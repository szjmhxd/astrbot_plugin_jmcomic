# astrbot_plugin_jmcomic

AstrBot 插件：发一个 JM 号码（或哔咔 Picacomic 作品 ID / 关键词），机器人先回复查询到的名称，再按插件配置发送图片（合并转发或逐张）、PDF、压缩包（可加密，密码以文字/图片一起发到会话）。

底层直接使用开源的 [jmcomic](https://github.com/hect0x7/JMComic-Crawler-Python) 库（MIT）；哔咔数据源只依赖 Python 标准库（`urllib`）。PDF / 压缩包加密与名称隐藏用 `pypdf`、`cryptography`、`pyzipper`、`py7zr`。本插件负责把它包成 AstrBot 指令，并处理 QQ 侧的发送形态。

## 功能

- **先名称、后内容**：查询成功先回一条文字（号码 / 名称 / 作者 / 章节 / 页数），再开始下载。
- **双数据源**：JM（`/jm`）与哔咔 Picacomic（`/pica`）共用同一条交付链路。
- **发送类型可选**：图片、PDF、压缩包三种分别开关，可只发其中一种或任意组合。
- **图片合并可选**：`merge_images` 开启时按页合并转发（原图不压缩，每条页数与原图总大小双上限，超限拆条）；关闭时逐张单独发送。
- **PDF 单独发送**：整本合成一个 PDF；无损封装超过 `pdf_max_mb`（默认 40 MB，最高按 40 生效）时，先在 JPEG 质量 95→75 档位中自动找出能装下的最高画质轻量压缩（尽量少降画质），最低档仍装不下才按页对半拆卷。文件消息段 / 本地路径上传失败时改用 `base64://` 交给 OneBot 兜底。
- **压缩包**：支持 `zip`（AES-256 内容加密）与 `7z`（AES-256 + 可加密内部文件名），超过 `archive_max_mb`（默认 40 MB，最高按 40 生效）自动按页拆分多卷。
- **超限不刷屏**：文件仍超过 base64 内联上限（48 MB）发不出去时只写日志并把文件保留在 `failed/`，不再往会话里发“文件过大/发送失败”的报错消息。
- **加密与密码**：PDF / 压缩包可分别加密；密码可选固定、随机（数字/大小写字母/特殊字符/汉字，汉字来源与长度可设）、开放 API 句子或当天日期星期；密码以文字和/或图片随文件发送。
- **文件名隐藏**：可把输出 PDF / 压缩包改名为随机字符并清空 PDF 元数据，7z 压缩包同时加密内部文件名。
- **访问白名单**：可指定只允许某些群号 / QQ 号使用，留空不限制。
- **网络自检**：`/jmnet` 并发探测发布页、跳转页、网页/接口域名，给出「是否需要代理」的结论。
- **登录内容**：配置里填登录 Cookie 后可下载仅登录可见的 JM 作品（Cookie 不写日志）；哔咔通过账号密码换取 token 并缓存，失效自动重登。
- **排队与清理**：同时下载数量可调（默认 1），超出的请求提示「已排队」；超过 24 小时的遗留临时目录自动清理。

## 指令

| 指令 | 说明 |
| --- | --- |
| `/jm 号码`（别名 `/禁漫`） | 查询并下载 JM 作品，群聊 / 私聊都可用 |
| `/jm号码`（无空格，如 `/jm422866`） | 同上；也支持 `/禁漫422866` |
| 私聊直接发纯数字 | 默认开启，可在配置里关闭（群聊不响应裸数字，避免误触发） |
| `/pica 关键词`（别名 `/哔咔`） | 搜索哔咔作品，返回作品 ID、标题、作者与点赞数 |
| `/pica <24 位作品 ID>` | 查询并下载哔咔作品；也支持 `/pica<ID>` 无空格写法与 `/pica <分享链接>` |
| 私聊直接发 24 位十六进制 ID | 与 JM 纯数字共用 `plain_id_in_private` 开关（群聊不响应） |
| `/picahelp` | 查看哔咔用法、账号/代理/发送设置 |
| `/jmhelp` | 查看 JM 用法与当前配置摘要 |
| `/jmnet` | JM 网络自检：各入口是否可达、HTTP 状态码 |

发送顺序固定为：**文字（名称）→ 图片（合并转发或逐张）→ 密码（仅开启加密时）→ 文件（PDF、压缩包）**。发送类型、加密与密码相关设置只能在 AstrBot 插件配置页修改，没有对话命令。

## 安装

1. 把整个 `astrbot_plugin_jmcomic` 目录放到 AstrBot 的 `data/plugins/` 下（或把打包好的 zip 在 WebUI 插件页上传）。要求 AstrBot `>=4.16,<5`，平台适配器为 `aiocqhttp`（OneBot v11）。
2. 安装 Python 依赖（`requirements.txt`）：

   ```text
   jmcomic>=2.6.5
   img2pdf>=0.6.0
   pillow>=10.0.0
   pypdf>=5.0.0
   cryptography>=3.1
   pyzipper>=0.3.6
   py7zr>=0.22.0
   ```

   国内网络如果 WebUI 装依赖卡住，进容器手动装：

   ```bash
   docker exec -it astrbot pip install -r /AstrBot/data/plugins/astrbot_plugin_jmcomic/requirements.txt \
       -i https://mirrors.aliyun.com/pypi/simple/
   ```

3. 在 WebUI 插件页重载插件，或重启 AstrBot。
4. 先在允许的会话里发 `/jmnet` 看网络，再发 `/jm 422866` 试跑；哔咔先填 `pica` 分组的账号密码，发 `/picahelp` 确认账号已配置。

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

## 哔咔（Picacomic）

哔咔所有接口（包括图片下载）都要求登录态，必须先填账号密码：

- 在配置的 `pica` 分组填 `account`（pica.life 的注册邮箱）和 `password`。
- 账号密码只用于调用 `/auth/sign-in` 换取 token；token 缓存在 `data/plugin_data/astrbot_plugin_jmcomic/pica_token.json`（不存密码），接口返回 401 时自动重新登录一次。
- 网络：实测 `picaapi.picacomic.com` 国内可直连，一般无需代理；需要时单独填 `pica.proxy_url`（仅支持 `http://`，不会沿用 JM 的 `network.proxy_url`）。
- 用法：`/pica 关键词` 搜索 → 复制作品 ID → `/pica <ID>` 下载整本；也可以直接发分享链接或私聊发 24 位 ID。

## 配置

配置文件在 AstrBot WebUI 的插件配置页，分组如下。

### basic

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `plain_id_in_private` | `true` | 私聊里单独发数字（JM 号码）或 24 位十六进制 ID（哔咔作品 ID）即触发；群聊始终要 `/jm 号码` 或 `/pica ID` |
| `max_concurrent` | `1` | 同时处理的漫画数量（1–3）；超出的请求会排队，轮到自动开始 |

### delivery

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `send_images` | `true` | 是否发送图片 |
| `merge_images` | `true` | 图片是否合并转发；`false` 时逐张单独发送 |
| `send_pdf` | `true` | 是否单独发送 PDF |
| `send_archive` | `false` | 是否单独发送压缩包 |
| `archive_format` | `zip` | 压缩包格式：`zip` 或 `7z` |
| `pages_per_forward` | `8` | 每条合并转发最多包含的页数（1–50）；还会受 `forward_max_mb` 约束，任一超限即拆下一条 |
| `forward_max_mb` | `3` | 单条合并转发原图总大小上限（MB，0–50，`0` 不限制）。**不改画质**，超限时拆成更多条合并转发；单张原图本身超限也会单独一条发送。base64 内联后体积约为原图的 1.33 倍 |
| `pdf_max_mb` | `40` | 单卷 PDF 上限（MB），**最高按 40 生效**（填更大或 `0` 都按 40 处理）。无损 PDF 超限时先自动逐档降低图片体积（JPEG 质量 95→75 里选能装下的最高档），装不下才按页对半拆卷 |
| `archive_max_mb` | `40` | 单卷压缩包上限（MB），**最高按 40 生效**（填更大或 `0` 都按 40 处理）。超限按页对半拆成多个压缩包 |
| `send_interval` | `1` | 相邻两条发送的间隔秒数 |
| `max_pages` | `0` | 单本页数上限，`0` 不限制。超限会先回复名称再拒绝下载 |

### security

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `encrypt_pdf` | `false` | PDF 加密（pypdf AES-256） |
| `encrypt_archive` | `false` | 压缩包加密（zip 用 pyzipper AES-256；7z 用 py7zr AES-256） |
| `encrypt_names` | `false` | 隐藏输出名称：PDF / 压缩包改名为随机字符（多卷带序号）、清空 PDF 元数据、7z 同时加密内部文件名（需有密码）。ZIP 格式本身不支持隐藏内部条目名 |
| `password_source` | `随机生成` | `固定密码` / `随机生成` / `开放 API 句子` / `当天日期星期`；每次下载生成一次，同次任务的 PDF 与压缩包共用 |
| `fixed_password` | 空 | 固定密码，仅 `password_source=固定密码` 时生效；留空回退随机生成；首尾空白去掉 |
| `password_send_mode` | `文字` | `文字` / `图片` / `文字+图片`：在发送加密文件前把密码发到会话；图片为白底黑字 PNG，缺中文字体时回退文字 |
| `random_length` | `12` | 随机密码长度（1–64） |
| `random_digits` / `random_lowercase` / `random_uppercase` | `true` | 是否包含数字 / 小写 / 大写字母 |
| `random_symbols` | `true` | 是否包含特殊字符（取自 `random_symbol_chars`） |
| `random_symbol_chars` | `!@#$%^&*` | 特殊字符集 |
| `random_chinese` | `false` | 随机密码是否包含汉字 |
| `chinese_source` | `常用汉字` | 汉字来源：`常用汉字` / `千字文` / `百家姓` / `自定义` |
| `chinese_custom_chars` | 空 | 自定义汉字表（`chinese_source=自定义` 时有效） |
| `sentence_api_url` | 一言 API | 开放 API 地址，支持纯文本或 JSON（自动识别 `hitokoto` / `sentence` / `content` / `text` / `data`）；仅 `http://` / `https://`；失败回退随机生成 |
| `sentence_max_length` | `16` | 句子密码截取长度（1–64） |
| `sentence_keep_punctuation` | `false` | 关闭时去掉空白与标点，只保留汉字/字母/数字；开启时除空白外保留标点 |
| `date_password_format` | `{date}{weekday}` | 日期密码模板，支持 `{yyyy}` `{yy}` `{mm}` `{dd}` `{date}` `{hour}` `{minute}` `{second}` `{time}` `{weekday}` `{weekday_num}`；默认如 `20261218星期五` |

> 随机密码开启的每个字符类别至少出现一次（长度足够时）；所有类别都关闭时回退为数字+小写字母。
>
> **PDF 汉字密码**：实现使用 PDF 1.7 扩展的 AES-256（R6，UTF-8 密码），pypdf 可正常用中文/空格密码加解密；但部分老旧 PDF 阅读器只支持 Latin-1 密码，打不开时请把密码改成纯 ASCII（或改用压缩包）。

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

### pica

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `account` | 空 | 哔咔账号（pica.life 注册邮箱），仅用于换取登录 token |
| `password` | 空 | 哔咔密码，只保存在插件配置里，不写日志 |
| `proxy_url` | 空 | 哔咔专用代理（可选），仅支持 `http://host:port`，不沿用 JM 的代理；留空直连（有环境变量代理则沿用） |

### access

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `allowed_sessions` | `[]` | 允许使用的群号 / QQ 号（也支持 `unified_msg_origin`）。留空不限制。**建议至少填上自己的 QQ 号或目标群** |

### advanced

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `keep_files` | `false` | 保留下载的图片、PDF、压缩包用于排障；位置 `data/plugin_data/astrbot_plugin_jmcomic/work/` |
| `stale_hours` | `24` | 超过 N 小时的遗留任务目录自动清理（0 关闭）；每次开始下载前顺手执行 |

## 工作原理

```text
用户消息
  ├─ /jm 422866（或私聊裸数字）
  │    └─ JmService（jmcomic）→ 查询 → 下载 → produce_outputs
  └─ /pica 关键词 / /pica <24 位 ID> / 私聊裸 24 位 ID
       ├─ 关键词：PicaService.search（带签名与 token）→ 回复搜索结果列表
       └─ ID：PicaService.fetch_comic → 回复名称/作者/章节/页数
            └─ PicaService.download（逐章拉图片列表，线程池下载，尾字节改写 MD5）→ produce_outputs
  ↓ produce_outputs（JM / 哔咔共用）
  ├─ 按配置生成 PDF（img2pdf 无损封装；超 pdf_max_mb 先自动选最高可用 JPEG 质量压缩，装不下再按页拆卷）
  ├─ 按配置生成压缩包（zip / 7z；超 archive_max_mb 且不超过 40 MB 拆卷）
  ├─ 需要加密时生成一次密码 → pypdf AES-256 / pyzipper AES-256 / py7zr AES-256
  └─ encrypt_names：输出文件改随机名、清 PDF 元数据、7z 加密内部文件名
  ↓ 统一交付
  ├─ 图片：每条合并转发 1 个 Node（文字头 + N 张原图；按页数与原图体积自动拆条），或逐张单独发送
  ├─ 密码（仅加密时）：文字 / 图片 / 文字+图片
  ├─ 每个 PDF / 压缩包：File 消息段 → OneBot 本地路径 → OneBot base64:// 兜底
  └─ 清理 work/<作业号>/
```

几个实现细节：

- 阻塞操作（查询、下载、转 PDF）都在 `asyncio.to_thread` 里跑，不卡事件循环。
- 同一会话同时只处理一个任务，重复发号码会提示等待。
- 不同会话共享 `max_concurrent` 个下载名额（JM 与哔咔共用）；名额满了会先提示「已排队」，轮到后自动开始。
- 合并转发始终发送原图，不做压缩。规划卡片时同时检查页数（`pages_per_forward`）与原图总体积（`forward_max_mb`），超限就另起一条合并转发；单页超过上限时单独成条。
- 生成的 PDF 会校验文件头（`%PDF-`）与最小体积，校验不过按生成失败处理，不会把坏文件发给用户。
- 每次开始下载前清理 `work/` 下超过 `stale_hours` 的旧任务目录（进程被强杀留下的）。
- 下载失败不中断：能下多少发多少，最后补一条「有 N 章 / N 页失败」的提示。
- PDF / 压缩包发送失败的文件会挪到 `data/plugin_data/astrbot_plugin_jmcomic/failed/`，并在回复里给出服务器路径，不会被清理掉。
- 密码只在本次任务内生成一次，PDF 与压缩包共用；密码只通过会话发给你，不会出现在日志或 `failed/` 文件名里。
- 哔咔 token 缓存在 `data/plugin_data/astrbot_plugin_jmcomic/pica_token.json`（只存 token 与账号，不存密码）；请求返回 401 / 1005 / 1008 时自动重登并重试一次。
- 临时文件默认发完即删；工作目录在 `data/plugin_data/astrbot_plugin_jmcomic/work/`。

## 常见问题

**发送 PDF / 压缩包时失败 / 没有收到文件**

- QQ 对群文件、私聊文件的大小和频率都有限制；跨容器时硬上限是 base64 内联的 48 MB。`pdf_max_mb` / `archive_max_mb` 最高按 40 MB 生效（旧配置里的 48/50/0 都会按 40 处理）。
- PDF 无损封装超过 40 MB 时，插件会在 JPEG 质量 95、92、90、87、85、82、80、78、76、75 中自动选「能装进上限的最高质量」，只在日志里记一条 `已自动压缩为 JPEG 质量 N`；最低档还装不下才按页对半拆卷。不想降一点画质就在插件配置里把上限设成 30 MB 以下让 PDF 提前拆卷（或者只发压缩包/图片）。
- 发送顺序：页面文件消息段 → OneBot `upload_group_file` / `upload_private_file`（本地路径）→ OneBot 上传接口传 `base64://`（硬上限 48 MB，含 base64 膨胀后请求约 64 MB）。真正超出大小发不出去时只写日志并把文件保留在 `failed/`，不再往会话里发报错消息；非大小原因的发送失败仍会提示并给出 `callback_api_base` 建议。
- **NapCat 与 AstrBot 不在同一容器 / 主机时**，NapCat 读不到 AstrBot 的 `/AstrBot/data/...` 路径，会报 `ENOENT: no such file or directory, realpath '/AstrBot/data/...'`。在 AstrBot 配置里设置 `callback_api_base` 为 NapCat 能访问到的 AstrBot 地址（例如 `http://astrbot:6185` 或局域网 IP:端口），插件会改用 HTTP 下载链接，不再依赖共享文件系统。不设置时只能靠 base64 兜底。
- 部分 OneBot 实现（NapCat / Lagrange 版本差异）对私聊文件支持不一致。群聊优先测试。
- PDF 通常比压缩包大：JM 下载到的图片多为 WebP，压缩包直接存原文件，而 PDF 不支持 WebP，无损封装会让体积翻倍（36 页 47 MB → ~97 MB）。这时会自动压缩或拆卷；更在意体积可关闭 `send_pdf`、只发压缩包或图片。

**`/jmnet` 全是 ❌**

- 看「发布页 / 跳转页」是否可达；全不可达就配代理。
- 403 不是网络不通，是节点地区被拒；换节点或关代理直连试试。

**第一次查询很慢（约 30 秒）**

- `html` 客户端要先访问发布页拿到当前可用域名，进程内会缓存，后续查询恢复正常速度。
- 如果嫌慢，可以配置 `domain_list` 直接指定一个可用域名跳过解析。

**合并转发发送失败 / 部分失败（retcode 100，QQ 未返回回执）**

- 合并转发会把图片 base64 内联进单次请求，原图 8 张一条时请求体容易过大。插件**不压缩画质**，而是按 `forward_max_mb`（默认 3 MB）把原图切成更多条合并转发；请求变小后失败率随之下降。
- 仍然失败时把 `forward_max_mb` 调小（如 2 MB）或把 `pages_per_forward` 调小（如 5），或确认机器人账号未被风控；设为 `0` 表示不按体积拆分。
- 发送日志里会分别记录成功与失败条数：`合并转发：成功 N 条，失败 M 条`。

**哔咔相关报错**

- 未配置账号：`/picahelp` 显示「未配置」时，到插件配置的 `pica` 分组填邮箱和密码。
- 登录失败 / 401 / 1005：账号密码错误或被封禁；token 过期会自动重登一次，仍失败请核对账号。
- 没找到作品：确认 24 位 ID 是否完整（从 `/pica 关键词` 结果里复制），或换用 `/pica <分享链接>`。
- 下载图片失败：检查 `pica.proxy_url` 是否填了 `http://` 代理，国内一般可直连。

**加密 / 密码相关**

- PDF 能打开但旧阅读器提示密码错误：PDF 中文密码依赖 AES-256（R6）支持，改用 ASCII 密码或换成压缩包最稳。
- ZIP 解压软件要求密码：压缩包加密用 AES-256，老版本解压软件可能不支持；建议用 7-Zip / WinRAR / 新版 Bandizip 等。需要连内部文件名一起隐藏时把 `archive_format` 改成 `7z` 并开启 `encrypt_names`。
- 密码图片没显示 / 只有文字：生成密码图片需要系统中文字体（可用环境变量 `ASTRBOT_JM_PASSWORD_FONT` 指定字体文件），缺少时自动回退文字发送。
- 开放 API 句子密码变成了随机密码：看日志里的 warning（API 超时、返回空或地址不是 http/https 都会回退）。
- 所有发送 / 加密 / 密码设置只能在 AstrBot WebUI 的插件配置里修改，对话里没有设置命令。

**插件加载失败，提示缺依赖**

- 确认 `requirements.txt` 里的包都装上了：`jmcomic`、`img2pdf`、`pillow`、`pypdf`、`cryptography`、`pyzipper`、`py7zr`。
- 插件本身在缺依赖时不会崩：发号码会回复「缺少依赖 jmcomic…」；生成加密文件时缺对应依赖会提示具体包名。

## 开发与测试

```bash
# 单元测试（在插件目录下）
python -m unittest discover -s tests -t .

# 格式与静态检查
ruff format .
ruff check .
```

当前测试 134 项，覆盖号码 / 哔咔 ID 解析、Cookie 解析、文件名清理、合并转发分片（页数与原图体积双上限）、PDF 拆卷与校验、下载结果排序、option 映射、异常翻译、失败清理、遗留目录清理、哔咔签名 / 登录态 / 服务层、密码生成（固定/随机/汉字来源/日期星期/句子 API/密码图片）、PDF / ZIP / 7z 加密、名称隐藏、输出编排、配置 schema、元数据与插件结构合规、日志规范。

```text
astrbot_plugin_jmcomic/
├─ main.py              # Star 子类：指令、配置读取、合并转发 / 文件发送
├─ jm/
│  ├─ models.py         # 数据结构（AlbumInfo / PageRef / PreparedAlbum 等）
│  ├─ utils.py          # 纯函数：号码解析、文件名清理、摘要、分片
│  ├─ service.py        # jmcomic 封装：查询、下载、网络自检
│  ├─ pdf.py            # img2pdf 封装、自动拆卷、PDF 加密与元数据清理
│  ├─ archives.py       # ZIP / 7z 打包、拆分与校验
│  ├─ passwords.py      # 固定 / 随机 / 日期星期 / 开放 API 句子密码
│  ├─ password_image.py # 密码渲染成 PNG 图片
│  └─ packaging.py      # 输出编排：PDF / 压缩包 / 加密 / 名称隐藏
├─ pica/
│  ├─ constants.py      # 哔咔 API 密钥与版本头
│  ├─ client.py         # HMAC 签名 + urllib 请求 / 图片下载
│  ├─ auth.py           # 账号登录、token 缓存与自动重登
│  ├─ utils.py          # 哔咔 ID / 链接解析、搜索结果与摘要格式化
│  └─ service.py        # 搜索、查详情、下载、调用 produce_outputs
├─ _conf_schema.json    # WebUI 配置 schema
├─ metadata.yaml
├─ requirements.txt
├─ NOTICE               # 第三方项目署名与许可声明
├─ LICENSE              # MIT
└─ tests/               # 开发用单元测试（源码压缩包中已排除）
```

## 致谢与灵感来源

本插件参考并受益于以下开源项目，完整许可与署名见 [NOTICE](NOTICE)：

- [JMComic-Crawler-Python（jmcomic）](https://github.com/hect0x7/JMComic-Crawler-Python)（MIT）：JM 查询 / 下载核心库，以依赖方式直接使用。
- [astrbot_plugin_pica](https://github.com/huashuiyue07/astrbot_plugin_pica)（MIT，Copyright (c) 2026 huashuiyue07）：哔咔 API 签名材料与请求头常量参考，据此重新实现签名、登录态缓存与图片下载；更早的公开实现参考 [zhenxun_plugin_pica](https://github.com/CCYellowStar2/zhenxun_plugin_pica)。
- [astrbot_plugin_hikari_jmcomic](https://github.com/higashitaniyume/astrbot_plugin_hikari_jmcomic)：`/jm` 指令与 JM 下载封装思路参考（Cookie 登录、超时与并发、排队与过期目录清理、PDF 校验等）。
- [astrbot-plugin-jmdownloader](https://github.com/CLRedfield/astrbot-plugin-jmdownloader)（MIT，Copyright (c) 2026 Rosepineux）：NapCat / OneBot 文件上传与发送兜底思路参考。

若上述署名或引用方式有误，欢迎通过 Issue 联系调整。

## 声明

- 本插件只做技术封装，不提供任何内容源；内容版权与合规由使用者自行负责，请遵守所在地区法律法规及 QQ 平台规则。
- 建议通过 `allowed_sessions` 只开放给自己的私聊或小群，不要放进公开群。
- 仅声明支持 `aiocqhttp`（OneBot v11）：合并转发与文件发送依赖该协议的能力。
- 元数据声明要求 AstrBot `>=4.16,<5`，分类为 `media`；发布压缩包不包含测试与开发配置（见 `.gitattributes`），体积远小于插件市场 16 MB 上限。
