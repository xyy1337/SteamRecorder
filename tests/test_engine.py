"""采集引擎：用假的 Steam 传输层和虚拟时钟。"""
import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime

import httpx
import pytest
from steamrecorder import db, maintenance
from steamrecorder.collector.engine import Collector
from steamrecorder.config import DAY, Settings
from steamrecorder.steam.api import InvalidKey, PrivateData, RateLimited, SteamClient, SteamError
from steamrecorder.steam.leetify import LeetifyClient

A = "76561198000000001"
T0 = 1_767_571_200.0


def sid(n):
    return str(76561198000001000 + n)


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat().replace("+00:00", "Z")


def leetify_match(mid: str, finished: float, *, map_name: str = "de_dust2", win: bool = True, kills: int = 20,
                  deaths: int = 15, assists: int = 4, hs: int = 8, damage: int = 2200, adr: float = 80.0,
                  rating: float = 1.1, team: int = 2, source: str = "matchmaking_premier") -> dict:
    own, other = (13, 9) if win else (9, 13)
    return {
        "id": mid, "finished_at": iso(finished), "data_source": source, "data_source_match_id": mid, "map_name": map_name,
        "has_banned_player": False, "replay_url": None,
        "team_scores": [{"team_number": 1, "score": other}, {"team_number": team, "score": own}],
        "stats": [
            {"steam64_id": "76561198000009999", "name": "other", "initial_team_number": 1, "total_kills": 5, "total_deaths": 5},
            {"steam64_id": None, "name": "placeholder"},
            {"steam64_id": A, "name": "A", "initial_team_number": team, "total_kills": kills, "total_deaths": deaths,
             "total_assists": assists, "total_damage": damage, "total_hs_kills": hs, "rounds_count": own + other, "rounds_won": own,
             "rounds_lost": other, "dpr": adr, "kd_ratio": round(kills / deaths, 2), "leetify_rating": rating, "mvps": 3},
        ],
    }


class Leetify:
    """最小的假 Leetify：Key 不对回 401，没收录回 404。"""

    def __init__(self):
        self.key = "k"
        self.profiles: dict[str, dict] = {}
        self.games: dict[str, list[dict]] = {}
        self.sidebar = {"ranks": [{"mapName": None, "dataSource": "perfect_world_arena", "latest": 2262},
                                  {"mapName": None, "dataSource": "faceit", "latest": 7},
                                  {"mapName": "de_dust2", "dataSource": "matchmaking_competitive", "latest": 8}],
                        "platforms": {"faceit": {"latestElo": 1459}}}
        self.game_details: dict[str, dict] = {}
        self.fail = None
        self.requests = 0

    def __call__(self, req):
        self.requests += 1
        if self.fail:
            return self.fail() if callable(self.fail) else self.fail
        if req.url.path.endswith("/sidebar-games"):
            return httpx.Response(200, json=self.sidebar)
        if req.url.path.endswith("/api/games/list-by-ids"):
            body = json.loads(req.content)
            return httpx.Response(200, json=[self.game_details[i] for i in body["gameIds"] if i in self.game_details])
        if req.method == "GET" and ("/api/games/" in req.url.path or "/v2/matches/" in req.url.path):
            mid = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json=self.game_details[mid]) if mid in self.game_details else httpx.Response(404, json={})
        if req.headers.get("authorization") != f"Bearer {self.key}":
            return httpx.Response(401, json={"error": "A valid API key is required"})
        sid = req.url.params["steam64_id"]
        if sid not in self.profiles:
            return httpx.Response(404, json={"error": "not found"})
        if req.url.path == "/v3/profile/matches":
            return httpx.Response(200, json=self.games.get(sid, []))
        if req.url.path == "/v3/profile":
            return httpx.Response(200, json=self.profiles[sid])
        return httpx.Response(404, json={})


