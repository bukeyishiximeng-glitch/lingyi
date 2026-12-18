"""Stage faster-whisper with lazy file-decoding imports for the Windows build."""

import importlib.metadata
import shutil
import sys
from pathlib import Path


def main(output: Path) -> None:
    distribution = importlib.metadata.distribution("faster-whisper")
    if distribution.version != "1.2.1":
        raise ValueError(f"Review the portable adaptation for faster-whisper {distribution.version}")
    source = Path(distribution.locate_file("faster_whisper"))
    audio = (source / "audio.py").read_text(encoding="utf-8")
    for original, replacement in (
        ("\nimport av\n", "\n"),
        ("    resampler = av.", "    import av\n\n    resampler = av."),
        ("def _ignore_invalid_frames(frames):\n", "def _ignore_invalid_frames(frames):\n    import av\n\n"),
        ("def _group_frames(frames, num_samples=None):\n", "def _group_frames(frames, num_samples=None):\n    import av\n\n"),
    ):
        if audio.count(original) != 1:
            raise ValueError(f"Unexpected upstream audio.py: {original.strip()}")
        audio = audio.replace(original, replacement)
    target = output / "faster_whisper"
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
    (target / "audio.py").write_text(audio, encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
