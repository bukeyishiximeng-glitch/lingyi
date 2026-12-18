# Third-Party Notices

This project bundles or optionally installs the following third-party
components. Keep this file with any redistribution or installer.

## Desktop webview shell

- Component: `pywebview==6.2.1`
- Source: https://github.com/r0x0r/pywebview
- License: BSD-3-Clause
- Purpose: displays the bundled local HTML interface in Windows WebView2 and
  exposes a local Python bridge for the existing audio and translation features.

## Kokoro neural TTS

- Component: `sherpa-onnx==2.0.4`
- Source: https://github.com/k2-fsa/sherpa-onnx
- License: Apache-2.0
- Purpose: local CPU inference for the Kokoro multi-language ONNX model.

## Kokoro multi-language model

- Model package: https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_1
- Upstream model: https://huggingface.co/hexgrad/Kokoro-82M-v1.1-zh
- License: Apache-2.0 (see `models/kokoro-v1_1/LICENSE` in local model installs)
- Contents used by the app: `model.onnx`, `voices.bin`, `tokens.txt`, and the
  English/Chinese lexicons. The installed voice set covers 100 Chinese speakers
  plus three English voices (`af_maple`, `af_sol`, `bf_vale`).
- The application exposes a curated subset of these voices; the underlying
  Apache-2.0 model allows commercial use subject to the Apache-2.0 notice and
  attribution requirements.

## Kokoro v1.0 optional voice pack

- Model package: https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_0
- Upstream model: https://huggingface.co/hexgrad/Kokoro-82M
- License: Apache-2.0
- Downloaded only when the user chooses the optional "Kokoro v1.0 扩展音色包"
  in the in-app voice library. Its `LICENSE` file is stored with the downloaded
  model files under `models/voices/kokoro_v1_0`.

## User-imported voice packs

The in-app ZIP importer accepts local Kokoro-compatible voice packs. The
project does not grant rights to third-party voice packs; users must verify the
license included with any pack they import.

## Optional VB-CABLE installer

The portable release includes the original, unmodified
`VBCABLE_Driver_Pack46.zip` from VB-Audio. VB-CABLE is donationware, and all
participation is welcome. The driver's own license is provided in its archive.

- Official download and support: https://vb-audio.com/Cable/
- Distribution terms: https://vb-audio.com/Services/licensing.htm
- Donation and licensing: https://shop.vb-audio.com/en/win-apps/11-vb-cable.html

## Other virtual audio software (not bundled)

- VoiceMeeter by VB-Audio: https://vb-audio.com/Voicemeeter/
- [VirtualDrivers/Virtual-Audio-Driver](https://github.com/VirtualDrivers/Virtual-Audio-Driver):
  MIT code; beta driver requires Windows test signing and is not bundled.
- [Mithronn/MicyWMD](https://github.com/Mithronn/MicyWMD):
  MIT code; experimental driver requires WDK build/test signing and is not bundled.
- [Microsoft Windows-driver-samples / SysVAD](https://github.com/microsoft/Windows-driver-samples/tree/main/audio/sysvad):
  MS-PL sample; any production driver requires Microsoft attestation signing and
  is not bundled.
- [duncanthrax/scream](https://github.com/duncanthrax/scream):
  MS-PL; Windows 11 installation requires test mode or special handling and is
  not bundled.

No open-source signed Windows 11 virtual audio driver is presently packaged.
See `docs/open-source-audio-options.md` for the evaluation and licensing table.

## Windows SAPI

Windows SAPI voices are provided by the user's Windows installation and are not
redistributed by this project. The SAPI fallback invokes the locally installed
Windows speech engine through PowerShell.

## Local Argos translation runtime

- Component: `ctranslate2==4.9.3`
- Source: https://github.com/OpenNMT/CTranslate2
- License: MIT
- Purpose: local neural machine translation inference.
- Component: `sentencepiece==0.2.3`
- Source: https://github.com/google/sentencepiece
- License: Apache-2.0
- Purpose: tokenization for the installed Argos translation packages.

## Other project components

Existing project dependencies retain their own licenses (including
`faster-whisper`, `Argos Translate`, `PyAudioWPatch`, and
`capture-system-or-process-audio`). The optional CUDA runtime packages in
`requirements-gpu.txt` are NVIDIA redistributables governed by NVIDIA's license
terms. See the corresponding package metadata and the project README for
references.
