import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from app.main import _parse_translation_pairs, build_parser
from pipeline.mt import (
    BaiduProvider,
    LANGUAGE_NAMES,
    SUPPORTED_LANGUAGES,
    VolcengineProvider,
    _clean_translation,
    clear_translation_cache,
    prepare_translation_packages,
    required_argos_pairs,
    translate_text,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return FakeResponse(self.responses.pop(0))


def _create_fake_argos_pkg(model_dir: Path, from_code: str, to_code: str, name: str | None = None) -> Path:
    pkg_dir = model_dir / "argos-packages" / (name or f"translate-{from_code}_{to_code}")
    (pkg_dir / "model").mkdir(parents=True, exist_ok=True)
    (pkg_dir / "metadata.json").write_text(
        json.dumps({"from_code": from_code, "to_code": to_code}),
        encoding="utf-8",
    )
    (pkg_dir / "model" / "model.bin").write_bytes(b"fake-model-weights")
    (pkg_dir / "sentencepiece.model").write_bytes(b"fake-spm")
    return pkg_dir


class TranslationProviderTests(unittest.TestCase):
    def test_baidu_uses_token_then_translation(self):
        session = FakeSession([{"access_token": "token"}, {"trans_result": [{"dst": "你好"}]}])
        provider = BaiduProvider("api", "secret", session=session)
        self.assertEqual(provider.translate("hello", "en", "zh"), "你好")
        self.assertEqual(len(session.calls), 2)

    def test_volcengine_parses_translation_list(self):
        session = FakeSession(
            [{"code": 20000000, "data": {"translation_list": [{"translation": "你好"}]}}]
        )
        provider = VolcengineProvider("api", session=session)
        self.assertEqual(provider.translate("hello", "en", "zh"), "你好")
        self.assertEqual(session.calls[0][1]["json"]["text_list"], ["hello"])

    def test_clean_translation_refines_chinese_and_english_and_preserves_underscores(self):
        self.assertEqual(
            _clean_translation("▁你 好 ， 世 界 。。", "zh"),
            "你好，世界。",
        )
        self.assertEqual(
            _clean_translation("等 等 …… 别 走 ！！", "zh"),
            "等等……别走！",
        )
        self.assertEqual(
            _clean_translation("▁Hello ,  player_one ! !  Wait ...", "en"),
            "Hello, player_one! Wait...",
        )
        self.assertEqual(
            _clean_translation("Ready ..  set_go ??", "en"),
            "Ready. set_go?",
        )

    def test_translate_text_lru_cache_hits_evicts_and_skips_long_texts(self):
        clear_translation_cache()
        calls = []

        class _FakeBackend:
            def translate(self, text: str) -> str:
                calls.append(text)
                return f"译:{text}"

        backend = _FakeBackend()
        model_dir = Path("D:/fake-argos-models")

        with mock.patch("pipeline.mt._get_argos_translation", return_value=backend):
            first = translate_text("  Rush B!  ", "en", "zh", model_dir)
            second = translate_text("Rush B!", "en", "zh", model_dir)
            self.assertEqual(first, "译:Rush B!")
            self.assertEqual(second, "译:Rush B!")
            self.assertEqual(calls, ["Rush B!"])

            # Long sentences (> 80 chars) bypass the cache
            long_text = "A" * 81
            translate_text(long_text, "en", "zh", model_dir)
            translate_text(long_text, "en", "zh", model_dir)
            self.assertEqual(calls.count(long_text), 2)

            # Verify LRU capacity (256) and recency promotion
            clear_translation_cache()
            calls.clear()
            for idx in range(256):
                translate_text(f"utt-{idx}", "en", "zh", model_dir)
            self.assertEqual(len(calls), 256)

            # Touch utt-0 so utt-1 becomes least-recently-used
            translate_text("utt-0", "en", "zh", model_dir)
            self.assertEqual(len(calls), 256)

            # Inserting 257th item evicts utt-1, keeping utt-0 cached
            translate_text("utt-256", "en", "zh", model_dir)
            self.assertEqual(len(calls), 257)

            translate_text("utt-0", "en", "zh", model_dir)
            self.assertEqual(len(calls), 257)

            translate_text("utt-1", "en", "zh", model_dir)
            self.assertEqual(len(calls), 258)

            # clear_translation_cache forces recomputation
            clear_translation_cache()
            translate_text("utt-0", "en", "zh", model_dir)
            self.assertEqual(len(calls), 259)

    def test_supported_languages_include_zh_en_ja_ko_ru(self):
        self.assertEqual(
            SUPPORTED_LANGUAGES,
            {"中文": "zh", "英语": "en", "日语": "ja", "韩语": "ko", "俄语": "ru"},
        )
        self.assertEqual(LANGUAGE_NAMES["ja"], "日语")
        self.assertEqual(LANGUAGE_NAMES["ko"], "韩语")
        self.assertEqual(LANGUAGE_NAMES["ru"], "俄语")

    def test_baidu_maps_ja_ko_ru_language_codes(self):
        session = FakeSession(
            [
                {"access_token": "token"},
                {"trans_result": [{"dst": "こんにちは"}]},
                {"trans_result": [{"dst": "안녕하세요"}]},
                {"trans_result": [{"dst": "Привет"}]},
            ]
        )
        provider = BaiduProvider("api", "secret", session=session)
        self.assertEqual(provider.translate("你好", "zh", "ja"), "こんにちは")
        self.assertEqual(provider.translate("你好", "ja", "ko"), "안녕하세요")
        self.assertEqual(provider.translate("你好", "ko", "ru"), "Привет")
        self.assertEqual(
            session.calls[1][1]["json"],
            {"q": "你好", "from": "zh", "to": "jp"},
        )
        self.assertEqual(
            session.calls[2][1]["json"],
            {"q": "你好", "from": "jp", "to": "kor"},
        )
        self.assertEqual(
            session.calls[3][1]["json"],
            {"q": "你好", "from": "kor", "to": "ru"},
        )

    def test_volcengine_supports_ja_ko_ru(self):
        session = FakeSession(
            [
                {"code": 20000000, "data": {"translation_list": [{"translation": "进攻B点"}]}},
                {"code": 20000000, "data": {"translation_list": [{"translation": "Привет"}]}},
            ]
        )
        provider = VolcengineProvider("api", session=session)
        self.assertEqual(provider.translate("Bサイトへ", "ja", "zh"), "进攻B点")
        self.assertEqual(provider.translate("안녕하세요", "ko", "ru"), "Привет")
        self.assertEqual(
            session.calls[0][1]["json"],
            {"source_language": "ja", "target_language": "zh", "text_list": ["Bサイトへ"]},
        )
        self.assertEqual(
            session.calls[1][1]["json"],
            {"source_language": "ko", "target_language": "ru", "text_list": ["안녕하세요"]},
        )

    def test_same_source_and_target_language_returns_immediately(self):
        clear_translation_cache()
        with mock.patch("pipeline.mt._get_argos_translation") as get_model:
            self.assertEqual(
                translate_text("  こんにちは  ", "ja", "ja", Path("D:/fake-argos")),
                "こんにちは",
            )
            get_model.assert_not_called()

        baidu_session = FakeSession([])
        baidu = BaiduProvider("api", "secret", session=baidu_session)
        self.assertEqual(baidu.translate("  Привет  ", "ru", "ru"), "Привет")
        self.assertEqual(baidu_session.calls, [])

        volc_session = FakeSession([])
        volc = VolcengineProvider("api", session=volc_session)
        self.assertEqual(volc.translate("  안녕하세요  ", "ko", "ko"), "안녕하세요")
        self.assertEqual(volc_session.calls, [])

    def test_required_argos_pairs_and_cli_pairs_expansion(self):
        self.assertEqual(required_argos_pairs("ja", "ja"), ())
        self.assertEqual(required_argos_pairs("en", "ja"), (("en", "ja"),))
        self.assertEqual(required_argos_pairs("ko", "en"), (("ko", "en"),))
        self.assertEqual(
            required_argos_pairs("ja", "zh"),
            (("ja", "en"), ("en", "zh")),
        )
        self.assertEqual(
            _parse_translation_pairs("ja-zh,zh-ja"),
            (("ja", "en"), ("en", "zh"), ("zh", "en"), ("en", "ja")),
        )

        parser = build_parser()
        live_args = parser.parse_args(
            ["live", "--source-language", "ja", "--target-language", "ru"]
        )
        self.assertEqual(live_args.source_language, "ja")
        self.assertEqual(live_args.target_language, "ru")
        prep_args = parser.parse_args(["prepare-translation", "--pairs", "ko-zh,en-ru"])
        self.assertEqual(prep_args.pairs, "ko-zh,en-ru")

    def test_prepare_translation_packages_skips_installed_and_expands_pivot(self):
        with tempfile.TemporaryDirectory() as tmp:
            model_dir = Path(tmp)
            _create_fake_argos_pkg(model_dir, "en", "zh")

            downloaded = []

            class _FakePkg:
                def __init__(self, from_code: str, to_code: str):
                    self.from_code = from_code
                    self.to_code = to_code

                def download(self):
                    downloaded.append((self.from_code, self.to_code))
                    return f"{self.from_code}-{self.to_code}.argosmodel"

            fake_module = mock.MagicMock()
            fake_module.get_available_packages.return_value = [
                _FakePkg("ja", "en"),
                _FakePkg("en", "zh"),
            ]

            with mock.patch("pipeline.mt.importlib.import_module", return_value=fake_module):
                prepare_translation_packages(model_dir, (("ja", "zh"),))

            # en->zh was already installed on disk; only ja->en should be downloaded
            self.assertEqual(downloaded, [("ja", "en")])
            fake_module.install_from_path.assert_called_once_with("ja-en.argosmodel")

    def test_translate_text_pivots_through_english_when_direct_pair_absent(self):
        clear_translation_cache()
        calls = []

        class _FakePairTranslator:
            def __init__(self, pair: tuple[str, str], mapping: dict[str, str]):
                self.pair = pair
                self.mapping = mapping

            def translate(self, text: str) -> str:
                calls.append((self.pair, text))
                return self.mapping[text]

        translators = {
            ("ja", "en"): _FakePairTranslator(
                ("ja", "en"), {"ありがとう": "Thank you"}
            ),
            ("en", "zh"): _FakePairTranslator(
                ("en", "zh"), {"Thank you": "▁谢 谢 ！！"}
            ),
        }

        with tempfile.TemporaryDirectory() as tmp:
            model_dir = Path(tmp)
            for src, tgt in (("ja", "en"), ("en", "zh")):
                _create_fake_argos_pkg(model_dir, src, tgt)

            def _fake_get(_dir: Path, src: str, tgt: str):
                if (src, tgt) not in translators:
                    raise LookupError(f"missing {src}->{tgt}")
                return translators[(src, tgt)]

            with mock.patch("pipeline.mt._get_argos_translation", side_effect=_fake_get):
                first = translate_text("ありがとう", "ja", "zh", model_dir)
                second = translate_text("ありがとう", "ja", "zh", model_dir)

            self.assertEqual(first, "谢谢！")
            self.assertEqual(second, "谢谢！")
            self.assertEqual(
                calls,
                [(("ja", "en"), "ありがとう"), (("en", "zh"), "Thank you")],
            )

    def test_missing_argos_pairs_respects_installed_direct_package(self):
        from pipeline.mt import missing_argos_pairs

        with tempfile.TemporaryDirectory() as tmp:
            model_dir = Path(tmp)
            _create_fake_argos_pkg(model_dir, "ja", "zh")
            self.assertEqual(missing_argos_pairs(model_dir, (("ja", "zh"),)), ())

    def test_find_package_dir_rejects_incomplete_packages(self):
        from pipeline.mt import _find_package_dir

        with tempfile.TemporaryDirectory() as tmp:
            model_dir = Path(tmp)
            # Missing sentencepiece.model
            missing_spm = model_dir / "argos-packages" / "translate-ja_en"
            (missing_spm / "model").mkdir(parents=True)
            (missing_spm / "metadata.json").write_text(
                json.dumps({"from_code": "ja", "to_code": "en"}),
                encoding="utf-8",
            )
            (missing_spm / "model" / "model.bin").write_bytes(b"weights")
            self.assertIsNone(_find_package_dir(model_dir, "ja", "en"))

            # Zero-byte model/model.bin
            empty_bin = model_dir / "argos-packages" / "translate-ko_en"
            (empty_bin / "model").mkdir(parents=True)
            (empty_bin / "metadata.json").write_text(
                json.dumps({"from_code": "ko", "to_code": "en"}),
                encoding="utf-8",
            )
            (empty_bin / "model" / "model.bin").write_bytes(b"")
            (empty_bin / "sentencepiece.model").write_bytes(b"spm")
            self.assertIsNone(_find_package_dir(model_dir, "ko", "en"))

            # Non-dict metadata.json (e.g. JSON array) is safely skipped
            bad_meta = model_dir / "argos-packages" / "translate-de_en"
            (bad_meta / "model").mkdir(parents=True)
            (bad_meta / "metadata.json").write_text("[]", encoding="utf-8")
            (bad_meta / "model" / "model.bin").write_bytes(b"weights")
            (bad_meta / "sentencepiece.model").write_bytes(b"spm")
            self.assertIsNone(_find_package_dir(model_dir, "de", "en"))

            # Complete package is accepted
            _create_fake_argos_pkg(model_dir, "ru", "en")
            self.assertIsNotNone(_find_package_dir(model_dir, "ru", "en"))

    def test_stdlib_argos_downloader_extracts_valid_zip_and_rejects_traversal(self):
        import io
        import zipfile
        from pipeline.mt import download_argos_package_stdlib, _safe_extract_argos_model

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(
                "translate-ja_en-1_9/metadata.json",
                json.dumps({"from_code": "ja", "to_code": "en"}),
            )
            zf.writestr("translate-ja_en-1_9/model/model.bin", b"fake-bin")
            zf.writestr("translate-ja_en-1_9/sentencepiece.model", b"fake-spm")
        archive_bytes = buf.getvalue()

        index_json = json.dumps(
            [
                {
                    "from_code": "ja",
                    "to_code": "en",
                    "links": ["https://example.invalid/ja_en.argosmodel"],
                }
            ]
        ).encode("utf-8")

        class _MockResp:
            def __init__(self, data: bytes):
                self._buf = io.BytesIO(data)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size: int = -1):
                return self._buf.read(size)

        with tempfile.TemporaryDirectory() as tmp:
            model_dir = Path(tmp)
            with mock.patch(
                "pipeline.mt.urllib.request.urlopen",
                side_effect=[_MockResp(index_json), _MockResp(archive_bytes)],
            ):
                installed = download_argos_package_stdlib(model_dir, "ja", "en")
            self.assertTrue((installed / "metadata.json").is_file())
            self.assertTrue((installed / "model" / "model.bin").is_file())
            self.assertTrue((installed / "sentencepiece.model").is_file())

            # Incomplete archive (missing sentencepiece.model) must NOT land in argos-packages
            broken_buf = io.BytesIO()
            with zipfile.ZipFile(broken_buf, "w") as zf:
                zf.writestr(
                    "translate-ko_en-1_9/metadata.json",
                    json.dumps({"from_code": "ko", "to_code": "en"}),
                )
                zf.writestr("translate-ko_en-1_9/model/model.bin", b"fake-bin")
            broken_index = json.dumps(
                [
                    {
                        "from_code": "ko",
                        "to_code": "en",
                        "links": ["https://example.invalid/ko_en.argosmodel"],
                    }
                ]
            ).encode("utf-8")
            with mock.patch(
                "pipeline.mt.urllib.request.urlopen",
                side_effect=[_MockResp(broken_index), _MockResp(broken_buf.getvalue())],
            ):
                with self.assertRaises(RuntimeError):
                    download_argos_package_stdlib(model_dir, "ko", "en")
            self.assertFalse((model_dir / "argos-packages" / "translate-ko_en-1_9").exists())
            self.assertEqual(list((model_dir / "argos-cache").glob("argos-extract-*")), [])

            # mkdtemp failure must still clean up temporary .argosmodel file
            with (
                mock.patch(
                    "pipeline.mt.urllib.request.urlopen",
                    side_effect=[_MockResp(broken_index)],
                ),
                mock.patch(
                    "pipeline.mt.tempfile.mkdtemp",
                    side_effect=OSError("disk full"),
                ),
            ):
                with self.assertRaises(OSError):
                    download_argos_package_stdlib(model_dir, "ko", "en")
            self.assertEqual(list((model_dir / "argos-cache").glob("*.argosmodel")), [])

            # Partial shutil.move failure must clean up incomplete target package
            valid_ko_buf = io.BytesIO()
            with zipfile.ZipFile(valid_ko_buf, "w") as zf:
                zf.writestr(
                    "translate-ko_en-1_9/metadata.json",
                    json.dumps({"from_code": "ko", "to_code": "en"}),
                )
                zf.writestr("translate-ko_en-1_9/model/model.bin", b"fake-bin")
                zf.writestr("translate-ko_en-1_9/sentencepiece.model", b"fake-spm")

            def _partial_move(_src: str, dst: str) -> None:
                dest = Path(dst)
                (dest / "model").mkdir(parents=True, exist_ok=True)
                (dest / "metadata.json").write_text(
                    json.dumps({"from_code": "ko", "to_code": "en"}),
                    encoding="utf-8",
                )
                raise OSError("no space left on device")

            with (
                mock.patch(
                    "pipeline.mt.urllib.request.urlopen",
                    side_effect=[_MockResp(broken_index), _MockResp(valid_ko_buf.getvalue())],
                ),
                mock.patch("pipeline.mt.shutil.move", side_effect=_partial_move),
            ):
                with self.assertRaises(OSError):
                    download_argos_package_stdlib(model_dir, "ko", "en")
            self.assertFalse((model_dir / "argos-packages" / "translate-ko_en-1_9").exists())
            self.assertEqual(list((model_dir / "argos-cache").glob("*.argosmodel")), [])
            self.assertEqual(list((model_dir / "argos-cache").glob("argos-extract-*")), [])

            bad_zip = model_dir / "bad.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../escape.txt", "boom")
            with self.assertRaises(RuntimeError):
                _safe_extract_argos_model(bad_zip, model_dir / "argos-packages")

    def test_warm_argos_translations_skips_missing_and_does_not_pollute_cache(self):
        from pipeline.mt import _TRANSLATION_CACHE, warm_argos_translations

        clear_translation_cache()
        with tempfile.TemporaryDirectory() as tmp:
            model_dir = Path(tmp)
            # Should not raise when no language packs are installed yet.
            warm_argos_translations(model_dir, (("ja", "zh"),))
            self.assertEqual(len(_TRANSLATION_CACHE), 0)

    def test_warm_argos_translations_prefers_direct_package_over_pivot(self):
        from pipeline.mt import warm_argos_translations

        warmed: list[tuple[str, str]] = []

        class _FakeTranslator:
            def __init__(self, pair: tuple[str, str]):
                self.pair = pair

            def translate(self, text: str) -> str:
                warmed.append(self.pair)
                return text

        with tempfile.TemporaryDirectory() as tmp:
            model_dir = Path(tmp)
            _create_fake_argos_pkg(model_dir, "ja", "zh")
            _create_fake_argos_pkg(model_dir, "ja", "en")
            _create_fake_argos_pkg(model_dir, "en", "zh")
            with mock.patch(
                "pipeline.mt._get_argos_translation",
                side_effect=lambda _dir, src, tgt: _FakeTranslator((src, tgt)),
            ):
                warm_argos_translations(model_dir, (("ja", "zh"),))
        self.assertEqual(warmed, [("ja", "zh")])

    def test_clean_translation_refines_japanese_punctuation_and_preserves_english_spaces(self):
        self.assertEqual(
            _clean_translation("▁こんにちは 、 みなさん 。。", "ja"),
            "こんにちは、みなさん。",
        )
        self.assertEqual(
            _clean_translation("「 ちょっと 待って 」 （ 了解 ） ！！", "ja"),
            "「ちょっと待って」（了解）！",
        )
        self.assertEqual(
            _clean_translation("ナイス プレイ 、 Good luck と 伝え ました ！", "ja"),
            "ナイスプレイ、Good luck と伝えました！",
        )


if __name__ == "__main__":
    unittest.main()
