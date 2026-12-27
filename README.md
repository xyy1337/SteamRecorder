# SteamRecorder

[English](README.en.md)

自部署的 Steam 公开动态与 CS2 战绩记录工具。装在自己的服务器上，持续记录指定目标和其好友什么时候玩了什么、玩了多久、可能和谁一起玩，并整合 Leetify 的 CS2 比赛数据。网页只有你一个人能登录，支持中英文、深色/浅色主题和手机访问。

![动态](docs/images/feed.png)

## 功能

- **动态和时间线**：上下线、正在玩的游戏、CS2 比赛记录、游戏库与愿望单增减、主页装扮、成就、徽章、好友和群组增减、主页留言、截图、作品、指南、评测、个人资料和封禁变化。可按类别筛选，每条 CS2 比赛动态都带 Leetify 单场详情外链。
- **CS2 比赛记录（Leetify）**
  - 摘要指标：比赛场次、胜率、爆头率、反应时间、预瞄、瞄准评分（Aim Rating）、道具评分。
  - 平台段位：优先模式 Premier 按 CS2 官方分段配色显示斜切徽章，另支持完美世界竞技平台、FACEIT、竞技与搭档模式段位图标。
  - 每场明细：地图、平台来源、比分、胜负平、本场段位图标与分数变化、K/D/A、ADR、爆头率、Leetify Rating，以及跳转 `leetify.com` 本场详情的外链。
  - 标题旁显示明暗自适应的 “Data provided by leetify” 徽章，点击新窗口打开该被监测人的 Leetify 主页。
- **CS 队友（独立标签页）**：基于 Leetify 最近 100 场比赛统计同队玩家，只显示同队 **2 场及以上** 的人，列出同队场次、胜率、估算时长和最近同队时间。第三方平台对局会标明平台（如完美平台、FACEIT），在平台昵称后附上 Steam ID，所有头像统一使用 Steam 头像。所有队友名字都可点开资料页，包括没有单独加进监控名单的人。
- **好友与非目标资料页（按需读取）**：打开目标的好友或 CS 队友的资料页时，可按需读取对方的公开 CS2 战绩与队友、成就、游戏库与徽章等级、截图/作品/指南/愿望单，以及社区网页的留言、评测、曾用名和群组名称，并回填对应历史动态供分类筛选。缓存档案不进在线列表、后台定时采集或目标好友关系图，超过 14 天未再查看会自动清理；点“设为目标”后才转为持续监控。社区网页读取遵循全局限速（5 秒一次），遇到 Steam 限制会自动暂停并给出提示。
- **隐身游玩推断**：对方显示离线但游戏时长在涨时，推断大概什么时候玩了多久，并明确标注为“推断”。Leetify 记录的 CS2 比赛如果落在显示离线的时间里，也会作为隐身游玩的依据，并按比赛时间定位；与已推断的时段重叠时只补充依据，不重复计时。好友的时长在显示离线期间增长时，会补查增长游戏的成就作为旁证（每次游戏库检查最多 2 款，接近每日 API 额度或被限流时跳过）。
- **和谁玩**：最近 30 天，按 Steam 房间/服务器标识和游戏时段重叠推测好友同玩记录，分三档：
  - **很可能**：出现在同一房间或同一服务器，或 Leetify 记录两人在同一场 CS2 比赛的同一队（只存了比赛结束时间，开始时间按回合数估算）；只有同一房间/服务器或同队比赛的那一段时间算“很可能”，前后的同游戏重叠仍按原来的规则分档；
  - **可能**：同一款游戏重叠至少 12 分钟，且开始或结束时间相差在 15 分钟内；
  - **线索**：同一款游戏重叠至少 12 分钟，但开始或结束时间相差超过 15 分钟（展开可看每段重叠时长，不计入“一起玩时长”）。隐身推断时段不参与统计；时长只按真实重叠区间累加（中途空档不计），人物总时长仅合计“很可能”和“可能”时段。
- **好友关系图**：查看好友之间谁认识谁，给好友加备注和标签。好友列表里的“共同好友”数与关系图上的连线数一致；对方好友列表未公开时，仍会统计从其他人好友列表里看到的共同好友。
- **统计**：7、30、90 天的每日时长柱状图、玩得最多的游戏（含其中隐身游玩估算）、Steam 总时长排行和好友时长对比。
- **其他网站**：一键打开 CSRep、CSStats、Leetify、FACEIT Finder 等网站上的资料。
- **多目标与数据管理**：可添加多个目标，左上角切换，每个目标的好友列表和页面互不混淆；没在看的目标也在后台继续记录。每天自动备份（保留最近 7 份），支持在网页导出不含密码和 Key 的 SQLite 数据文件，也可设置明细保留时长。

