# 声域 VOXFIELD Studio

直接打开 `index.html` 或部署到 GitHub Pages（main 分支根目录）。所有工程逻辑在单个 HTML 文件内，无需构建、注册账号或服务端才能打开。

- 无密钥：浏览器系统语音（仅播放）、meSpeak/eSpeak（可生成 WAV）、Piper Neural TTS（中文华言及多语种模型，首次下载）、Kokoro 英语（模型首次下载）、Meta MMS（模型首次下载，CC BY-NC 4.0 非商业）。
- 官方 API：Azure、科大讯飞、腾讯云、百度智能云、阿里云 NLS、MiniMax、Google Cloud、ElevenLabs、OpenAI、Deepgram、Cartesia；自定义 OpenAI 兼容端点。云端需要自己的授权凭据；某些 API 不允许浏览器 CORS，需要自建安全后端。密钥仅放在当前页面内存中，不持久化，不写入工程文件。实际免费额度和成本按厂家官方套餐。
- 多段脚本、每段独立音色和引擎、词典、字幕、音色搜索收藏、音频生成和历史、时间序列、拼接和真实分段时长 SRT、WAV 16-bit PCM、MP3 编码、ZIP 分段工程打包及采样率转换、DSP 滤波和混响、裁剪、静音修整、背景音混音、浏览器语音识别。
- 目录中列有其他厂商的官方文档，其条目不是已连接的可用引擎。
- 第三方依赖按需从 CDN 加载。网络可能影响模型下载；系统语音依设备而异。eSpeak/meSpeak 由上游 GPL 项目提供，Kokoro 模型、MMS 模型遵循各自许可证。使用厂商音色请遵照服务条款与合法授权。
- 云端密钥不要放入 GitHub 仓库；公开站点的客户端无法隐藏共享 API 密钥。建议设置账户限额、最小权限、浏览器来源限制，并在生产环境使用自己的服务端。

