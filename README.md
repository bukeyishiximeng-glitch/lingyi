# 聆译 · 游戏内实时语音翻译

聆译是面向 Windows 10/11 的游戏与语音聊天翻译工具。0.6.3 版支持中英双向离线翻译、悬浮字幕和 Kokoro 本地语音播报。

- **听懂对方**：采集整机或指定应用的声音，实时显示原文和译文，可选语音播报。
- **让对方听懂你**：在「我的声音」开启我方播报，按住说话键录入语音，通过虚拟麦克风将译文送到游戏或语音软件。
- **下载便携版**：在仓库的 Releases 页面下载 `LingYi-0.6.3-win64.zip`，解压整个文件夹后运行 `LingYi.exe`。我方播报需要虚拟音频设备，可在「设置 → 声音」按需安装 VB-CABLE。

便携版的详细步骤见[使用说明](docs/package-readme.md)，依赖和第三方组件见[第三方声明](THIRD_PARTY_NOTICES.md)。

### 界面预览

![主界面](docs/images/home.png)

![悬浮字幕](docs/images/overlay.png)

![音色库](docs/images/voices.png)

截图使用示例数据。声音设置和完整项目架构分别见 `docs/images/settings.png` 与 `docs/images/architecture.png`。

## 功能与实现

“聆译”（聆听 + 翻译）是 Windows 10/11 的离线/在线可选桌面语音翻译工具。当前已实现开发大纲的阶段 0、阶段 1、阶段 2 实时字幕、阶段 3 翻译语音播放、阶段 4 基于现有虚拟音频设备的反向语音翻译，并已进入阶段 5 发布与驱动评估：

- 枚举输入、输出和 WASAPI loopback 设备
- 录制固定时长 WAV
- 播放 WAV
- 设备格式选择和错误不崩溃的命令行入口
- 固定 WAV 的 faster-whisper 离线 ASR
- Argos Translate 中英双向离线翻译
- 空白音频过滤和逐句状态输出
- 声音来源选择：系统全部声音或单个软件进程树
- 百度 / 火山引擎在线翻译（可选，失败可回退本地 Argos）
- 实时链路：实时采集 → VAD 切句 → 有界队列 → ASR → 翻译 → 字幕
- 翻译语音播放：翻译文本 → Windows 本地离线 TTS → 有界队列 → 指定输出设备
- 播报失败不影响字幕；整机音频模式下播报期间暂停采集，避免回声循环
- 反向语音翻译：配置说话按键后按住 → 我方麦克风 → ASR → 翻译 → TTS → 已有虚拟麦克风播放端
- GPU 加速：检测到可用 CUDA/cuDNN 时自动使用 GPU Whisper，不可用时回退 CPU INT8
- 中文识别升级：默认使用 faster-whisper `small`，不使用会混入字幕的固定提示词
- 本地翻译加速：轻量 Argos CTranslate2 直连翻译、后台双向预热、Whisper 去除重复内层 VAD
- 低延迟默认值：静音切句 400ms、30ms 音频块、25ms 界面事件刷新
- 本地神经音色：中文/英文译文共用同一个“译文音色”选择，可点击“试听”；切换后下一句立即生效
- 内置音色库：可下载 Kokoro v1.0 扩展音色包，或导入从 GitHub/HuggingFace 下载的 Kokoro 兼容 ZIP 音色包到本地
- 本地历史记录：每次从“开始翻译”到“停止会话”保存为一条会话记录，包含原文、译文和说话方
- 桌面主界面：由 Windows WebView2 直接渲染本地网页界面，与设计演示版共用同一套页面、样式和动效，并通过本地桥接控制真实设备、翻译、音色和历史功能
- 悬浮字幕窗：置顶、半透明、点击穿透；顶部点阵移动，四角缩放，右上角设置，可在界面中开关
- 窗口标题栏与主界面统一为浅色风格

虚拟音频驱动已完成方案评估，并已提供阶段 5 的 `release-check` 自动检查；正式可分发驱动的签名、安装包和干净测试机兼容性测试仍受证书与微软签名账号阻塞，详见 `docs/release-readiness.md` 和 `docs/virtual-audio-driver-plan.md`。底部悬浮语言栏的完整控制也尚未完成。

## 环境

- Windows 11 已验证；Windows 10/11 是目标平台
- Python 3.14 64 位
- 虚拟环境、录音和本地模型存放在项目目录下

在项目根目录安装依赖（包括 ASR 和翻译运行库）：

```powershell
.\scripts\setup.ps1
```

