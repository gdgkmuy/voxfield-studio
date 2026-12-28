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