class World:
    """最小的假 Steam。"""

    def __init__(self):
        self.now = T0
        self.players, self.friends, self.games, self.bans = {}, {}, {}, {}
        self.achieved = False
        self.key = "k"
        self.private_games = set()
        self.fail = None
        self.requests = 0
        self.files: list[str] = []  # 截图
        self.wish, self.frame = {}, None
        self.leetify = Leetify()

    def player(self, s, **kw):
        self.players[s] = {"steamid": s, "personaname": s[-4:], "avatarfull": "a", "communityvisibilitystate": 3,
                           "personastate": 0, **kw}

    def __call__(self, req):
        self.requests += 1
        assert "key" not in req.url.params and req.headers["x-webapi-key"] == self.key
        if self.fail:
            return self.fail() if callable(self.fail) else self.fail
        q, path = req.url.params, req.url.path
        if "Summaries" in path:
            return httpx.Response(200, json={"response": {"players": [self.players[i] for i in q["steamids"].split(",") if i in self.players]}})
        if "Bans" in path:
            return httpx.Response(200, json={"players": [{"SteamId": i, "VACBanned": self.bans.get(i, False)} for i in q["steamids"].split(",")]})
        if "FriendList" in path:
            fl = self.friends.get(q["steamid"])
            if fl is None:
                return httpx.Response(401, json={})
            return httpx.Response(200, json={"friendslist": {"friends": [{"steamid": f, "friend_since": 5} for f in fl]}})
        if "Badges" in path:
            return httpx.Response(200, json={"response": {"player_level": 5, "player_xp": 9, "badges": []}})
        if "GroupList" in path:
            return httpx.Response(200, json={"response": {"success": True, "groups": []}})
        if "GetWishlist" in path:
            return httpx.Response(200, json={"response": {"items": [{"appid": a, "date_added": t} for a, t in self.wish.items()]} if self.wish else {}})
        if "GetItems" in path and "Browse" in path:
            ids = [x["appid"] for x in json.loads(q["input_json"])["ids"]]
            return httpx.Response(200, json={"response": {"store_items": [{"appid": a, "success": 1, "name": f"S{a}", "assets": {}} for a in ids]}})
        if "ItemsEquipped" in path:
            frame = {"communityitemid": self.frame, "item_title": self.frame, "image_large": "items/1/x.png"} if self.frame else {}
            return httpx.Response(200, json={"response": {"profile_background": {}, "avatar_frame": frame}})
        if "ProfileCustomization" in path:
            return httpx.Response(200, json={"response": {"profile_theme": {"theme_id": "T"}}})
        if "GetUserFiles" in path:
            rows = self.files if q["filetype"] == "4" and self.players[q["steamid"]]["communityvisibilitystate"] == 3 else []
            size, page = int(q["numperpage"]), int(q["page"])
            return httpx.Response(200, json={"response": {"total": len(rows), "publishedfiledetails": [
                {"result": 1, "publishedfileid": i, "visibility": 0, "consumer_appid": 730, "time_created": 7, "title": i,
                 "preview_url": "https://images.steamusercontent.com/x/"} for i in rows[(page - 1) * size : page * size]]}})
        if "Achievements" in path:
            if q["appid"] in self.private_games:
                return httpx.Response(403, json={"playerstats": {"error": "Profile is not public", "success": False}})
            if q["appid"] == "440":
                return httpx.Response(400, json={"playerstats": {"success": False}})
            return httpx.Response(200, json={"playerstats": {"success": True, "achievements": [
                {"apiname": "A1", "achieved": int(self.achieved), "unlocktime": int(self.now), "name": "First", "description": ""},
                {"apiname": "A2", "achieved": 0, "unlocktime": 0, "name": "Second"}]}})
        games = self.games.get(q["steamid"])
        body = {} if games is None else {"game_count": len(games), "games": [
            {"appid": a, "name": f"G{a}", "playtime_forever": m, "rtime_last_played": 0} for a, m in games.items()]}
        return httpx.Response(200, json={"response": body})


@pytest.fixture
def world():
    return World()


def make(world, path=":memory:", **cfg):
    async def nosleep(_):
        pass

    client = SteamClient("k", transport=httpx.MockTransport(world), sleep=nosleep)
    leetify = LeetifyClient(world.leetify.key, transport=httpx.MockTransport(world.leetify), sleep=nosleep)
    c = Collector(db.connect(path), client, replace(Settings(api_key="k"), **cfg), clock=lambda: world.now, leetify=leetify)
    c.teammate_delay = 0
    return c


