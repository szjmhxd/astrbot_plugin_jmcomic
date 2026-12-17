# astrbot_plugin_jmcomic

AstrBot 插件：发一个 JM 号码，机器人先回复查询到的名称，然后用 QQ 合并转发发送图片、单独发送合成好的 PDF。

底层直接使用开源的 [jmcomic](https://github.com/hect0x7/JMComic-Crawler-Python) 库（MIT），本插件只负责把它包成 AstrBot 指令，并处理 QQ 侧的发送形态。

## 功能

- **先名称、后内容**：查询成功先回一条文字（号码 / 名称 / 作者 / 章节 / 页数），再开始下载。
- **图片走合并转发**：按页切片（默认 8 页一条），每条合并转发一个卡片，避免刷屏。
- **PDF 单独发送**：整本合成一个 PDF 作为文件消息发出；超过大小上限自动按页对半拆卷。
- **访问白名单**：可指定只允许某些群号 / QQ 号使用，留空不限制。
- **网络自检**：`/jmnet` 并发探测发布页、跳转页、网页/接口域名，给出「是否需要代理」的结论。
- **登录内容**：配置里填登录 Cookie 后可下载仅登录可见的作品（Cookie 不写日志）。
- **排队与清理**：同时下载数量可调（默认 1），超出的请求提示「已排队」；超过 24 小时的遗留临时目录自动清理。

## 指令

| 指令 | 说明 |
| --- | --- |
| `/jm 号码`（别名 `/禁漫`） | 查询并发送，群聊 / 私聊都可用 |
| `/jm号码`（无空格，如 `/jm422866`） | 同上；也支持 `/禁漫422866` |
| 私聊直接发纯数字 | 默认开启，可在配置里关闭（群聊不响应裸数字，避免误触发） |
| `/jmhelp` | 查看用法与当前配置摘要 |
| `/jmnet` | 网络自检：各入口是否可达、HTTP 状态码 |

发送顺序固定为：**文字（名称）→ 合并转发（图片）→ 文件（PDF）**。

## 安装

1. 把整个 `astrbot_plugin_jmcomic` 目录放到 AstrBot 的 `data/plugins/` 下（或把打包好的 zip 在 WebUI 插件页上传）。
2. 安装 Python 依赖（`requirements.txt`）：

   ```text
   jmcomic>=2.6.5
   img2pdf>=0.6.0
   pillow>=10.0.0
   ```

   国内网络如果 WebUI 装依赖卡住，进容器手动装：

   ```bash
   docker exec -it astrbot pip install -r /AstrBot/data/plugins/astrbot_plugin_jmcomic/requirements.txt \
       -i https://mirrors.aliyun.com/pypi/simple/
   ```

3. 在 WebUI 插件页重载插件，或重启 AstrBot。
4. 先在允许的会话里发 `/jmnet` 看网络，再发 `/jm 422866` 试跑。

## 是否需要开代理？

**不一定，取决于客户端类型和当前网络。** 开发机实测（国内网络）：

| 场景 | 结果 |
| --- | --- |
| 默认接口客户端 `api`，直连 | 4 个 API 域名全部请求失败（`RequestRetryAllFailException: [/setting]`） |
| 网页客户端 `html`，直连 | **可用**。首次查询约 33 秒（先访问发布页/跳转页解析可用域名），之后走进程内缓存 |
| `html` + 本机 Clash（香港/常用节点） | 失败：`403`「ip地区禁止访问/爬虫被识别」 |
| `api` + 同一个 Clash 代理 | 仍然全部失败 |

结论：

- 插件默认 `client_impl: html`、**不填代理**，大多能直接用；第一次查询慢是正常现象。
- 如果 `/jmnet` 显示发布页、跳转页都不可达，再配置 `proxy_url`。
- **代理节点地区很关键**：面板里能用的节点，JM 可能直接返回 403。换了代理先跑 `/jmnet` 验证，看到 200/301/302 才算通。
- AstrBot 跑在 Docker 里时，`proxy_url` 不能写 `127.0.0.1`（那是容器自己），要写宿主机局域网 IP，例如 `http://192.168.1.10:7890`，并确认代理客户端开启了「允许局域网连接」（Allow LAN）。
- `proxy_url` 留空时，jmcomic 会退回到读取容器的 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量；都没有才真正直连。

## 配置

配置文件在 AstrBot WebUI 的插件配置页，分组如下。

### basic

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `plain_id_in_private` | `true` | 私聊里单独发数字即触发；群聊始终要 `/jm 号码` |
| `max_concurrent` | `1` | 同时处理的漫画数量（1–3）；超出的请求会排队，轮到自动开始 |

### delivery

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `send_images` | `true` | 是否合并转发图片 |
| `send_pdf` | `true` | 是否单独发送 PDF |
| `pages_per_forward` | `8` | 每条合并转发包含的页数（1–50）。页数多或风控严时调小 |
| `pdf_max_mb` | `50` | 单卷 PDF 上限（MB），`0` 不限制。超限按页对半拆卷成多个文件 |
| `send_interval` | `1` | 相邻两条发送的间隔秒数 |
| `max_pages` | `0` | 单本页数上限，`0` 不限制。超限会先回复名称再拒绝下载 |

### network

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `cookies` | 空 | 登录 Cookie，格式 `k=v; k2=v2`，仅登录可见的内容需要；只保存在插件配置里，不会写入日志 |
| `timeout` | `20` | 单次请求超时（秒，5–120）；网络慢或代理延迟高时调大 |
| `client_impl` | `html` | `html` 网页端（推荐，实测直连可用）；`api` 移动端接口（通常要有好代理） |
| `proxy_url` | 空 | 如 `http://192.168.1.10:7890` 或 `socks5://192.168.1.10:1080`；容器内不要写 `127.0.0.1` |
| `domain_list` | `[]` | 自定义域名列表，留空自动获取；域名失效时手动指定如 `18comic.vip` |
| `image_threads` | `8` | 图片下载并发数（1–32），NAS 建议 6–10 |
| `photo_threads` | `2` | 章节下载并发数（1–16）；越大越快但更容易被站点限流 |
| `retry_times` | `3` | 请求重试次数（1–10） |

### access

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `allowed_sessions` | `[]` | 允许使用的群号 / QQ 号（也支持 `unified_msg_origin`）。留空不限制。**建议至少填上自己的 QQ 号或目标群** |

### advanced

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `keep_files` | `false` | 保留下载的图片与 PDF 用于排障；位置 `data/plugin_data/astrbot_plugin_jmcomic/work/` |
| `stale_hours` | `24` | 超过 N 小时的遗留任务目录自动清理（0 关闭）；每次开始下载前顺手执行 |

## 工作原理

```text
用户消息
  └─ /jm 422866（或私聊裸数字）
       ├─ parse_album_id → 号码
       ├─ JmService.fetch_album（线程池）→ 回复名称/作者/章节/页数
       ├─ JmService.download（线程池）
       │    ├─ jmcomic 下载本站图片到 work/<作业号>/<专辑>/<章节>/
       │    ├─ 收集成功记录，按章节 index + 图片 index 排序
       │    └─ img2pdf 合成 PDF（超出 pdf_max_mb 自动拆卷）
       ├─ 每条合并转发：1 个 Node（文字头 + N 张 base64 图片）
       ├─ 每个 PDF：File 消息段发送，失败时退回 OneBot upload_group_file / upload_private_file
       └─ 清理 work/<作业号>/
```

几个实现细节：

- 阻塞操作（查询、下载、转 PDF）都在 `asyncio.to_thread` 里跑，不卡事件循环。
- 同一会话同时只处理一个任务，重复发号码会提示等待。
- 不同会话共享 `max_concurrent` 个下载名额；名额满了会先提示「已排队」，轮到后自动开始。
- 生成的 PDF 会校验文件头（`%PDF-`）与最小体积，校验不过按生成失败处理，不会把坏文件发给用户。
- 每次开始下载前清理 `work/` 下超过 `stale_hours` 的旧任务目录（进程被强杀留下的）。
- 下载失败不中断：能下多少发多少，最后补一条「有 N 章 / N 页失败」的提示。
- PDF 发送失败的文件会挪到 `data/plugin_data/astrbot_plugin_jmcomic/failed/`，并在回复里给出服务器路径，不会被清理掉。
- 临时文件默认发完即删；工作目录在 `data/plugin_data/astrbot_plugin_jmcomic/work/`。

## 常见问题

**发送 PDF 时失败 / 没有收到文件**

- QQ 对群文件、私聊文件的大小和频率都有限制，先看 `pdf_max_mb` 是否过大（建议 30–50）。
- 插件先走 AstrBot 文件消息段，失败会退回 OneBot 的 `upload_group_file` / `upload_private_file` 接口；两者都失败时会在回复里给出保留路径，日志里有异常栈。
- 部分 OneBot 实现（NapCat / Lagrange 版本差异）对私聊文件支持不一致。群聊优先测试。

**`/jmnet` 全是 ❌**

- 看「发布页 / 跳转页」是否可达；全不可达就配代理。
- 403 不是网络不通，是节点地区被拒；换节点或关代理直连试试。

**第一次查询很慢（约 30 秒）**

- `html` 客户端要先访问发布页拿到当前可用域名，进程内会缓存，后续查询恢复正常速度。
- 如果嫌慢，可以配置 `domain_list` 直接指定一个可用域名跳过解析。

**合并转发发送失败**

- 图片过多时 NapCat 可能拒收超大请求，把 `pages_per_forward` 调小（如 5–8）。
- 卡片内容会以 base64 形式经 OneBot 上报，单条过大时更容易超时。

**插件加载失败，提示缺依赖**

- 确认 `requirements.txt` 里的三个包都装上了：`jmcomic`、`img2pdf`、`pillow`。
- 插件本身在缺依赖时不会崩：发号码会回复「缺少依赖 jmcomic…」。

## 开发与测试

```bash
# 单元测试（在插件目录下）
python -m unittest discover -s tests -t .

# 格式与静态检查
ruff format .
ruff check .
```

当前测试 50 项，覆盖号码解析、Cookie 解析、文件名清理、合并转发分片、PDF 拆卷与校验、下载结果排序、option 映射、异常翻译、失败清理、遗留目录清理、配置 schema 与日志规范。

```text
astrbot_plugin_jmcomic/
├─ main.py              # Star 子类：指令、配置读取、合并转发 / 文件发送
├─ jm/
│  ├─ models.py         # 数据结构（AlbumInfo / PageRef / PreparedAlbum 等）
│  ├─ utils.py          # 纯函数：号码解析、文件名清理、摘要、分片
│  ├─ service.py        # jmcomic 封装：查询、下载、网络自检
│  └─ pdf.py            # img2pdf 封装与自动拆卷
├─ _conf_schema.json    # WebUI 配置 schema
├─ metadata.yaml
├─ requirements.txt
└─ tests/
```

## 声明

- 本插件只做技术封装，不提供任何内容源；内容版权与合规由使用者自行负责，请遵守所在地区法律法规及 QQ 平台规则。
- 建议通过 `allowed_sessions` 只开放给自己的私聊或小群，不要放进公开群。
- 仅声明支持 `aiocqhttp`（OneBot v11）：合并转发与文件发送依赖该协议的能力。
