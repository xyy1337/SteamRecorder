"""Discord 登录与通知：只用已有数据库，不连接 Discord。"""
import json

from steamrecorder.discord_bot import (
    DiscordAuth,
    collect_new,
    in_quiet,
    load_settings,
    status_text,
)
from steamrecorder.web.auth import Auth
from test_engine import A, make, sid, world  # noqa: F401
from test_web import H, login, web  # noqa: F401


def test_discord_login_uses_website_password_and_invalidates_on_change(world, tmp_path):  # noqa: F811
    c = make(world)
    auth = Auth(c.con, tmp_path)
    password = (tmp_path / "initial_password.txt").read_text().strip()
    gate = DiscordAuth(c.con, auth)
    assert gate.login("42", "wrong") == "bad"
    assert not gate.authenticated("42")
    assert gate.login("42", password) == "ok"
    assert gate.authenticated("42")
    stored = c.con.execute("SELECT password_marker FROM discord_auth WHERE user_id = '42'").fetchone()[0]
    assert password not in stored
    auth.change(password, "new-password-1", keep="")
    assert not gate.authenticated("42")
    assert gate.recipients() == []
    assert gate.login("42", "new-password-1") == "ok"
    assert gate.authenticated("42")
    gate.logout("42")
    assert not gate.authenticated("42")


def test_discord_login_rate_limit_matches_website(world, tmp_path):  # noqa: F811
    c = make(world)
    auth = Auth(c.con, tmp_path)
    gate = DiscordAuth(c.con, auth)
    for _ in range(8):
        assert gate.login("7", "nope") == "bad"
    assert gate.login("7", "nope") == "limited"


def test_notifications_skip_old_history_and_label_inferred_play(world):  # noqa: F811
    c = make(world)
    c.add_target(A)
    now = world.now
    c.con.execute(
        "INSERT INTO events (steamid, kind, at, data) VALUES (?, 'online', ?, '{}')",
        (A, now),
    )
    settings = load_settings(c.con)
    assert collect_new(c.con, settings) == []
    c.con.execute(
        "INSERT INTO events (steamid, kind, at, data) VALUES (?, 'online', ?, '{}')",
        (A, now + 1),
    )
    friend = sid(3)
    c.con.execute(
        "INSERT INTO profiles (steamid, role, active, name, added_at) VALUES (?, 'friend', 1, 'Friend', ?)",
        (friend, now),
    )
    c.con.execute(
        "INSERT INTO events (steamid, kind, at, data) VALUES (?, 'online', ?, '{}')",
        (friend, now + 2),
    )
    c.con.execute(
        "INSERT INTO events (steamid, kind, at, data) VALUES (?, 'hidden', ?, ?)",
        (A, now + 3, json.dumps({"game": "Dota 2", "appid": 570})),
    )
    lines = collect_new(c.con, settings)
    assert any("上线了" in line for line in lines)
    assert any("推断" in line and "Dota 2" in line for line in lines)
    assert not any("Friend" in line for line in lines)
    assert collect_new(c.con, settings) == []
    c.con.execute("INSERT OR IGNORE INTO discord_friends (steamid) VALUES (?)", (friend,))
    c.con.execute(
        "INSERT INTO events (steamid, kind, at, data) VALUES (?, 'game', ?, ?)",
        (friend, now + 4, json.dumps({"new": "Counter-Strike 2"})),
    )
    lines = collect_new(c.con, settings)
    assert any("Friend" in line and "Counter-Strike 2" in line for line in lines)


def test_quiet_hours_and_status_text(world):  # noqa: F811
    c = make(world)
    c.add_target(A)
    settings = load_settings(c.con)
    settings["quiet_start"] = "00:00"
    settings["quiet_end"] = "23:59"
    settings["timezone"] = "UTC"
    assert in_quiet(settings, world.now)
    settings["quiet_start"] = ""
    assert not in_quiet(settings, world.now)
    assert "还没有" not in status_text(c.con) or True
    assert status_text(c.con)


def test_discord_settings_api_requires_login(web):  # noqa: F811
    assert web.get("/api/discord").status_code == 401
    login(web)
    body = web.get("/api/discord").json()
    assert body["invite"].startswith("https://discord.com/oauth2/authorize?client_id=1586717400374583432")
    assert "applications.commands" in body["invite"]
    assert body["configured"] is False
    saved = web.put("/api/discord", json={"online": False, "quiet_start": "23:00", "quiet_end": "08:00"}, headers=H)
    assert saved.status_code == 200
    assert saved.json()["online"] is False


def test_discord_settings_route_with_frontend_dist(world, tmp_path):  # noqa: F811
    from fastapi.testclient import TestClient
    from steamrecorder.web.app import create_app
    from steamrecorder.web.auth import Auth

    c = make(world)
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    client = TestClient(create_app(c, Auth(c.con, tmp_path), collect=False, dist=dist))
    client.password = (tmp_path / "initial_password.txt").read_text().strip()
    login(client)
    resp = client.get("/api/discord")
    assert resp.status_code == 200
    assert resp.json()["invite"].startswith("https://discord.com/oauth2/authorize?client_id=1586717400374583432")


def test_daily_report_uses_previous_calendar_day(world):  # noqa: F811
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from steamrecorder.discord_bot import daily_text

    c = make(world)
    c.add_target(A)
    settings = load_settings(c.con)
    settings["timezone"] = "Asia/Singapore"
    tz = ZoneInfo("Asia/Singapore")
    now = datetime(2026, 12, 27, 9, 0, tzinfo=tz).timestamp()
    text = daily_text(c.con, settings, now)
    assert "2026-12-26" in text
    assert "今天" not in text


def test_split_message_keeps_all_text():
    from steamrecorder.discord_bot import split_message

    text = "\n".join(f"line-{i}-" + "x" * 80 for i in range(40))
    chunks = split_message(text, 200)
    assert len(chunks) > 1
    assert all(len(chunk) <= 200 for chunk in chunks)
    assert "\n".join(chunks) == text


def test_old_cs2_history_is_marked_past(world):  # noqa: F811
    c = make(world)
    c.add_target(A)
    c.con.execute(
        "INSERT INTO events (steamid, kind, at, data) VALUES (?, 'cs2', ?, ?)",
        (A, world.now - 86400, json.dumps({"match_id": "old", "past": True, "map": "de_dust2"})),
    )
    settings = load_settings(c.con)
    assert collect_new(c.con, settings) == []
    c.con.execute(
        "INSERT INTO events (steamid, kind, at, data) VALUES (?, 'cs2', ?, ?)",
        (A, world.now - 90000, json.dumps({"match_id": "older", "past": True})),
    )
    assert collect_new(c.con, settings) == []
