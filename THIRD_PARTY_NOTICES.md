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

## Bundled models and interface assets

- Lucide icons, ISC. Adapted icons appear in the desktop interface.
  License and attribution: https://github.com/lucide-icons/lucide/blob/main/LICENSE
- Microsoft Edge WebView2 Runtime is a system prerequisite. The app ships
  pywebview's WebView2 integration files. Runtime terms and distribution
  information: https://developer.microsoft.com/microsoft-edge/webview2/
- The portable package includes Systran's faster-whisper-small weights and
  the Argos en→zh and zh→en 1.9 model packages. The Argos maintainer describes
  `.argosmodel` binaries as MIT/CC0. Both bundled package READMEs identify
  the original OPUS-MT models as CC BY 4.0. The package includes their
  attribution and CC BY 4.0 text in `third-party-licenses`.
  See https://huggingface.co/Systran/faster-whisper-small and
  https://github.com/argosopentech/argospm-index for provenance.

## Frozen Python distributions

This inventory covers the portable application archive and its accompanying
runtime directory. License labels describe the named Python packages.
Transitive native libraries can carry separate terms. The build copies
license and notice files found in the installed distributions into
`third-party-licenses`, along with `CPython-LICENSE.txt` from the Python
installation used to freeze the application.

| Python distribution | Declared license |
| --- | --- |
| altgraph | MIT |
| annotated-types | MIT |
| anyio | MIT |
| bottle | MIT |
| capture-system-or-process-audio | MIT OR Apache-2.0 |
| certifi | MPL-2.0 |
| cffi | MIT-0 |
| charset-normalizer | MIT |
| click | BSD-3-Clause |
| clr_loader | MIT |
| colorama | BSD-3-Clause |
| ctranslate2 | MIT |
| faster-whisper | MIT |
| filelock | MIT |
| fsspec | BSD-3-Clause |
| h11 | MIT |
| hf-xet | Apache-2.0 |
| httpcore2 | BSD-3-Clause |
| httpx2 | BSD-3-Clause |
| huggingface-hub | Apache-2.0 |
| idna | BSD-3-Clause |
| Jinja2 | BSD-3-Clause |
| markdown-it-py | MIT |
| MarkupSafe | BSD-3-Clause |
| mdurl | MIT |
| numpy | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| onnxruntime | MIT |
| packaging | Apache-2.0 OR BSD-2-Clause |
| pefile | MIT |
| protobuf | BSD-3-Clause |
| proxy_tools | BSD-3-Clause in source; PyPI metadata declares MIT |
| PyAudioWPatch | Apache-2.0 |
| pycparser | BSD-3-Clause |
| pydantic | MIT |
| pydantic-core | MIT |
| Pygments | BSD-2-Clause |
| PyInstaller | GPL-2.0-or-later with bootloader exception |
| pythonnet | MIT |
| pywebview | BSD-3-Clause |
| pywin32-ctypes | BSD-3-Clause |
| PyYAML | MIT |
| requests | Apache-2.0 |
| rich | MIT |
| safetensors | Apache-2.0 |
| sentencepiece | Apache-2.0 |
| setuptools | MIT |
| sherpa-onnx | Apache-2.0 |
| sherpa-onnx-core | Apache-2.0 |
| socksio | MIT |
| tokenizers | Apache-2.0 |
| tqdm | MPL-2.0 AND MIT |
| truststore | MIT |
| typing-extensions | PSF-2.0 |
| typing-inspection | MIT |
| urllib3 | MIT |

## Portable speech recognition

The desktop build passes captured PCM arrays to faster-whisper. Its build
stages faster-whisper with the PyAV imports deferred to the unused file
decoding functions, allowing the portable distribution to omit PyAV and
its FFmpeg libraries. The source installation uses unmodified faster-whisper
and PyAV for the file-transcription commands.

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
