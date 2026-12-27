"""采集引擎：状态轮询 + 持久化的到期任务队列。

原则：请求失败、资料未公开、程序没在运行，都是“未知”，绝不记成离线或删除。
任务到期时间存在数据库里，重启后接着跑，也便于用虚拟时钟测试。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
import time
import zlib
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, ClassVar

from ..analysis.store import hidden_play
from ..config import Settings
from ..db import transaction
from ..steam.api import InvalidKey, RateLimited, SteamClient, SteamError
from ..steam.community import SPACING, CommunityBlocked, CommunityClient, CommunityError, Item, Page
from ..steam.leetify import LeetifyClient, LeetifyError, LeetifyPlayerNotFound, LeetifyRateLimited

log = logging.getLogger(__name__)
SYNC_LAG = 2 * 3600  # Steam 上报时长可能延迟
FRIEND_JOBS = ("library", "friends", "bans")
API_JOBS = (*FRIEND_JOBS, "achievements", "badges", "groups", "screenshots", "artworks", "guides", "leetify", "wishlist", "look")
COMMUNITY_JOBS = ("details", "comments", "reviews", "group_names", "aliases")
BAN_FIELDS = ("CommunityBanned", "VACBanned", "NumberOfVACBans", "NumberOfGameBans", "EconomyBan")

LEETIFY_SUMMARY = ("name", "privacy_mode", "winrate", "total_matches", "first_match_date", "ranks", "rating", "stats")


def _num(value: Any, cast: Callable[[Any], Any]) -> Any:
    try:
        return cast(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _parse_time(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def leetify_summary(raw: dict[str, Any]) -> dict[str, Any]:
    """只保留页面用得到的字段，不把整份资料（含最近队友）塞进数据库。"""
    out = {k: raw.get(k) for k in LEETIFY_SUMMARY}
    if isinstance(out.get("stats"), dict):
        out["stats"] = {k: v for k, v in out["stats"].items() if isinstance(v, (int, float))}
    return out


def leetify_match(steamid: str, match: dict[str, Any]) -> tuple[Any, ...] | None:
    """把一场 Leetify 比赛整理成一行；找不到自己的数据就返回 None。"""
    match_id = match.get("id")
    finished = _parse_time(match.get("finished_at"))
    if not match_id or finished is None:
        return None
    stats = next((s for s in match.get("stats") or [] if s.get("steam64_id") == steamid), None)
    if stats is None:
        return None
    team = stats.get("initial_team_number")
    own, other = 0, 0
    for ts in match.get("team_scores") or []:
        if ts.get("team_number") == team:
            own = _num(ts.get("score"), int) or 0
        else:
            other = _num(ts.get("score"), int) or 0
    outcome = "win" if own > other else "loss" if own < other else "tie"
    return (
        str(match_id), finished, match.get("data_source"), match.get("map_name"), outcome, own, other,
        _num(stats.get("total_kills"), int), _num(stats.get("total_deaths"), int), _num(stats.get("total_assists"), int),
        _num(stats.get("total_hs_kills"), int), _num(stats.get("total_damage"), int), _num(stats.get("dpr"), float),
        _num(stats.get("kd_ratio"), float), _num(stats.get("leetify_rating"), float), _num(stats.get("mvps"), int),
        _num(stats.get("rounds_won"), int), _num(stats.get("rounds_lost"), int),
    )
ACH_PRIVATE = -1  # achievement_checks.total：这款游戏的成就未公开


class Collector:
    def __init__(
        self, con: sqlite3.Connection, client: SteamClient, settings: Settings, clock: Callable[[], float] = time.time,
        community: CommunityClient | None = None, leetify: LeetifyClient | None = None,
    ) -> None:
        self.con, self.client, self.cfg, self.clock = con, client, settings, clock
        self.community = community
        self.leetify = leetify or LeetifyClient(settings.leetify_key)
        self.leetify_error: str | None = None
        self.leetify_paused_until = 0.0
        self.leetify_web_paused_until = 0.0
        self.teammate_delay = 0.8
        self.paused_until = 0.0
        # 存库：重启后也要等满，不能马上再去碰限制
        paused = con.execute("SELECT until FROM pauses WHERE source = 'community'").fetchone()
        self.community_paused_until = paused[0] if paused else 0.0
        teammate_pause = con.execute("SELECT until FROM pauses WHERE source = 'leetify_teammates'").fetchone()
        self.leetify_web_paused_until = teammate_pause[0] if teammate_pause else 0.0
        self.teammates_blocked = self.clock() < self.leetify_web_paused_until
        self.last_poll: float | None = None
        self.error: str | None = None
        self.wake = asyncio.Event()  # 名单或 Key 有变化时立即采样，不等下一分钟
        self._peek_locks: dict[str, asyncio.Lock] = {}  # 同一人的按需读取去重，不阻塞采集主循环
        if community:
            community.on_call = self._count_call
        client.on_call = self._count_call

    # ---- 额度 ------------------------------------------------------------
    def _day(self) -> str:
        return datetime.fromtimestamp(self.clock(), UTC).strftime("%Y-%m-%d")

    def _count_call(self, method: str) -> None:
        self.con.execute(
            "INSERT INTO api_usage VALUES (?, ?, 1) ON CONFLICT DO UPDATE SET calls = calls + 1", (self._day(), method)
        )

    def calls_today(self) -> int:
        return self.con.execute("SELECT COALESCE(SUM(calls), 0) FROM api_usage WHERE method <> 'community' AND day = ?", (self._day(),)).fetchone()[0]

    # ---- 名单 ------------------------------------------------------------
    def add_target(self, steamid: str) -> None:
        with transaction(self.con):
            self._ensure_profile(steamid, "target")

    def remove_target(self, steamid: str) -> None:
        """取消目标：仍是其他目标好友的降为好友，其余连同数据一起删除。"""
        with transaction(self.con):
            self.con.execute("UPDATE profiles SET role = 'friend' WHERE steamid = ?", (steamid,))
            self.con.execute(
                """DELETE FROM profiles WHERE role = 'friend' AND NOT EXISTS (
                     SELECT 1 FROM friend_edges e JOIN profiles t ON t.steamid = e.steamid
                     WHERE t.role = 'target' AND e.friend = profiles.steamid)"""
            )
            self.con.execute("DELETE FROM friend_edges WHERE friend NOT IN (SELECT steamid FROM profiles)")
            self.con.execute(
                f"DELETE FROM jobs WHERE steamid = ? AND kind NOT IN ({','.join('?' * len(FRIEND_JOBS))})", (steamid, *FRIEND_JOBS)
            )
            self.con.execute("DELETE FROM item_syncs WHERE steamid = ? AND kind = 'friend'", (steamid,))
            self.con.execute("DELETE FROM events WHERE steamid = ? AND kind IN ('friend_added', 'friend_removed')", (steamid,))
            self._refresh_active()

    def _ensure_profile(self, steamid: str, role: str) -> None:
        now = self.clock()
        old = self.con.execute("SELECT role, active FROM profiles WHERE steamid = ?", (steamid,)).fetchone()
        self.con.execute(
            """INSERT INTO profiles (steamid, role, added_at) VALUES (?, ?, ?)
               ON CONFLICT DO UPDATE SET active = 1,
                 role = CASE WHEN excluded.role = 'target' THEN 'target' ELSE role END""",
            (steamid, role, now),
        )
        if old and old["active"] and (role == "friend" or old["role"] == "target"):
            return
        self.wake.set()
        for kind in (*API_JOBS, *COMMUNITY_JOBS) if role == "target" else FRIEND_JOBS:
            # 目标立即采集；好友按 ID 打散到一个周期内，避免同时到期
            due = now if role == "target" else now + zlib.crc32(f"{kind}{steamid}".encode()) % int(self.cfg.friend_library)
            self.con.execute(
                """INSERT INTO jobs (steamid, kind, due_at) VALUES (?, ?, ?)
                   ON CONFLICT DO UPDATE SET due_at = MIN(due_at, excluded.due_at), failures = 0""",
                (steamid, kind, due),
            )

    def ensure_jobs(self) -> None:
        """升级后给已有目标补上新增的任务。"""
        for kind in (*API_JOBS, *COMMUNITY_JOBS):
            self.con.execute(
                "INSERT OR IGNORE INTO jobs (steamid, kind, due_at) SELECT steamid, ?, ? FROM profiles WHERE role = 'target'",
                (kind, self.clock()),
            )

    def _refresh_active(self) -> None:
        """不再是任何目标好友的人停止采集，但保留历史。"""
        self.con.execute(
            """UPDATE profiles SET active = (role = 'target' OR EXISTS (
                 SELECT 1 FROM friend_edges e JOIN profiles t ON t.steamid = e.steamid
                 WHERE t.role = 'target' AND e.friend = profiles.steamid AND e.removed_at IS NULL))"""
        )
        self.con.execute("UPDATE presence_spans SET is_open = 0 WHERE is_open AND steamid IN "
                         "(SELECT steamid FROM profiles WHERE NOT active)")

    def _event(self, steamid: str, kind: str, *, when: float | None = None, **data: Any) -> None:
        """when：Steam 给出的真实时间；没有就用发现的时间。"""
        self.con.execute(
            "INSERT INTO events (steamid, kind, at, data) VALUES (?, ?, ?, ?)",
            (steamid, kind, when or self.clock(), json.dumps(data, ensure_ascii=False)),
        )

    # ---- 状态 ------------------------------------------------------------
    async def poll_presence(self) -> None:
        ids = [r[0] for r in self.con.execute("SELECT steamid FROM profiles WHERE active")]
        if not ids:
            return
        players = await self.client.summaries(ids)
        self.last_poll, self.error = self.clock(), None
        with transaction(self.con):
            for steamid in ids:
                if steamid in players:
                    self._record_presence(steamid, players[steamid])

    def _record_presence(self, steamid: str, p: dict[str, Any]) -> None:
        now = self.clock()
        old = self.con.execute("SELECT * FROM profiles WHERE steamid = ?", (steamid,)).fetchone()
        if old is None:  # 请求期间被删除
            return
        name, avatar = p.get("personaname"), p.get("avatarfull")
        visibility = int(p.get("communityvisibilitystate", 1))
        for field, new in (("name", name), ("avatar", avatar), ("visibility", visibility)):
            if old[field] is not None and old[field] != new:
                self._event(steamid, "profile", field=field, old=old[field], new=new)
        state = int(p.get("personastate", 0))
        self.con.execute(
            """UPDATE profiles SET name = ?, avatar = ?, visibility = ?,
                 last_seen_active = CASE WHEN ? THEN ? ELSE last_seen_active END WHERE steamid = ?""",
            (name, avatar, visibility, state != 0, now, steamid),
        )
        span = self.con.execute("SELECT * FROM presence_spans WHERE steamid = ? AND is_open", (steamid,)).fetchone()
        if visibility != 3:  # 未公开的资料永远显示离线，不能采信
            if span:
                self.con.execute("UPDATE presence_spans SET is_open = 0 WHERE id = ?", (span["id"],))
            return
        key = (state, p.get("gameid"), p.get("gameextrainfo"), p.get("lobbysteamid"), p.get("gameserversteamid") or p.get("gameserverip"))
        continuous = span and now - span["ended_at"] <= max(180, 2.5 * self.cfg.presence_interval)
        old_key = tuple(span[k] for k in ("state", "game_id", "game_name", "lobby", "server")) if span else None
        if continuous and old_key == key:
            self.con.execute("UPDATE presence_spans SET ended_at = ? WHERE id = ?", (now, span["id"]))
            return
        if span:
            end = now if continuous else span["ended_at"]
            self.con.execute("UPDATE presence_spans SET is_open = 0, ended_at = ? WHERE id = ?", (end, span["id"]))
        self.con.execute(
            """INSERT INTO presence_spans (steamid, state, game_id, game_name, lobby, server, started_at, ended_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (steamid, *key, now, now),
        )
        if continuous:
            if old_key[1] != key[1]:
                self._event(steamid, "game", old=old_key[2], new=key[2], old_id=old_key[1], new_id=key[1])
            if (old_key[0] == 0) != (state == 0):
                self._event(steamid, "online" if state else "offline")

    # ---- 深度任务 --------------------------------------------------------
    def _interval(self, kind: str, profile: sqlite3.Row, calls: int) -> float:
        c = self.cfg
        if profile["role"] == "target":
            return getattr(c, "target_details" if kind == "group_names" else f"target_{kind}")
        value = {"library": c.friend_library, "friends": c.friend_friends, "bans": c.friend_bans}[kind]
        if kind == "library" and self.clock() - (profile["last_seen_active"] or profile["added_at"]) > c.idle_after:
            value = c.idle_library
        return value * 4 if calls >= c.soft_limit else value

    async def run_due_jobs(self, limit: int = 50) -> int:
        """跑到期任务，返回处理数量。限流时整体暂停，单个任务失败则指数退避。"""
        calls = self.calls_today()
        if calls >= self.cfg.hard_limit or self.clock() < self.paused_until:
            return 0
        rows = self.con.execute(
            f"""SELECT j.kind, j.failures, p.* FROM jobs j JOIN profiles p USING (steamid)
               WHERE j.due_at <= ? AND p.active AND j.kind IN ({','.join('?' * len(API_JOBS))})
               ORDER BY p.role = 'target' DESC, j.due_at LIMIT ?""",
            (self.clock(), *API_JOBS, limit),
        ).fetchall()
        done = 0
        bans = [r for r in rows if r["kind"] == "bans"]
        batches = [("bans", bans)] if bans else []
        batches += [(r["kind"], [r]) for r in rows if r["kind"] != "bans"]
        for kind, group in batches:
            if kind == "leetify" and (not self.leetify.has_key or self.clock() < self.leetify_paused_until):
                delay = 300.0 if not self.leetify.has_key else max(30.0, self.leetify_paused_until - self.clock())
                for r in group:
                    self._reschedule(r, delay, r["failures"])
                continue
            try:
                if kind == "bans":
                    await self._bans([r["steamid"] for r in group])
                else:
                    await getattr(self, f"_{kind}")(group[0])
            except LeetifyRateLimited as exc:
                self.leetify_paused_until = self.clock() + max(60.0, exc.retry_after)
                self.leetify_error = str(exc)
                log.warning("%s，暂停 %.0f 秒", exc, max(60.0, exc.retry_after))
                for r in group:
                    self._reschedule(r, min(3600, 60 * 2 ** r["failures"]), r["failures"] + 1)
            except LeetifyError as exc:
                log.warning("%s", exc)
                self.leetify_error = str(exc)
                for r in group:
                    self._reschedule(r, min(3600, 60 * 2 ** r["failures"]), r["failures"] + 1)
            except RateLimited as exc:
                self.paused_until = self.clock() + max(60.0, exc.retry_after)
                log.warning("%s，暂停 %.0f 秒", exc, max(60.0, exc.retry_after))
                break
            except InvalidKey:
                raise
            except SteamError as exc:
                log.warning("%s", exc)
                for r in group:
                    self._reschedule(r, min(3600, 60 * 2 ** r["failures"]), r["failures"] + 1)
            else:
                for r in group:
                    self._reschedule(r, self._interval(kind, r, calls), 0)
            done += len(group)
        return done

    def _reschedule(self, row: sqlite3.Row, delay: float, failures: int) -> None:
        self.con.execute(
            "UPDATE jobs SET due_at = ?, failures = ? WHERE steamid = ? AND kind = ?",
            (self.clock() + delay, failures, row["steamid"], row["kind"]),
        )

    def _exists(self, steamid: str) -> bool:
        return self.con.execute("SELECT 1 FROM profiles WHERE steamid = ?", (steamid,)).fetchone() is not None

    async def _library(self, profile: sqlite3.Row, *, track_items: bool = False) -> None:
        steamid = profile["steamid"]
        games = await self.client.owned_games(steamid)
        now = self.clock()
        with transaction(self.con):
            if not self._exists(steamid):
                return
            # 每个游戏的最新一条时长
            known = {
                r["appid"]: r
                for r in self.con.execute(
                    "SELECT appid, minutes, last_played, MAX(at) AS at FROM playtime_log WHERE steamid = ? GROUP BY appid", (steamid,)
                )
            }
            hidden_total = bool(games) and not any(g.get("playtime_forever") for g in games) and any(
                r["minutes"] for r in known.values()
            )
            public = games is not None and not hidden_total
            if profile["playtime_public"] is not None and bool(profile["playtime_public"]) != public:
                self._event(steamid, "privacy", item="playtime", public=public)
            self.con.execute("UPDATE profiles SET playtime_public = ? WHERE steamid = ?", (public, steamid))
            if not public:
                return  # 不记为有效检查，也不把时长归零
            last_check = self.con.execute("SELECT MAX(at) FROM library_checks WHERE steamid = ?", (steamid,)).fetchone()[0]
            grew = False
            grown: list[int] = []
            for g in games:
                appid, minutes = int(g["appid"]), int(g.get("playtime_forever", 0))
                played = int(g.get("rtime_last_played", 0)) or None
                if g.get("name"):
                    self.con.execute(
                        """INSERT INTO games (appid, name, icon) VALUES (?, ?, ?) ON CONFLICT DO UPDATE
                           SET name = excluded.name, icon = excluded.icon WHERE name <> excluded.name OR icon IS NOT excluded.icon""",
                        (appid, g["name"], g.get("img_icon_url") or None),
                    )
                prev = known.get(appid)
                if prev is None and not minutes:
                    continue
                if prev is None and last_check and minutes * 60 <= now - last_check + SYNC_LAG:
                    # 新出现且时长合理：从 0 起算；时长过大的多半是刚取消隐藏，只作基线
                    self._playtime(steamid, appid, last_check, 0, None)
                if prev is None or prev["minutes"] != minutes or prev["last_played"] != played:
                    self._playtime(steamid, appid, now, minutes, played)
                if prev is not None and minutes > prev["minutes"]:
                    grew = True
                    grown.append(appid)
            if (profile["role"] == "target" or track_items) and games:
                self._sync_library(steamid, [int(g["appid"]) for g in games])
            self.con.execute("INSERT OR IGNORE INTO library_checks VALUES (?, ?)", (steamid, now))
            if grew:
                self.con.execute("UPDATE profiles SET last_seen_active = ? WHERE steamid = ?", (now, steamid))
                self._record_hidden(steamid)
        if grew and profile["role"] == "friend" and profile["active"] and grown:
            await self._friend_hidden_achievements(steamid, grown)

    def _sync_library(self, steamid: str, appids: list[int]) -> None:
        """入库和消失。一次少掉一大批多半是接口没返回全，不判断消失。"""
        old = {r[0] for r in self.con.execute(
            "SELECT item_id FROM items WHERE steamid = ? AND kind = 'game' AND removed_at IS NULL", (steamid,))}
        lost = len(old - {str(a) for a in appids})
        self._sync_items(steamid, "game", Page([Item(str(a), None, {"appid": a}) for a in appids], lost <= max(5, len(old) // 5)))

    async def _leetify(self, profile: sqlite3.Row) -> None:
        """定时同步：比赛与摘要入库后，补齐段位和同队队友。"""
        if await self._leetify_core(profile):
            await self._backfill_ranks(profile["steamid"])
            await self._backfill_teammates(profile["steamid"])

    async def _leetify_core(self, profile: sqlite3.Row) -> bool:
        """Leetify 的比赛历史：首次同步的历史比赛标为 past 写进动态，之后的新比赛正常记录。"""
        steamid = profile["steamid"]
        try:
            matches = await self.leetify.matches(steamid)
            summary = await self.leetify.profile(steamid)
            extra = await self.leetify.sidebar_ranks(steamid)
        except LeetifyPlayerNotFound:
            with transaction(self.con):
                if self._exists(steamid):
                    self.con.execute("UPDATE profiles SET leetify = ?, leetify_at = ? WHERE steamid = ?",
                                     (json.dumps({"not_found": True}), self.clock(), steamid))
                    self.leetify_error = None
            return False
        now = self.clock()
        rows = [row for m in matches if (row := leetify_match(steamid, m)) is not None]
        with transaction(self.con):
            if not self._exists(steamid):
                return
            self.leetify_error = None
            first = profile["leetify_at"] is None
            known = {r["match_id"] for r in self.con.execute("SELECT match_id FROM leetify_matches WHERE steamid = ?", (steamid,))}
            for row in rows:
                match_id = row[0]
                if match_id in known:
                    self.con.execute(
                        """UPDATE leetify_matches SET finished_at = ?, data_source = ?, map_name = ?, outcome = ?, score_for = ?,
                             score_against = ?, kills = ?, deaths = ?, assists = ?, hs_kills = ?, damage = ?, adr = ?, kd = ?,
                             rating = ?, mvps = ?, rounds_won = ?, rounds_lost = ?, seen_at = ? WHERE steamid = ? AND match_id = ?""",
                        (*row[1:], now, steamid, match_id))
                    continue
                old_match = first or row[1] < profile["added_at"]
                self.con.execute(
                    """INSERT INTO leetify_matches (steamid, match_id, finished_at, data_source, map_name, outcome, score_for,
                         score_against, kills, deaths, assists, hs_kills, damage, adr, kd, rating, mvps, rounds_won, rounds_lost,
                         seen_at, notified) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (steamid, *row, now, 1 if old_match else 0))
                self._event(steamid, "cs2", when=row[1], match=True, match_id=match_id, map=row[3], outcome=row[4],
                            score_for=row[5], score_against=row[6], kills=row[7], deaths=row[8], assists=row[9],
                            hs_kills=row[10], damage=row[11], adr=row[12], rating=row[14], mvps=row[15], data_source=row[2],
                            **({"past": True} if old_match else {}))
            stored = leetify_summary(summary)
            if extra:
                ranks = dict(stored.get("ranks") or {})
                for key in ("perfect_world", "faceit", "faceit_elo"):
                    if extra.get(key) is not None:
                        ranks[key] = extra[key]
                stored["ranks"] = ranks
            self.con.execute("UPDATE profiles SET leetify = ?, leetify_at = ? WHERE steamid = ?",
                             (json.dumps(stored, ensure_ascii=False), now, steamid))
        return True

    async def _backfill_teammates(self, steamid: str, limit: int = 100) -> None:
        """给还没有队友数据的比赛补上同队队友（Leetify 单场详情，放慢速度，限流就暂停）。"""
        if self.clock() < self.leetify_web_paused_until:
            return
        rows = self.con.execute(
            "SELECT match_id FROM leetify_matches WHERE steamid = ? AND teammates IS NULL ORDER BY finished_at DESC LIMIT ?",
            (steamid, limit),
        ).fetchall()
        for r in rows:
            mates = await self.leetify.game_teammates(steamid, r["match_id"])
            if mates is None:
                # 失败时保留已有队友数据，并暂停一段时间，避免页面反复请求
                self.leetify_web_paused_until = self.clock() + 6 * 3600
                self.teammates_blocked = True
                self.con.execute(
                    "INSERT OR REPLACE INTO pauses VALUES ('leetify_teammates', ?)",
                    (self.leetify_web_paused_until,),
                )
                log.warning("Leetify 队友详情暂时读不到，已保留现有数据，6 小时内不再重复请求")
                return
            if self.teammates_blocked:
                self.teammates_blocked = False
                self.con.execute("DELETE FROM pauses WHERE source = 'leetify_teammates'")
            with transaction(self.con):
                if not self._exists(steamid):
                    return
                self.con.execute("UPDATE leetify_matches SET teammates = ? WHERE steamid = ? AND match_id = ?",
                                 (json.dumps(mates, ensure_ascii=False), steamid, r["match_id"]))
            await asyncio.sleep(self.teammate_delay)

    async def _backfill_ranks(self, steamid: str) -> None:
        """给还没有段位的比赛补上段位（Leetify 网页公开接口，批量请求）。"""
        rows = self.con.execute(
            "SELECT match_id FROM leetify_matches WHERE steamid = ? AND rank IS NULL AND rank_type IS NULL "
            "ORDER BY finished_at DESC LIMIT 100", (steamid,)
        ).fetchall()
        if not rows:
            return
        ids = [r["match_id"] for r in rows]
        found = await self.leetify.game_ranks(steamid, ids)
        if found is None:
            return  # 请求失败，下次再试，不标记为已查
        with transaction(self.con):
            if not self._exists(steamid):
                return
            for mid in ids:
                info = found.get(mid)
                if info and info.get("rank") is not None:
                    self.con.execute("UPDATE leetify_matches SET rank = ?, rank_type = ? WHERE steamid = ? AND match_id = ?",
                                     (info["rank"], info.get("rank_type"), steamid, mid))
                else:
                    self.con.execute("UPDATE leetify_matches SET rank_type = -1 WHERE steamid = ? AND match_id = ?", (steamid, mid))

    async def _wishlist(self, profile: sqlite3.Row) -> None:
        steamid = profile["steamid"]
        wanted = await self.client.wishlist(steamid)
        if wanted is None:
            return
        have = {r[0] for r in self.con.execute("SELECT appid FROM games")}
        names = await self.client.store_names([a for a in wanted if a not in have])
        with transaction(self.con):
            if not self._exists(steamid):
                return
            self.con.executemany("INSERT OR IGNORE INTO games (appid, name, icon) VALUES (?, ?, ?)", [(a, n, i) for a, (n, i) in names.items()])
            self._sync_items(steamid, "wishlist", Page([Item(str(a), at or None, {"appid": a}) for a, at in wanted.items()], True))

    async def _look(self, profile: sqlite3.Row) -> None:
        steamid = profile["steamid"]
        if profile["visibility"] != 3:
            return
        new = await self.client.look(steamid)
        if new is None:
            return
        with transaction(self.con):
            old = json.loads(profile["look"]) if profile["look"] else None
            if old is not None and self._exists(steamid):
                changes = [{"slot": k, "old": old.get(k), "new": new.get(k)} for k in new.keys() | old.keys() if old.get(k) != new.get(k)]
                if changes:
                    self._event(steamid, "look", changes=sorted(changes, key=lambda c: c["slot"]))
            self.con.execute("UPDATE profiles SET look = ? WHERE steamid = ?", (json.dumps(new, ensure_ascii=False), steamid))

    async def _friend_hidden_achievements(self, steamid: str, grown: list[int], limit: int = 2) -> None:
        """好友的时长在显示离线期间增长时，补查这些游戏的成就，作为隐身游玩的旁证。

        好友平时不采集成就。每次游戏库检查最多查 `limit` 款游戏；只在最近一次观察是离线、
        且该游戏自上次成就检查后没有查过时才查；接近每日额度或被限流时跳过。
        """
        if self.calls_today() >= self.cfg.soft_limit or self.clock() < self.paused_until:
            return
        last = self.con.execute(
            "SELECT state FROM presence_spans WHERE steamid = ? ORDER BY started_at DESC LIMIT 1", (steamid,)
        ).fetchone()
        if last is None or last["state"] != 0:
            return
        recent = hidden_play(self.con, steamid, self.clock() - 2 * 86400, self.clock())
        hidden_apps = {h.appid for h in recent}
        due = []
        for appid in grown:
            checked = self.con.execute(
                "SELECT at, total FROM achievement_checks WHERE steamid = ? AND appid = ?", (steamid, appid)
            ).fetchone()
            changed = self.con.execute(
                "SELECT MAX(at) FROM playtime_log WHERE steamid = ? AND appid = ?", (steamid, appid)
            ).fetchone()[0]
            if checked is not None and changed is not None and checked["at"] >= changed:
                continue  # 这次增长之后已经查过
            if checked is not None and checked["total"] == ACH_PRIVATE and self.clock() - checked["at"] < 86400:
                continue
            due.append(appid)
        # 已推断出隐身游玩的游戏优先
        due.sort(key=lambda a: a not in hidden_apps)
        for appid in due[:limit]:
            checked = self.con.execute(
                "SELECT total FROM achievement_checks WHERE steamid = ? AND appid = ?", (steamid, appid)
            ).fetchone()
            result = await self.client.achievements(steamid, appid)
            total = ACH_PRIVATE if result is None else len(result)
            with transaction(self.con):
                if not self._exists(steamid):
                    return
                for a in result or []:
                    if not a.get("achieved"):
                        continue
                    at = int(a.get("unlocktime") or 0)
                    new = self.con.execute(
                        "INSERT OR IGNORE INTO achievements VALUES (?, ?, ?, ?, ?, ?)",
                        (steamid, appid, a["apiname"], a.get("name") or a["apiname"], a.get("description") or None, at),
                    ).rowcount
                    past = {"past": True} if checked is None or checked["total"] == ACH_PRIVATE else {}
                    if new and (at or not past):
                        self._event(steamid, "achievement", when=at, appid=appid, name=a.get("name") or a["apiname"],
                                    description=a.get("description") or None, unlocked_at=at, **past)
                self.con.execute("INSERT OR REPLACE INTO achievement_checks VALUES (?, ?, ?, ?)",
                                 (steamid, appid, self.clock(), total))
        if due:
            self._record_hidden(steamid)

    def _record_hidden(self, steamid: str) -> None:
        """时长在显示离线时增长：写入动态；同一段继续增长时更新原来那条。"""
        now = self.clock()
        for h in hidden_play(self.con, steamid, now - 2 * 86400, now):
            data = {"appid": h.appid, "game": h.game, "start": h.start, "end": h.end, "strong": h.strong}
            for row in self.con.execute(
                "SELECT id, data FROM events WHERE steamid = ? AND kind = 'hidden' ORDER BY id DESC LIMIT 20", (steamid,)
            ).fetchall():
                old = json.loads(row["data"])
                if old["appid"] == h.appid and h.start <= old["end"] + 1800 and h.end >= old["start"] - 1800:
                    data["start"], data["end"] = min(old["start"], h.start), max(old["end"], h.end)
                    self.con.execute("UPDATE events SET data = ? WHERE id = ?", (json.dumps(data, ensure_ascii=False), row["id"]))
                    break
            else:
                self._event(steamid, "hidden", **data)

    def _playtime(self, steamid: str, appid: int, at: float, minutes: int, last_played: int | None) -> None:
        self.con.execute("INSERT OR REPLACE INTO playtime_log VALUES (?, ?, ?, ?, ?)", (steamid, appid, at, minutes, last_played))

    async def _friends(self, profile: sqlite3.Row) -> None:
        steamid, is_target = profile["steamid"], profile["role"] == "target"
        friends = await self.client.friends(steamid)
        now = self.clock()
        with transaction(self.con):
            if not self._exists(steamid):
                return
            public = friends is not None
            if profile["friends_public"] is not None and bool(profile["friends_public"]) != public:
                self._event(steamid, "privacy", item="friends", public=public)
            self.con.execute("UPDATE profiles SET friends_public = ? WHERE steamid = ?", (public, steamid))
            if friends is None:
                return
            if not is_target:  # 只保留监控名单内部的连线，不收集好友的好友
                watched = {r[0] for r in self.con.execute("SELECT steamid FROM profiles")}
                friends = {k: v for k, v in friends.items() if k in watched}
            edges = {r["friend"]: r for r in self.con.execute("SELECT * FROM friend_edges WHERE steamid = ?", (steamid,))}
            # 只看“作为目标时”有没有读全过：好友升为目标时，原有好友不能当成刚加的
            first_time = not self.con.execute("SELECT 1 FROM item_syncs WHERE steamid = ? AND kind = 'friend'", (steamid,)).fetchone()
            for friend, since in friends.items():
                edge = edges.get(friend)
                if is_target:
                    self._ensure_profile(friend, "friend")
                    if first_time:
                        if since:  # 按成为好友的真实时间补进动态
                            self._event(steamid, "friend_added", when=since, friend=friend, since=since, past=True)
                    elif edge is None or edge["removed_at"]:
                        self._event(steamid, "friend_added", when=since, friend=friend, since=since)
                self.con.execute(
                    """INSERT INTO friend_edges (steamid, friend, since, first_seen) VALUES (?, ?, ?, ?)
                       ON CONFLICT DO UPDATE SET since = excluded.since, misses = 0, removed_at = NULL
                       WHERE misses OR removed_at IS NOT NULL OR since IS NOT excluded.since""",
                    (steamid, friend, since, now),
                )
            for friend, edge in edges.items():
                if friend in friends or edge["removed_at"]:
                    continue
                gone = edge["misses"] >= 1  # 连续两次成功读取都不在，才算删除
                self.con.execute(
                    "UPDATE friend_edges SET misses = misses + 1, removed_at = ? WHERE steamid = ? AND friend = ?",
                    (now if gone else None, steamid, friend),
                )
                if gone and is_target:
                    self._event(steamid, "friend_removed", friend=friend, since=edge["since"])
            if is_target:
                self.con.execute("INSERT OR REPLACE INTO item_syncs VALUES (?, 'friend', ?)", (steamid, now))
                self._refresh_active()

    async def _bans(self, ids: list[str]) -> None:
        result = await self.client.bans(ids)
        with transaction(self.con):
            for steamid, raw in result.items():
                row = self.con.execute("SELECT bans FROM profiles WHERE steamid = ?", (steamid,)).fetchone()
                if row is None:
                    continue
                new = {k: raw.get(k) for k in BAN_FIELDS}
                old = json.loads(row["bans"]) if row["bans"] else None
                if old != new:
                    self.con.execute("UPDATE profiles SET bans = ? WHERE steamid = ?", (json.dumps(new), steamid))
                    if old is not None:
                        self._event(steamid, "bans", old=old, new=new)

    ACH_DUE_SQL = """FROM (
                 SELECT appid, MAX(at) AS at, MAX(last_played) AS played FROM playtime_log WHERE steamid = ? AND minutes > 0 GROUP BY appid
               ) p LEFT JOIN achievement_checks c ON c.steamid = ? AND c.appid = p.appid
               WHERE c.at IS NULL OR p.at > c.at OR (c.total = ? AND c.at < ?)"""

    def _achievements_pending(self, steamid: str) -> int:
        return self.con.execute(
            f"SELECT COUNT(*) {self.ACH_DUE_SQL}", (steamid, steamid, ACH_PRIVATE, self.clock() - 86400)
        ).fetchone()[0]

    async def _achievements(self, profile: sqlite3.Row, limit: int = 40) -> None:
        """只查上次检查后时长有变化的游戏；首次逐步补齐全部历史。"""
        steamid = profile["steamid"]
        due = self.con.execute(
            f"SELECT p.appid, c.total AS checked {self.ACH_DUE_SQL} ORDER BY p.played DESC LIMIT ?",
            (steamid, steamid, ACH_PRIVATE, self.clock() - 86400, limit),
        ).fetchall()
        for row in due:
            appid = row["appid"]
            result = await self.client.achievements(steamid, appid)
            total = ACH_PRIVATE if result is None else len(result)
            with transaction(self.con):
                if not self._exists(steamid):
                    return
                for a in result or []:
                    if not a.get("achieved"):
                        continue
                    at = int(a.get("unlocktime") or 0)
                    new = self.con.execute(
                        "INSERT OR IGNORE INTO achievements VALUES (?, ?, ?, ?, ?, ?)",
                        (steamid, appid, a["apiname"], a.get("name") or a["apiname"], a.get("description") or None, at),
                    ).rowcount
                    past = {"past": True} if row["checked"] in (None, ACH_PRIVATE) else {}
                    if new and (at or not past):
                        self._event(steamid, "achievement", when=at, appid=appid, name=a.get("name") or a["apiname"],
                                    description=a.get("description") or None, unlocked_at=at, **past)
                self.con.execute("INSERT OR REPLACE INTO achievement_checks VALUES (?, ?, ?, ?)",
                                 (steamid, appid, self.clock(), total))

    async def _badges(self, profile: sqlite3.Row) -> None:
        steamid = profile["steamid"]
        data = await self.client.badges(steamid)
        if data is None:
            return
        items = [Item(f"{b.get('appid', 0)}-{b['badgeid']}-{b.get('border_color', 0)}-{b['level']}", b.get("completion_time"),
                      {"appid": b.get("appid"), "badgeid": b["badgeid"], "level": b["level"], "xp": b.get("xp", 0)})
                 for b in data.get("badges", [])]
        with transaction(self.con):
            if not self._exists(steamid):
                return
            if profile["level"] is not None and profile["level"] != data["player_level"]:
                self._event(steamid, "level", old=profile["level"], new=data["player_level"])
            self.con.execute("UPDATE profiles SET level = ?, xp = ? WHERE steamid = ?",
                             (data["player_level"], data.get("player_xp"), steamid))
            self._sync_items(steamid, "badge", Page(items, False))

    async def _groups(self, profile: sqlite3.Row) -> None:
        gids = await self.client.groups(profile["steamid"])
        if gids is None:
            return
        with transaction(self.con):
            if self._exists(profile["steamid"]):
                self._sync_items(profile["steamid"], "group", Page([Item(g, None, {}) for g in gids], True))

    async def _files(self, profile: sqlite3.Row, kind: str, filetype: int) -> None:
        steamid = profile["steamid"]
        if profile["visibility"] is None:
            raise SteamError(f"{kind}: 还不知道资料是否公开，稍后再读")
        if profile["visibility"] != 3:  # 资料未公开时返回 0 条，不能当成删光了
            return
        files, complete = await self.client.files(steamid, filetype)
        items = [Item(f["publishedfileid"], f.get("time_created"), {
            "appid": f.get("consumer_appid"), "title": f.get("title") or "", "text": (f.get("short_description") or "")[:500],
            "image": f.get("preview_url") or None}) for f in files]
        with transaction(self.con):
            if self._exists(steamid):
                self._sync_items(steamid, kind, Page(items, complete))

    async def _screenshots(self, profile: sqlite3.Row) -> None:
        await self._files(profile, "screenshot", 4)

    async def _artworks(self, profile: sqlite3.Row) -> None:
        await self._files(profile, "artwork", 2)

    async def _guides(self, profile: sqlite3.Row) -> None:
        await self._files(profile, "guide", 10)

    def _sync_items(self, steamid: str, kind: str, page: Page) -> None:
        """首次同步只作基线；完整列表中连续两次缺失才算消失。"""
        now = self.clock()
        first = not self.con.execute("SELECT 1 FROM item_syncs WHERE steamid = ? AND kind = ?", (steamid, kind)).fetchone()
        old = {r["item_id"]: r for r in self.con.execute("SELECT * FROM items WHERE steamid = ? AND kind = ?", (steamid, kind))}
        for item in page.items:
            row, data = old.get(item.id), json.dumps(item.data, ensure_ascii=False)
            self.con.execute(
                """INSERT INTO items (steamid, kind, item_id, at, data, first_seen) VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT DO UPDATE SET data = excluded.data, misses = 0, removed_at = NULL
                   WHERE data <> excluded.data OR misses OR removed_at IS NOT NULL""",
                (steamid, kind, item.id, item.at, data, now),
            )
            if not first and (row is None or row["removed_at"]):
                self._event(steamid, f"{kind}_added", when=item.at, item=item.id, **item.data)
            elif first and item.at:
                self._event(steamid, f"{kind}_added", when=item.at, item=item.id, past=True, **item.data)
        if page.complete:
            present = {i.id for i in page.items}
            for item_id, row in old.items():
                if item_id in present or row["removed_at"]:
                    continue
                gone = row["misses"] >= 1
                self.con.execute("UPDATE items SET misses = misses + 1, removed_at = ? WHERE steamid = ? AND kind = ? AND item_id = ?",
                                 (now if gone else None, steamid, kind, item_id))
                if gone:
                    self._event(steamid, f"{kind}_removed", item=item_id, **json.loads(row["data"]))
        self.con.execute("INSERT OR REPLACE INTO item_syncs VALUES (?, ?, ?)", (steamid, kind, now))


    def _pause_community(self, exc: CommunityBlocked) -> None:
        """社区页面被拦后暂停。至少一小时；若 Steam 给了更长的 Retry-After，就等那么久。"""
        wait = 3600.0
        if exc.retry_after is not None:
            wait = max(wait, exc.retry_after)
        self.community_paused_until = self.clock() + wait
        self.con.execute("INSERT OR REPLACE INTO pauses VALUES ('community', ?)", (self.community_paused_until,))
        log.warning("%s，社区采集暂停 %.0f 秒", exc, wait)

    # ---- 社区页面 --------------------------------------------------------
    async def run_community_job(self) -> bool:
        """每次只跑一个；被拦就整体停一小时。资料未公开时不访问。"""
        if self.community is None or self.clock() < self.community_paused_until:
            return False
        row = self.con.execute(
            f"""SELECT j.kind, j.failures, p.* FROM jobs j JOIN profiles p USING (steamid)
                WHERE j.due_at <= ? AND p.role = 'target' AND p.visibility = 3
                  AND j.kind IN ({','.join('?' * len(COMMUNITY_JOBS))}) ORDER BY j.due_at LIMIT 1""",
            (self.clock(), *COMMUNITY_JOBS),
        ).fetchone()
        if row is None:
            return False
        steamid, kind = row["steamid"], row["kind"]
        try:
            if kind == "group_names":
                await self._group_names(steamid)
            elif kind == "details":
                self._save_details(row, await self.community.details(steamid))
            elif kind == "aliases":
                names = await self.community.aliases(steamid)
                self.con.execute("UPDATE profiles SET aliases = ? WHERE steamid = ?",
                                 (json.dumps([n for n in names if n != row["name"]], ensure_ascii=False), steamid))
            else:
                page = await getattr(self.community, kind)(steamid)
                with transaction(self.con):
                    if self._exists(steamid):
                        self._sync_items(steamid, kind.removesuffix("s"), page)
        except CommunityBlocked as exc:
            self._pause_community(exc)
            return False
        except CommunityError as exc:
            log.warning("%s：%s", kind, exc)
            self._reschedule(row, min(6 * 3600, 600 * 2 ** row["failures"]), row["failures"] + 1)
        else:
            self._reschedule(row, self._interval(kind, row, 0), 0)
        return True

    def _save_details(self, profile: sqlite3.Row, new: dict[str, str]) -> None:
        with transaction(self.con):
            for field, value in new.items():
                if profile[field] is not None and profile[field] != value and self._exists(profile["steamid"]):
                    self._event(profile["steamid"], "profile", field=field, old=profile[field], new=value)
            self.con.execute("UPDATE profiles SET summary = ?, custom_url = ? WHERE steamid = ?",
                             (new["summary"], new["custom_url"], profile["steamid"]))

    async def _group_names(self, steamid: str, limit: int = 3) -> None:
        missing = self.con.execute(
            "SELECT item_id FROM items WHERE steamid = ? AND kind = 'group' AND item_id NOT IN (SELECT gid FROM groups) LIMIT ?",
            (steamid, limit),
        ).fetchall()
        for row in missing:
            g = await self.community.group(row["item_id"])
            self.con.execute("INSERT OR REPLACE INTO groups VALUES (?, ?, ?, ?)", (row["item_id"], g["name"], g["url"], g["avatar"]))

    # ---- 按需读取公开资料（非目标好友、CS 队友或临时查看的 SteamID；不进监控轮询与后台任务） ----
    PEEK_TTL: ClassVar[dict[str, int]] = {"steam": 30 * 60, "community": 30 * 60}
    WEB_STEPS: ClassVar[tuple[str, ...]] = ("details", "comment", "review", "aliases", "group_names")
    WEB_TTL = 3600

    def _profile_row(self, steamid: str) -> sqlite3.Row:
        return self.con.execute("SELECT * FROM profiles WHERE steamid = ?", (steamid,)).fetchone()

    def _peek_get(self, key: str) -> str | None:
        row = self.con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _peek_set(self, key: str, value: str) -> None:
        self.con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))

    def _peek_fresh(self, steamid: str, section: str) -> bool:
        value = self._peek_get(f"peek:{section}:{steamid}")
        return value is not None and self.clock() - float(value) < self.PEEK_TTL[section]

    async def ensure_cached(self, steamid: str) -> sqlite3.Row | None:
        """给未入库的有效 SteamID 建 active=0 的缓存档案：不建 jobs、不写好友边、不进在线列表。"""
        row = self.con.execute("SELECT * FROM profiles WHERE steamid = ?", (steamid,)).fetchone()
        if row is not None:
            return row
        players = await self.client.summaries([steamid])
        p = players.get(steamid)
        if p is None:
            return None
        now = self.clock()
        visibility = int(p.get("communityvisibilitystate", 1))
        with transaction(self.con):
            self.con.execute(
                """INSERT INTO profiles (steamid, role, active, added_at, viewed_at, name, avatar, visibility, last_seen_active)
                   VALUES (?, 'friend', 0, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(steamid) DO UPDATE SET viewed_at = excluded.viewed_at""",
                (steamid, now, now, p.get("personaname"), p.get("avatarfull"), visibility,
                 now if int(p.get("personastate", 0)) else None),
            )
        return self._profile_row(steamid)

    async def peek(self, steamid: str, section: str = "all", batch: int = 10) -> dict[str, Any]:
        """按段补齐公开数据。相同 section 在缓存有效期内直接读库；多人同时打开只跑一份。"""
        lock = self._peek_locks.setdefault(steamid, asyncio.Lock())
        async with lock:
            sections = ["leetify", "steam", "achievements", "community"] if section == "all" else [section]
            for part in dict.fromkeys(sections):
                if part == "leetify":
                    await self._peek_leetify(steamid)
                elif part == "teammates":
                    await self._peek_teammates(steamid, batch)
                elif part == "steam":
                    await self._peek_steam(steamid)
                elif part == "achievements":
                    await self._peek_achievements(steamid, batch)
                elif part == "community":
                    await self._peek_community(steamid)
                elif part == "community_web":
                    await self._peek_community_web(steamid)
            row = self._profile_row(steamid)
            return {
                "ok": True,
                "leetify_at": row["leetify_at"] if row else None,
                "level": row["level"] if row else None,
                "teammates_pending": self.con.execute(
                    "SELECT COUNT(*) FROM leetify_matches WHERE steamid = ? AND teammates IS NULL", (steamid,)
                ).fetchone()[0],
                "teammates_paused": self.clock() < self.leetify_web_paused_until,
                "teammates_blocked": bool(self.teammates_blocked and self.clock() < self.leetify_web_paused_until),
                "achievements_pending": self._achievements_pending(steamid),
                "web_pending": len(self._web_pending(steamid)),
                "community_paused": self.clock() < self.community_paused_until,
            }

    def _pause_steam(self, exc: RateLimited) -> None:
        self.paused_until = self.clock() + max(60.0, exc.retry_after)

    async def _peek_leetify(self, steamid: str) -> None:
        if not self.leetify.has_key or self.clock() < self.leetify_paused_until:
            return
        row = self._profile_row(steamid)
        if row is None:
            return
        if row["leetify_at"] is not None and self.clock() - row["leetify_at"] < 900:
            return
        try:
            ok = await self._leetify_core(row)
            if ok:
                await self._backfill_ranks(steamid)
        except LeetifyRateLimited as exc:
            self.leetify_paused_until = self.clock() + max(60.0, exc.retry_after)
            self.leetify_error = str(exc)
        except LeetifyError as exc:
            self.leetify_error = str(exc)

    async def _peek_teammates(self, steamid: str, batch: int) -> None:
        try:
            await self._backfill_teammates(steamid, limit=max(1, min(batch, 10)))
        except LeetifyError:
            pass

    async def _peek_steam(self, steamid: str) -> None:
        row = self._profile_row(steamid)
        if row is None or row["role"] == "target" or self._peek_fresh(steamid, "steam"):
            return
        if self.clock() < self.paused_until:
            return
        for kind in ("basic", "bans", "library", "badges", "friends"):
            try:
                if kind == "basic":
                    p = (await self.client.summaries([steamid])).get(steamid)
                    if p and self._exists(steamid):
                        visibility = int(p.get("communityvisibilitystate", 1))
                        online = visibility == 3 and int(p.get("personastate", 0)) != 0
                        with transaction(self.con):
                            self.con.execute(
                                """UPDATE profiles SET name = ?, avatar = ?, visibility = ?,
                                     last_seen_active = CASE WHEN ? THEN ? ELSE last_seen_active END WHERE steamid = ?""",
                                (p.get("personaname"), p.get("avatarfull"), visibility, online, self.clock(), steamid),
                            )
                elif kind == "bans":
                    await self._bans([steamid])
                elif kind == "library":
                    await self._library(self._profile_row(steamid), track_items=True)
                elif kind == "badges":
                    await self._badges(self._profile_row(steamid))
                else:
                    await self._friends(self._profile_row(steamid))
            except RateLimited as exc:
                self._pause_steam(exc)
                break
            except SteamError as exc:
                log.info("按需读取 %s 的 %s 失败：%s", steamid, kind, exc)
        self._peek_set(f"peek:steam:{steamid}", str(self.clock()))

    async def _peek_achievements(self, steamid: str, batch: int) -> None:
        row = self._profile_row(steamid)
        if row is None or row["role"] == "target" or self.clock() < self.paused_until:
            return
        try:
            await self._achievements(row, limit=max(1, min(batch, 40)))
        except RateLimited as exc:
            self._pause_steam(exc)
        except SteamError as exc:
            log.info("按需读取 %s 成就失败：%s", steamid, exc)

    async def _peek_community(self, steamid: str) -> None:
        """Steam Web API 的社区相关数据（群组、愿望单、装扮、截图、作品、指南），不碰 5 秒限速的网页抓取。"""
        row = self._profile_row(steamid)
        if row is None or row["role"] == "target" or self._peek_fresh(steamid, "community"):
            return
        if self.clock() < self.paused_until:
            return
        for fn in (self._groups, self._wishlist, self._screenshots, self._artworks, self._guides, self._look):
            try:
                await fn(self._profile_row(steamid))
            except RateLimited as exc:
                self._pause_steam(exc)
                break
            except SteamError as exc:
                log.info("按需读取 %s 社区数据失败：%s", steamid, exc)
        self._peek_set(f"peek:community:{steamid}", str(self.clock()))

    def _web_done(self, steamid: str) -> dict[str, float]:
        try:
            data = json.loads(self._peek_get(f"peek:webdone:{steamid}") or "{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _web_pending(self, steamid: str) -> list[str]:
        if self.community is None or self._profile_row(steamid) is None:
            return []
        done, now = self._web_done(steamid), self.clock()
        return [s for s in self.WEB_STEPS if not (isinstance(done.get(s), (int, float)) and now - done[s] < self.WEB_TTL)]

    async def _peek_community_web(self, steamid: str) -> None:
        """每次最多推进一个社区网页步骤（共享 5 秒间隔与锁），避免一次请求被几十个群组拖成几分钟。"""
        row = self._profile_row(steamid)
        if row is None or row["role"] == "target" or self.community is None:
            return
        pending = self._web_pending(steamid)
        if not pending:
            return
        step = pending[0]
        done = self._web_done(steamid)
        if self.clock() < self.community_paused_until:
            return
        try:
            if step == "details":
                self._save_details(self._profile_row(steamid), await self.community.details(steamid))
            elif step == "comment":
                page = await self.community.comments(steamid)
                with transaction(self.con):
                    if self._exists(steamid):
                        self._sync_items(steamid, "comment", page)
            elif step == "review":
                page = await self.community.reviews(steamid)
                with transaction(self.con):
                    if self._exists(steamid):
                        self._sync_items(steamid, "review", page)
            elif step == "aliases":
                names = await self.community.aliases(steamid)
                self.con.execute("UPDATE profiles SET aliases = ? WHERE steamid = ?",
                                 (json.dumps([n for n in names if n != row["name"]], ensure_ascii=False), steamid))
            else:
                tried = list(done.get("tried") or [])
                missing = [r[0] for r in self.con.execute(
                    "SELECT item_id FROM items WHERE steamid = ? AND kind = 'group' "
                    "AND item_id NOT IN (SELECT gid FROM groups) ORDER BY item_id", (steamid,),
                )]
                for gid in [g for g in missing if g not in tried][:1]:
                    try:
                        g = await self.community.group(gid)
                    except CommunityBlocked:
                        raise
                    except CommunityError:
                        g = None
                    if g:
                        self.con.execute("INSERT OR REPLACE INTO groups VALUES (?, ?, ?, ?)",
                                         (gid, g["name"], g["url"], g["avatar"]))
                    tried.append(gid)
                done["tried"] = tried
        except CommunityBlocked as exc:
            self._pause_community(exc)
            return
        except CommunityError as exc:
            # 单页格式异常跳过这一项（TTL 后再重试），避免卡住后面的项目
            log.info("按需读取社区 %s 失败：%s", step, exc)
        if step == "group_names":
            untried = self.con.execute(
                "SELECT COUNT(*) FROM items WHERE steamid = ? AND kind = 'group' "
                "AND item_id NOT IN (SELECT gid FROM groups) AND item_id NOT IN (SELECT value FROM json_each(?))",
                (steamid, json.dumps(done.get("tried") or [])),
            ).fetchone()[0]
            if untried == 0:
                done["group_names"] = self.clock()
                done["tried"] = []
        else:
            done[step] = self.clock()
        self._peek_set(f"peek:webdone:{steamid}", json.dumps(done))

    # ---- 常驻 ------------------------------------------------------------
    async def run(self) -> None:
        """状态和深度任务分开跑，慢任务不会拖住每分钟的状态采样。"""
        self.ensure_jobs()
        async with asyncio.TaskGroup() as tg:
            tg.create_task(self._community_loop())
            tg.create_task(self._presence_loop())
            tg.create_task(self._job_loop())

    async def _presence_loop(self) -> None:
        while True:
            started = time.monotonic()
            try:
                if self.clock() >= self.paused_until:
                    await self.poll_presence()
            except RateLimited as exc:
                self.paused_until = self.clock() + max(60.0, exc.retry_after)
            except InvalidKey:
                raise
            except SteamError as exc:
                self.error = str(exc)
                log.warning("%s", exc)
            await self.idle(max(1.0, self.cfg.presence_interval - (time.monotonic() - started)))

    async def idle(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.wake.wait(), seconds)
        self.wake.clear()

    async def _job_loop(self) -> None:
        while True:
            await self.run_due_jobs(limit=20)
            await asyncio.sleep(3)

    async def _community_loop(self) -> None:
        while True:
            ran = await self.run_community_job()
            await asyncio.sleep(SPACING if ran else 30)
