# 更新记录

## v2.0.0 — 2026-12-18

对齐 AstrBot 官方插件开发指南与插件市场规范（功能、指令与配置项不变，旧配置继续沿用）：

- **元数据规范**：`metadata.yaml` 的 `version` 改为带引号的语义化版本 `"2.0.0"`（去掉旧 `v` 前缀，与 `main.py` 的 `PLUGIN_VERSION` 一致并纳入测试校验）；`astrbot_version` 补全上界 `">=4.16,<5"`；新增 `tags` 与 `social_link`，保留 `category: media`、`support_platforms: [aiocqhttp]`。主版本号随版本格式规范化升至 2.0.0。
- **入口规范**：`config` 参数改用官方示例的 `AstrBotConfig` 类型并兼容缺省；全部 Handler 位于 `Star` 子类且签名为 `(self, event)`，继续使用自动发现（不引入已弃用的 `@register`），不导入 `astrbot.core` 内部模块；运行数据仍写入 `StarTools.get_data_dir()`，阻塞操作均在 `asyncio.to_thread` 中执行。
- **配置安全**：`security.fixed_password`、`network.cookies`、`pica.password` 标记 `secret: true`，WebUI 以掩码显示。
- **署名与许可**：新增 `NOTICE`，记录 jmcomic、astrbot_plugin_pica（附 MIT 许可证文本）等来源与许可；README 增加「致谢与灵感来源」（hikari_jmcomic、pica、jmdownloader 等）；新增 `.gitattributes`，让 GitHub 源码压缩包排除 `tests/`、`pyproject.toml` 等开发文件。
- **格式与测试**：全仓库通过 `ruff format` 与 `ruff check`；新增元数据、schema、发布材料与插件结构合规测试，测试总数 134 项全部通过。

## v1.4.2 — 2026-12-18

- **PDF 超限自动“微调”压缩**：无损封装超过单卷上限时，自动在 JPEG 质量 `95→75` 共 10 档中选出能装进上限的最高质量（先试 95，再二分；通常只降一点点即可），日志记录 `已自动压缩为 JPEG 质量 N（x MB，尝试 k 次）`；最低档仍装不下才按页对半拆卷（每个半卷仍先尝试压缩，保住尽量高画质）；单页无法再拆时保留无损原件。
- **单卷上限统一按 40 MB 生效**：`pdf_max_mb` / `archive_max_mb` 新默认 40，旧配置里的 `48` / `50`（旧默认）或 `0` 一律按 `40 MB` 处理，不再以 50 MB 为基础拆卷。
- **超出大小不再往会话发报错**：`_send_file` 返回 `ok` / `oversize` / `failed`；`oversize` 文件只写日志并保留到 `failed/`，不向会话发送“文件过大 / 发送失败”提示；非大小原因的发送失败仍保留原有提示。
- 新增 `render_pdf_jpeg`、`build_pdfs_adaptive` 及自适应压缩、自动选档、拆卷回退、日志记录、JPEG 封装真实用例，共 6 项新测试；测试总数 120 项通过，`ruff check` 无告警。

## v1.4.1 — 2026-12-18

修复拆卷后的单卷仍可能超过 base64 内联上限、导致 PDF 发不出去的问题：

- **单卷上限钳制到发送上限**：`pdf_max_mb` / `archive_max_mb` 超过 `48` 或填 `0`（不限制）一律按 48 MB 处理，再按页对半拆卷，保证每卷都能通过 `base64://` 送达（之前默认 50 MB，拆出的 49.3 MB / 48.0 MB PDF 会被跳过并发送失败）。
- **默认单卷上限改为 40 MB**（`pdf_max_mb`、`archive_max_mb`）：留出余量，避免 JPG/WebP 等等原图打包后卡在 48 MB 边缘；例如 36 页 ~97 MB 的无损 PDF 会拆成 4 卷 ~24 MB 发送。
- **单卷仍超限时提前警告**：单页本身超过 48 MB 无法再拆时，日志提示「单卷仍超过发送上限」；发送失败回复里也会说明 48 MB 内联上限、建议调低单卷上限或改为逐张发图。
- 更新 `/jmhelp`、`/picahelp` 中的单卷上限说明（显示实际不超过 48 MB）；README 补充 PDF 体积大于压缩包的原因（WebP 原图直接打包 vs PDF 无损封装）。
- 测试 114 项全部通过。

## v1.4.0 — 2026-12-18

新增插件配置项（仅 AstrBot 插件设置可改，不提供对话命令），可自由组合发送内容与加密方式：

- **发送类型可组合**：`delivery.send_images`（图片）、`delivery.send_pdf`（PDF）、`delivery.send_archive`（压缩包）分别开关；新增 `delivery.merge_images` 控制图片合并转发（开）或逐张发送（关）。
- **压缩包**：新增 ZIP / 7z 输出（`delivery.archive_format`，默认 zip），按 `delivery.archive_max_mb`（默认 50 MB）自动拆分多卷；ZIP 加密用 AES-256（pyzipper），7z 用 AES-256（py7zr）。
- **加密**：`security.encrypt_pdf`、`security.encrypt_archive` 分别开启 PDF（pypdf AES-256）与压缩包加密。
- **密码来源**（`security.password_source`）：固定密码、随机生成、开放 API 句子、当天日期星期。
  - 固定密码：`fixed_password`（留空自动回退随机）。
  - 随机密码：`random_length`、`random_digits`、`random_lowercase`、`random_uppercase`、`random_symbols`、`random_symbol_chars`、`random_chinese`、`chinese_source`（常用汉字 / 千字文 / 百家姓 / 自定义）、`chinese_custom_chars`。
  - 开放 API 句子：`sentence_api_url`（默认一言 API）、`sentence_max_length`、`sentence_keep_punctuation`，失败自动回退随机密码。
  - 日期星期：`date_password_format` 支持 `{yyyy}` `{mm}` `{dd}` `{date}` `{hour}` `{minute}` `{second}` `{time}` `{weekday}` `{weekday_num}`，默认生成如 `20261218星期五`。
