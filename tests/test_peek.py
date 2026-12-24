"""非目标好友与未监控 CS 队友的按需查看（peek）：不进监控名单，公开数据按段补齐。"""
import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient
from steamrecorder import maintenance
from steamrecorder.web.app import create_app
from steamrecorder.web.auth import Auth
from test_community import COMMENT, REVIEW, community
from test_engine import A, World, go, leetify_match, make, sid

H = {"x-steamrecorder": "1"}


@pytest.fixture
def world():
    return World()


@pytest.fixture
def web(world, tmp_path):
    c = make(world)
    auth = Auth(c.con, tmp_path)
    client = TestClient(create_app(c, auth, collect=False, dist=tmp_path / "none"))
    client.password = (tmp_path / "initial_password.txt").read_text().strip()
    client.collector, client.dir = c, tmp_path
    assert client.post("/api/login", json={"password": client.password}, headers=H).status_code == 200
    return client


def friend_of_target(w, c, who=None):
    who = who or sid(1)
    w.friends = {A: [who]}
    w.player(A)
    w.player(who)
    c.add_target(A)
    go(c, w, 100)


def own_leetify_match(steamid: str, mid: str, finished: float) -> dict:
    m = leetify_match(mid, finished)
    for s in m["stats"]:
        if s.get("steam64_id") == A:
            s["steam64_id"] = steamid
    return m


def test_unknown_teammate_profile_is_cached_without_monitoring(web, world):
    c, B = web.collector, sid(1)
    world.player(B, personaname="Mate")
    c.add_target(A)
    friend_count_before = c.con.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]

    r = web.get(f"/api/profiles/{B}")
    assert r.status_code == 200
    p = r.json()
    assert p["name"] == "Mate" and p["role"] == "friend" and p["active"] == 0
    # 缓存档案不进在线列表、不建后台任务、不写状态采样
    assert all(x["steamid"] != B for x in web.get("/api/people").json())
    assert c.con.execute("SELECT COUNT(*) FROM jobs WHERE steamid = ?", (B,)).fetchone()[0] == 0
    assert c.con.execute("SELECT COUNT(*) FROM presence_spans WHERE steamid = ?", (B,)).fetchone()[0] == 0
    # 也不出现在目标的好友列表与关系图里
    assert web.get(f"/api/profiles/{A}/friends").json() == []
    # 其他只读接口也直接可用，不会因为并发比 profile 先请求而 404
    assert web.get(f"/api/profiles/{B}/games").status_code == 200
    assert web.get(f"/api/profiles/{B}/cs2").status_code == 200
    assert web.get(f"/api/profiles/{B}/cs2-teammates").status_code == 200
    # 非法格式和 Steam 上不存在的人都返回 404，不落库
    assert web.get("/api/profiles/not-an-id").status_code == 404
    assert web.get(f"/api/profiles/{sid(99)}").status_code == 404
    # 显式“设为目标”后转成完整监控目标并补齐任务
    c.add_target(B)
    row = c.con.execute("SELECT role, active FROM profiles WHERE steamid = ?", (B,)).fetchone()
    assert tuple(row) == ("target", 1)
    assert c.con.execute("SELECT COUNT(*) FROM jobs WHERE steamid = ?", (B,)).fetchone()[0] > 10
    assert friend_count_before == 1


