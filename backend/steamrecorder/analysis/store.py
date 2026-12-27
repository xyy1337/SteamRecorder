"""从数据库取数据，交给纯函数做推断。"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from typing import Any

from ..models import PresenceRow
from .hidden import LAG, HiddenPlay, detect_hidden_play, merge
from .together import Span, combine, game_intervals, lobby_spans, same_game_spans

NEAR = 15 * 60  # 开始或结束相差在此以内，视为“一起进出”
CS2 = "730"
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
    matches = []
    for r in con.execute(
        "SELECT finished_at, rounds_won, rounds_lost FROM leetify_matches WHERE steamid = ? AND finished_at > ? AND finished_at - 7200 < ?",
        (steamid, lo, until),
    ):
        end = float(r["finished_at"])
        matches.append((end - match_seconds(r["rounds_won"], r["rounds_lost"]), end))
    found = detect_hidden_play(presence(con, steamid, lo, until), samples, checks, unlocks, played, names, matches)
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


def match_seconds(rounds_won: int | None, rounds_lost: int | None) -> float:
    """Estimated CS2 match length from its rounds (same estimate as the CS teammates tab)."""
    return max(600.0, ((rounds_won or 0) + (rounds_lost or 0)) * 105.0 + 240.0)


def leetify_team_spans(con: sqlite3.Connection, a: str, b: str, since: float, until: float) -> list[Span]:
    """CS2 matches in which `a` and `b` were on the same team, from either side's stored Leetify data.

    Only the end time is stored, so the start is estimated from the round count.
    """
    spans: list[Span] = []
    seen: set[str] = set()
    for owner, mate in ((a, b), (b, a)):
        for r in con.execute(
            """SELECT match_id, finished_at, rounds_won, rounds_lost, teammates FROM leetify_matches
               WHERE steamid = ? AND teammates IS NOT NULL AND finished_at > ? AND finished_at - 7200 < ?""",
            (owner, since, until),
        ):
            if r["match_id"] in seen:
                continue
            try:
                mates = json.loads(r["teammates"])
            except (TypeError, ValueError):
                continue
            if not isinstance(mates, list) or not any(isinstance(m, dict) and str(m.get("id")) == mate for m in mates):
                continue
            seen.add(r["match_id"])
            end = float(r["finished_at"])
            start, end = max(end - match_seconds(r["rounds_won"], r["rounds_lost"]), since), min(end, until)
            if end > start:
                spans.append(Span(start, end, "Counter-Strike 2", "leetify", CS2, True))
    return spans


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
    # 会话区间用未裁剪的记录计算：窗口边界裁剪会把真实的开始/结束时间改成窗口边界，
    # 让本来起止相差很大的“线索”看起来像一起进出而变成“可能”。重叠本身仍按裁剪后的记录计算。
    mine_all = presence(con, steamid, since, until)
    mine = _clip(mine_all, since, until)
    my_games = game_intervals(mine_all)
    out = []
    for f in friends:
        rows_all = presence(con, f["steamid"], since, until)
        rows = _clip(rows_all, since, until)
        fg_games = game_intervals(rows_all)
        seen = sightings.get(steamid, []) + sightings.get(f["steamid"], [])
        team = leetify_team_spans(con, steamid, f["steamid"], since, until)
        spans = combine(same_game_spans(mine, rows) + lobby_spans(seen, steamid, f["steamid"]) + team)
        if not spans:
            continue
        items = [{"start": s.start, "end": s.end, "game": s.game, "estimated": s.estimated,
                  "basis": s.basis,
                  "tier": _tier(s, my_games.get(s.game_id or "", []), fg_games.get(s.game_id or "", []))} for s in spans]
        best = min(items, key=lambda i: ("very_likely", "likely", "clue").index(i["tier"]))["tier"]
        # 不同游戏的时段可能重叠，按时间并集计时长，避免重复计算
        seconds = sum(e - b for b, e in merge((s.start, s.end) for s, i in zip(spans, items) if i["tier"] != "clue"))
        out.append({"steamid": f["steamid"], "name": f["name"], "avatar": f["avatar"], "tier": best,
                    "seconds": seconds, "spans": items[-50:][::-1]})
    return sorted(out, key=lambda p: (("very_likely", "likely", "clue").index(p["tier"]), -p["seconds"]))
