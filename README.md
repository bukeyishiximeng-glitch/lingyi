<div align="center">

<img src="web-demo/lingyi.svg" alt="聆译 LingYi Logo" width="80" />

# 聆译 · LingYi

**专为 Windows 游戏玩家打造的实时语音翻译与悬浮字幕工具**

支持 **中 / 英 / 日 / 韩 / 俄** 五语互译 · 纯离线可用 · 可选在线 API 增强 · 双向语音播报 · 点击穿透悬浮字幕

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0078D6?style=flat-square&logo=windows)](https://github.com/bukeyishiximeng-glitch/lingyi/releases)
[![Languages](https://img.shields.io/badge/Languages-ZH%20%7C%20EN%20%7C%20JA%20%7C%20KO%20%7C%20RU-177a43?style=flat-square)](#支持语言与音色库)
[![Releases](https://img.shields.io/github/v/release/bukeyishiximeng-glitch/lingyi?style=flat-square&color=0071ec)](https://github.com/bukeyishiximeng-glitch/lingyi/releases)
[![Tests](https://img.shields.io/badge/Unit%20Tests-96%20passing-177a43?style=flat-square)](#开发与测试)

[下载最新版本](https://github.com/bukeyishiximeng-glitch/lingyi/releases) · [快速上手](#快速上手) · [功能特性](#核心特性) · [音色与语言](#支持语言与音色库) · [打包构建](#打包与更新)

</div>

---

## 界面预览

![聆译主界面](docs/images/home.png)

| 音色库 | 悬浮字幕 | 设置 |
| :---: | :---: | :---: |
| ![音色库](docs/images/voices.png) | ![悬浮字幕](docs/images/overlay.png) | ![设置](docs/images/settings.png) |

---

## 核心特性

- **双向实时语音翻译**：
  - **对方语音**：采集整机音频或单个游戏/语音软件进程（WASAPI Process Loopback），实时输出译文字幕与语音播报。
  - **我方语音（按键说话）**：自定义全局 PTT 按键，按住说话、松开即刻切句翻译并输出至虚拟麦克风（兼容 VB-CABLE）。
- **低延迟与流畅体验**：
  - 向量化跨块高通降噪 + 平滑自适应底噪 VAD + Whisper 静音幻觉过滤。
  - 轻量 CTranslate2 直连离线翻译 + 短句 LRU 缓存 + 浮层字幕脏检查与二分字号拟合。
  - 自动探测 NVIDIA CUDA（`float16`），不可用时自动无缝回退 CPU `INT8`。
- **中 / 英 / 日 / 韩 / 俄 五语互译**：
  - 语音识别默认使用 `faster-whisper small`（原生支持多语种）。
  - 支持 **本地离线 Argos**（非英语言对自动英语中转，缺失包按需下载）与 **百度翻译 / 火山引擎在线翻译**（可选失败回退离线）。
- **可自定义悬浮字幕窗**：
  - 置顶、半透明、点击穿透、双栏显示（对方 / 我方），支持仅显示对方译文、自由调整颜色/字体/透明度/尺寸与位置。
- **双轨打包 & 智能增量更新**：
  - 提供 **离线完整版**（解压即用）与 **精简程序包**（`-Lite`，不含模型权重，大幅缩小下载体积）。
  - 内置 GitHub Releases 自动更新与 SHA-256 校验；本地已有核心模型时优先下载 `lite` 包并保留已有模型与自下语言包，更新速度显著提升。
- **隐私优先**：
  - 所有录音测试、历史记录（`config/history.json`）与 API 密钥（`config/app_settings.json`）均仅保存在本机，不会上传或提交至仓库。

---

## 支持语言与音色库

| 分组 | 默认 / 可选音色 | 说明 |
| :--- | :--- | :--- |
| **中文 (`zh`)** | Kokoro v1.1（7 音色） / Kokoro v1.0 扩展包 | Apache-2.0，纯离线低显存占用 |
| **英语 (`en`)** | Kokoro v1.1（3 音色） / v1.0 扩展包 / Supertonic 3 | 可独立绑定英语音色 |
| **日 / 韩 / 俄 (`ja`/`ko`/`ru`)** | Supertonic 3 多语种包（10 音色，一键通用） | ~145 MB 一包覆盖 31 语种（不含中文），CPU 实时率 0.16–0.20；可选下载 Piper 俄语女声包（Irina） |
| **在线增强（可选 · BYOK）** | 火山引擎 / 豆包 TTS v3 | 用户自填 API Key，单向流式 24 kHz 合成，失败/断网自动回退本地音色 |

> 在软件 **「音色」** 页中可按 **`中文 | 英语 | 日 / 韩 / 俄`** 三组分别绑定输出音色，并支持当前语言实时试听；**「设置 → 翻译服务」** 内置百度智能云 / 火山引擎控制台直达按钮，方便一键获取 API Key。

---

## 快速上手

### 方式一：下载便携版（推荐普通用户）

前往 [GitHub Releases](https://github.com/bukeyishiximeng-glitch/lingyi/releases) 下载最新版本：
- **`LingYi-<version>-win64.zip`**：离线完整版（内置 `faster-whisper small`、中英 Argos 与 Kokoro v1.1，解压即用）
- **`LingYi-<version>-win64-lite.zip`**：精简程序包（适合已安装过旧版且保留本地模型的用户快速升级）

解压后双击 `LingYi.exe` 即可启动。需要让队友听到你的译文语音时，在 **「设置 → 声音」** 中按引导安装/选用 [VB-CABLE](https://vb-audio.com/Cable/) 虚拟声卡即可。

### 方式二：从源码运行

环境要求：Windows 10/11 64 位、Python 3.14。

```powershell
# 1. 安装基础依赖
.\scripts\setup.ps1

# 2. 按需下载本地模型（运行时无需联网）
.\.venv\Scripts\python.exe -m app.main prepare-whisper --model-name small
.\.venv\Scripts\python.exe -m app.main prepare-translation --pairs en-zh,zh-en
.\.venv\Scripts\python.exe -m app.main prepare-voices

# 3. 可选：启用 NVIDIA GPU 加速（CUDA 12）
.\.venv\Scripts\python.exe -m pip install -r requirements-gpu.txt

# 4. 启动桌面界面（或直接双击 start_gui.bat）
.\.venv\Scripts\python.exe -m app.main gui
```

**常用命令行入口：**

```powershell
# 列出音频设备 / 可采集的软件进程
.\.venv\Scripts\python.exe -m app.main list-devices
.\.venv\Scripts\python.exe -m app.main list-sources

# 按需下载其他语言离线 Argos 包（非英语言对自动展开英语中转）
.\.venv\Scripts\python.exe -m app.main prepare-translation --pairs ja-zh,zh-ja

# 实时翻译命令行模式 / 固定音频识别翻译
.\.venv\Scripts\python.exe -m app.main live --source system --target-language zh
.\.venv\Scripts\python.exe -m app.main transcribe .\tests\fixtures\jfk.wav --source-language en --target-language zh

# 发布前环境自检
.\.venv\Scripts\python.exe -m app.main release-check
```

### 可选环境变量（在线翻译 / 火山 TTS v3）

也可直接在桌面 **「设置 → 翻译服务」** 中填写，仅保存于本地 `config/app_settings.json`：

```powershell
$env:BAIDU_TRANSLATE_API_KEY = "你的百度 API Key"
$env:BAIDU_TRANSLATE_SECRET_KEY = "你的百度 Secret Key"
$env:VOLC_TRANSLATE_API_KEY = "你的火山引擎 API Key"
$env:VOLC_TTS_API_KEY = "你的火山引擎 TTS Key（未填则复用上方火山 Key）"
```

---

## 系统架构

![架构图](docs/images/architecture.png)

```text
音频采集 (WASAPI Loopback / Process Loopback / 麦克风)
  → 向量化高通降噪 + 自适应底噪 VAD 切句
  → faster-whisper ASR (CUDA float16 / CPU INT8) + 静音幻觉过滤
  → 翻译引擎 (Argos CTranslate2 直连/中转 | 百度 | 火山) + 短句 LRU 缓存
  → 悬浮字幕 (WebView2 点击穿透) + 语音播报 (火山 TTS v3 / Kokoro / Supertonic 3 / SAPI)
```

---

## 打包与更新

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt

# 打离线完整版（dist\LingYi-<version>-win64.zip）
powershell -ExecutionPolicy Bypass -File .\scripts\build_release.ps1 -Version 0.7.0

# 打精简程序包（dist\LingYi-<version>-win64-lite.zip，不含 models/）
powershell -ExecutionPolicy Bypass -File .\scripts\build_release.ps1 -Version 0.7.0 -Lite
```

打包脚本自动排除 `config\app_settings.json`、`config\history.json`、`.env` 与任何用户密钥，并生成 `.sha256` 校验文件。

---

## 开发与测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

单元测试不访问真实音频设备与付费在线 API；当前全部 **96 项单元测试** 均已通过。

---

## 已知限制与路线图

- **单进程采集**：需要 Windows 10 build 20348+，且受部分游戏的 DRM / 反作弊策略限制。
- **虚拟音频驱动**：目前复用用户本机已安装的虚拟音频设备（如 VB-CABLE）；独立签名安装包与干净测试机兼容性检查见 `docs/release-readiness.md`。
- **下一步计划**：
  - 🎮 **游戏战术术语库**：针对 FPS / MOBA 报点短语（如 `cover left` → `架住左边`、`push B` → `冲 B 点`、`eco round` → `经济局`）提供可扩展替换表。
  - 📦 **在线精简版首次启动引导**：进一步简化首次下载模型体验。

---

## 开源组件与致谢

本项目集成或参考了以下开源项目，完整许可证清单见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)：

- [faster-whisper](https://github.com/SYSTRAN/faster-whisper)（语音识别）
- [Argos Translate](https://github.com/argosopentech/argos-translate) / [CTranslate2](https://github.com/OpenNMT/CTranslate2)（离线翻译）
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)（本地语音推理运行时，Apache-2.0）
- [Kokoro-82M](https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_1)（中英神经音色，Apache-2.0）
- [Supertonic 3](https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models)（多语种轻量化音色）
- [PyAudioWPatch](https://github.com/s0d3s/PyAudioWPatch) & [capture-system-or-process-audio](https://github.com/s0d3s/capture-system-or-process-audio)（音频采集）
