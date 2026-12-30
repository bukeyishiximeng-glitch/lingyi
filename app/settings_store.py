"""Local application settings, including user API credentials."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


DEFAULT_APP_SETTINGS: dict[str, Any] = {
    "ptt_key_vk": 0xA5,
    "ptt_key_name": "右 Alt",
    "mic_source": "",
    "output_device": "",
    "virtual_output_device": "",
    "baidu_api_key": "",
    "baidu_secret_key": "",
    "volc_api_key": "",
    "volc_tts_enabled": False,
    "volc_tts_resource_id": "seed-tts-2.0",
    "volc_tts_speaker": "",
    "voices_by_language": {},
}


class AppSettingsStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> dict[str, Any]:
        try:
            values = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            values = {}
        if not isinstance(values, dict):
            values = {}
        return {**DEFAULT_APP_SETTINGS, **values}

    def save(self, values: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        temp_path.write_text(
            json.dumps(values, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temp_path, self.path)
