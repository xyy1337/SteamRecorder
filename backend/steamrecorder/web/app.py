"""网页接口。所有处理函数都是 async 且不在事务中 await，与采集共用一个事件循环和数据库连接。"""
from __future__ import annotations

import contextlib
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .. import config, db
from ..analysis.relations import ACTIVE_FRIENDS_SQL, listed_friends, mutual_counts, mutual_people
from ..analysis.stats import play_stats
from ..analysis.store import hidden_play, partners, presence
from ..collector.engine import Collector
from ..discord_bot import INVITE, DiscordService, load_settings, read_token, save_settings, save_token
from ..steam.api import InvalidKey, SteamClient, SteamError, TargetNotFound
from ..steam.community import CommunityClient
from ..steam.leetify import LeetifyClient, LeetifyError, LeetifyKeyInvalid, LeetifyPlayerNotFound
from ..steam.steamid import is_steamid64
from . import extras
from .auth import COOKIE, TTL, Auth

PROBE_ID = "76561197960287930"  # Steam 文档里的示例账号，只用来验证 Key
log = logging.getLogger(__name__)
CSP = ("default-src 'self'; img-src 'self' data: https://*.steamstatic.com https://images.steamusercontent.com https://leetify.com; "
       "style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"


async def supervise(collector: Collector) -> None:
    """采集出错不影响网页；记录原因，一分钟后重试。"""
    while True:
        try:
            await collector.run()
        except* Exception as group:
            exc = group.exceptions[0]
            collector.error = str(exc) if isinstance(exc, SteamError) else f"内部错误 {type(exc).__name__}"
            log.error("采集停止：%s", collector.error, exc_info=None if isinstance(exc, SteamError) else exc)
        await collector.idle(60)


def create_app(collector: Collector, auth: Auth, *, collect: bool = True, dist: Path = DIST) -> FastAPI:
    con = collector.con
    recent: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    def together(steamid: str) -> list[dict[str, Any]]:
        """最近 30 天可能一起玩的人。好友多时计算较慢，缓存两分钟。"""
        now = time.time()
        if steamid not in recent or recent[steamid][0] < now - 120:
            for old in [k for k, v in recent.items() if v[0] < now - 120]:
                del recent[old]
            recent[steamid] = (now, partners(con, steamid, now - 30 * 86400, now))
        return recent[steamid][1]

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        bot = DiscordService(collector, auth)
        app.state.discord = bot
        bot.autostart = collect
        if collect:
            await bot.start()
        try:
            async with extras.running(*((supervise(collector), extras.maintain(collector)) if collect else ())):
                yield
        finally:
            await bot.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Response:
        path = request.url.path
        if path.startswith("/api/"):
            if request.method not in ("GET", "HEAD"):
                origin = request.headers.get("origin")
                if request.headers.get("x-steamrecorder") != "1" or (origin and urlsplit(origin).netloc != request.headers.get("host")):
                    return JSONResponse({"detail": "请求来源不对"}, 403)
            if path not in ("/api/login", "/api/me") and not auth.valid(request.cookies.get(COOKIE)):
                return JSONResponse({"detail": "请先登录"}, 401)
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        if path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        elif path.startswith("/assets/"):
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            # HTML 和根目录下的 favicon 等每次协商缓存，避免部署后拿到旧页面或旧图标
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    # ---- 登录 ----
    @app.get("/api/me")
    async def me(request: Request) -> dict[str, bool]:
        ok = auth.valid(request.cookies.get(COOKIE))
        return {"ok": ok, "initial": ok and auth.initial()}

    @app.post("/api/login")
    async def login(request: Request, password: Annotated[str, Body(embed=True, max_length=200)]) -> Response:
        try:
            # 反向代理写在 X-Forwarded-For 最后的才是它看到的地址，前面的可以伪造
            ip = request.headers.get("x-forwarded-for", "").rsplit(",", 1)[-1].strip() or (request.client.host if request.client else "")
            token = auth.login(password, ip)
        except PermissionError:
            raise HTTPException(429, "尝试次数过多，请 15 分钟后再试") from None
        if not token:
            raise HTTPException(400, "密码不对")
        resp = JSONResponse({"ok": True})
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        resp.set_cookie(COOKIE, token, max_age=TTL, httponly=True, samesite="strict", secure=secure)
        return resp

    @app.post("/api/logout")
    async def logout(request: Request) -> Response:
        auth.logout(request.cookies.get(COOKIE))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE)
        return resp

    @app.post("/api/password")
    async def password(request: Request, old: Annotated[str, Body(max_length=200)],
                       new: Annotated[str, Body(min_length=10, max_length=200)]) -> dict[str, bool]:
        if not auth.change(old, new, request.cookies[COOKIE]):
            raise HTTPException(400, "当前密码不对")
        return {"ok": True}

    # ---- 数据 ----
    def profile_or_404(steamid: str) -> Any:
        row = con.execute("SELECT * FROM profiles WHERE steamid = ?", (steamid,)).fetchone()
        if row is None:
            raise HTTPException(404, "没有监控这个账号")
        return row

    async def ensure_viewable(steamid: str) -> Any:
        """资料页可读账号：未入库的有效 SteamID 自动建 active=0 的缓存档案（不进监控名单和在线列表）。"""
        row = con.execute("SELECT * FROM profiles WHERE steamid = ?", (steamid,)).fetchone()
        if row is not None:
            if row["role"] != "target" and not row["active"]:
                con.execute("UPDATE profiles SET viewed_at = ? WHERE steamid = ? AND active = 0", (time.time(), steamid))
            return row
        if not is_steamid64(steamid) or not collector.client.has_key:
            raise HTTPException(404, "没有监控这个账号")
        try:
            created = await collector.ensure_cached(steamid)
        except SteamError as exc:
            raise HTTPException(502, str(exc)) from None
        if created is None:
            raise HTTPException(404, "没有监控这个账号")
        return created

    @app.get("/api/people")
    async def people() -> list[dict[str, Any]]:
        """名单和当前状态，targets 是此人属于哪些目标（目标包含自己）。超过 3 分钟没有新采样就是未知。"""
        belongs: dict[str, list[str]] = {}
        for r in con.execute(
            """SELECT steamid AS target, steamid FROM profiles WHERE role = 'target'
               UNION SELECT e.steamid, e.friend FROM friend_edges e JOIN profiles t ON t.steamid = e.steamid
               WHERE t.role = 'target' AND e.removed_at IS NULL"""):
            belongs.setdefault(r["steamid"], []).append(r["target"])
        fresh = time.time() - max(180, 2.5 * collector.cfg.presence_interval)
        rows = con.execute(
            """SELECT p.steamid, p.role, p.name, p.avatar, p.visibility, p.level, p.last_seen_active, g.icon,
                 s.state, s.game_id, s.game_name, s.started_at, s.ended_at,
                 (SELECT MIN(started_at) FROM presence_spans x WHERE x.steamid = p.steamid AND x.game_id = s.game_id
                    AND x.started_at >= COALESCE((SELECT MAX(ended_at) FROM presence_spans y WHERE y.steamid = p.steamid
                      AND y.game_id IS NOT s.game_id), 0)) AS game_since
               FROM profiles p LEFT JOIN presence_spans s ON s.steamid = p.steamid AND s.is_open
               LEFT JOIN games g ON g.appid = CAST(s.game_id AS INTEGER)
               WHERE p.active ORDER BY p.name COLLATE NOCASE""").fetchall()
        out = []
        for r in rows:
            known = r["state"] is not None and r["ended_at"] >= fresh
            status = "unknown" if not known else "game" if r["game_id"] else "online" if r["state"] else "offline"
            out.append({"steamid": r["steamid"], "role": r["role"], "name": r["name"] or r["steamid"], "avatar": r["avatar"],
                        "level": r["level"], "private": r["visibility"] not in (None, 3), "status": status, "state": r["state"],
                        "game": r["game_name"] if status == "game" else None, "appid": r["game_id"] if status == "game" else None,
                        "icon": r["icon"] if status == "game" else None,
                        "since": (r["game_since"] if status == "game" else r["started_at"]) if known else None,
                        "last_active": r["last_seen_active"], "targets": belongs.get(r["steamid"], [])})
        return out

    @app.get("/api/events")
    async def events(steamid: str | None = None, kinds: str | None = None, friends_of: str | None = None,
                     before: str | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 80) -> list[dict[str, Any]]:
        where, args = ["1"], []
        if steamid:
            where.append("e.steamid = ?")
            args.append(steamid)
        if friends_of:  # 某个目标和他现在的好友
            where.append("(e.steamid = ? OR e.steamid IN (SELECT steamid FROM (" + ACTIVE_FRIENDS_SQL.replace("?1", "?") + ")))")
            args += [friends_of, friends_of, friends_of, friends_of]
        if kinds:
            names = kinds.split(",")
            where.append(f"e.kind IN ({','.join('?' * len(names))})")
            args += names
        if before:
            try:
                at, last = before.split("_")
                args += [float(at), int(last)]
            except ValueError:
                raise HTTPException(400, "分页参数不对") from None
            where.append("(e.at, e.id) < (?, ?)")
        rows = con.execute(
            f"""SELECT e.*, p.name, p.avatar, p.role FROM events e JOIN profiles p USING (steamid)
                WHERE {' AND '.join(where)} ORDER BY e.at DESC, e.id DESC LIMIT ?""", (*args, limit)).fetchall()
        people = {r["steamid"]: r for r in con.execute("SELECT steamid, name, avatar FROM profiles")}
        out = []
        for r in rows:
            data = json.loads(r["data"])
            appid = data.get("appid") or data.get("new_id") or data.get("old_id")
            if appid and str(appid).isdigit() and (g := con.execute("SELECT * FROM games WHERE appid = ?", (int(appid),)).fetchone()):
                data |= {"icon": g["icon"], "icon_appid": g["appid"], "game": data.get("game") or g["name"]}
            if "friend" in data:
                known = people.get(data["friend"])
                data["friend_name"], data["friend_avatar"] = (known["name"] or data["friend"], known["avatar"]) if known else (data["friend"], None)
            if r["kind"].startswith("group_") and (g := con.execute("SELECT * FROM groups WHERE gid = ?", (data["item"],)).fetchone()):
                data["name"] = g["name"]
            out.append({"id": r["id"], "steamid": r["steamid"], "name": r["name"], "avatar": r["avatar"], "role": r["role"],
                        "kind": r["kind"], "at": r["at"], "data": data})
        return out

    @app.get("/api/profiles/{steamid}")
    async def profile(steamid: str) -> dict[str, Any]:
        p = dict(await ensure_viewable(steamid))
        p["bans"] = json.loads(p["bans"]) if p["bans"] else None
        now = time.time()  # 图表配色跟着游戏走：最近 90 天玩得最多的 7 个，按编号固定
        p["palette"] = sorted(g["appid"] for g in play_stats(con, steamid, now, 90, ZoneInfo("UTC"))["games"][:7])
        raw_leetify = json.loads(p.pop("leetify", None) or "{}")
        p["leetify"] = {"synced": p["leetify_at"] is not None, "not_found": bool(raw_leetify.get("not_found"))}
        p["look"] = json.loads(p["look"]) if p["look"] else None
        p["tags"] = json.loads(p["tags"])
        p["aliases"] = json.loads(p["aliases"]) if p["aliases"] else []
        p["friends"] = con.execute(f"SELECT COUNT(*) FROM ({ACTIVE_FRIENDS_SQL})", (steamid,)).fetchone()[0]
        p["counts"] = dict(con.execute(
            "SELECT kind, COUNT(*) FROM items WHERE steamid = ? AND removed_at IS NULL GROUP BY kind", (steamid,)).fetchall())
        p["synced"] = dict(con.execute("SELECT kind, at FROM item_syncs WHERE steamid = ?", (steamid,)).fetchall())
        p["achievements"] = con.execute("SELECT COUNT(*) FROM achievements WHERE steamid = ?", (steamid,)).fetchone()[0]
        p["tracked_since"] = con.execute("SELECT MIN(started_at) FROM presence_spans WHERE steamid = ?", (steamid,)).fetchone()[0]
        return p

    @app.get("/api/profiles/{steamid}/timeline")
    async def timeline(steamid: str, days: Annotated[int, Query(ge=1, le=60)] = 7) -> dict[str, Any]:
        await ensure_viewable(steamid)
        now = time.time()
        since = now - (days + 1) * 86400  # 多给一天，前端按浏览器时区切日
        spans = [{"start": max(r.started_at, since), "end": r.ended_at, "state": r.state, "game": r.game_name, "appid": r.game_id}
                 for r in presence(con, steamid, since, now)]
        hidden = [{**h.to_dict(), "start": max(h.start, since)} for h in hidden_play(con, steamid, since, now)]
        return {"now": now, "spans": spans, "hidden": hidden}

    @app.get("/api/profiles/{steamid}/games")
    async def games(steamid: str) -> list[dict[str, Any]]:
        await ensure_viewable(steamid)
        return [dict(r) for r in con.execute(
            """SELECT l.appid, g.name, g.icon, l.minutes, l.last_played, l.minutes - l.base AS gained,
                 c.total AS ach_total, (SELECT COUNT(*) FROM achievements a WHERE a.steamid = ?1 AND a.appid = l.appid) AS ach_done
               FROM (SELECT appid, minutes, last_played, MAX(at),
                       (SELECT minutes FROM playtime_log f WHERE f.steamid = ?1 AND f.appid = p.appid ORDER BY at LIMIT 1) AS base
                     FROM playtime_log p WHERE steamid = ?1 GROUP BY appid) l
               LEFT JOIN games g USING (appid) LEFT JOIN achievement_checks c ON c.steamid = ?1 AND c.appid = l.appid
               ORDER BY l.last_played DESC, l.minutes DESC""", (steamid,))]

    @app.get("/api/profiles/{steamid}/achievements")
    async def achievements(steamid: str, page: Annotated[int, Query(ge=1, le=10000)] = 1) -> dict[str, Any]:
        """一页 200 个，新的在前。"""
        await ensure_viewable(steamid)
        rows = con.execute(
            """SELECT a.appid, a.api, a.name, a.description, a.unlocked_at, g.name AS game, g.icon FROM achievements a
               LEFT JOIN games g USING (appid) WHERE a.steamid = ? ORDER BY a.unlocked_at DESC, a.appid, a.api LIMIT 200 OFFSET ?""",
            (steamid, (page - 1) * 200))
        return {"total": con.execute("SELECT COUNT(*) FROM achievements WHERE steamid = ?", (steamid,)).fetchone()[0],
                "items": [dict(r) for r in rows]}

    @app.get("/api/profiles/{steamid}/cs2")
    async def cs2(steamid: str) -> dict[str, Any]:
        """CS2 比赛记录，数据来自 Leetify。"""
        p = await ensure_viewable(steamid)
        raw = json.loads(p["leetify"] or "{}")
        matches = [dict(r) for r in con.execute(
            """SELECT match_id AS id, finished_at, data_source, map_name, outcome, score_for, score_against, kills, deaths,
                 assists, hs_kills, damage, adr, kd, rating, mvps, rounds_won, rounds_lost, notified, rank, rank_type
               FROM leetify_matches WHERE steamid = ? ORDER BY finished_at DESC LIMIT 100""", (steamid,))]
        return {"profile": raw or None, "matches": matches, "at": p["leetify_at"], "has_key": collector.leetify.has_key,
                "error": collector.leetify_error}

    @app.get("/api/profiles/{steamid}/cs2-teammates")
    async def cs2_teammates(steamid: str) -> list[dict[str, Any]]:
        """Leetify 比赛记录里的同队队友统计（最近 100 场，只保留同队 2 场及以上）。"""
        await ensure_viewable(steamid)
        rows = con.execute(
            "SELECT finished_at, outcome, rounds_won, rounds_lost, data_source, teammates FROM leetify_matches "
            "WHERE steamid = ? AND teammates IS NOT NULL ORDER BY finished_at DESC LIMIT 100", (steamid,)).fetchall()
        valve = {"matchmaking", "matchmaking_competitive", "matchmaking_premier", "matchmaking_wingman"}
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            try:
                mates = json.loads(r["teammates"])
            except (TypeError, ValueError):
                continue
            if not isinstance(mates, list):
                continue
            source = r["data_source"] or ""
            seconds = max(600, ((r["rounds_won"] or 0) + (r["rounds_lost"] or 0)) * 105 + 240)
            for m in mates:
                if not isinstance(m, dict) or not m.get("id"):
                    continue
                sid = str(m["id"])
                name = (m.get("name") or "").strip()
                item = out.setdefault(sid, {"steamid": sid, "name": name or sid, "matches": 0, "wins": 0, "losses": 0,
                                            "ties": 0, "seconds": 0, "last": None, "avatar": None, "tracked": False,
                                            "sources": {}, "platform_names": {}})
                item["matches"] += 1
                if name:
                    item["name"] = name
                if r["outcome"] in ("win", "loss", "tie"):
                    item[{"win": "wins", "loss": "losses", "tie": "ties"}[r["outcome"]]] += 1
                item["seconds"] += seconds
                item["last"] = max(item["last"] or 0, r["finished_at"])
                item["sources"][source] = item["sources"].get(source, 0) + 1
                if source not in valve and name:
                    item["platform_names"][source] = name
        result = [x for x in out.values() if x["matches"] >= 2]
        if result:
            ids = [x["steamid"] for x in result]
            cached = {r["steamid"]: r for r in con.execute("SELECT * FROM steam_cache")}
            now = time.time()
            need = [sid for sid in ids if sid not in cached or now - (cached[sid]["updated_at"] or 0) > 7 * 86400]
            if need:
                try:
                    players = await collector.client.summaries(need)
                    with con:
                        for sid, p in players.items():
                            con.execute(
                                "INSERT INTO steam_cache (steamid, name, avatar, updated_at) VALUES (?, ?, ?, ?) "
                                "ON CONFLICT(steamid) DO UPDATE SET name = excluded.name, avatar = excluded.avatar, "
                                "updated_at = excluded.updated_at",
                                (sid, p.get("personaname"), p.get("avatarfull"), now))
                    cached = {r["steamid"]: r for r in con.execute("SELECT * FROM steam_cache")}
                except SteamError:
                    pass
            for item in result:
                sid = item["steamid"]
                p = cached.get(sid)
                if p:
                    item["avatar"] = p["avatar"]
                    if p["name"]:
                        item["name"] = p["name"]
                tracked = con.execute("SELECT name, avatar FROM profiles WHERE steamid = ?", (sid,)).fetchone()
                if tracked:
                    item["tracked"] = True
                    if not item["avatar"]:
                        item["avatar"] = tracked["avatar"]
                item["winrate"] = round(item["wins"] / item["matches"], 4) if item["matches"] else 0
                item["third_party"] = [s for s in item["sources"] if s and s not in valve]
        return sorted(result, key=lambda x: (-x["matches"], -(x["last"] or 0)))

    @app.get("/api/profiles/{steamid}/items")
    async def items(steamid: str) -> list[dict[str, Any]]:
        await ensure_viewable(steamid)
        out = []
        for r in con.execute(
            """SELECT i.*, g.name AS group_name, g.url AS group_url, g.avatar AS group_avatar FROM items i
               LEFT JOIN groups g ON i.kind = 'group' AND g.gid = i.item_id
               WHERE i.steamid = ? AND i.kind NOT IN ('badge', 'game') ORDER BY COALESCE(i.at, i.first_seen) DESC, i.item_id DESC""", (steamid,)):
            data = json.loads(r["data"])
            if r["kind"] == "group":
                data = {"name": r["group_name"], "url": r["group_url"], "avatar": r["group_avatar"]}
            elif data.get("appid") and (g := con.execute("SELECT name, icon FROM games WHERE appid = ?", (data["appid"],)).fetchone()):
                data |= {"game": g["name"], "icon": g["icon"]}
            out.append({"kind": r["kind"], "id": r["item_id"], "at": r["at"], "first_seen": r["first_seen"],
                        "removed_at": r["removed_at"], "data": data})
        return out

    @app.post("/api/profiles/{steamid}/peek")
    async def peek_profile(steamid: str, section: Annotated[str, Body(embed=True, max_length=32)] = "all",
                           batch: Annotated[int, Body(embed=True, ge=1, le=40)] = 10) -> dict[str, Any]:
        """按需读取公开数据（Leetify、游戏库/徽章/好友/成就、社区 API 或单步社区网页），缓存并去重。"""
        await ensure_viewable(steamid)
        return await collector.peek(steamid, section=section, batch=batch)

    @app.get("/api/profiles/{steamid}/partners")
    async def partner_list(steamid: str) -> list[dict[str, Any]]:
        await ensure_viewable(steamid)
        return together(steamid)

    @app.get("/api/profiles/{steamid}/friends")
    async def friends(steamid: str) -> list[dict[str, Any]]:
        await ensure_viewable(steamid)
        played = {p["steamid"]: p for p in together(steamid)}
        mutual = mutual_counts(con, steamid)
        people = mutual_people(con, steamid)
        return [{**r, "tags": json.loads(r["tags"]), "mutual": mutual.get(r["steamid"], 0),
                 "mutual_friends": people.get(r["steamid"], []),
                 "together": round(played[r["steamid"]]["seconds"]) if r["steamid"] in played else 0,
                 "tier": played[r["steamid"]]["tier"] if r["steamid"] in played else None} for r in listed_friends(con, steamid)]

    # ---- 管理 ----
    @app.post("/api/key")
    async def set_key(key: Annotated[str, Body(embed=True, max_length=100)]) -> dict[str, bool]:
        """先向 Steam 验证，通过才保存。"""
        key = key.strip()
        if collector.cfg.key_from_env:
            raise HTTPException(409, "Key 写在 .env 里，请到那里修改")
        if not re.fullmatch(r"[0-9A-Fa-f]{32}", key):
            raise HTTPException(400, "Steam API Key 应该是 32 位字母和数字")
        probe = SteamClient(key, transport=collector.client.transport)
        try:
            await probe.summaries([PROBE_ID])
        except InvalidKey as exc:
            raise HTTPException(400, str(exc)) from None
        except SteamError as exc:
            raise HTTPException(502, f"暂时无法向 Steam 验证：{exc}") from None
        finally:
            await probe.close()
        config.write_secret(collector.cfg.key_path, key)
        collector.client.set_key(key)
        collector.error = None
        collector.wake.set()
        return {"ok": True}

    @app.post("/api/leetify_key")
    async def set_leetify_key(key: Annotated[str, Body(embed=True, max_length=200)]) -> dict[str, bool]:
        """先向 Leetify 验证，通过才保存。"""
        key = key.strip()
        if collector.cfg.leetify_key_from_env:
            raise HTTPException(409, "Key 写在 .env 里，请到那里修改")
        if not re.fullmatch(r"[A-Za-z0-9._\-]{8,200}", key):
            raise HTTPException(400, "Leetify API Key 格式不对")
        probe = LeetifyClient(key, transport=collector.leetify.transport)
        try:
            await probe.validate_key(key)
        except LeetifyKeyInvalid:
            raise HTTPException(400, "Leetify API Key 不对或已失效") from None
        except LeetifyPlayerNotFound:
            pass  # Key 有效，只是示例账号没被 Leetify 收录
        except LeetifyError as exc:
            raise HTTPException(502, f"暂时无法向 Leetify 验证：{exc}") from None
        finally:
            await probe.close()
        config.write_secret(collector.cfg.leetify_key_path, key)
        collector.leetify.set_key(key)
        collector.leetify_error = None
        now = time.time()
        con.execute("UPDATE jobs SET due_at = ? WHERE kind = 'leetify' AND due_at > ?", (now, now))
        collector.wake.set()
        return {"ok": True}

    @app.post("/api/targets")
    async def add_target(target: Annotated[str, Body(embed=True, max_length=200)]) -> dict[str, str]:
        try:
            steamid = await collector.client.resolve(target)
        except TargetNotFound as exc:
            raise HTTPException(404, str(exc)) from None
        except SteamError as exc:
            raise HTTPException(502, str(exc)) from None
        collector.add_target(steamid)
        return {"steamid": steamid}

    @app.delete("/api/targets/{steamid}")
    async def remove_target(steamid: str) -> dict[str, bool]:
        if profile_or_404(steamid)["role"] != "target":
            raise HTTPException(400, "这个账号不是目标")
        collector.remove_target(steamid)
        return {"ok": True}

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        now = time.time()
        return {
            "now": now, "last_poll": collector.last_poll, "error": collector.error if collector.client.has_key else None,
            "key": collector.client.has_key, "key_from_env": collector.cfg.key_from_env,
            "leetify_key": collector.leetify.has_key, "leetify_key_from_env": collector.cfg.leetify_key_from_env,
            "leetify_error": collector.leetify_error if collector.leetify.has_key else None,
            "calls": collector.calls_today(), "soft_limit": collector.cfg.soft_limit, "hard_limit": collector.cfg.hard_limit,
            "paused_until": collector.paused_until if collector.paused_until > now else None,
            "community_paused_until": collector.community_paused_until if collector.community_paused_until > now else None,
            "teammates_blocked": bool(collector.teammates_blocked and collector.leetify_web_paused_until > now),
            "jobs": [dict(r) for r in con.execute(
                """SELECT kind, COUNT(*) AS total, SUM(failures > 0) AS failing, MIN(due_at) AS next FROM jobs
                   JOIN profiles USING (steamid) WHERE active GROUP BY kind""")],
        }

    extras.register(app, collector, profile_or_404, together)

    @app.get("/api/discord")
    async def discord_settings() -> dict[str, Any]:
        data = load_settings(con)
        token = read_token(collector.cfg.data_dir)
        bot = getattr(app.state, "discord", None)
        return {
            **data,
            "configured": bool(token),
            "token_from_env": bool(__import__("os").environ.get("DISCORD_BOT_TOKEN", "").strip()),
            "connected": bool(bot and bot.ready),
            "invite": INVITE,
            "friends": [dict(r) for r in con.execute("SELECT steamid, name FROM profiles WHERE steamid IN (SELECT steamid FROM discord_friends) ORDER BY name")],
        }

    @app.put("/api/discord")
    async def save_discord(body: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
        try:
            save_settings(con, body)
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from None
        if "token" in body and not __import__("os").environ.get("DISCORD_BOT_TOKEN", "").strip():
            token = str(body.get("token") or "").strip()
            if len(token) > 200:
                raise HTTPException(400, "Token 太长")
            before = read_token(collector.cfg.data_dir)
            save_token(collector.cfg.data_dir, token)
            bot = getattr(app.state, "discord", None)
            if bot is not None and before != read_token(collector.cfg.data_dir) and getattr(bot, "autostart", False):
                await bot.restart()
        return await discord_settings()

    @app.post("/api/discord/test")
    async def discord_test() -> dict[str, Any]:
        bot = getattr(app.state, "discord", None)
        if bot is None or not bot.token():
            raise HTTPException(400, "还没有配置 Discord Bot Token")
        try:
            sent = await bot.send_dm("SteamRecorder 测试消息")
        except Exception:  # noqa: BLE001
            raise HTTPException(502, "测试消息发送失败") from None
        if sent == 0:
            raise HTTPException(400, "还没有已登录的 Discord 用户")
        return {"sent": sent}

    # ---- 前端 ----
    if dist.is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"))

        root = dist.resolve()

        @app.get("/{path:path}")
        async def spa(path: str) -> Response:
            if path.startswith("api/"):
                raise HTTPException(404)
            candidate = (dist / path).resolve()
            if candidate.parent == root and candidate.is_file() and candidate.name != "index.html":
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")


    return app


def serve(host: str, port: int) -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = config.load()
    con = db.connect(cfg.db_path)
    with db.exclusive(cfg.data_dir):
        collector = Collector(con, SteamClient(cfg.api_key), cfg, community=CommunityClient())
        app = create_app(collector, Auth(con, cfg.data_dir))
        log.info("SteamRecorder 启动：http://%s:%s", host, port)
        uvicorn.run(app, host=host, port=port, log_level="info", access_log=False, server_header=False)
