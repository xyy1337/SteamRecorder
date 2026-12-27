"""好友之间的连线与共同好友。"""
from __future__ import annotations

import sqlite3
from collections import Counter
from typing import Any

# 任一方向仍有效，且任一方向都没有记下删除，才算现在的好友。
# 一边已经记下删除时，另一边残留的旧连线不能把这段关系重新算成好友。
ACTIVE_FRIENDS_SQL = """
WITH directed AS (
    SELECT friend AS other, since, removed_at FROM friend_edges WHERE steamid = ?1
    UNION ALL
    SELECT steamid AS other, since, removed_at FROM friend_edges WHERE friend = ?1
),
ended AS (
    SELECT DISTINCT other FROM directed WHERE removed_at IS NOT NULL
)
SELECT other AS steamid,
       MAX(CASE WHEN removed_at IS NULL THEN since END) AS since,
       MAX(removed_at) AS removed_at
FROM directed
WHERE other <> ?1
GROUP BY other
HAVING SUM(removed_at IS NULL) > 0 AND other NOT IN (SELECT other FROM ended)
"""

LISTED_FRIENDS_SQL = """
WITH directed AS (
    SELECT friend AS other, since, removed_at, 1 AS forward FROM friend_edges WHERE steamid = ?1
    UNION ALL
    SELECT steamid AS other, since, removed_at, 0 AS forward FROM friend_edges WHERE friend = ?1
),
ended AS (
    SELECT DISTINCT other FROM directed WHERE removed_at IS NOT NULL
)
SELECT other AS steamid,
       COALESCE(MAX(CASE WHEN forward = 1 THEN since END), MAX(since)) AS since,
       CASE WHEN other IN (SELECT other FROM ended) THEN MAX(removed_at) END AS removed_at
FROM directed
WHERE other <> ?1
GROUP BY other
"""


def active_friend_ids(con: sqlite3.Connection, steamid: str) -> list[str]:
    return [r["steamid"] for r in con.execute(ACTIVE_FRIENDS_SQL, (steamid,))]


def listed_friends(con: sqlite3.Connection, steamid: str) -> list[dict[str, Any]]:
    """好友列表：正向和反向的有效好友，以及已经结束的关系。同一人只出现一次。"""
    rows = con.execute(
        f"""SELECT p.steamid, p.name, p.avatar, f.since, f.removed_at, p.friends_public, p.tags, p.note
            FROM ({LISTED_FRIENDS_SQL}) f JOIN profiles p ON p.steamid = f.steamid
            ORDER BY f.removed_at IS NOT NULL, f.since DESC""",
        (steamid,),
    ).fetchall()
    return [dict(r) for r in rows]


def mutual_edges(con: sqlite3.Connection, target: str) -> list[tuple[str, str]]:
    """目标的好友之间，谁和谁也是好友。任一方的好友列表里有对方就算，已结束的关系不算。"""
    rows = con.execute(
        f"""WITH inside(friend) AS (
               SELECT steamid FROM ({ACTIVE_FRIENDS_SQL})
           )
           SELECT e.steamid, e.friend FROM friend_edges e
           JOIN inside a ON a.friend = e.steamid
           JOIN inside b ON b.friend = e.friend
           WHERE e.removed_at IS NULL AND e.steamid <> e.friend
             AND NOT EXISTS (
                 SELECT 1 FROM friend_edges x
                 WHERE x.removed_at IS NOT NULL
                   AND ((x.steamid = e.steamid AND x.friend = e.friend)
                     OR (x.steamid = e.friend AND x.friend = e.steamid))
             )""",
        (target,),
    )
    return sorted({tuple(sorted((r[0], r[1]))) for r in rows})


def mutual_counts(con: sqlite3.Connection, target: str) -> dict[str, int]:
    """目标的好友各自认识其中多少人。与关系图同一口径，所以列表里的数字就是图上这个人的连线数。"""
    return dict(Counter(v for edge in mutual_edges(con, target) for v in edge))


def mutual_people(con: sqlite3.Connection, target: str) -> dict[str, list[dict[str, Any]]]:
    """每个好友与目标的共同好友。"""
    neighbors: dict[str, set[str]] = {}
    for a, b in mutual_edges(con, target):
        neighbors.setdefault(a, set()).add(b)
        neighbors.setdefault(b, set()).add(a)
    ids = {sid for group in neighbors.values() for sid in group}
    profiles = {}
    if ids:
        marks = ",".join("?" * len(ids))
        profiles = {
            r["steamid"]: {"steamid": r["steamid"], "name": r["name"], "avatar": r["avatar"]}
            for r in con.execute(f"SELECT steamid, name, avatar FROM profiles WHERE steamid IN ({marks})", tuple(ids))
        }
    out: dict[str, list[dict[str, Any]]] = {}
    for sid, group in neighbors.items():
        people = [profiles.get(other, {"steamid": other, "name": None, "avatar": None}) for other in group]
        people.sort(key=lambda p: (p["name"] or p["steamid"]).lower())
        out[sid] = people
    return out
