"""Desktop launcher used by the packaged Windows build."""

from __future__ import annotations

from app.web_runtime import run_web_gui


def main() -> int:
    return run_web_gui()


if __name__ == "__main__":
    raise SystemExit(main())
