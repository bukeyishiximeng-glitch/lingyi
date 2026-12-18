"""Desktop launcher used by the packaged Windows build."""

from __future__ import annotations

import sys
from pathlib import Path

from app.updater import PortableUpdater
from app.web_runtime import run_web_gui


def main() -> int:
    updater = PortableUpdater(Path(sys.executable).resolve().parent)
    updater.start()
    result = run_web_gui(updater=updater)
    updater.launch_pending()
    return result


if __name__ == "__main__":
    raise SystemExit(main())