准备本地模型、语言包和音色模型。下载只在以下显式命令中发生，运行时不联网：

```powershell
.\.venv\Scripts\python.exe -m app.main prepare-whisper --model-name small
.\.venv\Scripts\python.exe -m app.main prepare-translation
.\.venv\Scripts\python.exe -m app.main prepare-voices
```

`prepare-voices` 会下载 Kokoro v1.1 多语言本地神经语音模型（Apache-2.0）到
`models\kokoro-v1_1`。不运行该命令时仍可回退到 Windows 系统语音，但默认的神经
音色不可用。

## 阶段 0 使用

列出设备：

```powershell
.\.venv\Scripts\python.exe -m app.main list-devices
```

录制默认输出设备的 WASAPI loopback 30 秒：

```powershell
.\.venv\Scripts\python.exe -m app.main record --source loopback
```

录制麦克风 30 秒：

```powershell
.\.venv\Scripts\python.exe -m app.main record --source microphone
```

也可以通过 `--device-index` 选择 `list-devices` 输出的设备，并通过 `--duration` 和 `--output` 调整测试参数。录音是用户主动执行的本地测试，默认不上传音频；录音文件会写入项目的 `recordings` 目录。

播放测试录音：

```powershell
.\.venv\Scripts\python.exe -m app.main play
```

## 声音来源选择

列出“全部声音”和当前有音频会话的软件：

```powershell
.\.venv\Scripts\python.exe -m app.main list-sources
```

从系统全部声音录制 30 秒（16 kHz 单声道 WAV）：

```powershell
.\.venv\Scripts\python.exe -m app.main record-source --source system --duration 30
```

从某个软件进程树录制，先用 `list-sources` 找到它的 PID：

```powershell
.\.venv\Scripts\python.exe -m app.main record-source --source application --pid 7864 --duration 30
```

单软件采集使用 Windows Process Loopback，需要 Windows 10 build 20348 及以上。软件重启后 PID 会变化，需要重新发现；这类应用也受 DRM 或反作弊环境限制。

## 阶段 1 使用

将自己的英文测试音频放在项目根目录，命名为 `sample.wav`，然后识别并翻译：

```powershell
.\.venv\Scripts\python.exe -m app.main transcribe `
  .\sample.wav `
  --source-language en `
  --target-language zh
