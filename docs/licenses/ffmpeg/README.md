# PyAV Windows x64 FFmpeg provenance

This inventory records sources and license texts for local validation. The
redistribution review for the installed PyAV 18.1.1 wheel remains open.

- Wheel `avcodec` SHA-256:
  `6414cb870eb65ac89e0d693f1fa2c952a516614318c8cb2d7cb5d8e7f78b035c`.
- `pyav-ffmpeg-8.1.3-1.tar.gz` contains the vendor tag's workflow, package
  manifest, build scripts and patches. Its SHA-256 is
  `66c8ab27bc8f43eec044fafd6f1c2e842d333147a16b9c15c706a5c798448431`.
- The vendor manifest pins FFmpeg 8.1.3, x264 commit
  `b35605ace3ddf7c1a5d67a2eb553f034aef41d55` and x265 4.3.
  See `scripts/pkg.py` in the vendor archive for source URLs and checksums.
- Vendor GitHub Actions run `42721322180` published the Windows x64 bundle.
  `ffmpeg-windows-x86_64.tar.gz` has SHA-256
  `e35e85e109dc1ecca15860a6070d9be6eb366159e4d21833ea214b7f68aa30c1`.
  Its `avcodec-62.dll` also reports LGPL v3 or later and enables x264/x265.
- `FFmpeg-LICENSE.md`, the `FFmpeg-COPYING.*` files, `x264-COPYING` and
  `x265-COPYING` come from the corresponding upstream versions.
- The vendor `patches/ffmpeg.patch` moves x264 and x265 to the version-3
  dependency check. The wheel DLL reports LGPL v3 or later. FFmpeg's
  upstream licensing documentation requires GPL for these encoders under
  the ordinary open-source route.

Local downloads are under `build/license-provenance`. The FFmpeg and x265
source archives match the vendor manifest checksums. The x264 archive at
the vendor URL did not pass archive validation. The GitHub mirror archive
`x264-b35605a-git-mirror.tar.gz` contains the pinned source revision and has
SHA-256 `cd71a7515b0e9a012e1ac9b1f8415bebcaf6fc97d4db32286642ac4c0fbe24f9`.
The wheel-repair mapping, complete
corresponding source including shipped toolchain runtimes, and the legal
basis for redistribution of this particular binary still require review.
