# SteamRecorder

[简体中文](README.md)

Self-hosted recorder for Steam public activity and CS2 match data. Run it on your own server to track when a target player and their friends play, for how long, and who they probably played with, enriched with Leetify CS2 match data. Single-user web login, with Chinese and English interfaces, dark/light themes, and mobile support.

![Stats](docs/images/stats-en.png)

## Features

- **Activity and timeline**: online status, games played, CS2 matches, library and wishlist changes, profile look, achievements, badges, friends and groups, comments, screenshots, artwork, guides, reviews, profile and ban changes. Filter by category; every CS2 match links to its Leetify match details.
- **CS2 match history (Leetify)**
  - Summary cards: matches, win rate, headshot %, reaction time, preaim, Aim Rating, and utility rating.
  - Platform ranks: Premier badges colored by official CS2 rank thresholds, plus Perfect World Arena, FACEIT, Competitive, and Wingman rank icons.
  - Per-match rows: map, platform source, score, result, rank icon/rating change, K/D/A, ADR, headshot %, Leetify Rating, and an external link to `leetify.com`.
  - Light/dark adaptive "Data provided by leetify" badge next to the match history heading, linking to the tracked player's Leetify profile.
- **CS teammates (dedicated tab)**: aggregates the last 100 Leetify matches and lists only teammates played with **2 or more times**, showing matches together, win rate, estimated time, and last played. Third-party platform matches (e.g. Perfect World Arena, FACEIT) are labeled and show the platform name alongside the Steam ID. Avatars always come from Steam. Every teammate's name links to a profile page, even if they are not in the monitoring list.
- **Friend and non-target profiles (on-demand)**: opening a friend's or CS teammate's profile loads their public CS2 matches and teammates, achievements, games and badge level, screenshots/artwork/guides/wishlist, and community comments, reviews, aliases, and group names on demand, backfilling matching historical feed items for category filters. Cached profiles are excluded from the online list, background jobs, and target friend graphs, and are cleaned up after 14 days without being viewed. Click "Make target" for continuous tracking. Community web pages follow the shared 5-second rate limit and pause automatically when Steam throttles them.
- **Hidden play detection**: when someone appears offline but their playtime increases, SteamRecorder estimates when and how long they played and clearly marks it as an estimate. A CS2 match recorded by Leetify that falls within time shown as offline is also evidence of hidden play and places it at the match time; where it overlaps already inferred hidden play it only adds evidence and is not counted twice. When a friend's playtime grows while they appear offline, achievements for the games that grew are fetched as supporting evidence (at most 2 games per library check, skipped near the daily API limit or while rate limited).
- **Played with**: estimates for the last 30 days among friends, in three tiers:
  - **Very likely**: seen in the same lobby or on the same game server, or recorded by Leetify on the same team in the same CS2 match (only the match end time is stored, so the start is estimated from the round count). Only the time in the same lobby/server or the same-team match counts as "Very likely"; the surrounding same-game overlap keeps its usual tier;
  - **Likely**: playing the same game with at least 12 minutes of overlap and start/stop times within 15 minutes;
  - **Weak**: at least 12 minutes of overlap in the same game, but start/stop times more than 15 minutes apart (expand to see the overlap of each span; not counted toward time together). Estimated hidden-play spans are excluded; durations sum only actual overlap intervals (no break gaps) and the per-person total counts only "Very likely" and "Likely" spans.
- **Friend graph**: see which friends know each other, and add notes and tags. The mutual friend count in the friend list matches each person's edge count in the graph; even when a friend's own list is private, mutual friends visible from other public friend lists are still counted.
- **Stats**: daily playtime charts over 7, 30, or 90 days, most played games (including estimated hidden play), all-time Steam playtime, and comparison with friends.
- **Other sites**: one-click links to CSRep, CSStats, Leetify, FACEIT Finder, and more.
- **Multiple targets and data management**: track several targets and switch from the top-left switcher; targets keep recording in the background. Automatic daily backups (7 kept), SQLite export without passwords or keys, and configurable retention for detailed history.

| CS2 matches | CS teammates |
|---|---|
| ![CS2 matches](docs/images/cs2-en.png) | ![CS teammates](docs/images/cs-teammates-en.png) |

Screenshots use made-up data.

## Install

