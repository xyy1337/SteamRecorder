"""好友之间的连线与共同好友。"""
from __future__ import annotations

import sqlite3
from collections import Counter


def mutual_edges(con: sqlite3.Connection, target: str) -> list[tuple[str, str]]:
    """目标的好友之间，谁和谁也是好友。任一方的好友列表里有对方就算。"""
    rows = con.execute(
        """WITH inside(friend) AS (
               SELECT friend FROM friend_edges WHERE steamid = ?1 AND removed_at IS NULL
           )
           SELECT e.steamid, e.friend FROM friend_edges e
           JOIN inside a ON a.friend = e.steamid
           JOIN inside b ON b.friend = e.friend
           WHERE e.removed_at IS NULL AND e.steamid <> e.friend""", (target,))
    return sorted({tuple(sorted((r[0], r[1]))) for r in rows})


def mutual_counts(con: sqlite3.Connection, target: str) -> dict[str, int]:
    """目标的好友各自认识其中多少人。与关系图同一口径，所以列表里的数字就是图上这个人的连线数。"""
    return dict(Counter(v for edge in mutual_edges(con, target) for v in edge))
