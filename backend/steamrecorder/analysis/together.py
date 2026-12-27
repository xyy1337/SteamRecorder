"""Tracked profiles playing together.

Two kinds of evidence, kept apart because they are not equally strong:

* confirmed - Steam reported both profiles in the same lobby or on the same game server
  at the same time (only some games expose this);
* likely    - the two are friends and played the same game at the same time for at least
  `MIN_OVERLAP`. Playing the same popular game at the same time alone means little, so
  the friendship is required.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from ..models import PresenceRow
from .hidden import merge

MIN_OVERLAP = 12 * 60


@dataclass
class Span:
    start: float
    end: float
    game: str | None
    basis: str  # lobby | server | game | leetify
    game_id: str | None = None
    estimated: bool = False  # 起止时间由 Leetify 比赛结束时间和回合数估算

    @property
    def seconds(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def confirmed(self) -> bool:
        return self.basis in ("lobby", "server", "leetify")


def _same_game(a: Span, b: Span) -> bool:
    if a.game_id and b.game_id:
        return a.game_id == b.game_id
    return a.game == b.game or not a.game or not b.game


def lobby_spans(sightings: Sequence[dict[str, Any]], a: str, b: str) -> list[Span]:
    """Times `a` and `b` were seen in the same lobby or on the same server."""
    mine = [s for s in sightings if s["steamid"] == a]
    theirs = [s for s in sightings if s["steamid"] == b]
    spans: list[Span] = []
    for x in mine:
        for y in theirs:
            gx, gy = x.get("game"), y.get("game")
            gidx, gidy = x.get("game_id"), y.get("game_id")
            if gidx is not None and gidy is not None:
                if str(gidx) != str(gidy):
                    continue
            elif gx and gy and gx != gy:
                continue
            gid = str(gidx if gidx is not None else gidy) if (gidx is not None or gidy is not None) else None
            for basis in ("lobby", "server"):
                if x[basis] and x[basis] == y[basis]:
                    start, end = max(x["start"], y["start"]), min(x["end"], y["end"])
                    # one poll in common still counts: both were seen there at that moment
                    if end >= start:
                        spans.append(Span(start, max(end, start + 1), gx or gy, basis, gid))
                    break
    return spans


def game_intervals(rows: Iterable[PresenceRow]) -> dict[str, list[tuple[float, float]]]:
    """Each person's continuous sessions per appid (small sampling gaps merged)."""
    out: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for r in rows:
        if r.state != 0 and r.game_id:
            out[str(r.game_id)].append((r.started_at, r.ended_at))
    return {k: merge(v, gap=180) for k, v in out.items()}


def same_game_spans(rows_a: Sequence[PresenceRow], rows_b: Sequence[PresenceRow], names: dict[str, str] | None = None) -> list[Span]:
    """Overlapping play of the same game (only meaningful between friends)."""
    names = dict(names or {})
    for r in list(rows_a) + list(rows_b):
        if r.game_id and r.game_name:
            names.setdefault(str(r.game_id), r.game_name)
    ga, gb = game_intervals(rows_a), game_intervals(rows_b)
    spans: list[Span] = []
    for game in set(ga) & set(gb):
        for s, e in ga[game]:
            for c, d in gb[game]:
                lo, hi = max(s, c), min(e, d)
                if hi - lo >= MIN_OVERLAP:
                    spans.append(Span(lo, hi, names.get(game, f"App {game}"), "game", game))
    return spans


def _merge_same_basis(spans: Iterable[Span]) -> list[Span]:
    """Merge overlapping/touching stretches of one kind of evidence (never bridge gaps)."""
    out: list[Span] = []
    for s in sorted(spans, key=lambda x: (x.start, x.end)):
        last = out[-1] if out else None
        if last and s.start <= last.end and _same_game(last, s):
            last.end = max(last.end, s.end)
            last.game = last.game or s.game
            last.game_id = last.game_id or s.game_id
            last.estimated = last.estimated and s.estimated
        else:
            out.append(Span(s.start, s.end, s.game, s.basis, s.game_id, s.estimated))
    return out


def _cut(span: Span, cuts: Sequence[Span]) -> list[Span]:
    """Parts of `span` not covered by confirmed `cuts` of the same game."""
    pieces: list[Span] = []
    t = span.start
    for c in sorted(cuts, key=lambda x: x.start):
        if not _same_game(span, c) or c.end <= t or c.start >= span.end:
            continue
        if c.start > t:
            pieces.append(Span(t, c.start, span.game, span.basis, span.game_id, span.estimated))
        t = max(t, c.end)
        if t >= span.end:
            break
    if t < span.end:
        pieces.append(Span(t, span.end, span.game, span.basis, span.game_id, span.estimated))
    return pieces


def combine(spans: Iterable[Span]) -> list[Span]:
    """Merge overlapping/touching stretches of the same kind (never bridge gaps).

    Confirmed stretches (same lobby/server, or a Leetify match on the same team) keep only
    their own time: the rest of a same-game overlap stays a separate, weaker span instead of
    the whole overlap being labelled confirmed.
    """
    spans = list(spans)
    confirmed = _merge_same_basis(s for s in spans if s.confirmed)
    weak = _merge_same_basis(s for s in spans if not s.confirmed)
    out = list(confirmed)
    for w in weak:
        out.extend(p for p in _cut(w, confirmed) if p.seconds > 0)
    return sorted(out, key=lambda x: (x.start, x.end))