```

## Demo

一条命令跑通「音频 → 识别 → 翻译 → 置顶半透明字幕窗」：

```powershell
.\.venv\Scripts\python.exe -m app.main demo .\sample.wav
```

传入一段英文 WAV（例如 `sample.wav`），识别后翻译成中文并弹出字幕窗（8 秒后自动关闭）。不想弹窗可加 `--no-window`。也可以实时采集系统声音或某个软件再翻译：

```powershell
.\.venv\Scripts\python.exe -m app.main demo --capture system --duration 6 --target-language zh
```

```powershell
.\.venv\Scripts\python.exe -m app.main demo --capture application --pid 7864 --duration 6 --target-language zh
```

字幕窗使用 Python 自带的 tkinter，先用于演示；正式阶段 2 的界面再迁移到大纲指定的 PySide6。

在线翻译需要用户自己配置密钥。百度使用 App Key 和 Secret Key：

```powershell
$env:BAIDU_TRANSLATE_API_KEY = '你的百度API Key'
$env:BAIDU_TRANSLATE_SECRET_KEY = '你的百度Secret Key'
.\.venv\Scripts\python.exe -m app.main transcribe .\sample.wav --source-language en --target-language zh --translator baidu --fallback-offline
```

火山引擎使用新版 API Key：

```powershell
$env:VOLC_TRANSLATE_API_KEY = '你的火山API Key'
.\.venv\Scripts\python.exe -m app.main transcribe .\sample.wav --source-language en --target-language zh --translator volc --fallback-offline
```

`--fallback-offline` 表示线上服务失败时回退到本地 Argos；不加该选项时，线上失败会直接报告错误。真实密钥不应写入代码或提交 GitHub。

在线翻译请求默认超时为 3 秒，避免网络异常时长时间等待；本地 Argos 仍是默认的离线翻译链路。

桌面设置中也可以填写在线翻译 API 密钥：

1. 百度翻译：在百度智能云控制台进入“翻译”产品并创建应用，获取 API Key 和 Secret Key；在设置中选择“百度翻译（在线）”，填写两个字段并点击“保存 API 密钥”。
2. 火山引擎：在火山引擎控制台进入“语音技术”并创建机器翻译 / 语音翻译应用，获取 API Key；在设置中选择“火山引擎（在线）”，填写 API Key 并保存。
3. 密钥只保存到项目目录 `config/app_settings.json`，该文件已加入 `.gitignore`，不会提交到 GitHub。

当前默认使用 `small` 模型并自动尝试 CUDA `float16`，不可用时回退 CPU INT8。模型保存在项目的 `models` 目录。`small` 相比 `base` 中文识别更稳定。识别时不注入固定提示词，避免提示内容出现在字幕中。

## 阶段 2 使用

打开桌面主界面（接近最终版本，已去掉“语音变声”和“声音工坊”）：

```powershell
.\.venv\Scripts\python.exe -m app.main gui
```

也可以直接双击项目目录里的 `start_gui.bat` 启动，不需要手动切盘符。

界面说明：

- 左侧：实时翻译 / 音色库 / 历史记录；左下角：输入设备、设置（使用系统线性图标）
- 中间：我的语言、对方语言、扬声器来源（“整机音频 / 选择应用”按钮）、对方语音播报、开始/暂停/停止；选择应用会打开带应用图标的应用选择页
- 我方语音：我方字幕、按键说话（可自定义全局按键，按住说话、松开翻译并输出到虚拟麦克风）；内置“测试麦克风”和实时音量条，识别出的我方原文会先显示在预览字幕中，翻译完成后再补译文
- 右侧：原文和译文对话字幕区
- 悬浮字幕：开启后桌面立即显示半透明双栏字幕或预览，中间竖线分隔对方和我方；长文本自动换行并适配字号；右上角齿轮可开启“对方只显示译文（隐藏原文）”、调整颜色/透明度/字体/位置与显示内容；顶部中间点阵可移动，四个角可拖动缩放
- 底部悬浮语言栏：等待参考图后实现
- 设置：选择我方输入麦克风、对方语音播报输出设备、虚拟麦克风输出设备、翻译服务和百度/火山 API Key；“关于”包含说明书与注意事项，“使用说明”提供虚拟声卡安装引导
- 历史记录：主界面左侧入口，按每次“开始翻译 → 停止会话”展示一次会话，数据保存在本地 `config/history.json`

命令行实时模式：

```powershell
.\.venv\Scripts\python.exe -m app.main live --source system --target-language zh
```

用 WAV 按实时节奏模拟输入（测试用）：

```powershell
.\.venv\Scripts\python.exe -m app.main live --input .\sample.wav --source-language en --target-language zh
```

队列有界（默认容量 2），消费跟不上时丢弃最旧片段并统计；关闭/停止后会释放音频设备。

## 阶段 3 使用

语音播报默认关闭。在主界面“对方说的话”区域勾选“对方语音播报（本机播放译文）”，然后点击开始翻译即可。

在左下角设置页的“语音播报输出设备”中可以选择耳机或扬声器；默认使用系统默认输出设备。

- 默认音色使用本地 Kokoro 神经语音（离线），点击左侧“音色库”页面，在左上“译文音色”面板查看当前音色，并在右侧名称网格中选择和试听；也可以切回 Windows 系统语音。
- 播报按句顺序串行执行，队列容量为 2；处理不过来时会丢弃最旧的待播句，避免连续讲话重叠成无法理解的语音。
- 播报只使用当前字幕对应的译文；TTS 失败时只在会话区记录“语音播报失败”，字幕和识别链路继续工作。
- “整机音频”采集模式下，播报期间会暂停采集并清空当前分段，避免播报声被 loopback 再次识别造成循环；选择单个软件时不会暂停采集。
- 建议把语音播报输出设备与游戏声音设备错开（例如游戏走扬声器、播报走耳机），进一步降低回声风险。

Kokoro 模型与 sherpa-onnx 运行时均为 Apache-2.0，适合后续商用；许可证记录见 `THIRD_PARTY_NOTICES.md`。

## 阶段 4 使用

我方播报使用 Windows 中已安装的虚拟音频设备。虚拟音频设备通常同时提供：

- 播放端：例如 `CABLE Input (VB-Audio Virtual Cable)`
- 麦克风端：例如 `CABLE Output (VB-Audio Virtual Cable)`

打开“设置 → 声音”可检查当前虚拟端点。已有可用虚拟音频设备时可以直接选用；
需要安装时，点击“安装 VB-CABLE”打开随附的 VB-Audio 官方安装程序，安装完成后
重启 Windows，再回到聆译重新检测。VB-CABLE 是 Donationware，欢迎自愿支持作者。

使用步骤：

1. 点左下角设置，确认“虚拟麦克风输出设备”已选中虚拟音频设备的播放端（检测到虚拟设备时会自动选中）。
2. 设置页会显示它匹配到的输入设备名称；在游戏或语音软件里把该输入设备选为麦克风。
3. 在主界面“说话按键”点击设置按键并按下想要的键位；然后勾选“按键说话（我方语音翻译）”，再点击“开始翻译”。未设置按键时不会开启麦克风收音。
4. 按住所设置的按键说话，松开后立即切句并识别翻译，译文会发送到所选虚拟麦克风。

如果无法确认麦克风是否工作，点击“我方语音（麦克风）”下方的“测试麦克风”：状态会显示“检测到声音 / 未检测到明显声音”，下方的音量条会随声音变化。若显示“正在测试麦克风，请说话…”但没有绿色音量条，请检查输入设备是否选错或被系统静音。

行为说明：

- 只有按住所设置的说话按键时才把我方语音送入识别；松开后会立刻结束当前分段，不等待 400ms 的静音判断。
- 我方播报按句串行队列输出，不与我方下一句 PTT 重叠；关闭“按键说话”或“停止会话”会立即停止当前播放并清除待播句。
- 我方麦克风链路在未按住说话按键时保持暂停，不会继续把上一句发送到虚拟麦克风。
- 如果虚拟音频设备或控制面板开启了本地监听，请在驱动里关闭监听，避免虚拟输出回灌到物理麦克风形成回声。
- 我方播报与对方语音播报建议选择不同输出设备；如果选择同一设备，程序会在开始前提示并阻止会话。

## 低延迟与 GPU 加速

阶段 4 同时调整了默认延迟参数：静音切句从 650ms 降到 400ms，音频采集块从 100ms 降到 30ms，界面事件轮询从 100ms 降到 25ms；这减少了“说完等字幕”的固定延迟和界面刷新延迟。

本地翻译进一步做了三项优化：

- Argos 直接使用本地 CTranslate2 模型与 SentencePiece 分词，绕开会拖慢首句的 Stanza 句法分词器；
- 应用启动后在后台预热中英双向翻译和 Whisper 模型，点击“开始翻译”时不再等待模型首次加载；
- Whisper 关闭与外部切句 VAD 重复的内层 Silero VAD，并关闭不需要的时间戳输出。

当前机器实测：轻量 Argos 首次冷启动翻译约 0.27 秒（原来约 5.9 秒），后续每句约 0.03 秒；`small` Whisper GPU 每句约 0.15–0.35 秒，相比 `base` 简体中文结果更稳定。`medium` 在 6GB 显存上也能运行，但耗时约 0.3–0.6 秒/句且本次测试没有更准确，因此没有设为默认。实际延迟仍受音频长度、GPU、CPU 和网络 API 状态影响。

如果本机有 NVIDIA GPU，可在项目虚拟环境内安装 CUDA 12 运行库以启用 GPU Whisper：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-gpu.txt
```