Piper 音色目录来自 [diffusionstudio/piper-voices](https://huggingface.co/diffusionstudio/piper-voices) 并与浏览器适配器支持 ID 交叉核对。各模型许可证请查看其 MODEL_CARD。

## 官方免密钥体验
新增官方体验中心：微软 Speech Studio、腾讯云语音体验中心与 TRTC 文档所指向 Flow TTS、讯飞 AI 百宝箱、百度产品体验、阿里云与 CosyVoice 模型页。用户可复制文稿、打开厂商页面、在厂商允许的条件下获取音频，再将音频直接导入工程对应分段，完成混音和导出。需注意，官方网页可能要求登录或消耗额度，本站不调用未经授权的内部接口。浏览器提供的微软系统语音可直接选择朗读，是否有自然语音取决于设备与浏览器；不能用 Web Speech 直接下载声音。新工程默认 Piper 华言普通话神经音色。

## 第三方免费公共云（非厂商官方 API）
- LibreTTS：公开文档 https://github.com/LibreSpark/LibreTTS#api-说明；公开服务 https://libretts.is-an.org/api/tts。2026-12-29 实测晓晓、云希返回真实 MP3，无 API Key，允许网页跨域；服务公布目录 1042 条（包括不同模型，非全部逐一验证）。
- SpeechSter / FreeApi.Pro：公开文档 https://freeapi.pro/speech。晓晓实测返回真实 MP3，支持跨域。公布的 583 个条目有近似/语言/默认映射；本项目仅将 298 个去重后精确匹配的微软发音人列入，不冒充独立真实音色。
- 慕名 API：公开文档 https://xiaoapi.cn/detail/25，公开接口 https://xiaoapi.cn/v1/zs_tts.php，公布讯飞、百度音色。两种音源均实测未生成音频，因此明确标为实验/当前异常，不默认启用，保留手动调用适配器，仅对服务恢复后的有效音频解码。
- 第三方服务可能限制或停止服务，文本直接发送至所选第三方，不要输入敏感信息。不会自动切换到别的公共服务或偷偷重试。保留本地模型与正式 API。

## 2026-12-29 第二轮公共接口排查
- 阿里通义 Qwen3-TTS 官方开源模型演示（https://huggingface.co/spaces/Qwen/Qwen3-TTS）：公开 Gradio 队列 API，9 个预设音色；实际匿名获得 24kHz、2.46 秒 PCM WAV，支持 GitHub Pages 跨域。不等同于商业云音色；共享 GPU 额度有限。
- Abena AI（https://github.com/abenaai/abena-ai-api）：公布 29 个音色，匿名短句获得 22.05kHz PCM WAV，允许跨域。游客字符额度有限，支持手动短句合成。
- 共享演示禁止批量调用，不自动拆句、不自动重试、不绕过额度，不使用隐蔽网页接口。
- 网页「官方免密钥体验」增加可核对来源的排查记录，明确标明讯飞、百度、万象、PaddleSpeech、阿里 49 音色云端演示、腾讯 AuK、MesmerTools 等的鉴权、错误或跨域限制。未返回音频的服务不计为已验证可用，不能保证全网无遗漏。

## 2026-12-29 讯飞专项新增：松鼠公共 API
- 文档：https://code.szfx.top/api/xftts.html 。松鼠 API 公开提供无需密钥的讯飞在线语音合成接口，列出小燕、许久、小萍、小婧、许小宝五个普通话音色。匿名请求小燕生成 2.556 秒、16 kHz 的真实 MP3，接口 JSON 与音频均允许 CORS。不是讯飞官方商业 API；其他发音人以实际返回为准。共享资源保守限制手动短句，音量及语速可在声域处理，未公开的原生音调参数不调用。

## 2026-12-29 百度专项新增：电子导盲犬 WebSpeech
- 文档：https://www.eguidedog.net/cn/WebSpeech_cn.php 。公共服务器为非商业网站提供有限量免费服务；商业及政府网站须按项目规定另行取得支持，百度/讯飞上游可能产生额外费用。仅集成文档和页面中列明的百度普通话女声与男声。
- 验证：女声 SAVEMP3 方式返回 2.016 秒 MP3；男声公开 JavaScript 库的 BASE64 JSONP 传输返回 1.980 秒 MP3；两者 16 kHz，实际波形非静音。原下载地址不提供 CORS，因此使用 WebSpeech 开发库明确实现的跨站 BASE64 回调方法，并在无同源权限的沙箱 iframe 中执行回调，主页面仅接收经过验证的 Base64 音频，不加载第三方脚本到主页面。用户单次手动短句，不自动分段或重复请求。

## 请求长度与 WebSpeech 音色更新（v9）
- 移除全局 160 字保护，分别规划请求：松鼠讯飞约 200 字/次（实测 197 字得到 48.7 秒 MP3）；电子导盲犬约 60 字/次（实测 60 字得到 14.4 秒 MP3，而 197 字由服务端显式拒绝）。按标点分段、串行合成、合并音频，单次工作站操作最多各 8 个公共请求；无并发、自动重试或额度绕过。
- Abena 按公开文档 500 字/次，Qwen 公共 GPU 单次保守使用 300 字，仍遵守共享额度及一次任务限制。
- “合成全部分段”仅生成尚未就绪的段落，复用已生成或导入的音频。公共服务按上述请求预算顺序处理。
- 电子导盲犬体验页公开 6 项音色全部导入：原百度男/女声；讯飞普通话、讯飞粤语小梅；Ekho 普通话、Ekho 粤语。2026-12-29 实测新增粤语两声均成功，其余两声分别返回免费额度已达上限及不支持。保留可见目录并标注状态，不伪造效果。未公开或被官网注释隐藏的音色不计入。

## jTTS 5.0.1 原生控制台（v10）
- 独立网页 jtts.html 与自行编写的 jtts-bridge.zip，主站有专用入口。对照原厂 JavaFastSynth 手册实现公开参数控件与 Windows JNI 桥接源代码；只发布自有代码，不公开分发原厂 DLL、安装器、音库、许可文件。
- 已核验原包：网络版约 22.65 MB，JavaFastSynth 0.38 MB（32 位 JNI），张楠 2.82 GB，定制铁路 0.99 GB。原厂安装手册要求许可与授权加密锁。GitHub Pages 不能运行 DLL/JNI；必须在已授权且兼容的 Windows 主机安装平台和音库，再连接本机桥接服务或受保护的 HTTPS 后端。
- 原生音库 ID、授权及真实音频要由已安装服务提供；未连接时界面明确标注，不能使用其他引擎假冒 jTTS。JS 语法、Python 参数验证、Java 源码与官方 JNI 接口联编已校验，未具备 Windows 原生环境和授权，真实合成尚未验证。

## Ubuntu/Wine 服务器 API 桥接与管理后台（2026-12-29）

服务器上已存在合法部署的 `/opt/jtts`（jTTS 5.0、张楠音库、Wine 前缀和授权注册表），QQ 机器人也在复用同一引擎。网站前端只部署在 GitHub Pages；服务器不再托管控制台网页，只运行独立的 jTTS API、SQLite 管理后台和 HTTPS 隧道：

- API 服务：`/opt/voxfield-jtts/voxfield_jtts_server.py`
- 管理后台模块：`/opt/voxfield-jtts/voxfield_jtts_admin.py`
- 配置、密钥、管理员密码和数据库：`/etc/voxfield-jtts/`
- SQLite 数据库：`/etc/voxfield-jtts/voxfield-jtts.db`（权限 600）
- systemd 服务：`voxfield-jtts.service` 与 `voxfield-jtts-ngrok.service`
- 服务器控制命令：`voxfield-jtts-ctl on|off|status|url|restart|token|admin-password|logs`
- NAT：外网 `11009/tcp` → 内网 `5598/tcp`（复用现有“jtts服务”映射，未改动其他 NAT 规则）
- 本机健康检查：`http://127.0.0.1:5598/healthz`
- 公网 HTTP 健康检查：`http://110.42.96.27:11009/healthz`
- HTTPS 入口：ngrok agent 仅把 `127.0.0.1:5598` 暴露为账号分配的固定 `*.ngrok-free.dev` / `*.ngrok-free.app` 域名；authtoken 保存在 `/etc/voxfield-jtts/ngrok.yml`，不写入仓库。

### jTTS 管理后台

管理后台路径为 `/admin`，当前公网地址：`https://quotable-debatable-balsamic.ngrok-free.dev/admin`。ngrok 免费版首次用浏览器打开时可能出现安全提示页，点击继续访问即可；页面内 API 请求会自动携带 `ngrok-skip-browser-warning: true`。

- 默认管理员用户名：`admin`。
- 初始管理员密码由服务器首次启动随机生成，只保存在 `/etc/voxfield-jtts/admin-password`（权限 600）；在服务器执行 `voxfield-jtts-ctl admin-password` 查看，不要写入仓库、截图或聊天记录。
- 支持管理员登录、会话 Cookie、CSRF 校验和管理员改密。
- 支持用户管理：创建、停用、删除用户，设置请求次数配额和字符数配额。
- 支持 API 密钥管理：为用户创建、停用、删除密钥；数据库只保存 SHA-256 哈希和前缀，完整密钥仅在创建成功时显示一次。
- 支持用量统计：请求次数、字符数、音频字节数、今日用量、最近调用记录、状态、错误信息、来源 IP 和任务 ID。
- 配额在提交合成任务前预留；任务完成后按实际文本字符数和音频字节数回写。超额请求返回 `429`，不会调用引擎。
- 旧的静态 Bearer Token 已自动迁移为 `github-pages` 用户下的 `legacy-server-token` 密钥，旧令牌仍可用于 API；可在后台停用或删除。

安全边界：

- 所有合成接口必须携带后台创建的 Bearer API 密钥；密钥只在创建时展示一次，数据库不保存明文。
- 仅允许 `https://gdgkmuy.github.io` 来源；校验 Host，限制请求体、文本长度、音频大小、单 IP 频率和全局串行任务数。
- 管理后台写操作要求管理员会话和 `X-CSRF-Token`；管理接口不接受普通 API 密钥代替管理员登录。
- 不使用 shell，不接受网页传入的服务器路径；Wine、引擎、音库和输出路径全部由服务端固定。临时 WAV 写入 `/dev/shm`，任务结束即删除。
- 新服务使用独立 systemd 沙箱和 `/opt/voxfield-jtts` 目录；不修改 QQ 机器人、远程控制台、`/opt/qqbot-server`、`/opt/rc` 或 `/opt/jtts` 中的引擎文件。
- 关闭功能：在服务器执行 `voxfield-jtts-ctl off`，会同时停止并取消 API 与 ngrok 隧道开机自启；重新开启执行 `voxfield-jtts-ctl on`。

GitHub Pages 是 HTTPS，浏览器会阻止它直接调用 `http://110.42.96.27:11009`。当前使用 ngrok 提供浏览器信任的 HTTPS API 入口；API 地址已内置在 `jtts.html` 中，页面不显示地址输入框。前端只要求使用者填写后台创建的 API 密钥，不能硬编码进公开前端。