- **密码随文件发送**：`security.password_send_mode` 可选文字 / 图片 / 文字+图片；图片为白底黑字 PNG，系统缺少中文字体时自动回退文字；密码绝不写入日志。
- **名称隐藏**：`security.encrypt_names` 开启后 PDF 与压缩包使用随机文件名（不含作品名/号码），PDF 元数据清空，7z 额外加密内部文件名（ZIP 格式限制无法隐藏内部条目名）。
- 输出编排抽取为共享模块 `jm/packaging.py`，JM 与哔咔共用；新增 `jm/passwords.py`、`jm/archives.py`、`jm/password_image.py`。
- `/jmhelp`、`/picahelp` 显示发送内容、各文件类型、加密与密码发送方式摘要，并注明这些设置只能在插件配置中修改。
- 新增依赖：`pypdf>=5.0.0`、`cryptography>=3.1`、`pyzipper>=0.3.6`、`py7zr>=0.22.0`。
- 测试 111 项，新增密码生成、密码图片、PDF / ZIP / 7z 加密、名称隐藏、输出编排与服务层集成用例。

## v1.3.0 — 2026-12-18

- 移除合并转发图片的缩略图压缩：图片一律发送下载到的原图，不再降画质。
- 新增 `delivery.forward_max_mb`（默认 3 MB，0 为不限制）：单条合并转发的原图总大小上限。超过上限自动拆成多条合并转发；单张原图本身超限时单独一条发送。与 `pages_per_forward` 共同约束，任一超限即拆条。
- `/jmhelp`、`/picahelp` 的合并转发一栏改为显示「每条最多 N 页 / 原图上限 X MB」。
- 测试 71 项（移除缩略图转换用例，新增按体积拆条用例）。

## v1.2.0 — 2026-12-17

接入哔咔（Picacomic），并修复合并转发与 PDF 发送在跨容器 / 大图场景下的失败：

- 新增哔咔数据源：`/pica <关键词>` 搜索作品、`/pica <24 位 ID>` 下载整本、`/pica <分享链接>` 自动识别 ID；私聊可直接发送 24 位作品 ID；`/picahelp` 查看配置。
- 哔咔配置分组：`pica.account`、`pica.password`、`pica.proxy_url`（独立代理，不沿用 JM 代理）；token 自动缓存、过期自动重登，密码不写日志。
- 合并转发前统一生成缩略图：宽度超过 1080 的图片等比缩小并转成 JPEG，单条 base64 体积显著降低，减少 QQ 回执超时（retcode 100）；PDF 仍使用原图不受影响。
- PDF 发送失败时增加 `base64://` 兜底：页面文件消息段和本地路径上传都失败时，直接把文件以 base64 交给 OneBot 上传接口；超过 48MB 不内联并保留文件到 `failed/`。
- PDF 发送失败提示补充 `callback_api_base` 配置说明：NapCat 与 AstrBot 不在同一容器 / 主机时，设置后 AstrBot 会生成 HTTP 下载链接。
- 测试 74 项，新增哔咔签名 / 登录态 / 服务层与缩略图转换用例。

## v1.1.0 — 2026-12-17

综合同类插件的常用能力：

- 新增 `network.cookies`：解析 `k=v; k2=v2` 的登录 Cookie，供仅登录可见的作品使用（不写日志）。
- 新增 `network.timeout`（请求超时，默认 20 秒）与 `network.photo_threads`（章节并发，默认 2）。
- 新增 `basic.max_concurrent`（同时处理的漫画数，默认 1）：超出名额的请求先提示「已排队」，轮到自动开始。
- 新增 `advanced.stale_hours`（默认 24）：每次开始下载前清理 work 下过期的遗留任务目录。
- 生成的 PDF 增加合法性校验（`%PDF-` 文件头 + 最小 1KB），坏文件按生成失败处理。
- 支持 `/jm123456` 这类前缀与号码之间没有空格的写法。
- `/jmhelp` 显示 Cookie 是否已配置、同时下载数量。

## v1.0.0 — 2026-12-16

首个版本。

- `/jm 号码`（别名 `/禁漫`）查询并下载；私聊可直接发送纯数字号码。
- 先回复名称 / 作者 / 章节 / 页数，再用 QQ 合并转发发送图片。
- 图片合成 PDF 后作为文件单独发送；超过 `pdf_max_mb` 自动按页对半拆卷。
- 网络设置：`client_impl`（默认 html）、`proxy_url`、`domain_list`、并发数与重试次数。
- `/jmhelp` 查看配置，`/jmnet` 做网络自检并给出是否需要代理的结论。
- 访问白名单、单本页数上限、保留临时文件等开关。
