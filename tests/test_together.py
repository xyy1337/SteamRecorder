"""“和谁玩”：底层纯函数与线上实际调用的 analysis.store.partners（三档、时长口径、窗口裁剪）。"""
import json

from steamrecorder import db
from steamrecorder.analysis.store import partners as store_partners
from steamrecorder.analysis.together import Span, combine, lobby_spans, same_game_spans
from steamrecorder.models import PresenceRow

A, B = "76561198000000001", "76561198000000002"
H = 3600.0
T0 = 1_767_571_200.0


def game_row(sid, start_h, end_h, game="730", state=1, name="Counter-Strike 2"):
    return PresenceRow(0, sid, state, game, name, "desktop", T0 + start_h * H, T0 + end_h * H, False)


def sighting(sid, lobby, start_h, end_h, server=None):
    return {"steamid": sid, "lobby": lobby, "server": server, "game_id": "730", "game": "Counter-Strike 2",
            "start": T0 + start_h * H, "end": T0 + end_h * H}


def test_same_lobby_is_confirmed():
    spans = lobby_spans([sighting(A, "L1", 20, 22), sighting(B, "L1", 20.5, 23), sighting(B, "L2", 10, 11)], A, B)
    assert len(spans) == 1 and spans[0].basis == "lobby" and spans[0].confirmed
    assert spans[0].seconds == 1.5 * H


def test_short_overlap_and_other_games_are_ignored():
    assert same_game_spans([game_row(A, 20, 21)], [game_row(B, 20 + 50 / 60, 22)]) == []  # 10 minutes
    short = same_game_spans([game_row(A, 20, 21)], [game_row(B, 20.75, 22)])  # 15 minutes
    assert len(short) == 1 and abs(short[0].seconds - 15 * 60) < 1
    assert same_game_spans([game_row(A, 20, 22)], [game_row(B, 20, 22, game="570")]) == []


def test_lobby_and_server_require_same_game():
    a = {**sighting(A, None, 20, 21, server="S1"), "game": "Counter-Strike 2", "game_id": "730"}
    b = {**sighting(B, None, 20, 21, server="S1"), "game": "Other Game", "game_id": "570"}
    assert lobby_spans([a, b], A, B) == []
    b2 = {**b, "game": "CS2 别名", "game_id": "730"}  # 同一 appid 即使显示名不同仍是同一游戏
    assert len(lobby_spans([a, b2], A, B)) == 1


def test_lobby_sighting_upgrades_a_likely_session():
    spans = combine(same_game_spans([game_row(A, 20, 22)], [game_row(B, 20, 22)])
                    + lobby_spans([sighting(A, "L", 21, 21.5), sighting(B, "L", 21, 21.5)], A, B))
    # 只有同一房间的那半小时算“很可能”，前后的同游戏重叠仍是较弱的依据
    assert [(s.basis, round((s.start - T0) / H, 2), round((s.end - T0) / H, 2)) for s in spans] == [
        ("game", 20, 21), ("lobby", 21, 21.5), ("game", 21.5, 22)]


def test_combine_does_not_bridge_gaps():
    out = combine([Span(T0, T0 + 1800, "CS2", "game", "730"), Span(T0 + 2100, T0 + 3600, "CS2", "game", "730")])
    assert len(out) == 2 and sum(s.seconds for s in out) == 3300


# ---- 以下直接测试生产接口 /partners、/friends、/graph 共用的 analysis.store.partners ----

def _profile(con, sid, role="friend"):
    con.execute("INSERT INTO profiles (steamid, role, active, added_at, name) VALUES (?, ?, 1, ?, ?)",
                (sid, role, T0, sid[-4:]))


def _span_row(con, sid, start, end, *, game="730", name="Counter-Strike 2", state=1, lobby=None, server=None):
    con.execute(
        """INSERT INTO presence_spans (steamid, state, game_id, game_name, lobby, server, started_at, ended_at, is_open)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)""",
        (sid, state, game, name, lobby, server, start, end),
    )


def _with_friend_b():
    con = db.connect(":memory:")
    _profile(con, A, "target")
    _profile(con, B)
    con.execute("INSERT INTO friend_edges (steamid, friend, first_seen) VALUES (?, ?, ?)", (A, B, T0))
    return con