程序启动会话时会自动尝试 `CUDA float16`；如果 GPU 或运行库不可用，会自动回退到 CPU INT8，不会中断翻译。GPU 的第一次模型初始化会比 CPU 慢几秒，但之后的逐句识别会明显更快。当前机器已经验证 RTX 3060 Laptop GPU 可用。

## 音色选择

“音色库”位于左侧导航“实时翻译”和“历史记录”之间，采用左侧当前音色与音色包、右侧音色名称网格的布局：

- 音色库使用同一个“译文音色”入口，不再分中文/英文两套设置。
- 默认 `自动双语（推荐）`：中文译文使用「中文 · 女声 1」，英文译文使用「英文 · Sol」。仍可手动选择其他音色。
- 内置 Kokoro 音色会加载 `pipeline/kokoro-game-lexicon.txt` 中的补充发音，覆盖 `enemies`、`teammates`、`flashbang` 等报点词。
- 音色列表中保留 `系统语音（按语言自动）`，选择后由 Windows 根据目标语言自动挑选对应系统音色。
- 右侧音色选择只显示名称，不显示头像；点击名称立即试听，点击“确认选择”后从下一句译文开始生效。
- “试听当前音色”按钮使用混合中英文试听句，播放到“语音播报输出设备”，不会写入虚拟麦克风；再次点击试听会停止上一段试听。
- 音色库左侧的“音色包与导入”可下载免费的 Apache-2.0 扩展音色包，也可以导入本地 Kokoro 兼容 ZIP。