def go(c, world, seconds, step=60):
    async def inner():
        for _ in range(int(seconds // step)):
            world.now += step
            try:
                await c.poll_presence()
            except SteamError:
                pass
            await c.run_due_jobs(limit=1000)
    asyncio.run(inner())


def kinds(c, s=A):
    """新发现的动态，不含首次读取时补录的旧内容。"""
    return [r[0] for r in c.con.execute(
        "SELECT kind FROM events WHERE steamid = ? AND json_extract(data, '$.past') IS NULL ORDER BY id", (s,))]


def past(c, s=A):
    return [tuple(r) for r in c.con.execute(
        "SELECT kind, at FROM events WHERE steamid = ? AND json_extract(data, '$.past') ORDER BY id", (s,))]


def spans(c, s=A):
    return [(r["state"], r["game_id"], r["started_at"] - T0, r["ended_at"] - T0)
            for r in c.con.execute("SELECT * FROM presence_spans WHERE steamid = ? ORDER BY id", (s,))]


def test_screenshots(world):
    c = make(world, target_screenshots=600)
    c.add_target(A)
    world.player(A)
    world.files = [str(i) for i in range(150)]  # 两页
    go(c, world, 60)
    shots = "SELECT COUNT(*) FROM items WHERE kind = 'screenshot' AND removed_at IS NULL"
    assert c.con.execute(shots).fetchone()[0] == 150 and past(c)[0] == ("screenshot_added", 7) and kinds(c) == []
    world.player(A, communityvisibilitystate=1)  # 转为私密：看不到，不是删光了
    go(c, world, 3600)
    assert "screenshot_removed" not in kinds(c)
    world.player(A)
    world.files = ["new", *world.files[1:]]
    go(c, world, 3600)
    assert [k for k in kinds(c) if "shot" in k] == ["screenshot_added", "screenshot_removed"]


def test_library_additions_and_removals(world):
    c = make(world)
    c.add_target(A)
    world.player(A)
    world.games[A] = {i: 0 for i in range(1, 41)}
    go(c, world, 1200)
    assert kinds(c) == []  # 原有的游戏只作基线
    world.games[A] = {**world.games[A], 99: 0}
    go(c, world, 1200)
    assert kinds(c) == ["game_added"]
    world.games[A] = {99: 0}  # 一下子少了四十个：多半没返回全
    go(c, world, 3600)
    assert kinds(c) == ["game_added"]
    world.games[A] = {i: 0 for i in range(1, 41)}
    go(c, world, 1800)
    assert kinds(c) == ["game_added", "game_removed"]


def test_leetify_matches_become_events(world):
    c = make(world)
    c.add_target(A)
    world.player(A)
    world.games[A] = {730: 100}
    world.leetify.profiles[A] = {"name": "A", "privacy_mode": "public", "winrate": 0.5, "total_matches": 2,
                                 "ranks": {"leetify": 5.0}, "rating": {"aim": 60}, "stats": {"accuracy_head": 0.4, "recent_teammates": []}}
    world.leetify.games[A] = [leetify_match("m-old", T0 - 3 * DAY), leetify_match("m-old2", T0 - 4 * DAY, win=False)]
    def detail(rank: int) -> dict:
        return {"dataSource": "matchmaking_competitive", "playerStats": [
            {"steam64Id": A, "initialTeamNumber": 2, "name": "A", "dataSourceRanks": {"rankValue": rank, "rankType": 12}},
            {"steam64Id": "76561198000007777", "initialTeamNumber": 2, "name": "Mate"},
            {"steam64Id": "76561198000009999", "initialTeamNumber": 3, "name": "other"},
        ]}
    world.leetify.game_details = {"m-old": {**detail(9), "id": "m-old"}, "m-old2": {**detail(4), "id": "m-old2"}}
    go(c, world, 60)
    assert kinds(c) == []  # 首次同步的历史比赛标为 past，不算新动态
    rows = c.con.execute("SELECT match_id, notified, rank, rank_type FROM leetify_matches WHERE steamid = ? ORDER BY match_id", (A,)).fetchall()
    assert [tuple(r) for r in rows] == [("m-old", 1, 9, 12), ("m-old2", 1, 4, 12)]
    history = [json.loads(r[0]) for r in c.con.execute("SELECT data FROM events WHERE kind = 'cs2' ORDER BY at")]
    assert [(e["match_id"], e.get("past")) for e in history] == [("m-old2", True), ("m-old", True)]
    summary = json.loads(c.con.execute("SELECT leetify FROM profiles WHERE steamid = ?", (A,)).fetchone()[0])
    assert summary["ranks"] == {"leetify": 5.0, "perfect_world": 2262, "faceit": 7, "faceit_elo": 1459}
    assert "recent_teammates" not in summary["stats"]
    mates = json.loads(c.con.execute("SELECT teammates FROM leetify_matches WHERE steamid = ? AND match_id = 'm-old'", (A,)).fetchone()[0])
    assert mates == [{"id": "76561198000007777", "name": "Mate"}]
    assert json.loads(c.con.execute("SELECT teammates FROM leetify_matches WHERE steamid = ? AND match_id = 'm-old2'", (A,)).fetchone()[0]) == mates
    world.leetify.games[A].insert(0, leetify_match("m-new", T0 + 500, kills=25, deaths=10))
    go(c, world, 1000)
    assert c.con.execute("SELECT rank_type FROM leetify_matches WHERE steamid = ? AND match_id = 'm-new'", (A,)).fetchone()[0] == -1
    data = [json.loads(r[0]) for r in c.con.execute("SELECT data FROM events WHERE kind = 'cs2' AND json_extract(data, '$.past') IS NULL")]
    assert len(data) == 1
    d = data[0]
    assert (d["match_id"], d["map"], d["outcome"], d["score_for"], d["score_against"]) == ("m-new", "de_dust2", "win", 13, 9)
    assert (d["kills"], d["deaths"], d["assists"], d["hs_kills"], d["damage"], d["adr"], d["rating"], d["mvps"]) == (25, 10, 4, 8, 2200, 80.0, 1.1, 3)
    assert c.con.execute("SELECT notified FROM leetify_matches WHERE steamid = ? AND match_id = 'm-new'", (A,)).fetchone()[0] == 0
    assert d["match"] is True and "past" not in d
    world.leetify.games[A].insert(0, leetify_match("m-lose", T0 + 2000, win=False, map_name="de_nuke", source="faceit"))
    go(c, world, 1000)
    fresh = [json.loads(r[0]) for r in c.con.execute(
        "SELECT data FROM events WHERE kind = 'cs2' AND json_extract(data, '$.past') IS NULL ORDER BY id")]
    assert [(e["match_id"], e["outcome"], e["map"]) for e in fresh] == [("m-new", "win", "de_dust2"), ("m-lose", "loss", "de_nuke")]
    assert c.con.execute("SELECT COUNT(*) FROM leetify_matches WHERE steamid = ?", (A,)).fetchone()[0] == 4


def test_leetify_not_found_and_errors(world):
    c = make(world)
    c.add_target(A)
    world.player(A)
    go(c, world, 60)  # 没收录：404
    row = c.con.execute("SELECT leetify, leetify_at FROM profiles WHERE steamid = ?", (A,)).fetchone()
    assert json.loads(row[0]) == {"not_found": True} and row[1] is not None and c.leetify_error is None
    world.leetify.profiles[A] = {"name": "A"}
    world.leetify.games[A] = []
    go(c, world, 1000)
    row = c.con.execute("SELECT leetify, leetify_at FROM profiles WHERE steamid = ?", (A,)).fetchone()
    assert json.loads(row[0])["name"] == "A" and c.leetify_error is None
    world.leetify.fail = httpx.Response(500)
    go(c, world, 1000)
    assert c.leetify_error and "HTTP 500" in c.leetify_error
    failures = c.con.execute("SELECT failures FROM jobs WHERE steamid = ? AND kind = 'leetify'", (A,)).fetchone()[0]
    assert failures >= 1
    world.leetify.fail = httpx.Response(429, headers={"Retry-After": "120"})
    c.con.execute("UPDATE jobs SET due_at = ? WHERE kind = 'leetify'", (world.now,))
    go(c, world, 60)
    assert c.leetify_paused_until == world.now + 120 and "频繁" in c.leetify_error
    calls = world.leetify.requests
    go(c, world, 60)  # 暂停期间不再请求
    assert world.leetify.requests == calls


def test_leetify_needs_key(world):
    c = make(world)
    c.leetify.set_key("")
    c.add_target(A)
    world.player(A)
    world.leetify.profiles[A] = {"name": "A"}
    go(c, world, 120)
    assert world.leetify.requests == 0
    due = c.con.execute("SELECT due_at FROM jobs WHERE steamid = ? AND kind = 'leetify'", (A,)).fetchone()[0]
    assert due >= world.now + 240
    c.leetify.set_key("k")
    c.con.execute("UPDATE jobs SET due_at = ? WHERE kind = 'leetify'", (world.now,))
    go(c, world, 60)
    assert world.leetify.requests > 0 and c.leetify_error is None


def test_wishlist_and_look(world):
    c = make(world)
    c.add_target(A)
    world.player(A)
    world.wish, world.frame = {10: 500, 20: 600}, "f1"
    go(c, world, 60)
    assert kinds(c) == [] and [e for e in past(c) if e[0] == "wishlist_added"] == [("wishlist_added", 500), ("wishlist_added", 600)]
    assert c.con.execute("SELECT name FROM games WHERE appid = 10").fetchone()[0] == "S10"
    saved, world.wish = world.wish, {}  # 空列表分不清是清空还是未公开
    go(c, world, 3 * 3600)
    assert kinds(c) == []
    world.wish, world.frame = {10: saved[10]}, "f2"
    go(c, world, 4 * 3600)
    assert sorted(kinds(c)) == ["look", "wishlist_removed"]
    change = json.loads(c.con.execute("SELECT data FROM events WHERE kind = 'look'").fetchone()[0])["changes"]
    assert [(x["slot"], x["old"]["name"], x["new"]["name"]) for x in change] == [("avatar_frame", "f1", "f2")]


def test_presence_merges_and_records_game(world):
    c = make(world)
    c.add_target(A)
    world.player(A)
    go(c, world, 300)
    world.player(A, personastate=1, gameid="730", gameextrainfo="CS2")
    go(c, world, 300)
    assert spans(c) == [(0, None, 60, 360), (1, "730", 360, 600)]
    assert kinds(c) == ["game", "online"]


def test_outage_is_a_gap_not_offline(world):
    c = make(world)
    c.add_target(A)
    world.player(A, personastate=1)
    go(c, world, 300)
    world.fail = httpx.Response(503)
    go(c, world, 1200)
    world.fail = None
    go(c, world, 120)
    assert spans(c) == [(1, None, 60, 300), (1, None, 1560, 1620)]
    assert kinds(c) == []


def test_private_profile_is_unknown(world):
    c = make(world)
    c.add_target(A)
    world.player(A, communityvisibilitystate=1)
    go(c, world, 300)
    assert spans(c) == []


def test_friend_removed_only_after_two_reads(world):
    c = make(world)
    c.add_target(A)
    world.friends[A] = [sid(1), sid(2)]
    go(c, world, 60)
    assert kinds(c) == []  # 首次读取只是基线
    world.friends[A] = [sid(1)]
    go(c, world, 1800)
    assert "friend_removed" not in kinds(c)
    world.friends[A] = None  # 转为私密，不算删除
    go(c, world, 1800)
    assert kinds(c) == ["privacy"]
    world.friends[A] = [sid(1), sid(3)]
    go(c, world, 1800)
    assert kinds(c)[1:] == ["privacy", "friend_added", "friend_removed"]
    active = {r[0] for r in c.con.execute("SELECT steamid FROM profiles WHERE active")}
    assert active == {A, sid(1), sid(3)}


def test_hidden_playtime_is_not_reset(world):
    c = make(world)
    c.add_target(A)
    log = lambda: [(r["appid"], r["minutes"]) for r in c.con.execute("SELECT * FROM playtime_log ORDER BY at, appid, minutes")]
    world.games[A] = {730: 100}
    go(c, world, 60)
    world.games[A] = {730: 0}
    go(c, world, 1200)
    assert log() == [(730, 100)] and kinds(c) == ["privacy"]
    world.games[A] = {730: 110, 440: 9, 570: 5000}
    go(c, world, 600)
    # 440 新增且时长合理，从 0 起算；570 只作基线
    assert sorted(log()) == [(440, 0), (440, 9), (570, 5000), (730, 100), (730, 110)]


def test_ban_change(world):
    c = make(world)
    c.add_target(A)
    go(c, world, 60)
    world.bans[A] = True
    go(c, world, 6 * 3600 + 60)
    assert kinds(c) == ["bans"]


def test_restart_resumes(world, tmp_path):
    path = tmp_path / "d" / "x.db"
    c = make(world, path)
    c.add_target(A)
    world.player(A, personastate=1)
    go(c, world, 120)
    c.con.close()
    assert path.stat().st_mode & 0o777 == 0o600
    before = world.requests
    c = make(world, path)
    go(c, world, 60)
    assert world.requests == before + 1  # 只有状态请求，深度任务未到期
    assert spans(c) == [(1, None, 60, 180)]


def test_remove_target_deletes_orphans(world):
    c = make(world)
    B = sid(99)
    c.add_target(A)
    c.add_target(B)
    world.friends = {A: [sid(1), sid(2)], B: [sid(2)]}
    go(c, world, 60)
    c.remove_target(A)
    assert {r[0] for r in c.con.execute("SELECT steamid FROM profiles")} == {B, sid(2)}
    assert c.con.execute("SELECT COUNT(*) FROM friend_edges WHERE steamid = ?", (A,)).fetchone()[0] == 0


def test_rate_limit_pauses_jobs(world):
    c = make(world)
    c.add_target(A)
    world.fail = httpx.Response(429, headers={"Retry-After": "300"})
    asyncio.run(c.run_due_jobs())
    assert world.requests == 1 and c.paused_until == T0 + 300
    asyncio.run(c.run_due_jobs())
    assert world.requests == 1


def test_error_kinds(world):
    c = make(world)
    for resp, exc in ((httpx.Response(403, text="<html>"), InvalidKey), (httpx.Response(401, json={}), PrivateData),
                      (httpx.Response(429), RateLimited), (httpx.Response(200, text="<html>"), SteamError)):
        world.fail = resp
        with pytest.raises(exc):
            asyncio.run(c.client.summaries([A]))


def test_achievements_only_after_baseline(world):
    c = make(world)
    c.add_target(A)
    world.games[A] = {730: 100, 440: 5}
    world.achieved = True
    go(c, world, 1800)
    assert kinds(c) == []  # 已有成就只作基线
    calls = c.con.execute("SELECT SUM(calls) FROM api_usage WHERE method = 'GetPlayerAchievements'").fetchone()[0]
    assert calls == 2  # 时长没变就不再查


def test_private_game_does_not_block_other_achievements(world):
    c = make(world)
    c.add_target(A)
    world.games[A] = {252490: 100, 730: 100}
    world.private_games, world.achieved = {"252490"}, True
    go(c, world, 1800)
    checks = "SELECT appid, total FROM achievement_checks ORDER BY appid"
    assert [tuple(r) for r in c.con.execute(checks)] == [(730, 2), (252490, -1)]
    world.private_games = set()  # 一天后重试，变公开时已有的成就只作基线
    go(c, world, 90000)
    assert [tuple(r) for r in c.con.execute(checks)] == [(730, 2), (252490, 2)]
    assert "achievement" not in kinds(c)


def test_hidden_play_reaches_the_feed(world):
    c = make(world)
    c.add_target(A)
    world.player(A)
    world.games[A] = {730: 100}
    go(c, world, 4 * 3600)
    for m in range(30, 91, 30):  # 显示离线，但时长每半小时涨 30 分钟
        world.games[A] = {730: 100 + m}
        go(c, world, 1800)
    rows = [json.loads(r[0]) for r in c.con.execute("SELECT data FROM events WHERE kind = 'hidden'")]
    assert len(rows) == 1 and rows[0]["game"] == "G730"  # 同一段合并成一条
    assert 80 * 60 <= rows[0]["end"] - rows[0]["start"] <= 100 * 60


def test_promoted_friend_keeps_real_friend_dates(world):
    c = make(world)
    c.add_target(A)
    b = sid(1)
    world.friends = {A: [b], b: [A, sid(9)]}
    go(c, world, DAY + 3600)  # 已作为好友读过 b 的列表
    c.add_target(b)
    go(c, world, 60)
    assert kinds(c, b) == [] and [e for e in past(c, b) if e[0] == "friend_added"] == [("friend_added", 5)] * 2
    c.remove_target(b)  # sid(9) 随之删除，不留下只有编号的动态
    assert past(c, b) == [] and kinds(c, b) == []


def test_day_with_200_friends_stays_in_budget(world):
    c = make(world)
    c.add_target(A)
    ids = [sid(i) for i in range(200)]
    world.friends = {A: ids, **{i: ids[:20] for i in ids}}
    for i in [A, *ids]:
        world.player(i, personastate=1)
        world.games[i] = {730: 10}
    go(c, world, DAY)
    usage = dict(c.con.execute("SELECT method, SUM(calls) FROM api_usage GROUP BY 1").fetchall())
    size = c.con.execute("SELECT page_count * page_size FROM pragma_page_count, pragma_page_size").fetchone()[0]
    print(json.dumps(usage), size)
    assert sum(usage.values()) < 20_000
    assert c.con.execute("SELECT COUNT(*) FROM presence_spans").fetchone()[0] == 201


def test_prune_keeps_leetify_and_no_duplicate_cs2_events(world):
    c = make(world)
    c.add_target(A)
    world.player(A)
    world.leetify.profiles[A] = {"name": "A", "ranks": {}, "rating": {}, "stats": {}}
    world.leetify.games[A] = [leetify_match("m-old", T0 - 200 * DAY)]
    go(c, world, 60)
    count_events = lambda: c.con.execute("SELECT COUNT(*) FROM events WHERE kind = 'cs2'").fetchone()[0]
    assert count_events() == 1 and c.con.execute("SELECT COUNT(*) FROM leetify_matches").fetchone()[0] == 1
    maintenance.prune(c.con, world.now, 90)
    # 明细保留期不会删掉 Leetify 比赛行，下次同步也不会把它们当成新比赛重复写动态
    assert c.con.execute("SELECT COUNT(*) FROM leetify_matches").fetchone()[0] == 1
    go(c, world, 1000)
    assert count_events() == 1 and c.con.execute("SELECT COUNT(*) FROM leetify_matches").fetchone()[0] == 1


def _ach_calls(c):
    return c.con.execute(
        "SELECT COALESCE(SUM(calls), 0) FROM api_usage WHERE method = 'GetPlayerAchievements'").fetchone()[0]


def test_friend_offline_playtime_growth_fetches_achievements_bounded(world):
    c = make(world)
    c.add_target(A)
    f = sid(1)
    world.friends[A] = [f]
    world.player(A)
    world.player(f)  # 好友一直显示离线
    world.games[A] = {730: 10}
    world.games[f] = {730: 100, 570: 50, 440: 20}
    go(c, world, 2 * 3600)
    before = _ach_calls(c)
    world.games[f] = {730: 160, 570: 90, 440: 50}  # 三款游戏时长增长
    go(c, world, 3600)
    fetched = _ach_calls(c) - before
    assert 1 <= fetched <= 2  # 每次最多 2 款
    assert c.con.execute("SELECT COUNT(*) FROM achievement_checks WHERE steamid = ?", (f,)).fetchone()[0] <= 2


def test_friend_visible_play_does_not_fetch_achievements(world):
    c = make(world)
    c.add_target(A)
    f = sid(1)
    world.friends[A] = [f]
    world.player(A)
    world.player(f, personastate=1, gameid="730", gameextrainfo="G730")
    world.games[A] = {730: 10}
    world.games[f] = {730: 100}
    go(c, world, 2 * 3600)
    world.games[f] = {730: 160}
    go(c, world, 3600)
    assert c.con.execute("SELECT COUNT(*) FROM achievement_checks WHERE steamid = ?", (f,)).fetchone()[0] == 0
