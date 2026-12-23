"""用虚构数据启动网页，不访问 Steam。用法：uv run python scripts/demo.py [端口]，密码 demo-password"""
import json
import random
import sys
import tempfile
import time
from pathlib import Path

import uvicorn
from argon2 import PasswordHasher
from steamrecorder import db
from steamrecorder.collector.engine import Collector
from steamrecorder.config import Settings
from steamrecorder.steam.api import SteamClient
from steamrecorder.steam.community import Item, Page
from steamrecorder.web.app import create_app
from steamrecorder.web.auth import Auth

NOW, H, D = time.time(), 3600, 86400
rnd = random.Random(7)
GAMES = {730: "Counter-Strike 2", 105600: "Terraria", 438100: "VRChat", 359550: "Tom Clancy's Rainbow Six Siege", 570: "Dota 2",
         1245620: "ELDEN RING", 413150: "Stardew Valley", 252490: "Rust"}
sid = lambda n: str(76561198000001000 + n)
NAMES = ["小林", "Kestrel", "夜航船", "Mochi", "一个名字特别特别长的好友用来测试换行和截断", "arden", "二毛", "Pixel", "鲸落", "Otis", "Juno", "北极星"]
tmp = Path(tempfile.mkdtemp(prefix="steamrecorder-demo-"))
con = db.connect(tmp / "demo.sqlite3")
c = Collector(con, SteamClient("demo"), Settings(api_key="demo", leetify_key="demo", data_dir=tmp))
A = sid(0)


def event(steamid, kind, at, **data):
    con.execute("INSERT INTO events (steamid, kind, at, data) VALUES (?, ?, ?, ?)", (steamid, kind, at, json.dumps(data)))


