import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.updater import PortableUpdater, REPOSITORY, _has_local_core_models, latest_update


def _make_release(version: str, include_lite: bool = True, include_full: bool = True):
    tag = f"v{version}"
    assets = []
    if include_full:
        name = f"LingYi-{version}-win64.zip"
        assets.append(
            {
                "name": name,
                "browser_download_url": f"https://github.com/{REPOSITORY}/releases/download/{tag}/{name}",
                "state": "uploaded",
                "digest": "sha256:" + "a" * 64,
                "size": 1000 * 1024 * 1024,
            }
        )
    if include_lite:
        name = f"LingYi-{version}-win64-lite.zip"
        assets.append(
            {
                "name": name,
                "browser_download_url": f"https://github.com/{REPOSITORY}/releases/download/{tag}/{name}",
                "state": "uploaded",
                "digest": "sha256:" + "b" * 64,
                "size": 95 * 1024 * 1024,
            }
        )
    return {"tag_name": tag, "draft": False, "prerelease": False, "assets": assets}


class _FakeResponse:
    def __init__(self, payload: dict):
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)


class UpdaterTests(unittest.TestCase):
    def test_prefers_lite_asset_when_enabled_and_present(self):
        release = _make_release("0.7.0", include_lite=True, include_full=True)
        with mock.patch("app.updater.urllib.request.urlopen", return_value=_FakeResponse(release)):
            result = latest_update("0.6.9", prefer_lite=True)
        self.assertIsNotNone(result)
        self.assertTrue(result[1].endswith("LingYi-0.7.0-win64-lite.zip"))

    def test_falls_back_to_full_asset_when_lite_missing(self):
        release = _make_release("0.7.0", include_lite=False, include_full=True)
        with mock.patch("app.updater.urllib.request.urlopen", return_value=_FakeResponse(release)):
            result = latest_update("0.6.9", prefer_lite=True)
        self.assertIsNotNone(result)
        self.assertTrue(result[1].endswith("LingYi-0.7.0-win64.zip"))

    def test_selects_full_asset_when_prefer_lite_is_false(self):
        release = _make_release("0.7.0", include_lite=True, include_full=True)
        with mock.patch("app.updater.urllib.request.urlopen", return_value=_FakeResponse(release)):
            result = latest_update("0.6.9", prefer_lite=False)
        self.assertIsNotNone(result)
        self.assertTrue(result[1].endswith("LingYi-0.7.0-win64.zip"))

    def test_has_local_core_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            self.assertFalse(_has_local_core_models(app_dir))
            models_dir = app_dir / "_internal" / "models"

            # Only Whisper base model must NOT count as core small model.
            whisper_base = (
                models_dir / "whisper" / "models--Systran--faster-whisper-base" / "snapshots" / "b1"
            )
            whisper_base.mkdir(parents=True)
            (whisper_base / "model.bin").write_bytes(b"base-weights")

            # Single-direction ru_en Argos package must NOT satisfy en_zh + zh_en.
            argos_ru_en = (
                models_dir / "argos" / "argos-packages" / "translate-ru_en-1_9" / "model"
            )
            argos_ru_en.mkdir(parents=True)
            (argos_ru_en / "model.bin").write_bytes(b"ru-en")
            self.assertFalse(_has_local_core_models(app_dir))

            # Zero-byte Whisper small model.bin must NOT count.
            whisper_small = (
                models_dir / "whisper" / "models--Systran--faster-whisper-small" / "snapshots" / "s1"
            )
            whisper_small.mkdir(parents=True)
            (whisper_small / "model.bin").write_bytes(b"")

            argos_en_zh = (
                models_dir / "argos" / "argos-packages" / "translate-en_zh-1_9" / "model"
            )
            argos_zh_en = (
                models_dir / "argos" / "argos-packages" / "translate-zh_en-1_9" / "model"
            )
            argos_en_zh.mkdir(parents=True)
            argos_zh_en.mkdir(parents=True)
            (argos_en_zh / "model.bin").write_bytes(b"en-zh")
            (argos_zh_en / "model.bin").write_bytes(b"zh-en")
            self.assertFalse(_has_local_core_models(app_dir))

            # Non-empty small + only en_zh (zero-byte zh_en) must still be False.
            (whisper_small / "model.bin").write_bytes(b"small-weights")
            (argos_zh_en / "model.bin").write_bytes(b"")
            self.assertFalse(_has_local_core_models(app_dir))

            # Non-empty small + both en_zh and zh_en returns True.
            (argos_zh_en / "model.bin").write_bytes(b"zh-en")
            self.assertTrue(_has_local_core_models(app_dir))

    def test_launch_pending_preserves_missing_model_dirs_without_overwriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            old_internal = app_dir / "_internal"
            (old_internal / "scripts").mkdir(parents=True)
            (old_internal / "scripts" / "apply_update.ps1").write_text("# stub", encoding="utf-8")
            (old_internal / "release-version.txt").write_text("0.6.9", encoding="ascii")
            old_whisper_shared = (
                old_internal
                / "models"
                / "whisper"
                / "models--Systran--faster-whisper-small"
                / "snapshots"
                / "snap-shared"
            )
            old_whisper_extra = (
                old_internal
                / "models"
                / "whisper"
                / "models--Systran--faster-whisper-small"
                / "snapshots"
                / "snap-extra"
            )
            old_whisper_shared.mkdir(parents=True)
            old_whisper_extra.mkdir(parents=True)
            (old_whisper_shared / "model.bin").write_bytes(b"old-shared-whisper")
            (old_whisper_extra / "model.bin").write_bytes(b"extra-snap-whisper")
            (old_internal / "models" / "argos" / "argos-packages" / "translate-en_zh-1_9").mkdir(
                parents=True
            )
            (
                old_internal
                / "models"
                / "argos"
                / "argos-packages"
                / "translate-en_zh-1_9"
                / "model.bin"
            ).write_bytes(b"old-en-zh")
            (old_internal / "models" / "argos" / "argos-packages" / "translate-ja_en-1_9").mkdir(
                parents=True
            )
            (
                old_internal
                / "models"
                / "argos"
                / "argos-packages"
                / "translate-ja_en-1_9"
                / "model.bin"
            ).write_bytes(b"extra-ja-en")
            (old_internal / "models" / "kokoro-v1_1").mkdir(parents=True)
            (old_internal / "models" / "kokoro-v1_1" / "new.bin").write_bytes(b"old-kokoro")

            pending = app_dir / ".lingyi-update-1" / "ready" / "LingYi"
            new_internal = pending / "_internal"
            new_whisper_shared = (
                new_internal
                / "models"
                / "whisper"
                / "models--Systran--faster-whisper-small"
                / "snapshots"
                / "snap-shared"
            )
            new_whisper_shared.mkdir(parents=True)
            (new_whisper_shared / "model.bin").write_bytes(b"new-shared-whisper")
            (new_internal / "models" / "kokoro-v1_1").mkdir(parents=True)
            (new_internal / "models" / "kokoro-v1_1" / "new.bin").write_bytes(b"new-kokoro")
            (new_internal / "models" / "argos" / "argos-packages" / "translate-en_zh-1_9").mkdir(
                parents=True
            )
            (
                new_internal
                / "models"
                / "argos"
                / "argos-packages"
                / "translate-en_zh-1_9"
                / "model.bin"
            ).write_bytes(b"new-en-zh")

            updater = PortableUpdater(app_dir)
            updater.pending = pending
            with mock.patch("app.updater.subprocess.Popen"):
                updater.launch_pending()

            self.assertEqual(
                (new_whisper_shared / "model.bin").read_bytes(),
                b"new-shared-whisper",
            )
            self.assertEqual(
                (
                    new_internal
                    / "models"
                    / "whisper"
                    / "models--Systran--faster-whisper-small"
                    / "snapshots"
                    / "snap-extra"
                    / "model.bin"
                ).read_bytes(),
                b"extra-snap-whisper",
            )
            self.assertEqual(
                (
                    new_internal
                    / "models"
                    / "argos"
                    / "argos-packages"
                    / "translate-en_zh-1_9"
                    / "model.bin"
                ).read_bytes(),
                b"new-en-zh",
            )
            self.assertEqual(
                (
                    new_internal
                    / "models"
                    / "argos"
                    / "argos-packages"
                    / "translate-ja_en-1_9"
                    / "model.bin"
                ).read_bytes(),
                b"extra-ja-en",
            )
            self.assertEqual(
                (new_internal / "models" / "kokoro-v1_1" / "new.bin").read_bytes(),
                b"new-kokoro",
            )


    def test_latest_update_prefers_manifest_without_hitting_api(self):
        manifest = _make_release("0.7.2", include_lite=True, include_full=True)
        requested_urls = []

        def _fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            requested_urls.append(url)
            if url.endswith("latest.json"):
                return _FakeResponse(manifest)
            raise AssertionError(f"Should not call API fallback when latest.json succeeds: {url}")

        with mock.patch("app.updater.urllib.request.urlopen", side_effect=_fake_urlopen):
            result = latest_update("0.6.9", prefer_lite=True)
        self.assertIsNotNone(result)
        self.assertTrue(result[1].endswith("LingYi-0.7.2-win64-lite.zip"))
        self.assertEqual(len(requested_urls), 1)
        self.assertTrue(requested_urls[0].endswith("/latest.json"))

    def test_latest_update_falls_back_to_api_when_manifest_unavailable(self):
        release = _make_release("0.7.2", include_lite=False, include_full=True)

        def _fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("latest.json"):
                raise OSError("manifest unavailable")
            return _FakeResponse(release)

        with mock.patch("app.updater.urllib.request.urlopen", side_effect=_fake_urlopen):
            result = latest_update("0.6.9", prefer_lite=True)
        self.assertIsNotNone(result)
        self.assertTrue(result[1].endswith("LingYi-0.7.2-win64.zip"))


if __name__ == "__main__":
    unittest.main()