| CS2 比赛记录 | CS 队友 |
|---|---|
| ![CS2 比赛记录](docs/images/cs2.png) | ![CS 队友](docs/images/cs-teammates.png) |

| 统计 | 关系图 |
|---|---|
| ![统计](docs/images/stats.png) | ![关系图](docs/images/graph.png) |

截图里都是虚构数据。

## 安装

需要一台装了 [Docker](https://docs.docker.com/engine/install/)（含 Compose）的 Linux 服务器或电脑：

```bash
git clone <你的仓库地址> steamrecorder && cd steamrecorder && ./install.sh
```

第一次构建需要几分钟。装完会显示访问地址（默认 `http://127.0.0.1:8890`）和随机初始密码。网页默认只监听本机 `127.0.0.1`，不直接暴露到公网。

**远程服务器**：先在自己电脑上运行 `ssh -L 8890:127.0.0.1:8890 用户名@服务器地址` 并保持窗口开着，再打开 `http://127.0.0.1:8890`；或按 [部署教程](docs/部署教程.md) 用 Caddy / Nginx 配 HTTPS 域名访问。

### 第一次登录

登录后按页面引导完成四步：

1. **修改密码**：换成至少 10 位的新密码。
2. **Steam API Key**：在 <https://steamcommunity.com/dev/apikey> 申请（域名填 `localhost` 即可，Steam 账号需消费满 5 美元）。程序先验证再保存。
3. **Leetify API Key**：在 <https://leetify.com/app/developer> 登记应用获取，用于 CS2 比赛数据；平台段位图标与 CS 队友补充数据来自 Leetify 网页公开接口。同样先验证再保存。
4. **添加要看的人**：粘贴 Steam 主页链接、自定义 URL 名或 64 位 SteamID。对方的好友会自动加入追踪。

对方需在 Steam 隐私设置里公开“游戏详情”和“好友列表”，否则对应内容显示“未公开”。动态和在线记录从安装后开始积累，无法回溯安装前的在线历史。

### 日常维护

以下命令都在项目目录里执行：

| 要做的事 | 命令 |
|---|---|
| 更新到最新版（保留数据） | `git pull && ./install.sh` |
| 忘记密码，生成新随机密码 | `docker compose exec steamrecorder steamrecorder reset-password` |
| 查看运行日志 | `docker compose logs --tail 50` |
| 停止 / 启动 | `docker compose stop` / `docker compose start` |
| 卸载（保留数据卷） | `docker compose down` |

更多内容（备份与恢复、改端口 `STEAMRECORDER_PORT`、子路径部署 `VITE_BASE`、HTTPS 反代配置、常见问题）见 [docs/部署教程.md](docs/部署教程.md)。

## 环境变量（可选）

一般直接在网页里填 Key 即可。复制 `.env.example` 为 `.env` 后可配置：

- `STEAMRECORDER_PORT`：宿主机映射端口，默认 `8890`。
- `STEAM_API_KEY` / `LEETIFY_API_KEY`：写在这里则以环境变量为准，网页里不能再修改。
- `VITE_BASE`：网页路径前缀，默认 `/`。若要挂在子路径（如 `/steamrecorder/`），设为 `/steamrecorder/` 后重新运行 `./install.sh`，并让反代转发时去掉该前缀（详见部署教程）。

请勿把填了真实 Key 的 `.env` 提交到 Git 仓库（仓库已默认忽略它）。

## 使用前请知道

- 只读取公开数据，不登录对方账号，不绕过 Steam 隐私设置。
- 请遵守 [Steam Web API 条款](https://steamcommunity.com/dev/apiterms)和当地法律。条款对获取他人数据有限制，监控他人有合规风险，Key 也可能被停用。请不要用来骚扰或跟踪别人。
- 本项目与 Valve 及 Leetify 均无隶属关系。“Leetify”及相关徽章、段位图标归其权利人所有。
- 代码采用 [MIT 许可证](LICENSE)，第三方代码来源见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 开发

技术栈：FastAPI + SQLite + httpx（Python ≥ 3.12），Vue 3 + Vite + Tailwind CSS。需要 [uv](https://docs.astral.sh/uv/) 和 Node.js。非 Docker 方式直接运行后端时依赖 POSIX 文件锁（`fcntl`），请在 Linux、macOS 或 WSL 下开发（Windows 可直接用 Docker 运行）。

```bash
uv sync && (cd frontend && npm ci && npm run build)
uv run python scripts/demo.py        # 全虚构数据预览界面：http://127.0.0.1:8891，密码 demo-password，不访问 Steam
uv run steamrecorder serve           # 采集 + 网页：http://127.0.0.1:8890，数据存于 data/（可加 --host / --port）
./scripts/check.sh                  # ruff、i18n 漏译检查与 pytest
```

其他命令行子命令：`uv run steamrecorder --help`（支持 `check`、`add`、`remove`、`status`、`run`、`reset-password`、`serve`）。

## Discord 机器人

机器人运行在现有 SteamRecorder 容器里，只读取已经保存的数据，不会额外请求 Steam。没有配置 Bot Token 时不会启动。在服务器、私信和私密频道里都使用斜杠命令，不使用文字前缀命令。

### 创建应用并邀请

1. 打开 [Discord 开发者后台](https://discord.com/developers/applications)，新建一个应用。
2. 在左侧 **Bot** 页面重置并复制 Bot Token。不要打开特权意图（Presence Intent、Server Members Intent、Message Content Intent）。程序只使用普通的服务器意图。
3. 在 **OAuth2 → URL Generator** 勾选 `bot` 和 `applications.commands`，Bot 权限保持为 0，再用生成的链接把机器人加到服务器，或安装到自己的账号。
4. 网页设置里的“邀请机器人”链接使用代码中固定的应用 ID：
   https://discord.com/oauth2/authorize?client_id=1586717400374583432&permissions=0&scope=bot%20applications.commands
   如果这是你自己新建的应用，请改用第 3 步为该应用生成的邀请链接。

### 配置 Token

- 登录网页，在设置的 Discord 一栏粘贴 Bot Token 并保存。保存后机器人会重新加载，不必重启容器。
- 也可以在 `.env` 里设置 `DISCORD_BOT_TOKEN`。`compose.yaml` 已经会把它传入容器。环境变量优先于网页里保存的 Token；设置了环境变量时，网页不能再修改 Token。修改 `.env` 后需要重新创建容器，例如 `docker compose up -d`。
- 不要把 Token 写进仓库，也不要发到聊天里。

### 登录和退出

在 Discord 使用 `/login`，在弹出的私密窗口里输入和网页相同的密码。不要把密码发在聊天或命令参数里。密码不对时会提示；短时间内尝试过多时，需要 15 分钟后再试。

`/logout` 退出当前 Discord 账号的登录。修改网页密码后，之前的 Discord 登录立即失效，需要重新 `/login`。还没登录时，其他命令只会回复“请先使用 /login 输入网页密码。”

### 命令

| 命令 | 作用 |
|---|---|
| `/login` | 打开私密窗口，用网页密码登录 |
| `/logout` | 退出 Discord 登录 |
| `/status` | 查看各监控目标当前在线、离线，或正在玩哪款游戏 |
| `/today` | 查看今天各监控目标的游玩时长和游戏 |
| `/together` | 查看最近 30 天可能一起玩的人，不含只有线索的记录 |
| `/cs2` | 查看监控目标最近的 CS2 比赛 |
| `/subscribe` | 开始接收某个已记录好友的通知，好友名可以自动补全 |
| `/unsubscribe` | 停止某个好友的通知 |

服务器里的命令回复只有使用者自己能看到。

### 私信通知和安静时段

通知只私信已经登录的 Discord 用户，不会发到服务器频道。可以通知上线、开始或切换游戏、新的 CS2 比赛、推断的离线游玩、好友增减、封禁变化，以及每日报告。通知内容是中文。

默认只通知监控目标。用 `/subscribe` 订阅的好友，会对所有已登录的 Discord 用户生效，不是只对执行订阅的那个人。

网页设置可以开关通知总开关和各类通知，设置每日报告的小时（0–23）、安静时段和时区，并发送测试消息。测试消息只发给已登录用户；还没有人登录时无法发送。

每日报告在设定的小时之后发送，内容是前一个完整自然日的游玩记录和可能一起玩的人。默认时区是 `Asia/Singapore`，默认在 9 点之后发送。

安静时段用开始和结束时间表示，可以跨过午夜。开始或结束留空，或者两者相同，则不启用安静时段。安静时段内的通知会先留着，结束后再私信。每日报告如果到了发送时间但仍在安静时段内，也会等到安静时段结束。

短时间内的多条通知会合并，大约在最后一条之后 45 秒再发出。机器人第一次运行只记下当前位置，不补发以前的历史。没有人登录时，这段时间的通知不会留到之后再发。关闭通知总开关期间产生的事件也不会补发。

### 限制

- 在服务器里使用的是斜杠命令。命令同步到 Discord 后，客户端里可能要过一会儿才出现。
- 私信能否送达，取决于对方是否允许接收私信。发送失败时会稍后重试。
- 机器人故障不会停止 Steam 采集。