def test_store_partners_requires_friendship_even_with_shared_lobby():
    con = db.connect(":memory:")
    _profile(con, A, "target")
    _profile(con, B)
    _span_row(con, A, T0 + 20 * H, T0 + 22 * H, lobby="L1")
    _span_row(con, B, T0 + 20 * H, T0 + 22 * H, lobby="L1")
    assert store_partners(con, A, T0, T0 + 30 * H) == []  # 陌生人同房间也不进“和谁玩”
    con.execute("INSERT INTO friend_edges (steamid, friend, first_seen) VALUES (?, ?, ?)", (A, B, T0))
    got = store_partners(con, A, T0, T0 + 30 * H)
    assert len(got) == 1 and got[0]["steamid"] == B and got[0]["tier"] == "very_likely"


def test_store_partners_seconds_do_not_include_gaps():
    con = _with_friend_b()
    # B 连续玩 1 小时；A 玩 30 分钟后休息 6 分钟再玩 24 分钟 -> 真实重叠 54 分钟，不能算成 60 分钟
    _span_row(con, A, T0, T0 + 30 * 60)
    _span_row(con, A, T0 + 36 * 60, T0 + 60 * 60)
    _span_row(con, B, T0, T0 + 60 * 60)
    got = store_partners(con, A, T0 - 60, T0 + 2 * H)
    assert len(got) == 1 and got[0]["tier"] == "likely"
    assert abs(got[0]["seconds"] - 54 * 60) < 1
    assert len(got[0]["spans"]) == 2  # 空档不被合并进同一段


def test_store_partners_matches_by_appid_not_game_name():
    con = _with_friend_b()
    _span_row(con, A, T0, T0 + 40 * 60, name="Counter-Strike 2")
    _span_row(con, B, T0 + 60, T0 + 41 * 60, name="CS2 特殊服")  # 同一 appid，显示名不同
    got = store_partners(con, A, T0 - 60, T0 + 2 * H)
    assert len(got) == 1 and got[0]["tier"] == "likely"
    assert abs(got[0]["seconds"] - (40 * 60 - 60)) < 1


def test_store_partners_clue_keeps_overlap_length_out_of_total():
    con = _with_friend_b()
    # 起止都差超过 15 分钟，但重叠 20 分钟 >= 12 分钟 -> clue，总时长为 0，span 保留真实重叠长度
    _span_row(con, A, T0, T0 + 60 * 60)
    _span_row(con, B, T0 + 40 * 60, T0 + 90 * 60)
    got = store_partners(con, A, T0 - 60, T0 + 3 * H)
    assert len(got) == 1 and got[0]["tier"] == "clue" and got[0]["seconds"] == 0
    assert abs((got[0]["spans"][0]["end"] - got[0]["spans"][0]["start"]) - 20 * 60) < 1


def test_store_partners_clips_to_window():
    con = _with_friend_b()
    _span_row(con, A, T0 - H, T0 + 30 * 60)
    _span_row(con, B, T0 - H, T0 + 30 * 60)
    since, until = T0, T0 + 3600  # 窗口只覆盖 1 小时，裁剪后重叠 30 分钟
    got = store_partners(con, A, since, until)
    assert len(got) == 1 and abs(got[0]["seconds"] - 30 * 60) < 1
    assert all(s["start"] >= since and s["end"] <= until for s in got[0]["spans"])


def test_partial_index_for_lobby_server_used():
    con = db.connect(":memory:")
    assert con.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    names = {r[1] for r in con.execute("PRAGMA index_list(presence_spans)")}
    assert "presence_by_lobby_server" in names
    plan = con.execute(
        """EXPLAIN QUERY PLAN SELECT steamid, lobby, server, game_id, game_name, started_at, ended_at FROM presence_spans
           WHERE (lobby IS NOT NULL OR server IS NOT NULL) AND ended_at > 1 AND started_at < 2""",
    ).fetchall()
    assert any("presence_by_lobby_server" in row[3] for row in plan)


# ---- 窗口裁剪、Leetify 同队比赛 ----