def test_peek_friend_fills_cs2_feed_achievements_and_cache(web, world):
    c, B = web.collector, sid(1)
    friend_of_target(world, c, B)
    assert web.get(f"/api/events?steamid={B}").json() == []

    world.games[B] = {730: 120}
    world.achieved = True
    world.files = ["shot1"]
    world.wish = {440: 100}
    world.leetify.profiles[B] = {"name": "B", "winrate": 0.5, "total_matches": 1, "ranks": {"leetify": 4.2},
                                 "rating": {"aim": 70}, "stats": {"accuracy_head": 0.5}}
    world.leetify.games[B] = [own_leetify_match(B, "bm1", world.now - 600)]
    world.leetify.game_details = {
        "bm1": {
            "id": "bm1",
            "playerStats": [
                {"steam64Id": B, "name": "B", "initialTeamNumber": 2,
                 "dataSourceRanks": {"rankValue": 12000, "rankType": 11}},
                {"steam64Id": sid(8), "name": "Mate", "initialTeamNumber": 2},
            ],
        }
    }

    r = web.post(f"/api/profiles/{B}/peek", json={"section": "all", "batch": 10}, headers=H)
    assert r.status_code == 200 and r.json()["ok"] is True

    kinds = {e["kind"] for e in web.get(f"/api/events?steamid={B}&limit=200").json()}
    assert {"cs2", "achievement", "screenshot_added", "wishlist_added"} <= kinds
    cs2_feed = web.get(f"/api/events?steamid={B}&kinds=cs2").json()
    assert len(cs2_feed) == 1 and cs2_feed[0]["data"]["match_id"] == "bm1"

    cs2 = web.get(f"/api/profiles/{B}/cs2").json()
    assert cs2["at"] == world.now and cs2["matches"][0]["rank"] == 12000
    prof = web.get(f"/api/profiles/{B}").json()
    assert prof["leetify"]["synced"] is True and prof["level"] == 5
    assert prof["synced"]["group"] and prof["synced"]["screenshot"]
    assert web.get(f"/api/profiles/{B}/games").json()[0]["appid"] == 730
    assert web.get(f"/api/profiles/{B}/achievements").json()["total"] == 1

    # 仍在缓存有效期内：再次 peek 不再请求 Leetify，切到 CS2 筛选也能立刻读到数据
    before = world.leetify.requests
    web.post(f"/api/profiles/{B}/peek", json={"section": "leetify"}, headers=H)
    assert world.leetify.requests == before

    # 角色仍是好友、不新增 Leetify 定时任务
    assert c.con.execute("SELECT role FROM profiles WHERE steamid = ?", (B,)).fetchone()[0] == "friend"
    assert c.con.execute("SELECT COUNT(*) FROM jobs WHERE steamid = ? AND kind = 'leetify'", (B,)).fetchone()[0] == 0


def test_peek_leetify_concurrent_dedup(world):
    c = make(world)
    B = sid(1)
    world.player(B)
    asyncio.run(c.ensure_cached(B))
    world.leetify.profiles[B] = {"name": "B", "winrate": 0.5, "total_matches": 0, "ranks": {}}
    world.leetify.games[B] = []

    async def both():
        await asyncio.gather(c.peek(B, "leetify"), c.peek(B, "leetify"))

    asyncio.run(both())
    # 只请求一轮（matches + profile + sidebar-games = 3 次），第二个并发调用直接命中缓存
    assert world.leetify.requests == 3


