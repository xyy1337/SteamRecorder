"""Discord 机器人：先用网页密码登录，再查看已有记录并接收通知。不额外请求 Steam。"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .analysis.stats import play_stats
from .analysis.store import partners
from .config import write_secret
from .maintenance import get_setting, set_setting
from .web.auth import Auth

log = logging.getLogger(__name__)

CLIENT_ID = "1586717400374583432"
INVITE = (
    "https://discord.com/oauth2/authorize?client_id=1586717400374583432"
    "&permissions=0&scope=bot%20applications.commands"
)
BURST_SECONDS = 45
DEFAULTS = {
    "enabled": True,
    "online": True,
    "games": True,
    "cs2": True,
    "hidden": True,
    "friends": True,
    "bans": True,
    "daily": True,
    "daily_hour": 9,
    "quiet_start": "",
    "quiet_end": "",
    "timezone": "Asia/Singapore",
}

NOTIFY_KINDS = {"online", "game", "cs2", "hidden", "friend_added", "friend_removed", "bans"}


def token_path(data_dir) -> Any:
    return data_dir / "discord_bot_token"


def read_token(data_dir) -> str:
    env = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if env:
        return env
    path = token_path(data_dir)
    if path.is_file():
        return path.read_text().strip()
    return ""


def save_token(data_dir, token: str) -> None:
    path = token_path(data_dir)
    token = token.strip()
    if not token:
        path.unlink(missing_ok=True)
        return
    write_secret(path, token)


def load_settings(con) -> dict[str, Any]:
    raw = get_setting(con, "discord", "")
    data = dict(DEFAULTS)
    if raw:
        try:
            stored = json.loads(raw)
        except ValueError:
            stored = {}
        if isinstance(stored, dict):
            data.update({k: stored[k] for k in DEFAULTS if k in stored})
    return data


def save_settings(con, data: dict[str, Any]) -> dict[str, Any]:
    current = load_settings(con)
    for key in DEFAULTS:
        if key in data:
            current[key] = data[key]
    current["daily_hour"] = min(23, max(0, int(current["daily_hour"])))
    for key in ("quiet_start", "quiet_end"):
        value = str(current[key] or "")
        if value and not _valid_hhmm(value):
            raise ValueError("安静时段格式应为 HH:MM")
        current[key] = value
    try:
        ZoneInfo(str(current["timezone"]))
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("无法识别这个时区") from None
    for key in ("enabled", "online", "games", "cs2", "hidden", "friends", "bans", "daily"):
        current[key] = bool(current[key])
    set_setting(con, "discord", json.dumps(current, ensure_ascii=False))
    return current


def _valid_hhmm(value: str) -> bool:
    try:
        hour, minute = value.split(":")
        return len(hour) == 2 and len(minute) == 2 and 0 <= int(hour) <= 23 and 0 <= int(minute) <= 59
    except ValueError:
        return False


def zone_of(settings: dict[str, Any]) -> ZoneInfo:
    try:
        return ZoneInfo(str(settings.get("timezone") or "Asia/Singapore"))
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("Asia/Singapore")


def in_quiet(settings: dict[str, Any], now: float) -> bool:
    start, end = settings.get("quiet_start") or "", settings.get("quiet_end") or ""
    if not start or not end or start == end:
        return False
    local = datetime.fromtimestamp(now, zone_of(settings))
    cur = local.hour * 60 + local.minute
    sh, sm = map(int, start.split(":"))
    eh, em = map(int, end.split(":"))
    a, b = sh * 60 + sm, eh * 60 + em
    if a < b:
        return a <= cur < b
    return cur >= a or cur < b


class DiscordAuth:
    def __init__(self, con, auth: Auth) -> None:
        self.con, self.auth = con, auth

    def authenticated(self, user_id: str) -> bool:
        row = self.con.execute("SELECT password_marker FROM discord_auth WHERE user_id = ?", (str(user_id),)).fetchone()
        return bool(row) and row["password_marker"] == self.auth.password_marker()

    def login(self, user_id: str, password: str) -> str:
        """返回 ok / bad / limited。不保存明文密码。"""
        try:
            ok = self.auth.check_password(password, f"discord:{user_id}")
        except PermissionError:
            return "limited"
        if not ok:
            return "bad"
        self.con.execute(
            "INSERT OR REPLACE INTO discord_auth (user_id, password_marker, authenticated_at) VALUES (?, ?, ?)",
            (str(user_id), self.auth.password_marker(), time.time()),
        )
        return "ok"

    def logout(self, user_id: str) -> None:
        self.con.execute("DELETE FROM discord_auth WHERE user_id = ?", (str(user_id),))

    def recipients(self) -> list[str]:
        marker = self.auth.password_marker()
        return [r["user_id"] for r in self.con.execute("SELECT user_id, password_marker FROM discord_auth") if r["password_marker"] == marker]


def _name(con, steamid: str) -> str:
    row = con.execute("SELECT name FROM profiles WHERE steamid = ?", (steamid,)).fetchone()
    return (row["name"] if row and row["name"] else steamid)


def _watched(con, steamid: str) -> bool:
    row = con.execute("SELECT role, active FROM profiles WHERE steamid = ?", (steamid,)).fetchone()
    if row is None:
        return False
    if row["role"] == "target":
        return True
    return con.execute("SELECT 1 FROM discord_friends WHERE steamid = ?", (steamid,)).fetchone() is not None


def _clock(ts: float, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%m-%d %H:%M")


def format_event(con, row, settings: dict[str, Any]) -> str | None:
    kind = row["kind"]
    if kind not in NOTIFY_KINDS or not _watched(con, row["steamid"]):
        return None
    toggle = {
        "online": "online",
        "game": "games",
        "cs2": "cs2",
        "hidden": "hidden",
        "friend_added": "friends",
        "friend_removed": "friends",
        "bans": "bans",
    }[kind]
    if not settings.get(toggle, True):
        return None
    data = json.loads(row["data"] or "{}")
    if data.get("past"):
        return None
    who = _name(con, row["steamid"])
    tz = zone_of(settings)
    when = _clock(row["at"], tz)
    if kind == "online":
        return f"{when} {who} 上线了"
    if kind == "game":
        new = data.get("new") or data.get("new_id")
        old = data.get("old") or data.get("old_id")
        if new and old:
            return f"{when} {who} 从 {old} 换到了 {new}"
        if new:
            return f"{when} {who} 开始玩 {new}"
        return f"{when} {who} 停止了游戏"
    if kind == "cs2":
        match = con.execute(
            "SELECT map_name, score_for, score_against, kills, deaths FROM leetify_matches WHERE steamid = ? AND match_id = ?",
            (row["steamid"], data.get("match_id")),
        ).fetchone()
        map_name = (match["map_name"] if match else None) or data.get("map") or "未知地图"
        score = ""
        kd = ""
        if match and match["score_for"] is not None:
            score = f" {match['score_for']}:{match['score_against']}"
        elif data.get("score_for") is not None:
            score = f" {data.get('score_for')}:{data.get('score_against')}"
        if match and match["kills"] is not None:
            kd = f"，K/D {match['kills']}/{match['deaths']}"
        link = ""
        if data.get("match_id"):
            link = f" https://leetify.com/app/match-details/{data['match_id']}"
        return f"{when} {who} 完成一场 CS2：{map_name}{score}{kd}{link}"
    if kind == "hidden":
        game = data.get("game") or data.get("appid") or "游戏"
        return f"{when} {who} 可能在离线时玩了 {game}（推断）"
    if kind == "friend_added":
        friend = _name(con, str(data.get("friend") or ""))
        return f"{when} {who} 新增好友 {friend}"
    if kind == "friend_removed":
        friend = _name(con, str(data.get("friend") or ""))
        return f"{when} {who} 不再是 {friend} 的好友"
    if kind == "bans":
        return f"{when} {who} 的封禁状态有变化"
    return None


def collect_new(con, settings: dict[str, Any]) -> list[str]:
    """读取尚未处理的事件。第一次运行只记下当前位置，不补发旧历史。"""
    cursor = get_setting(con, "discord_cursor", "")
    max_id = con.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
    if cursor == "":
        set_setting(con, "discord_cursor", str(max_id))
        return []
    rows = con.execute("SELECT * FROM events WHERE id > ? ORDER BY id", (int(cursor),)).fetchall()
    lines = []
    last = int(cursor)
    for row in rows:
        last = row["id"]
        line = format_event(con, row, settings)
        if line:
            lines.append(line)
    if rows:
        set_setting(con, "discord_cursor", str(last))
    return lines


def pending_lines(con) -> list[str]:
    raw = get_setting(con, "discord_pending", "[]")
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return [str(x) for x in data] if isinstance(data, list) else []


def set_pending(con, lines: list[str]) -> None:
    set_setting(con, "discord_pending", json.dumps(lines, ensure_ascii=False))


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours and minutes:
        return f"{hours} 小时 {minutes} 分钟"
    if hours:
        return f"{hours} 小时"
    return f"{minutes} 分钟"



def split_message(text: str, limit: int = 1900) -> list[str]:
    """按行拆成多条，单行过长时再切开，不丢内容。"""
    chunks: list[str] = []
    current = ""
    for line in (text or "").split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if not current:
            current = line
        elif len(current) + 1 + len(line) <= limit:
            current += "\n" + line
        else:
            chunks.append(current)
            current = line
    if current or not chunks:
        chunks.append(current)
    return chunks

def status_text(con) -> str:
    rows = con.execute(
        "SELECT steamid, name, role FROM profiles WHERE role = 'target' ORDER BY name"
    ).fetchall()
    if not rows:
        return "还没有监控目标。"
    lines = []
    for p in rows:
        span = con.execute(
            "SELECT state, game_name FROM presence_spans WHERE steamid = ? AND is_open = 1", (p["steamid"],)
        ).fetchone()
        if span is None:
            state = "状态未知"
        elif span["game_name"]:
            state = f"正在玩 {span['game_name']}"
        elif span["state"]:
            state = "在线"
        else:
            state = "离线"
        lines.append(f"{p['name'] or p['steamid']}：{state}")
    return "\n".join(lines)


def today_text(con, settings: dict[str, Any], now: float | None = None) -> str:
    now = time.time() if now is None else now
    tz = zone_of(settings)
    targets = con.execute("SELECT steamid, name FROM profiles WHERE role = 'target' ORDER BY name").fetchall()
    if not targets:
        return "还没有监控目标。"
    blocks = []
    for p in targets:
        stats = play_stats(con, p["steamid"], now, 1, tz)
        games = stats["games"]
        total = sum(g["seconds"] for g in games)
        title = p["name"] or p["steamid"]
        if not games:
            blocks.append(f"{title}：今天还没有记录到游玩。")
            continue
        parts = [f"{g['name']} {_duration(g['seconds'])}" + ("（含推断离线）" if g.get("hidden") else "") for g in games[:8]]
        blocks.append(f"{title}：今天 {_duration(total)}\n" + "\n".join(parts))
    return "\n\n".join(blocks)


def together_text(con, now: float | None = None) -> str:
    now = time.time() if now is None else now
    targets = con.execute("SELECT steamid, name FROM profiles WHERE role = 'target' ORDER BY name").fetchall()
    if not targets:
        return "还没有监控目标。"
    blocks = []
    for p in targets:
        people = [x for x in partners(con, p["steamid"], now - 30 * 86400, now) if x.get("tier") != "clue"]
        title = p["name"] or p["steamid"]
        if not people:
            blocks.append(f"{title}：最近 30 天没有可能一起玩的人。")
            continue
        lines = [f"{x['name'] or x['steamid']} {_duration(x['seconds'])}" for x in people[:10]]
        blocks.append(f"{title} 最近 30 天可能一起玩：\n" + "\n".join(lines))
    return "\n\n".join(blocks)


def cs2_text(con, settings: dict[str, Any]) -> str:
    tz = zone_of(settings)
    rows = con.execute(
        """SELECT m.steamid, m.match_id, m.finished_at, m.map_name, m.score_for, m.score_against, m.kills, m.deaths, p.name
           FROM leetify_matches m JOIN profiles p ON p.steamid = m.steamid
           WHERE p.role = 'target' ORDER BY m.finished_at DESC LIMIT 8"""
    ).fetchall()
    if not rows:
        return "还没有 CS2 比赛记录。"
    lines = []
    for m in rows:
        score = f" {m['score_for']}:{m['score_against']}" if m["score_for"] is not None else ""
        kd = f"，K/D {m['kills']}/{m['deaths']}" if m["kills"] is not None else ""
        lines.append(
            f"{_clock(m['finished_at'], tz)} {m['name'] or m['steamid']} {m['map_name'] or '未知地图'}{score}{kd}"
            f" https://leetify.com/app/match-details/{m['match_id']}"
        )
    return "\n".join(lines)


def previous_day_end(settings: dict[str, Any], now: float) -> float:
    local = datetime.fromtimestamp(now, zone_of(settings))
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.timestamp() - 1


def daily_text(con, settings: dict[str, Any], now: float | None = None) -> str:
    """前一个完整自然日的游玩和可能一起玩的人。"""
    now = time.time() if now is None else now
    end = previous_day_end(settings, now)
    tz = zone_of(settings)
    day = datetime.fromtimestamp(end, tz).strftime("%Y-%m-%d")
    targets = con.execute("SELECT steamid, name FROM profiles WHERE role = 'target' ORDER BY name").fetchall()
    if not targets:
        return f"每日报告 {day}\n还没有监控目标。"
    blocks = [f"每日报告 {day}"]
    for p in targets:
        stats = play_stats(con, p["steamid"], end, 1, tz)
        games = stats["games"]
        total = sum(g["seconds"] for g in games)
        title = p["name"] or p["steamid"]
        if not games:
            blocks.append(f"{title}：这一天没有记录到游玩。")
        else:
            parts = [f"{g['name']} {_duration(g['seconds'])}" + ("（含推断离线）" if g.get("hidden") else "") for g in games[:8]]
            blocks.append(f"{title}：{_duration(total)}\n" + "\n".join(parts))
        people = [x for x in partners(con, p["steamid"], end - 86400 + 1, end) if x.get("tier") != "clue"]
        if people:
            lines = [f"{x['name'] or x['steamid']} {_duration(x['seconds'])}" for x in people[:10]]
            blocks.append(f"{title} 可能一起玩：\n" + "\n".join(lines))
    return "\n\n".join(blocks)


def daily_due(con, settings: dict[str, Any], now: float) -> bool:
    if not settings.get("daily"):
        return False
    local = datetime.fromtimestamp(now, zone_of(settings))
    if local.hour < int(settings.get("daily_hour", 9)):
        return False
    return get_setting(con, "discord_daily", "") != local.strftime("%Y-%m-%d")


def mark_daily(con, settings: dict[str, Any], now: float) -> None:
    local = datetime.fromtimestamp(now, zone_of(settings))
    set_setting(con, "discord_daily", local.strftime("%Y-%m-%d"))


class DiscordService:
    def __init__(self, collector, auth: Auth) -> None:
        self.collector = collector
        self.con = collector.con
        self.auth = auth
        self.discord_auth = DiscordAuth(self.con, auth)
        self.client = None
        self.task: asyncio.Task | None = None
        self.last_event_at = 0.0
        self.ready = False
        self.autostart = False

    def token(self) -> str:
        return read_token(self.collector.cfg.data_dir)

    async def start(self) -> None:
        if not self.token():
            log.info("未配置 Discord Bot Token，机器人未启动")
            return
        if self.task is not None and not self.task.done():
            return
        self.task = asyncio.create_task(self._run(), name="discord-bot")

    async def restart(self) -> None:
        """只重启 Discord 机器人，不动采集。"""
        await self.stop()
        self.client = None
        self.task = None
        self.ready = False
        await self.start()

    async def stop(self) -> None:
        if self.client is not None:
            await self.client.close()
        if self.task is not None:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
            except Exception:
                log.exception("Discord 机器人关闭时出错")

    async def _run(self) -> None:
        try:
            import discord
            from discord import app_commands
        except Exception:
            log.exception("无法加载 discord.py，机器人未启动")
            return
        try:
            await self._serve(discord, app_commands)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Discord 机器人停止，Steam 采集不受影响")

    async def _serve(self, discord, app_commands) -> None:
        service = self
        intents = discord.Intents.none()
        intents.guilds = True

        class LoginModal(discord.ui.Modal, title="登录 SteamRecorder"):
            password = discord.ui.TextInput(label="网页密码", style=discord.TextStyle.short, required=True, max_length=200)

            async def on_submit(self, interaction: discord.Interaction) -> None:
                result = service.discord_auth.login(str(interaction.user.id), str(self.password.value))
                if result == "limited":
                    text = "尝试次数过多，请 15 分钟后再试。"
                elif result == "bad":
                    text = "密码不对。"
                else:
                    text = "已登录。"
                    if service.auth.initial():
                        text += " 还在用初始密码，建议在网页设置里改掉。"
                await interaction.response.send_message(text, ephemeral=True)

        class Bot(discord.Client):
            def __init__(self) -> None:
                super().__init__(intents=intents)
                self.tree = app_commands.CommandTree(self)

            async def setup_hook(self) -> None:
                await self.tree.sync()

            async def on_ready(self) -> None:
                service.ready = True
                log.info("Discord 机器人已连接")

        bot = Bot()
        self.client = bot

        async def guard(interaction) -> bool:
            if service.discord_auth.authenticated(str(interaction.user.id)):
                return True
            await interaction.response.send_message("请先使用 /login 输入网页密码。", ephemeral=True)
            return False

        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        @bot.tree.command(name="login", description="用网页密码登录")
        async def login(interaction: discord.Interaction) -> None:
            await interaction.response.send_modal(LoginModal())

        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        @bot.tree.command(name="logout", description="退出 Discord 登录")
        async def logout(interaction: discord.Interaction) -> None:
            service.discord_auth.logout(str(interaction.user.id))
            await interaction.response.send_message("已退出登录。", ephemeral=True)

        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        @bot.tree.command(name="status", description="查看监控目标当前状态")
        async def status(interaction: discord.Interaction) -> None:
            if not await guard(interaction):
                return
            await service.reply(interaction, status_text(service.con))

        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        @bot.tree.command(name="today", description="查看今天的游玩记录")
        async def today(interaction: discord.Interaction) -> None:
            if not await guard(interaction):
                return
            await service.reply(interaction, today_text(service.con, load_settings(service.con)))

        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        @bot.tree.command(name="together", description="查看最近 30 天可能一起玩的人")
        async def together(interaction: discord.Interaction) -> None:
            if not await guard(interaction):
                return
            await service.reply(interaction, together_text(service.con))

        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        @bot.tree.command(name="cs2", description="查看最近的 CS2 比赛")
        async def cs2(interaction: discord.Interaction) -> None:
            if not await guard(interaction):
                return
            await service.reply(interaction, cs2_text(service.con, load_settings(service.con)))

        async def friend_choices(interaction: discord.Interaction, current: str):
            if not service.discord_auth.authenticated(str(interaction.user.id)):
                return []
            q = (current or "").strip()
            if q:
                rows = service.con.execute(
                    """SELECT steamid, name FROM profiles WHERE role = 'friend' AND active = 1
                       AND (LOWER(COALESCE(name, '')) LIKE ? OR steamid LIKE ?)
                       ORDER BY name LIMIT 25""",
                    (f"%{q.lower()}%", f"%{q}%"),
                ).fetchall()
            else:
                rows = service.con.execute(
                    "SELECT steamid, name FROM profiles WHERE role = 'friend' AND active = 1 ORDER BY name LIMIT 25"
                ).fetchall()
            q = (current or "").lower()
            out = []
            for r in rows:
                label = r["name"] or r["steamid"]
                if q and q not in label.lower() and q not in r["steamid"]:
                    continue
                out.append(app_commands.Choice(name=label[:100], value=r["steamid"]))
            return out[:25]

        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        @bot.tree.command(name="subscribe", description="接收某个好友的上线和游戏通知")
        @app_commands.describe(friend="好友")
        @app_commands.autocomplete(friend=friend_choices)
        async def subscribe(interaction: discord.Interaction, friend: str) -> None:
            if not await guard(interaction):
                return
            row = service.con.execute("SELECT role, name FROM profiles WHERE steamid = ?", (friend,)).fetchone()
            if row is None or row["role"] != "friend":
                await interaction.response.send_message("请选择一个已记录的好友。", ephemeral=True)
                return
            service.con.execute("INSERT OR IGNORE INTO discord_friends (steamid) VALUES (?)", (friend,))
            await interaction.response.send_message(f"已订阅 {row['name'] or friend}。", ephemeral=True)

        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        @bot.tree.command(name="unsubscribe", description="停止某个好友的通知")
        @app_commands.describe(friend="好友")
        @app_commands.autocomplete(friend=friend_choices)
        async def unsubscribe(interaction: discord.Interaction, friend: str) -> None:
            if not await guard(interaction):
                return
            service.con.execute("DELETE FROM discord_friends WHERE steamid = ?", (friend,))
            await interaction.response.send_message("已取消订阅。", ephemeral=True)

        notify = asyncio.create_task(self._notify_loop(), name="discord-notify")
        try:
            await bot.start(self.token())
        finally:
            notify.cancel()
            service.ready = False


    async def reply(self, interaction, text: str) -> None:
        chunks = split_message(text)
        await interaction.response.send_message(chunks[0], ephemeral=True)
        for chunk in chunks[1:]:
            await interaction.followup.send(chunk, ephemeral=True)

    async def send_dm(self, text: str) -> int:
        if self.client is None or not self.ready:
            raise RuntimeError("Discord 机器人还没连接")
        chunks = split_message(text)
        sent = 0
        for user_id in self.discord_auth.recipients():
            user = await self.client.fetch_user(int(user_id))
            for chunk in chunks:
                await user.send(chunk)
            sent += 1
        return sent

    async def deliver_pending(self, text: str) -> bool:
        """发给尚未收到这一批的已登录用户。全部成功才算完成。"""
        recipients = self.discord_auth.recipients()
        if not recipients:
            return True
        delivered = set(json.loads(get_setting(self.con, "discord_delivered", "[]") or "[]"))
        chunks = split_message(text)
        ok = True
        for user_id in recipients:
            if user_id in delivered:
                continue
            try:
                user = await self.client.fetch_user(int(user_id))
                for chunk in chunks:
                    await user.send(chunk)
            except Exception:
                log.exception("Discord 私信发送失败")
                ok = False
                continue
            delivered.add(user_id)
            set_setting(self.con, "discord_delivered", json.dumps(sorted(delivered)))
        if ok and all(uid in delivered for uid in recipients):
            set_setting(self.con, "discord_delivered", "[]")
            return True
        return False

    async def _notify_loop(self) -> None:
        while True:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Discord 通知失败，Steam 采集不受影响")
            await asyncio.sleep(15)

    async def _tick(self) -> None:
        settings = load_settings(self.con)
        if not settings.get("enabled", True):
            collect_new(self.con, settings)
            return
        now = time.time()
        lines = collect_new(self.con, settings)
        pending = pending_lines(self.con)
        recipients = self.discord_auth.recipients()
        if not recipients:
            # 没人登录时不堆积，避免之后登录收到一大段旧通知。
            if lines or pending:
                set_pending(self.con, [])
                set_setting(self.con, "discord_delivered", "[]")
                set_setting(self.con, "discord_next", "[]")
            if daily_due(self.con, settings, now):
                mark_daily(self.con, settings, now)
            return
        delivered = json.loads(get_setting(self.con, "discord_delivered", "[]") or "[]")
        if lines:
            if delivered:
                later = json.loads(get_setting(self.con, "discord_next", "[]") or "[]")
                later.extend(lines)
                set_setting(self.con, "discord_next", json.dumps(later, ensure_ascii=False))
            else:
                pending.extend(lines)
                self.last_event_at = now
                set_pending(self.con, pending)
        if daily_due(self.con, settings, now) and not in_quiet(settings, now):
            pending.append(daily_text(self.con, settings, now))
            mark_daily(self.con, settings, now)
            set_pending(self.con, pending)
            self.last_event_at = 0
        if not pending:
            return
        if in_quiet(settings, now):
            return
        if self.last_event_at and now - self.last_event_at < BURST_SECONDS:
            return
        if not self.ready:
            return
        text = "\n".join(pending)
        if await self.deliver_pending(text):
            later = json.loads(get_setting(self.con, "discord_next", "[]") or "[]")
            set_pending(self.con, later if isinstance(later, list) else [])
            set_setting(self.con, "discord_next", "[]")