def test_store_partners_window_clip_does_not_turn_clue_into_likely():
    con = _with_friend_b()
    # A 玩 0–4 小时，B 玩 2–6 小时：起止都差 2 小时 -> 线索
    _span_row(con, A, T0, T0 + 4 * H)
    _span_row(con, B, T0 + 2 * H, T0 + 6 * H)
    full = store_partners(con, A, T0 - H, T0 + 7 * H)
    assert len(full) == 1 and full[0]["tier"] == "clue"
    # 窗口从第 2 小时开始，裁剪后两人的开始时间都变成窗口起点，仍应是线索
    clipped = store_partners(con, A, T0 + 2 * H, T0 + 7 * H)
    assert len(clipped) == 1 and clipped[0]["tier"] == "clue" and clipped[0]["seconds"] == 0


def test_store_partners_short_lobby_only_confirms_its_own_part():
    con = _with_friend_b()
    _span_row(con, A, T0, T0 + 2 * H)
    _span_row(con, B, T0, T0 + 2 * H)
    _span_row(con, A, T0 + H, T0 + H + 1800, lobby="L")
    _span_row(con, B, T0 + H, T0 + H + 1800, lobby="L")
    # 上面额外插入的房间记录与游戏记录重叠；按时间看分段
    got = store_partners(con, A, T0 - H, T0 + 3 * H)
    assert len(got) == 1 and got[0]["tier"] == "very_likely"
    tiers = sorted((round((s["start"] - T0) / 60), round((s["end"] - T0) / 60), s["tier"]) for s in got[0]["spans"])
    assert (60, 90, "very_likely") in tiers
    assert all(t == "very_likely" for _, _, t in tiers if t != "likely")


def _match(con, owner, mid, finished, mates, rounds=22):
    con.execute(
        """INSERT INTO leetify_matches (steamid, match_id, finished_at, rounds_won, rounds_lost, teammates, seen_at)
           VALUES (?, ?, ?, ?, 10, ?, ?)""",
        (owner, mid, finished, rounds - 10, json.dumps([{"id": m, "name": m} for m in mates]), finished),
    )


def test_store_partners_leetify_same_team_is_very_likely_and_estimated():
    con = _with_friend_b()
    # 两人都在玩 CS2，但 B 晚 40 分钟开始、晚 40 分钟结束 -> 只靠时段重叠是线索
    _span_row(con, A, T0, T0 + 2 * H)
    _span_row(con, B, T0 + 40 * 60, T0 + 2 * H + 40 * 60)
    assert store_partners(con, A, T0 - H, T0 + 4 * H)[0]["tier"] == "clue"
    _match(con, A, "m1", T0 + 90 * 60, [B])
    got = store_partners(con, A, T0 - H, T0 + 4 * H)
    assert len(got) == 1 and got[0]["tier"] == "very_likely"
    team = [s for s in got[0]["spans"] if s["basis"] == "leetify"]
    assert len(team) == 1 and team[0]["estimated"] and team[0]["tier"] == "very_likely"
    assert team[0]["end"] == T0 + 90 * 60
    # 时长按并集计算，不重复计算与线索重叠的部分；线索本身不计时长
    assert abs(got[0]["seconds"] - (team[0]["end"] - team[0]["start"])) < 1


def test_store_partners_leetify_requires_friendship_and_same_team():
    con = db.connect(":memory:")
    _profile(con, A, "target")
    _profile(con, B)
    _match(con, A, "m1", T0 + 90 * 60, [B])
    assert store_partners(con, A, T0 - H, T0 + 4 * H) == []  # 不是 Steam 好友
    con.execute("INSERT INTO friend_edges (steamid, friend, first_seen) VALUES (?, ?, ?)", (A, B, T0))
    assert store_partners(con, A, T0 - H, T0 + 4 * H)[0]["tier"] == "very_likely"
    con.execute("UPDATE leetify_matches SET teammates = ?", (json.dumps([{"id": "76561198000000009"}]),))
    assert store_partners(con, A, T0 - H, T0 + 4 * H) == []  # 对手或无关玩家不算


def test_store_partners_leetify_from_friend_side_counts_once():
    con = _with_friend_b()
    _match(con, A, "m1", T0 + 90 * 60, [B])
    _match(con, B, "m1", T0 + 90 * 60, [A])
    got = store_partners(con, A, T0 - H, T0 + 4 * H)
    assert len(got[0]["spans"]) == 1