You need a Linux machine with [Docker](https://docs.docker.com/engine/install/) (including Compose):

```bash
git clone <your-repo-url> steamrecorder && cd steamrecorder && ./install.sh
```

The first build takes a few minutes. The script prints the address (default `http://127.0.0.1:8890`) and a random initial password. The web server binds only to `127.0.0.1` by default and is not exposed to the public internet.

For a remote server, run `ssh -L 8890:127.0.0.1:8890 user@server` on your computer, keep it open, and open http://127.0.0.1:8890 — or set up HTTPS with Caddy or Nginx (see [docs/部署教程.md](docs/部署教程.md), in Chinese).

### First login

The page walks you through four steps:

1. **Change the password** to one of at least 10 characters.
2. **Steam API key** from <https://steamcommunity.com/dev/apikey> (`localhost` works as the domain; requires a Steam account with at least $5 spent). Verified with Steam before saving.
3. **Leetify API key** from <https://leetify.com/app/developer> for CS2 match data. Rank icons and extra CS teammate data come from Leetify's public web endpoints. Verified before saving.
4. **Add someone to track** by profile URL, custom URL name, or SteamID64. Their friends are added automatically.

The target must make "Game details" and "Friends list" public in their Steam privacy settings, or those items show as private. Recording starts after installation and cannot recover past online history.

### Maintenance

Run these commands from the project directory:

| Task | Command |
|---|---|
| Update (keeps data) | `git pull && ./install.sh` |
| Reset a forgotten password | `docker compose exec steamrecorder steamrecorder reset-password` |
| Logs | `docker compose logs --tail 50` |
| Stop / Start | `docker compose stop` / `docker compose start` |
| Remove containers (keeps data volume) | `docker compose down` |

## Environment variables (optional)

Entering keys in the web UI is recommended. Copy `.env.example` to `.env` to configure:

- `STEAMRECORDER_PORT`: host port, default `8890`.
- `STEAM_API_KEY` / `LEETIFY_API_KEY`: if set here, they take precedence over the web UI and cannot be changed there.
- `VITE_BASE`: URL base path, default `/`. Set to `/steamrecorder/` (or another subpath) and re-run `./install.sh` if hosting under a subpath, and strip that prefix in your reverse proxy.

Never commit a `.env` containing real API keys (it is gitignored by default).

## Before you use it

- Only public data is read. Nothing logs into another account or bypasses privacy settings.
- Follow the [Steam Web API terms](https://steamcommunity.com/dev/apiterms) and local law. Tracking others carries compliance risk and Steam may revoke your key. Do not use this to harass or stalk anyone.
- Not affiliated with Valve or Leetify. Code is under the [MIT license](LICENSE); see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Development

Stack: FastAPI + SQLite + httpx (Python 3.12+), Vue 3 + Vite + Tailwind CSS. Requires [uv](https://docs.astral.sh/uv/) and Node.js. Running the backend directly outside Docker uses POSIX file locking (`fcntl`), so develop on Linux, macOS, or WSL (or use Docker on Windows).

```bash
uv sync && (cd frontend && npm ci && npm run build)
uv run python scripts/demo.py        # Demo UI with fictional data: http://127.0.0.1:8891, password demo-password
uv run steamrecorder serve           # Collector + web UI: http://127.0.0.1:8890, data in data/
./scripts/check.sh                  # Ruff, i18n check, and pytest
```

## Discord bot

The bot runs inside the existing SteamRecorder container and only reads data already stored. It does not make extra Steam requests. It stays off when no bot token is configured. In servers, direct messages, and private channels it uses slash commands, not text prefix commands.

### Create an application and invite the bot

1. Open the [Discord Developer Portal](https://discord.com/developers/applications) and create an application.
2. On the **Bot** page, reset and copy the bot token. Do not enable privileged intents (Presence Intent, Server Members Intent, Message Content Intent). The bot only uses the ordinary guilds intent.
3. Under **OAuth2 → URL Generator**, select `bot` and `applications.commands`, leave bot permissions at 0, and use the generated link to add the bot to a server or install it on your account.
4. The invite link in the web settings uses the application ID built into the code:
   https://discord.com/oauth2/authorize?client_id=1586717400374583432&permissions=0&scope=bot%20applications.commands
   If you created your own application, use the invite link generated for that application in step 3 instead.

### Configure the token

- Sign in to the website, paste the bot token in the Discord section of the settings, and save. The bot reloads after saving. You do not need to restart the container.
- You can also set `DISCORD_BOT_TOKEN` in `.env`. `compose.yaml` already passes it into the container. The environment variable takes precedence over a token saved in the website, and while it is set the website cannot change the token. After changing `.env`, recreate the container, for example with `docker compose up -d`.
- Do not commit the token or paste it into chat.

### Log in and out

Use `/login` in Discord and enter the same password as the website in the private modal. Do not send the password in chat or as a command argument. A wrong password is rejected. After too many attempts in a short time, wait 15 minutes before trying again.

`/logout` signs out the current Discord account. Changing the website password immediately ends earlier Discord logins, and you need to use `/login` again. Until you log in, the other commands only reply that you must use `/login` and enter the website password.

### Commands

| Command | What it does |
|---|---|
| `/login` | Opens a private modal and logs in with the website password |
| `/logout` | Signs out of Discord login |
| `/status` | Shows whether each monitored target is online, offline, or in a game |
| `/today` | Shows today's play time and games for each monitored target |
| `/together` | Shows people who may have played together in the last 30 days, excluding clue-only records |
| `/cs2` | Shows recent CS2 matches for the monitored targets |
| `/subscribe` | Starts notifications for one recorded friend, with name autocomplete |
| `/unsubscribe` | Stops notifications for one friend |

Replies in servers are visible only to the person who used the command.

### Direct-message notifications and quiet hours

Notifications are direct messages to logged-in Discord users only. They are not posted in server channels. They can cover coming online, starting or switching games, new CS2 matches, inferred offline play, friend list changes, ban changes, and the daily report. Notification text is in Chinese.

By default only monitored targets are included. A friend subscribed with `/subscribe` is included for every logged-in Discord user, not only for the person who subscribed.

The Discord section of the web settings can turn notifications on or off, enable each kind, set the daily report hour (0–23), set quiet hours and the time zone, and send a test message. The test message goes only to logged-in users, and it cannot be sent if nobody is logged in.

The daily report is sent after the configured hour. It covers the previous full calendar day: play records and people who may have played together. The default time zone is `Asia/Singapore`, and the default hour is 9.

Quiet hours use a start and an end time, and they may cross midnight. If either time is empty, or the two times are the same, quiet hours are off. Notifications that arrive during quiet hours are held and sent by direct message after quiet hours end. A daily report that becomes due during quiet hours also waits until quiet hours end.

Several notifications close together are combined and sent about 45 seconds after the last one. The first run only records the current position and does not send older history. While nobody is logged in, notifications from that period are not kept for later. Events that happen while notifications are turned off are not sent later either.

### Limitations

- Commands used in servers are slash commands. After they are synced to Discord, they may take a little while to appear in the client.
- A direct message can be delivered only if the recipient allows direct messages. Failed sends are retried later.
- A bot failure does not stop Steam collection.