def test_peek_teammates_batches_and_web_steps(web, world):
    c, B = web.collector, sid(1)
    world.player(B, personaname="Cached")
    web.get(f"/api/profiles/{B}")
    for i in range(5):
        c.con.execute(
            """INSERT INTO leetify_matches (steamid, match_id, finished_at, outcome, seen_at, notified)
               VALUES (?, ?, ?, 'win', ?, 1)""",
            (B, f"tm{i}", world.now - i * 100, world.now),
        )
        c.con.execute("UPDATE leetify_matches SET teammates = NULL WHERE match_id = ?", (f"tm{i}",))
    world.leetify.game_details = {
        f"tm{i}": {"id": f"tm{i}", "playerStats": [
            {"steam64Id": B, "name": "B", "initialTeamNumber": 2},
            {"steam64Id": sid(8), "name": "Mate", "initialTeamNumber": 2},
        ]}
        for i in range(5)
    }

    pending = []
    for _ in range(5):
        body = web.post(f"/api/profiles/{B}/peek", json={"section": "teammates", "batch": 2}, headers=H).json()
        pending.append(body["teammates_pending"])
        if not body["teammates_pending"]:
            break
    assert pending == [3, 1, 0]
    # 临时缓存档案不会因为游戏 0 场数据而有 friends 接口 500
    assert web.get(f"/api/profiles/{B}/friends").status_code == 200

    # 社区网页：群组里有一个永久失败的 gid，也必须有限步内跑完不死循环
    def handler(req):
        path = req.url.path
        if path.startswith("/comment/"):
            return httpx.Response(200, json={"success": True, "total_count": 1, "comments_html": COMMENT.format(id=7)})
        if path.endswith("/recommended/"):
            return httpx.Response(200, text=REVIEW, request=req)
        if path.endswith("/ajaxaliases/"):
            return httpx.Response(200, json=[{"newname": "OldName", "timechanged": "1 Dec"}])
        if path.startswith("/gid/"):
            if path.split("/gid/")[1].split("/")[0].endswith("999"):
                return httpx.Response(404)
            return httpx.Response(
                200,
                text="<memberList><groupDetails><groupName>Group X</groupName><groupURL>gx</groupURL></groupDetails></memberList>",
            )
        if req.url.params.get("xml") == "1":
            return httpx.Response(200, text="<profile><customURL>cached</customURL><summary>hello</summary></profile>")
        return httpx.Response(404)

    # 两个群组，其中 356700000000001999 永远 404
    for gid in ("356700000000001001", "356700000000001999"):
        c.con.execute("INSERT INTO items (steamid, kind, item_id, data, first_seen) VALUES (?, 'group', ?, '{}', ?)",
                      (B, gid, world.now))
    c.community = community(handler)
    steps = 0
    for _ in range(15):
        body = web.post(f"/api/profiles/{B}/peek", json={"section": "community_web"}, headers=H).json()
        steps += 1
        if body["web_pending"] == 0:
            break
    assert body["web_pending"] == 0 and steps <= 12
    prof = web.get(f"/api/profiles/{B}").json()
    assert prof["summary"] == "hello" and prof["aliases"] == ["OldName"]
    items = web.get(f"/api/profiles/{B}/items").json()
    comments = [i for i in items if i["kind"] == "comment"]
    groups = [i for i in items if i["kind"] == "group"]
    assert len(comments) == 1 and prof["synced"]["comment"] and prof["synced"]["review"]
    named = {g["data"]["name"] for g in groups if g["data"]}
    assert "Group X" in named
    assert any(e["kind"] == "comment_added" for e in web.get(f"/api/events?steamid={B}").json())


def test_peek_community_web_respects_block_pause(web, world):
    c, B = web.collector, sid(1)
    world.player(B)
    web.get(f"/api/profiles/{B}")
    hits = []

    def handler(req):
        hits.append(req.url.path)
        return httpx.Response(429)

    c.community = community(handler)
    body = web.post(f"/api/profiles/{B}/peek", json={"section": "community_web"}, headers=H).json()
    assert body["community_paused"] is True
    # 已暂停时再次 peek 不再打社区网页
    web.post(f"/api/profiles/{B}/peek", json={"section": "community_web"}, headers=H)
    assert len(hits) == 1


def test_prune_viewed_only_removes_stale_cached_profiles(web, world):
    c = web.collector
    stale, recent, target, friend = sid(1), sid(2), sid(3), sid(4)
    now = world.now
    for s, role, active, viewed in (
        (stale, "friend", 0, now - 20 * 86400),
        (recent, "friend", 0, now - 3600),
        (target, "target", 1, now - 20 * 86400),
        (friend, "friend", 1, now - 20 * 86400),
    ):
        c.con.execute("INSERT INTO profiles (steamid, role, active, added_at, viewed_at) VALUES (?, ?, ?, ?, ?)",
                      (s, role, active, now - 30 * 86400, viewed))
        c.con.execute("INSERT INTO events (steamid, kind, at, data) VALUES (?, 'online', ?, '{}')", (s, now - 3600))
    c.con.execute("INSERT INTO settings VALUES ('peek:steam:' || ?, '1')", (stale,))

    removed = maintenance.prune_viewed(c.con, now)
    assert removed == 1
    remaining = {r[0] for r in c.con.execute("SELECT steamid FROM profiles")}
    assert remaining == {recent, target, friend}
    assert c.con.execute("SELECT COUNT(*) FROM events WHERE steamid = ?", (stale,)).fetchone()[0] == 0
    assert c.con.execute("SELECT COUNT(*) FROM settings WHERE key LIKE ?", (f"peek:%:{stale}",)).fetchone()[0] == 0