def span(steamid, state, a, b, app=None):
    con.execute("INSERT INTO presence_spans (steamid, state, game_id, game_name, started_at, ended_at, is_open) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (steamid, state, app and str(app), app and GAMES[app], a, b, b >= NOW - 1))


con.executemany("INSERT INTO games (appid, name) VALUES (?, ?)", GAMES.items())
c.add_target(A)
for i in range(1, len(NAMES)):
    c._ensure_profile(sid(i), "friend")
    con.execute("INSERT INTO friend_edges (steamid, friend, since, first_seen) VALUES (?, ?, ?, 0)", (A, sid(i), int(NOW - i * 40 * D)))
for i, name in enumerate(NAMES):
    con.execute("UPDATE profiles SET name = ?, visibility = ?, friends_public = ?, playtime_public = 1, last_seen_active = ? WHERE steamid = ?",
                (name, 1 if i == 9 else 3, i != 5, NOW - i * 5 * H, sid(i)))
con.execute("UPDATE profiles SET level = 57, summary = '周末固定开黑', bans = ? WHERE steamid = ?",
            (json.dumps({"NumberOfVACBans": 0, "NumberOfGameBans": 1, "EconomyBan": "none"}), A))
START = NOW - 9 * D
events = []
for i in range(len(NAMES)):
    if i == 9:
        continue
    t = START
    while t < NOW:
        off = min(NOW, t + rnd.uniform(6, 14) * H)
        span(sid(i), 0, t, off)
        t = off
        if t >= NOW:
            break
        app = rnd.choice(list(GAMES)[: 8 if i else 5])
        idle = min(NOW, t + rnd.uniform(0.1, 1) * H)
        play = min(NOW, idle + rnd.uniform(0.5, 4) * H)
        span(sid(i), 1, t, idle)
        events.append((sid(i), "online", t, {}))
        if play > idle:
            span(sid(i), 1, idle, play, app)
            events.append((sid(i), "game", idle, {"old": None, "new": GAMES[app], "new_id": str(app)}))
        t = play
        if t < NOW:
            events.append((sid(i), "game", t, {"old": GAMES[app], "new": None, "old_id": str(app)}))
            events.append((sid(i), "offline", t, {}))
# 目标与好友一起进出的一局、一段隐身、一段没有监控
gap = NOW - 3.3 * D
con.execute("DELETE FROM presence_spans WHERE steamid = ? AND started_at > ?", (A, NOW - 4 * D))
span(A, 0, NOW - 4 * D, gap)
span(A, 0, gap + 9 * H, NOW - 3 * H)
span(A, 1, NOW - 3 * H, NOW - 2.8 * H)
span(A, 1, NOW - 2.8 * H, NOW, 730)
con.execute("DELETE FROM presence_spans WHERE steamid = ? AND ended_at > ?", (sid(1), NOW - 4 * H))
span(sid(1), 1, NOW - 2.75 * H, NOW, 730)
for i in range(1, 9 * 48):
    con.execute("INSERT INTO library_checks VALUES (?, ?)", (A, START + i * 1800))
for n, app in enumerate(GAMES):
    con.execute("INSERT INTO playtime_log VALUES (?, ?, ?, ?, ?)", (A, app, START + 1800, 90000 // (n + 1) ** 2, int(START - n * D)))
    con.execute("INSERT INTO achievement_checks VALUES (?, ?, ?, ?)", (A, app, NOW, 40))
k0 = int((NOW - 1.6 * D - START) / 1800)
for k in range(5):
    con.execute("INSERT INTO playtime_log VALUES (?, 438100, ?, ?, ?)", (A, START + (k0 + k) * 1800, 10000 + 30 * k, int(START + (k0 + k) * 1800 - 60)))
events += [
    (A, "hidden", NOW - 1.5 * D, {"appid": 438100, "game": "VRChat", "start": NOW - 1.6 * D, "end": NOW - 1.5 * D, "strong": True}),
    (A, "achievement", NOW - 2 * H, {"appid": 730, "name": "全新的开始", "description": "完成第一场比赛", "unlocked_at": NOW - 2 * H}),
    (A, "comment_added", NOW - 5 * H, {"item": "1", "author": "Kestrel", "text": "昨晚那把太离谱了\n下次再来"}),
    (A, "friend_added", NOW - 26 * H, {"friend": sid(3), "since": 0}),
    (A, "friend_removed", NOW - 30 * H, {"friend": sid(4), "since": 0}),
    (A, "level", NOW - 50 * H, {"old": 56, "new": 57}),
    (A, "profile", NOW - 52 * H, {"field": "name", "old": "林", "new": "小林"}),
]
LEETIFY = {"name": "小林", "privacy_mode": "public", "winrate": 0.56, "total_matches": 312, "first_match_date": "2023-09-02T10:00:00.000Z",
           "ranks": {"leetify": 5.8, "premier": 14500, "faceit": 6, "faceit_elo": 1180, "perfect_world": 2062},
           "rating": {"aim": 62.5, "positioning": 58.1, "utility": 44.3, "clutch": 51.0, "opening": 49.2},
           "stats": {"accuracy_head": 0.43, "accuracy_enemy_spotted": 0.21, "reaction_time_ms": 612, "preaim": 8.4}}
MATCHES = [
    ("m-1", NOW - 0.4 * H, "matchmaking_premier", "de_dust2", "win", 13, 9, 24, 15, 5, 12, 2710, 92.4, 1.18, 1.32, 4, 13, 9),
    ("m-2", NOW - 26 * H, "matchmaking_competitive", "de_inferno", "loss", 8, 13, 14, 19, 3, 6, 1580, 68.7, 0.85, 0.91, 1, 8, 13),
    ("m-3", NOW - 2.2 * D, "faceit", "de_mirage", "win", 13, 11, 21, 17, 7, 9, 2380, 84.1, 1.06, 1.14, 3, 13, 11),
    ("m-4", NOW - 2.9 * D, "matchmaking_competitive", "de_nuke", "tie", 12, 12, 18, 18, 4, 8, 2010, 76.2, 1.0, 1.02, 2, 12, 12),
    ("m-5", NOW - 3.6 * D, "matchmaking_premier", "de_ancient", "win", 13, 7, 19, 12, 6, 7, 2140, 88.0, 1.25, 1.21, 3, 13, 7),
    ("m-6", NOW - 4.1 * D, "perfect_world_arena", "de_anubis", "loss", 10, 13, 16, 20, 2, 5, 1720, 64.5, 0.8, 0.87, 1, 10, 13),
    ("m-7", NOW - 0.2 * H, "perfect_world_arena", "de_mirage", "win", 13, 8, 22, 14, 5, 10, 2450, 96.0, 1.12, 1.18, 5, 13, 8),
]
events += [
    (A, "cs2", NOW - 0.4 * H, {"match": True, "match_id": "m-1", "map": "de_dust2", "outcome": "win", "score_for": 13, "score_against": 9,
                              "kills": 24, "deaths": 15, "assists": 5, "hs_kills": 12, "damage": 2710, "adr": 92.4, "rating": 1.32, "mvps": 4,
                              "data_source": "matchmaking_premier"}),
    (A, "cs2", NOW - 26 * H, {"match": True, "match_id": "m-2", "map": "de_inferno", "outcome": "loss", "score_for": 8, "score_against": 13,
                              "kills": 14, "deaths": 19, "assists": 3, "hs_kills": 6, "damage": 1580, "adr": 68.7, "rating": 0.91, "mvps": 1,
                              "data_source": "matchmaking_competitive"}),
    (A, "game_added", NOW - 4 * H, {"item": "252490", "appid": 252490}), (A, "game_removed", NOW - 31 * H, {"item": "570", "appid": 570}),
    (A, "wishlist_added", NOW - 4.5 * H, {"item": "413150", "appid": 413150}), (A, "wishlist_removed", NOW - 32 * H, {"item": "570", "appid": 570}),
    (A, "look", NOW - 7 * H, {"changes": [{"slot": "avatar_frame", "old": {"name": "黑灰细框"}, "new": {"name": "粉红猫掌"}},
                                          {"slot": "showcases", "old": [], "new": []}, {"slot": "theme", "old": "SteamDeck", "new": "GameProfile"}]}),
]
for row in MATCHES:
    con.execute("""INSERT INTO leetify_matches (steamid, match_id, finished_at, data_source, map_name, outcome, score_for, score_against,
                   kills, deaths, assists, hs_kills, damage, adr, kd, rating, mvps, rounds_won, rounds_lost, seen_at, notified)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""", (A, *row, NOW))
# 虚构的每场段位与同队队友（CS 队友页演示）
for idx, row in enumerate(MATCHES):
    mid, source = row[0], row[2]
    rank, rank_type = (14500 + idx * 12, 11) if "premier" in source else (8, 12)
    if source == "faceit":
        rank, rank_type = 6, None
    elif source == "perfect_world_arena":
        rank, rank_type = 1950 + idx * 18, None
    mates = []
    if idx % 2 == 0 or source != "perfect_world_arena":
        mates.append({"id": sid(1), "name": NAMES[1]})
    if idx % 3 != 1:
        mates.append({"id": sid(2), "name": NAMES[2]})
    if source == "perfect_world_arena":
        mates.append({"id": "76561198000008888", "name": "完美路人小甲"})
    else:
        mates.append({"id": "76561198000009988", "name": "路人小乙"})
    con.execute("UPDATE leetify_matches SET rank = ?, rank_type = ?, teammates = ? WHERE steamid = ? AND match_id = ?",
                (rank, rank_type, json.dumps(mates, ensure_ascii=False), A, mid))
# 最近 7 天的时长样本，让统计页图表有数据
for day_offset in range(7, 0, -1):
    base = NOW - day_offset * D
    for app, mins in ((730, 120 + day_offset * 7), (438100, 60 + day_offset * 3), (105600, 40)):
        prev = (7 - day_offset) * mins * 3
        for step, add in ((0, 0), (1, mins // 2), (2, mins)):
            con.execute("INSERT INTO playtime_log VALUES (?, ?, ?, ?, ?)",
                        (A, app, base + step * 2 * H, 90000 // 4 + prev + add, int(base - 600)))
con.execute("UPDATE profiles SET leetify = ?, leetify_at = ? WHERE steamid = ?", (json.dumps(LEETIFY), NOW - 0.4 * H, A))
con.execute("UPDATE profiles SET look = ? WHERE steamid = ?", (json.dumps({"profile_background": {"name": "Classroom"}, "avatar_frame": {"name": "粉红猫掌"},
                                                                          "showcases": [{"type": 13}, {"type": 6}]}), A))
for e in sorted(events, key=lambda e: e[2]):
    event(e[0], e[1], e[2], **e[3])
for n in range(12):
    con.execute("INSERT INTO achievements VALUES (?, ?, ?, ?, ?, ?)", (A, list(GAMES)[n % 4], f"a{n}", f"成就 {n + 1}", "一段说明文字", int(NOW - n * D)))
c._sync_items(A, "comment", Page([Item("1", NOW - 30 * H, {"author": "Mochi", "author_id": sid(4), "text": "周末还打吗 <3"})], True))
c._sync_items(A, "review", Page([Item("105600", None, {"appid": 105600, "recommended": True, "text": "玩了三遍还想玩", "hours": "300"})], True))
c._sync_items(A, "wishlist", Page([Item(str(a), NOW - a * 100, {"appid": a}) for a in (413150, 252490, 1245620)], True))
c._sync_items(A, "group", Page([Item("1", None, {}), Item("2", None, {})], True))
con.execute("INSERT INTO groups VALUES ('1', '周末开黑小队', 'x', NULL)")
# 谁和谁互相认识
for ring in ((1, 2, 3, 4), (5, 6, 7, 8), (10, 11, 3)):
    for x in ring:
        for y in ring:
            if x != y:
                con.execute("INSERT OR IGNORE INTO friend_edges (steamid, friend, since, first_seen) VALUES (?, ?, 0, 0)", (sid(x), sid(y)))
for i in range(1, len(NAMES)):
    con.execute("INSERT INTO playtime_log VALUES (?, ?, ?, ?, NULL)", (sid(i), list(GAMES)[i % 8], NOW - 40 * D, 5000))
    con.execute("INSERT INTO playtime_log VALUES (?, ?, ?, ?, NULL)", (sid(i), list(GAMES)[i % 8], NOW - H, 5000 + 1700 // i))
con.execute("UPDATE profiles SET tags = ?, note = ? WHERE steamid = ?", (json.dumps(["同学"], ensure_ascii=False), "周末常一起玩", sid(1)))
for n in range(6):
    event(A, "badge_added", NOW - 6 * H - n, item=str(n), appid=list(GAMES)[n], level=1, past=True)
auth = Auth(con, tmp)
con.execute("UPDATE auth SET password = ?", (PasswordHasher().hash("demo-password"),))
c.last_poll = NOW
uvicorn.run(create_app(c, auth, collect=False), host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8891, log_level="warning")
