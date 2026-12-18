# 开源语音与虚拟音频方案调研

调研日期：2026-12-16

## 结论

1. **本地 TTS 继续使用 Kokoro + sherpa-onnx**：两者均为 Apache-2.0，
   CPU 推理快，当前 Python 3.14 和 Windows 便携包已验证可用。
2. **默认音色改为“自动双语（推荐）”**：中文译文使用中文默认音色，
   英文译文使用英文默认音色，仍然只保留一个“译文音色”选择入口。
3. **不在主包中内置虚拟声卡驱动**：当前没有一个无需测试签名、可直接
   随开源项目打包的成熟开源 Windows 11 虚拟音频驱动。继续让用户自行
   安装 VB-CABLE / VoiceMeeter，并选择配套输入设备。
4. 所有随包使用和外部推荐组件的来源、许可证与打包状态记录在
   `THIRD_PARTY_NOTICES.md`。

## TTS 候选

| 项目 | 许可证 | 结论 |
|---|---|---|
| [Kokoro](https://github.com/hexgrad/kokoro) + [Kokoro-82M-v1.1-zh](https://huggingface.co/hexgrad/Kokoro-82M-v1.1-zh) + [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | Apache-2.0 | **采用**。CPU 推理，ONNX 运行时，中英文测试更清晰，打包体积可控。 |
| [MeloTTS](https://github.com/myshell-ai/MeloTTS) + `vits-melo-tts-zh_en` | MIT | 已下载实测。能生成中英文，但相同测试句清晰度低于 Kokoro，未纳入主包。 |
| [CosyVoice](https://github.com/FunAudioLLM/CosyVoice) | 代码 Apache-2.0 | 效果好，但依赖 PyTorch、GPU 和 0.5B 级模型，与当前 Python 3.14 便携包不匹配。 |
| [F5-TTS](https://github.com/SWivid/F5-TTS) | 代码 MIT；预训练权重 CC-BY-NC | **排除**。权重带非商业限制，不适合开源/商用安全默认方案。 |
| [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS) | MIT | 适合音色克隆，但多模型、PyTorch/GPU、打包和下载成本高，暂不作为默认。 |
| [Piper](https://github.com/rhasspy/piper) / [Piper1-GPL](https://github.com/OHF-Voice/piper1-gpl) | 旧项目 MIT；新项目 GPL-3.0-or-later；声音模型另计 | 速度快，但声音模型许可不统一，不采用。 |
| [IndexTTS](https://github.com/index-tts/index-tts) | Bilibili Model Use License Agreement | **排除**。不是通用 MIT/Apache 模型许可。 |

### MeloTTS 实测记录

- 模型：`sherpa-onnx` 官方发布 `vits-melo-tts-zh_en.tar.bz2`，159.3MB。
- 许可证：随包 `LICENSE` 为 MIT，来源 `https://github.com/myshell-ai/MeloTTS`。
- 加载：`sherpa-onnx 2.0.4` 可正常加载 `model.onnx`、`lexicon.txt`、`tokens.txt`。
- 结论：能运行，但清晰度不如 Kokoro，未采用。

### 虚拟音频链路实测

- 经 `CABLE Input (设备 30)` 播放 24kHz 单声道 TTS，在
  `CABLE Output (设备 38)` 回录：
  - 静音段 RMS 约 `0.00001`；
  - 语音峰值约 `0.3275`，未削波；
  - 英文识别结果正确。
- 说明 VB-CABLE 链路没有明显底噪或削波；此前的电子感主要来自音色与目标语言不匹配。

## 开源虚拟音频驱动候选

| 项目 | 许可证 | 当前限制 |
|---|---|---|
| [VirtualDrivers/Virtual-Audio-Driver](https://github.com/VirtualDrivers/Virtual-Audio-Driver) | MIT | README 标注 beta，需要测试签名；生产签名版由项目方付费定制，不适合当前免费开源主包。 |
| [Mithronn/MicyWMD](https://github.com/Mithronn/MicyWMD) | MIT | 基于微软 SimpleAudioSample，实验性质，需要 WDK 构建和测试签名。 |
| [Microsoft SysVAD](https://github.com/microsoft/Windows-driver-samples/tree/main/audio/sysvad) | MS-PL | 官方示例，需二次开发和微软认证签名后才能分发。 |
| [Scream](https://github.com/duncanthrax/scream) | MS-PL | Windows 11 需要测试模式或特殊安装方式，不属于即装即用生产驱动。 |

Windows 10/11 的 64 位内核音频驱动进入普通用户机器需要受信任的代码签名，
新驱动通常还需要微软硬件开发者中心的 attestation signing。没有这些材料时，
不能把自编或测试签名的驱动打包进正式版本，也不应要求普通用户开启测试签名。

## 后续可选路线

- **短期**：保持 VB-CABLE / VoiceMeeter 用户自行安装，应用负责自动匹配输出端与
  麦克风输入端，并提供“测试我方播报”。
- **开源驱动路线**：基于 MIT/MSPL 项目做独立可选安装包，同时准备代码签名
  证书、微软签名流程、安装/卸载/升级和干净机器测试；在此之前不并入主包。