切换后从下一句译文开始生效。所有 Kokoro 音色都在本地运行。

内置音色库当前提供：

- **Kokoro v1.0 扩展音色包**：Apache-2.0，约 376 MB，下载后增加 4 个中文音色和 6 个英文音色（音色名在列表中以“扩展 · ”开头）。
- **导入本地音色包**：选择从 GitHub 或 HuggingFace 下载的 Kokoro 兼容 ZIP；压缩包需要包含 `model.onnx`、`voices.bin`、`tokens.txt`、`lexicon-us-en.txt`、`lexicon-gb-en.txt`、`lexicon-zh.txt`。软件会校验文件、读取说话人列表并保存到 `models/voices`，随后可直接在音色名称网格中使用。导入第三方音色包前请自行确认其许可证。

音色方案调研过的项目包括：

- Kokoro-82M-v1.1-zh + sherpa-onnx：模型和运行时均为 Apache-2.0，中文有 100 个音色可选空间，英文有 3 个音色；当前采用。
- MeloTTS：MIT，已下载测试，当前中英文清晰度不如 Kokoro，未纳入主包。
- Piper：离线更快，但引擎是 GPL-3.0-or-later，且官方声音库中不少中文音色的数据集许可不明确或限制非商业用途；为降低商用时版权风险，不作为当前默认方案。
- kokoro-onnx：MIT 包装层，但中英文模型需要额外适配；本项目直接采用兼容 ONNX 的 sherpa-onnx 运行时。

应用从 Kokoro v1.1 的 103 个内置说话人中精选 7 个中文音色（4 女、3 男）和 3 个英文音色提供选择；下载扩展包后再增加 4 个中文音色和 6 个英文音色。若后续需要暴露全部 100 个中文音色，只需调整 `pipeline/voices.py` 的音色目录。

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

单元测试不访问真实音频设备；真实设备验收需要用户主动执行上面的录音和播放命令。

## Windows 便携版打包

发布构建依赖只记录在 `requirements-build.txt`，安装到项目虚拟环境后运行：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
powershell -ExecutionPolicy Bypass -File .\scripts\build_release.ps1
```

脚本会生成 `dist\LingYi-0.6.3-win64\LingYi\LingYi.exe` 和 `dist\LingYi-0.6.3-win64.zip`。
发布包只包含 `faster-whisper small`、Argos 和 Kokoro 基础模型，不包含扩展音色包、
`config\app_settings.json`、`config\history.json`、`.env` 或任何用户 API 密钥。

## 阶段 5：发布检查（进行中）

在阶段 5 中，先运行发布前检查确认当前机器和打包素材是否齐全：

```powershell
.\.venv\Scripts\python.exe -m app.main release-check
```

检查会列出 Windows 版本、Python 架构、核心依赖、所在磁盘可用空间、离线模型、
GPU/CUDA、音频设备、虚拟音频端点、代码签名工具和打包工具。当前本机已验证
本机已有虚拟音频端点可识别；签名证书、微软签名账号、正式驱动和安装包仍
待具备后完成。完整验收项见 `docs/release-readiness.md`。

## 方案记录

阶段 0 采用 [PyAudioWPatch](https://github.com/s0d3s/PyAudioWPatch)。声音来源选择采用 [capture-system-or-process-audio](https://github.com/s0d3s/capture-system-or-process-audio)（MIT/Apache-2.0 双许可）。阶段 1 采用 [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 和 [Argos Translate](https://github.com/argosopentech/argos-translate)。`faster-whisper==1.2.1` 与 PyAV 19 存在已知兼容问题，因此依赖固定为 `av==18.1.1`；相关背景见 [上游 issue](https://github.com/SYSTRAN/faster-whisper/issues/1589)。

阶段 3 最初采用 Windows 自带离线 SAPI 语音；音色增强后默认改用 Kokoro 本地神经语音，SAPI 保留为回退和额外系统音色。Kokoro 模型（Apache-2.0）、sherpa-onnx（Apache-2.0）和 NVIDIA 可选运行库的许可证记录见 `THIRD_PARTY_NOTICES.md`。

阶段 4 采用 `virtual_audio/routing.py` 对现有 Windows 音频端点做匹配；当前虚拟路由依赖用户电脑上已经安装的虚拟音频设备。CUDA 运行库作为 `requirements-gpu.txt` 的可选依赖放在项目虚拟环境中，不写系统盘。自建可分发驱动的签名限制和后续方案见 `docs/virtual-audio-driver-plan.md`。
