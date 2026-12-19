# FanBot

基于 [NoneBot2](https://nonebot.dev) 的 QQ 机器人，FanBot 使用 OneBot v11 适配器，Milky 协议端通过进程内插件接入。

## 功能

| 插件 | 说明 |
| --- | --- |
| OneBot v11 适配器 | 连接 QQ 协议端（NapCat / Lagrange / go-cqhttp 等） |
| milky_bridge | 将 Milky 事件和 API 转换为 OneBot v11 |
| parser | 解析 B 站 / 抖音 / 微博 / 小红书 / 推特 等链接，直接发原视频、图片和文案 |
| llmchat | 大模型聊天，支持私聊、群聊触发、随机插话、MCP 工具调用 |
| maimaidx | 舞萌 DX 查分、绑定、猜歌、别名推送等 |
| [maimai_sync](src/plugins/maimai_sync/README.md) | 私聊用国服二维码字符串或已验证的好友码，将个人成绩同步至水鱼 |
| memes | 表情包生成 |
| apscheduler | 定时任务 |
| greeting | 本地插件：群友早安 / 晚安打卡、名次与睡眠时长 |
| plugin_manager | 本地插件：在聊天里查看插件列表、加载状态和详情 |

## 环境要求

- Python 3.10 ~ 3.14
- 一个 OneBot v11 协议端，或一个支持 Milky 1.3 的协议端
- Linux 上跑 maimaidx 图片渲染需要 Chromium 及其系统依赖
- 中文字体（plugin_manager 画中文用，缺省会自动找 Noto Sans CJK / 思源黑体 / 文泉驿）

## 部署指南

### 1. 拉代码、装依赖

```bash
git clone https://github.com/Lslost/FanBot.git
cd FanBot

python3 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -r requirements.txt
```

`requirements.txt` 里每个包都写了用途，以及 maimaidx 的版本注意事项，出问题可以先看那里的注释。不想用 venv 的话跳过前两步直接 `pip install` 也行。

### 2. 装 Playwright 浏览器

maimaidx 的图片渲染靠 Playwright 驱动 Chromium：

```bash
playwright install chromium
playwright install-deps chromium   # 装系统依赖，第一次需要 sudo
```

### 3. 配置 .env

```bash
cp .env.example .env.prod ;
echo "ENVIRONMENT=prod" > .env
```

`.env.example` 里每一项都有注释，说明哪些必填、哪些不填就退回默认行为。最少要改这几项：

- `SUPERUSERS` —— 超级用户 QQ 号（JSON 数组，如 `["10001"]`）
- `MAIMAIDX_PATH` —— maimaidx 静态资源目录，必须是**绝对路径**且指向 `static`
- `LLMCHAT__API_PRESETS` —— 大模型的 `api_key` / `model_name` / `api_base`，不填 llmchat 会加载失败
- `NICKNAME` —— 机器人昵称（maimaidx 的称呼默认取这里的第一个）

常用的还有：

- `parser_bili_ck` —— B 站 cookie，必须含 `SESSDATA`，否则 B 站视频解析不了
- `DIVINGFISH_CLIENT_ID` / `DIVINGFISH_CLIENT_SECRET` —— 水鱼查分器的 OAuth 应用，填了才走 OAuth 授权

两个容易踩的坑：不想要的配置项请**整行注释掉**，不要写 `XXX=None`（会被当成字符串 `"None"`）；也别写「空值 + 行内注释」。

### 4. 连协议端

`python main.py` 和 `nb run` 均使用 OneBot v11 适配器。FanBot 默认监听 `127.0.0.1:3939`，可用 `HOST` / `PORT` 配置。

#### OneBot v11

- **反向 WS**由协议端连接 `ws://<机器人IP>:<PORT>/onebot/v11/ws`。如果配置了令牌，协议端需与 FanBot 的 `ONEBOT_V11_ACCESS_TOKEN` 一致。
- **正向 WS**由机器人主动连接协议端，在 FanBot 中设置 `ONEBOT_V11_WS_URLS=["ws://127.0.0.1:3001"]`。

#### Milky

在 FanBot 使用的环境文件里设置 `MILKY_CLIENTS`。现有配置可直接沿用。

```dotenv
MILKY_CLIENTS='[{"host":"127.0.0.1","port":8080,"access_token":"xxx","secure":false}]'
```

`milky_bridge` 随 FanBot 加载，使用支持 WebSocket 客户端的 NoneBot 驱动连接 Milky 的 `/event`。默认驱动配置已包含 `~websockets`。`secure=true` 时走 HTTPS / WSS。列表可配置多个不同的 QQ 账号。

Milky 事件会进入 OneBot v11 的事件解析和消息处理流程。该账号发出的 OneBot API 调用会转为 Milky HTTP 请求。如果配置保存在 `.env.prod`，可用 `ENVIRONMENT=prod python main.py` 启动。如果此前已启动独立转换进程，切换时先停掉该进程，避免同一 QQ 账号重复接入。

事件和 API 映射复用了 `molanp/milky2onebot`。parser 发送本地音视频或文件时，Milky 协议端需要能读取相同路径。分机部署且不能共享路径时，可使用 `parser_use_base64=True`。[上游 API 覆盖清单](https://github.com/molanp/milky2onebot/blob/360819f1dbaafa437a28bd90e70b45f52f75f9ab/docs/api-coverage.md)

## 启动方法

二选一，两种方式都能正常跑。

### python main.py

```bash
python main.py
```

入口 `main.py` 初始化 NoneBot 并注册协议适配器，再按 `plugin_index.json` 的清单加载插件。

### nb run

```bash
nb run

# 开发时热重载
nb run --reload
```

`nb` 命令由 nb-cli 提供（已经写在 `requirements.txt` 里）。它读 `pyproject.toml` 的 `[tool.nonebot]`：适配器列表来自 `[tool.nonebot.adapters]`，插件列表来自 `[tool.nonebot.plugins]`，插件目录是 `[tool.nonebot.plugin_dirs]`。如果 `nb` 不在 PATH 里，用 `python -m nb_cli run` 等价替代。

> 两个入口不要同时跑，会抢同一个端口和数据库。日常固定用一个就行；换了入口之后，插件清单以新入口的配置为准。

### 后台常驻（systemd）

`/etc/systemd/system/fanbot.service`：

```ini
[Unit]
Description=FanBot
After=network.target

[Service]
Type=simple
User=<你的用户>
WorkingDirectory=/path/to/FanBot
ExecStart=/path/to/FanBot/.venv/bin/python main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now fanbot
sudo journalctl -u fanbot -f
```

## 目录结构

```
main.py            启动入口（python main.py）
pyproject.toml     项目元信息 + [tool.nonebot] 配置（nb run 用）
plugin_index.json  main.py 读的插件清单
src/adapters/      OneBot v11 适配器的进程内 API 路由
src/plugins/       本地插件：greeting、plugin_manager、milky_bridge、maimai_sync
src/utils/         本地工具：项目路径和进程管理
data/              localstore 数据目录（数据库 / 缓存），LOCALSTORE_USE_CWD=true 时生成在项目根目录
.env.example       配置模板，复制成 .env.prod 后修改
```
