# 虚拟音频驱动与安装包方案

## 结论

当前不能在没有代码签名证书和微软硬件开发者中心账号的情况下，直接生成一个
被 Windows 正式信任、可分发给普通用户的生产虚拟音频驱动。

本机已经完成应用侧的虚拟音频路由：应用会识别虚拟音频输出端、匹配显示对应
麦克风输入端，并把 PTT 翻译语音发送到该输出端。以下项目已评估：

- [VirtualDrivers/Virtual-Audio-Driver](https://github.com/VirtualDrivers/Virtual-Audio-Driver)：
  自述为 beta，要求启用测试签名，不适合直接作为正式安装包驱动。
- [Mithronn/MicyWMD](https://github.com/Mithronn/MicyWMD)：
  教学/实验性质，需要 WDK 构建以及测试签名。
- [Microsoft SysVAD](https://github.com/microsoft/Windows-driver-samples/tree/main/audio/sysvad)：
  微软 WDK 示例，需要二次开发、签名和兼容性测试。
- [duncanthrax/scream](https://github.com/duncanthrax/scream)：
  MS-PL，Windows 11 需要测试模式或特殊安装方式，不适合作为正式主包默认方案。

完整的许可证、实测结论和 TTS 候选比较见
`docs/open-source-audio-options.md`。当前主包不打包任何内核音频驱动，仍由用户
自行从官方渠道安装 VB-CABLE / VoiceMeeter。

## 发布生产版驱动需要

1. 基于 SysVAD 或兼容开源方案准备驱动包，并做好安装/卸载/升级和蓝屏恢复。
2. 使用受信任的代码签名证书对驱动包签名。
3. 通过微软合作伙伴中心进行硬件/驱动认证或 attestation signing。
4. 在干净的 Windows 10/11 机器上测试安装、卸载、睡眠唤醒、设备切换和升级。
5. 评估目标游戏反作弊对虚拟音频驱动的兼容性；不能承诺所有游戏都允许虚拟
   音频驱动。

## 应用侧已准备好的接口

- `virtual_audio/routing.py` 负责在系统音频端点中识别虚拟设备并匹配对应麦克风。
- 设置页已提供“虚拟麦克风输出设备”。
- 设置页“使用说明”提供免费虚拟音频设备推荐与安装引导（VB-CABLE、VoiceMeeter），
  只提供官方下载入口和安全提示，不打包第三方驱动，也不把商业软件列为安装推荐。
- 安装驱动后，只需在设备枚举中加入驱动暴露的播放端和麦克风端，应用会自动
  优先选择虚拟设备；用户仍需在游戏或语音软件中把虚拟麦克风选为输入设备。

在获得代码签名证书和签名账号前，不应自行启用 Windows 测试签名模式来分发
驱动，也不应把未签名的测试驱动建议给普通用户安装。

阶段 5 的自动发布前检查与验收清单见 `docs/release-readiness.md`。
