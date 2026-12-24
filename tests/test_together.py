"""“和谁玩”：底层纯函数与线上实际调用的 analysis.store.partners（三档、时长口径、窗口裁剪）。"""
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
    assert len(spans) == 1 and spans[0].basis == "lobby" and spans[0].seconds == 2 * H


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
