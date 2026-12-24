"""从数据库取数据，交给纯函数做推断。"""
from __future__ import annotations

import sqlite3
from dataclasses import replace
from typing import Any

from ..models import PresenceRow
from .hidden import LAG, HiddenPlay, detect_hidden_play
from .together import Span, combine, game_intervals, lobby_spans, same_game_spans

NEAR = 15 * 60  # 开始或结束相差在此以内，视为“一起进出”
SQL_PRESENCE = "SELECT * FROM presence_spans WHERE steamid = ? AND ended_at > ? AND started_at < ? ORDER BY started_at"


def presence(con: sqlite3.Connection, steamid: str, since: float, until: float) -> list[PresenceRow]:
    return [
        PresenceRow(r["id"], steamid, r["state"], r["game_id"], r["game_name"], None, r["started_at"], r["ended_at"], bool(r["is_open"]))
        for r in con.execute(SQL_PRESENCE, (steamid, since, until))
    ]


def hidden_play(con: sqlite3.Connection, steamid: str, since: float, until: float) -> list[HiddenPlay]:
    lo = since - LAG - 86400
    # 每个游戏带上窗口之前的最后一条，才能算出窗口内的第一次增长
    samples = [dict(r) for r in con.execute(
        """SELECT appid, at, minutes, last_played FROM playtime_log p WHERE steamid = ? AND at <= ? AND at >= COALESCE(
             (SELECT MAX(at) FROM playtime_log WHERE steamid = p.steamid AND appid = p.appid AND at < ?), 0)""",
        (steamid, until, lo))]
    checks = [r[0] for r in con.execute(
        """SELECT at FROM library_checks WHERE steamid = ? AND at <= ? AND at >= COALESCE(
             (SELECT MAX(at) FROM library_checks WHERE steamid = ? AND at < ?), 0)""", (steamid, until, steamid, lo))]
    apps = {s["appid"] for s in samples}
    names = {r["appid"]: r["name"] for r in con.execute("SELECT appid, name FROM games") if r["appid"] in apps}
    unlocks = [(f"{r['appid']}:{r['api']}", r["unlocked_at"]) for r in con.execute(
        "SELECT appid, api, unlocked_at FROM achievements WHERE steamid = ? AND unlocked_at BETWEEN ? AND ?", (steamid, lo, until))]
    played = [(f"{s['appid']}:{s['last_played']}", s["last_played"]) for s in samples if s["last_played"]]
    found = detect_hidden_play(presence(con, steamid, lo, until), samples, checks, unlocks, played, names)
    return [h for h in found if h.end > since]


def _tier(span: Span, sa: list[tuple[float, float]], sb: list[tuple[float, float]]) -> str:
    """sa/sb：双方在 span 这款 appid 上合并后的连续会话区间，避免状态碎片把真实起止点切丢。"""
    if span.confirmed:
        return "very_likely"
    ga = [iv for iv in sa if iv[0] <= span.start and iv[1] >= span.end]
    gb = [iv for iv in sb if iv[0] <= span.start and iv[1] >= span.end]
    close = ga and gb and any(abs(a0 - b0) <= NEAR or abs(a1 - b1) <= NEAR for a0, a1 in ga for b0, b1 in gb)
    return "likely" if close else "clue"


def _clip(rows: list[PresenceRow], since: float, until: float) -> list[PresenceRow]:
    out: list[PresenceRow] = []
    for r in rows:
        start, end = max(r.started_at, since), min(r.ended_at, until)
        if end > start:
            out.append(replace(r, started_at=start, ended_at=end))
    return out


def partners(con: sqlite3.Connection, steamid: str, since: float, until: float) -> list[dict[str, Any]]:
    """可能一起玩的好友，每段都带依据等级。隐身推断的时段不参与。"""
    friends = con.execute(
        """SELECT DISTINCT p.steamid, p.name, p.avatar FROM profiles p JOIN friend_edges e
           ON (e.steamid = ? AND e.friend = p.steamid) OR (e.friend = ? AND e.steamid = p.steamid) WHERE e.removed_at IS NULL""",
        (steamid, steamid)).fetchall()
    sightings: dict[str, list[dict[str, Any]]] = {}
    for r in con.execute(
        """SELECT steamid, lobby, server, game_id, game_name, started_at, ended_at FROM presence_spans
           WHERE (lobby IS NOT NULL OR server IS NOT NULL) AND ended_at > ? AND started_at < ?""", (since, until)):
        start, end = max(r["started_at"], since), min(r["ended_at"], until)
        if end <= start:
            continue
        sightings.setdefault(r["steamid"], []).append({"steamid": r["steamid"], "lobby": r["lobby"], "server": r["server"],
                                                       "game": r["game_name"], "game_id": r["game_id"], "start": start, "end": end})
    mine = _clip(presence(con, steamid, since, until), since, until)
    my_games = game_intervals(mine)
    out = []
    for f in friends:
        rows = _clip(presence(con, f["steamid"], since, until), since, until)
        fg_games = game_intervals(rows)
        seen = sightings.get(steamid, []) + sightings.get(f["steamid"], [])
        spans = combine(same_game_spans(mine, rows) + lobby_spans(seen, steamid, f["steamid"]))
        if not spans:
            continue
        items = [{"start": s.start, "end": s.end, "game": s.game,
                  "tier": _tier(s, my_games.get(s.game_id or "", []), fg_games.get(s.game_id or "", []))} for s in spans]
        best = min(items, key=lambda i: ("very_likely", "likely", "clue").index(i["tier"]))["tier"]
        seconds = sum(s.seconds for s, i in zip(spans, items) if i["tier"] != "clue")
        out.append({"steamid": f["steamid"], "name": f["name"], "avatar": f["avatar"], "tier": best,
                    "seconds": seconds, "spans": items[-50:][::-1]})
    return sorted(out, key=lambda p: (("very_likely", "likely", "clue").index(p["tier"]), -p["seconds"]))
