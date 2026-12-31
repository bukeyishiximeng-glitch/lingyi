import json
from pathlib import Path
import tempfile
import unittest

from pipeline.glossary import (
    BUILTIN_GLOSSARY_PATH,
    GLOSSARY_CATEGORIES,
    GlossaryEntry,
    GlossaryProvider,
    GlossaryStore,
    MAX_CUSTOM_ENTRIES,
    MAX_TERM_LENGTH,
    normalize_phrase,
)
from pipeline.mt import SUPPORTED_LANGUAGES


class _RecordingTranslator:
    """Fake TranslationProvider recording every call and allowing custom behavior."""

    def __init__(self, fn=None):
        self.calls: list[tuple[str, str, str]] = []
        self._fn = fn

    def translate(self, text: str, from_code: str, to_code: str) -> str:
        self.calls.append((text, from_code, to_code))
        if self._fn is not None:
            return self._fn(text, from_code, to_code)
        return f"MT[{from_code}->{to_code}]: {text}"


class GlossaryTests(unittest.TestCase):
    def test_builtin_glossary_loads_and_fields_are_complete(self):
        self.assertTrue(BUILTIN_GLOSSARY_PATH.is_file())
        raw = json.loads(BUILTIN_GLOSSARY_PATH.read_text(encoding="utf-8"))
        self.assertEqual(raw.get("version"), 1)
        entries = raw.get("entries")
        self.assertIsInstance(entries, list)
        self.assertGreaterEqual(len(entries), 110)

        valid_langs = set(SUPPORTED_LANGUAGES.values())
        seen_keys: set[tuple[str, str, str]] = set()
        pair_counts: dict[tuple[str, str], int] = {}
        category_counts: dict[str, int] = {}

        for item in entries:
            self.assertIn(item["category"], GLOSSARY_CATEGORIES)
            self.assertIn(item["from_code"], valid_langs)
            self.assertIn(item["to_code"], valid_langs)
            self.assertNotEqual(item["from_code"], item["to_code"])
            self.assertTrue(item["source"].strip())
            self.assertTrue(item["target"].strip())
            self.assertLessEqual(len(item["source"]), MAX_TERM_LENGTH)
            self.assertLessEqual(len(item["target"]), MAX_TERM_LENGTH)
            self.assertIsInstance(item.get("note", ""), str)

            key = (item["from_code"], item["to_code"], normalize_phrase(item["source"]))
            self.assertNotIn(key, seen_keys, f"Duplicate builtin key: {key}")
            seen_keys.add(key)
            pair = (item["from_code"], item["to_code"])
            pair_counts[pair] = pair_counts.get(pair, 0) + 1
            category_counts[item["category"]] = category_counts.get(item["category"], 0) + 1

        self.assertGreaterEqual(pair_counts.get(("en", "zh"), 0), 50)
        self.assertGreaterEqual(pair_counts.get(("zh", "en"), 0), 30)
        self.assertGreaterEqual(pair_counts.get(("ja", "zh"), 0), 10)
        self.assertGreaterEqual(pair_counts.get(("ko", "zh"), 0), 10)
        self.assertGreaterEqual(pair_counts.get(("ru", "zh"), 0), 10)
        for cat in GLOSSARY_CATEGORIES:
            self.assertGreater(category_counts.get(cat, 0), 0)

        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            snap = store.snapshot()
            self.assertTrue(snap["enabled"])
            self.assertEqual(snap["enabled_categories"], ["general", "fps", "moba"])
            self.assertEqual(snap["categories"], GLOSSARY_CATEGORIES)
            self.assertEqual(snap["builtin_count"], len(entries))
            self.assertEqual(snap["custom_count"], 0)

    def test_normalize_phrase_handles_whitespace_case_and_trailing_punct(self):
        self.assertEqual(normalize_phrase("  Cover   Left!!  "), "cover left")
        self.assertEqual(normalize_phrase("Don't peek?"), "don't peek")
        self.assertEqual(normalize_phrase("等一下！？。"), "等一下")
        self.assertEqual(normalize_phrase("  ...  "), "")

    def test_custom_entry_overrides_builtin_and_deletes_back_to_builtin(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            before = store.match_exact("Cover left!", "en", "zh")
            self.assertIsNotNone(before)
            self.assertEqual(before.translated, "架住左边")
            self.assertEqual(before.hits[0]["origin"], "builtin")

            saved = store.upsert_custom_entry(
                {
                    "category": "fps",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "cover left",
                    "target": "帮我架左路",
                    "note": "队伍习惯叫法",
                }
            )
            self.assertIsInstance(saved, GlossaryEntry)
            self.assertFalse(saved.builtin)

            after = store.match_exact("cover left", "en", "zh")
            self.assertIsNotNone(after)
            self.assertEqual(after.translated, "帮我架左路")
            self.assertEqual(after.hits[0]["origin"], "custom")

            # list_entries exposes custom override without duplicating builtin
            listed = store.list_entries(query="cover left", from_code="en", to_code="zh")
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["target"], "帮我架左路")
            self.assertFalse(listed[0]["builtin"])

            # Reloading from disk keeps custom override
            reloaded = GlossaryStore(Path(tmp) / "glossary.json")
            self.assertEqual(reloaded.match_exact("cover left", "en", "zh").translated, "帮我架左路")

            # Deleting custom entry restores builtin behavior
            self.assertTrue(reloaded.delete_custom_entry("en", "zh", "Cover Left!"))
            self.assertFalse(reloaded.delete_custom_entry("en", "zh", "cover left"))
            restored = reloaded.match_exact("cover left", "en", "zh")
            self.assertEqual(restored.translated, "架住左边")
            self.assertEqual(restored.hits[0]["origin"], "builtin")

    def test_exact_hit_bypasses_inner_translator_with_zero_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            inner = _RecordingTranslator()
            provider = GlossaryProvider(inner, store)

            self.assertEqual(provider.translate("  Cover Left!  ", "en", "zh"), "架住左边")
            self.assertEqual(provider.translate("等一下。", "zh", "en"), "hold on")
            self.assertEqual(provider.translate("", "en", "zh"), "")
            self.assertEqual(provider.translate("hello", "en", "en"), "hello")
            self.assertEqual(inner.calls, [])

    def test_longest_phrase_priority_and_non_overlapping_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            store.upsert_custom_entry(
                {
                    "category": "fps",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "push",
                    "target": "推进",
                }
            )
            # Also add a term whose source appears inside another term's target to ensure no double-replace
            store.upsert_custom_entry(
                {
                    "category": "fps",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "B点",
                    "target": "误触发二次替换",
                }
            )
            result = store.apply_terms("Let's push B site then push B!", "en", "zh")
            self.assertIsNotNone(result)
            self.assertFalse(result.exact_hit)
            self.assertEqual(result.translated, "Let's 强攻B包点 then 进攻B点!")
            self.assertEqual(
                [h["source"] for h in result.hits],
                ["push B site", "push B"],
            )

    def test_ascii_word_boundary_prevents_substring_false_positives(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            # "eco" must NOT match inside "second"; "top" must NOT match inside "stop"
            self.assertIsNone(store.apply_terms("Give me a second to stop middle.", "en", "zh"))
            # Standalone "eco" SHOULD match
            hit = store.apply_terms("This is an eco game.", "en", "zh")
            self.assertIsNotNone(hit)
            self.assertIn("存钱局", hit.translated)
            self.assertEqual(hit.hits[0]["source"], "eco")

    def test_multilingual_ja_ko_ru_to_zh_matching(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")

            # Exact hits
            self.assertEqual(store.match_exact("カバー！", "ja", "zh").translated, "掩护")
            self.assertEqual(store.match_exact("엄호!", "ko", "zh").translated, "掩护")
            self.assertEqual(store.match_exact("прикрой!", "ru", "zh").translated, "掩护我")

            # In-sentence CJK/Korean/Russian matching without requiring ASCII word boundaries
            ja_res = store.apply_terms("今リロード中だからカバーして", "ja", "zh")
            self.assertIsNotNone(ja_res)
            self.assertIn("正在换弹", ja_res.translated)
            self.assertIn("掩护", ja_res.translated)

            ko_res = store.apply_terms("지금 왼쪽에 적 발견, 플래시!", "ko", "zh")
            self.assertIsNotNone(ko_res)
            self.assertIn("左边", ko_res.translated)
            self.assertIn("发现敌人", ko_res.translated)
            self.assertIn("闪光弹", ko_res.translated)

            ru_res = store.apply_terms("Враг слева, кидаю флешка и дым", "ru", "zh")
            self.assertIsNotNone(ru_res)
            self.assertIn("敌人", ru_res.translated)
            self.assertIn("左边", ru_res.translated)
            self.assertIn("闪光弹", ru_res.translated)
            self.assertIn("烟雾弹", ru_res.translated)

    def test_placeholder_protection_restores_cleanly_and_handles_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            inner = _RecordingTranslator(
                lambda text, _s, _t: text.replace("Please", "请")
                .replace("and", "并且")
                .replace("[[LYTERM1]]", "【【 lyterm 1 】】")
            )
            provider = GlossaryProvider(inner, store)

            out = provider.translate("Please cover left and push B site", "en", "zh")
            self.assertEqual(len(inner.calls), 1)
            self.assertIn("[[LYTERM0]]", inner.calls[0][0])
            self.assertIn("[[LYTERM1]]", inner.calls[0][0])
            self.assertEqual(out, "请 架住左边 并且 强攻B包点")
            self.assertNotIn("LYTERM", out)

    def test_placeholder_collision_and_corrupted_placeholder_never_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")

            # Input already contains "LYTERM0": prefix must shift to avoid collision
            inner_ok = _RecordingTranslator(lambda text, _s, _t: f"译:{text}")
            provider_ok = GlossaryProvider(inner_ok, store)
            res = provider_ok.translate("note LYTERM0 then cover left", "en", "zh")
            self.assertIn("LYTERM0", res)
            self.assertIn("架住左边", res)
            self.assertNotIn("LYTERM1X", res)

            # Inner translator corrupts placeholder into broken token & leaves source term
            inner_corrupt = _RecordingTranslator(
                lambda text, _s, _t: "请 [[LYTERM0_BROKEN]] 并且 push B site 现在"
            )
            provider_corrupt = GlossaryProvider(inner_corrupt, store)
            corrupted_out = provider_corrupt.translate(
                "Please cover left and push B site now", "en", "zh"
            )
            self.assertNotIn("LYTERM", corrupted_out)
            self.assertNotIn("[[", corrupted_out)
            self.assertIn("强攻B包点", corrupted_out)

            # Inner translator returns ONLY a mangled placeholder -> safe local fallback
            inner_only_broken = _RecordingTranslator(lambda _text, _s, _t: "[[LYTERM_DEAD]]")
            provider_dead = GlossaryProvider(inner_only_broken, store)
            dead_out = provider_dead.translate("Please cover left now", "en", "zh")
            self.assertNotIn("LYTERM", dead_out)
            self.assertIn("架住左边", dead_out)

    def test_global_switch_and_category_toggles(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            inner = _RecordingTranslator()
            provider = GlossaryProvider(inner, store)

            # Disable FPS category -> FPS terms stop matching while MOBA still matches
            store.set_enabled_categories(["general", "moba"])
            self.assertIsNone(store.match_exact("cover left", "en", "zh"))
            self.assertEqual(store.match_exact("gank", "en", "zh").translated, "抓人")
            self.assertEqual(provider.translate("cover left", "en", "zh"), "MT[en->zh]: cover left")
            self.assertEqual(len(inner.calls), 1)

            # Invalid category raises ValueError
            with self.assertRaises(ValueError):
                store.set_enabled_categories(["general", "rpg"])

            # Disable global switch -> everything passes through to inner
            store.set_enabled(False)
            self.assertIsNone(store.lookup("gank", "en", "zh"))
            self.assertEqual(provider.translate("gank", "en", "zh"), "MT[en->zh]: gank")
            self.assertEqual(len(inner.calls), 2)

            # Re-enable persists across reload
            store.set_enabled(True)
            reloaded = GlossaryStore(Path(tmp) / "glossary.json")
            self.assertTrue(reloaded.enabled)
            self.assertEqual(reloaded.enabled_categories, ("general", "moba"))

    def test_export_import_and_invalid_input_filtering(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            store.upsert_custom_entry(
                {
                    "category": "fps",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "heaven",
                    "target": "二楼高台",
                    "note": "地图点位",
                }
            )
            exported_custom = store.export_payload(include_builtin=False)
            self.assertEqual(exported_custom["version"], 1)
            self.assertEqual(len(exported_custom["entries"]), 1)

            exported_all = store.export_payload(include_builtin=True)
            self.assertEqual(
                len(exported_all["entries"]),
                store.snapshot()["builtin_count"] + 1,
            )

            # Import into a second store with valid + updated + invalid entries
            other = GlossaryStore(Path(tmp) / "other.json")
            stats = other.import_payload(
                {
                    "version": 1,
                    "entries": [
                        exported_custom["entries"][0],
                        {
                            "category": "fps",
                            "from_code": "en",
                            "to_code": "zh",
                            "source": "Heaven!",
                            "target": "A二楼",
                        },
                        {
                            "category": "invalid_cat",
                            "from_code": "en",
                            "to_code": "zh",
                            "source": "bad",
                            "target": "坏",
                        },
                        {
                            "category": "general",
                            "from_code": "en",
                            "to_code": "en",
                            "source": "same",
                            "target": "same",
                        },
                        {
                            "category": "general",
                            "from_code": "en",
                            "to_code": "zh",
                            "source": "x" * (MAX_TERM_LENGTH + 1),
                            "target": "超长",
                        },
                        "not-a-dict",
                    ],
                },
                replace_custom=False,
            )
            self.assertEqual(stats, {"added": 1, "updated": 1, "skipped": 4})
            self.assertEqual(other.match_exact("heaven", "en", "zh").translated, "A二楼")

            # replace_custom=True clears old custom entries
            replace_stats = other.import_payload(
                {
                    "version": 1,
                    "entries": [
                        {
                            "category": "moba",
                            "from_code": "en",
                            "to_code": "zh",
                            "source": "scuttle",
                            "target": "河蟹",
                        }
                    ],
                },
                replace_custom=True,
            )
            self.assertEqual(replace_stats, {"added": 1, "updated": 0, "skipped": 0})
            self.assertIsNone(other.match_exact("heaven", "en", "zh"))
            self.assertEqual(other.match_exact("scuttle", "en", "zh").translated, "河蟹")

            # Bad top-level payloads raise ValueError
            for bad_payload in ([], {"version": 2, "entries": []}, {"version": 1}):
                with self.assertRaises(ValueError):
                    other.import_payload(bad_payload)  # type: ignore[arg-type]

    def test_atomic_save_utf8_no_bom_and_corrupted_file_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_path = Path(tmp) / "nested" / "glossary.json"
            store = GlossaryStore(user_path)
            store.upsert_custom_entry(
                {
                    "category": "general",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "nice shot",
                    "target": "好枪法",
                }
            )
            raw_bytes = user_path.read_bytes()
            self.assertFalse(raw_bytes.startswith(b"\xef\xbb\xbf"))
            self.assertIn("好枪法", raw_bytes.decode("utf-8"))
            # No leftover .tmp files
            self.assertEqual(list(user_path.parent.glob("*.tmp")), [])

            # Corrupt user JSON -> load() falls back to defaults without crashing
            user_path.write_text("{broken json!!!", encoding="utf-8")
            recovered = GlossaryStore(user_path)
            snap = recovered.snapshot()
            self.assertTrue(snap["enabled"])
            self.assertEqual(snap["enabled_categories"], ["general", "fps", "moba"])
            self.assertEqual(snap["custom_count"], 0)
            self.assertGreaterEqual(snap["builtin_count"], 110)

            # Corrupt builtin JSON -> still initializes gracefully
            bad_builtin = Path(tmp) / "bad_builtin.json"
            bad_builtin.write_text("not-json", encoding="utf-8")
            empty_builtin_store = GlossaryStore(Path(tmp) / "u2.json", builtin_path=bad_builtin)
            self.assertEqual(empty_builtin_store.snapshot()["builtin_count"], 0)

    def test_custom_entry_validation_and_max_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            with self.assertRaises(ValueError):
                store.upsert_custom_entry(
                    {
                        "category": "fps",
                        "from_code": "en",
                        "to_code": "zh",
                        "source": "   !!!   ",
                        "target": "空词",
                    }
                )
            with self.assertRaises(ValueError):
                store.upsert_custom_entry(
                    {
                        "category": "fps",
                        "from_code": "xx",
                        "to_code": "zh",
                        "source": "abc",
                        "target": "测试",
                    }
                )

            # Enforce MAX_CUSTOM_ENTRIES limit while still allowing update of existing key
            payload = {
                "version": 1,
                "entries": [
                    {
                        "category": "general",
                        "from_code": "en",
                        "to_code": "zh",
                        "source": f"term-{i}",
                        "target": f"术语-{i}",
                    }
                    for i in range(MAX_CUSTOM_ENTRIES)
                ],
            }
            stats = store.import_payload(payload, replace_custom=True)
            self.assertEqual(stats["added"], MAX_CUSTOM_ENTRIES)
            with self.assertRaises(ValueError):
                store.upsert_custom_entry(
                    {
                        "category": "general",
                        "from_code": "en",
                        "to_code": "zh",
                        "source": "term-overflow",
                        "target": "超限",
                    }
                )
            # Updating an existing entry at capacity still succeeds
            updated = store.upsert_custom_entry(
                {
                    "category": "general",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "term-0",
                    "target": "术语-0-更新",
                }
            )
            self.assertEqual(updated.target, "术语-0-更新")

    def test_preview_with_and_without_translator(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            inner = _RecordingTranslator(
                lambda text, _s, _t: text.replace("Please", "请")
            )

            # Exact hit does not call translator even when supplied
            exact_preview = store.preview("Cover left!", "en", "zh", translator=inner)
            self.assertEqual(exact_preview["translated"], "架住左边")
            self.assertTrue(exact_preview["exact_hit"])
            self.assertFalse(exact_preview["used_translator"])
            self.assertEqual(len(exact_preview["hits"]), 1)
            self.assertEqual(inner.calls, [])

            # Partial hit without translator shows local replacement preview
            local_preview = store.preview("Please cover left", "en", "zh", translator=None)
            self.assertEqual(local_preview["translated"], "Please 架住左边")
            self.assertFalse(local_preview["exact_hit"])
            self.assertFalse(local_preview["used_translator"])
            self.assertEqual(len(local_preview["hits"]), 1)

            # Partial hit with translator uses placeholder protection
            full_preview = store.preview("Please cover left", "en", "zh", translator=inner)
            self.assertEqual(full_preview["translated"], "请 架住左边")
            self.assertFalse(full_preview["exact_hit"])
            self.assertTrue(full_preview["used_translator"])
            self.assertEqual(len(inner.calls), 1)

            # Empty input
            empty_preview = store.preview("   ", "en", "zh", translator=inner)
            self.assertEqual(empty_preview["translated"], "")
            self.assertFalse(empty_preview["used_translator"])

    def test_gui_import_and_web_runtime_glossary_commands(self):
        import app.gui as gui_module
        from app.web_runtime import DesktopController

        self.assertTrue(hasattr(gui_module, "TranslatorApp"))
        self.assertIs(gui_module.GlossaryProvider, GlossaryProvider)
        self.assertIs(gui_module.GlossaryStore, GlossaryStore)

        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")

            class _DummyApp:
                def __init__(self, glossary_store: GlossaryStore):
                    self.glossary_store = glossary_store

            controller = DesktopController()
            dummy_app = _DummyApp(store)

            listed = controller._apply_glossary_command(
                dummy_app, "glossary_list", {"category": "fps", "from_code": "en", "to_code": "zh"}
            )
            self.assertTrue(listed["ok"])
            self.assertGreater(len(listed["entries"]), 0)
            self.assertEqual(listed["snapshot"]["custom_count"], 0)

            upserted = controller._apply_glossary_command(
                dummy_app,
                "glossary_upsert",
                {
                    "entry": {
                        "category": "fps",
                        "from_code": "en",
                        "to_code": "zh",
                        "source": "Fake A",
                        "target": "假打A",
                        "note": "战术测试",
                    }
                },
            )
            self.assertTrue(upserted["ok"])
            self.assertEqual(upserted["snapshot"]["custom_count"], 1)

            preview = controller._apply_glossary_command(
                dummy_app,
                "glossary_preview",
                {"text": "Fake A!", "from_code": "en", "to_code": "zh"},
            )
            self.assertTrue(preview["ok"])
            self.assertTrue(preview["result"]["exact_hit"])
            self.assertEqual(preview["result"]["translated"], "假打A")
            self.assertFalse(preview["result"]["used_translator"])

            exported = controller._apply_glossary_command(
                dummy_app, "glossary_export", {"include_builtin": False}
            )
            self.assertTrue(exported["ok"])
            self.assertEqual(len(exported["payload"]["entries"]), 1)

            toggled = controller._apply_glossary_command(
                dummy_app, "glossary_set_enabled", {"enabled": False}
            )
            self.assertTrue(toggled["ok"])
            self.assertFalse(toggled["snapshot"]["enabled"])

            cats = controller._apply_glossary_command(
                dummy_app, "glossary_set_categories", {"categories": ["general", "moba"]}
            )
            self.assertTrue(cats["ok"])
            self.assertEqual(cats["snapshot"]["enabled_categories"], ["general", "moba"])

            imported = controller._apply_glossary_command(
                dummy_app,
                "glossary_import",
                {
                    "payload": {
                        "version": 1,
                        "entries": [
                            {
                                "category": "moba",
                                "from_code": "en",
                                "to_code": "zh",
                                "source": "Ward river",
                                "target": "河道插眼",
                            }
                        ],
                    },
                    "replace_custom": False,
                },
            )
            self.assertTrue(imported["ok"])
            self.assertEqual(imported["stats"]["added"], 1)
            self.assertEqual(imported["snapshot"]["custom_count"], 2)

            deleted = controller._apply_glossary_command(
                dummy_app,
                "glossary_delete",
                {"from_code": "en", "to_code": "zh", "source": "Fake A"},
            )
            self.assertTrue(deleted["ok"])
            self.assertEqual(deleted["snapshot"]["custom_count"], 1)

            # Invalid input returns ok=False with Chinese error message
            missing = controller._apply_glossary_command(
                dummy_app,
                "glossary_delete",
                {"from_code": "en", "to_code": "zh", "source": "not-found"},
            )
            self.assertFalse(missing["ok"])
            self.assertIn("未找到", missing["error"])

            invalid = controller._apply_glossary_command(
                dummy_app,
                "glossary_upsert",
                {"entry": {"category": "bad", "from_code": "en", "to_code": "zh", "source": "a", "target": "b"}},
            )
            self.assertFalse(invalid["ok"])
            self.assertTrue(invalid["error"])

            # Re-enable glossary before verifying atomic rename match behavior
            reenabled = controller._apply_glossary_command(
                dummy_app, "glossary_set_enabled", {"enabled": True}
            )
            self.assertTrue(reenabled["ok"])
            self.assertTrue(reenabled["snapshot"]["enabled"])

            # Atomic rename via web_runtime previous_key
            renamed = controller._apply_glossary_command(
                dummy_app,
                "glossary_upsert",
                {
                    "entry": {
                        "category": "moba",
                        "from_code": "en",
                        "to_code": "zh",
                        "source": "Ward baron",
                        "target": "大龙插眼",
                    },
                    "previous_key": {
                        "from_code": "en",
                        "to_code": "zh",
                        "source": "Ward river",
                    },
                },
            )
            self.assertTrue(renamed["ok"])
            self.assertEqual(renamed["snapshot"]["custom_count"], 1)
            self.assertIsNone(store.match_exact("Ward river", "en", "zh"))
            self.assertEqual(store.match_exact("Ward baron", "en", "zh").translated, "大龙插眼")

            # Reject non-bool strings for boolean flags & oversized preview text
            bad_bool_enabled = controller._apply_glossary_command(
                dummy_app, "glossary_set_enabled", {"enabled": "false"}
            )
            self.assertFalse(bad_bool_enabled["ok"])
            self.assertIn("参数类型无效", bad_bool_enabled["error"])

            bad_bool_list = controller._apply_glossary_command(
                dummy_app, "glossary_list", {"include_builtin": "true"}
            )
            self.assertFalse(bad_bool_list["ok"])

            bad_bool_import = controller._apply_glossary_command(
                dummy_app,
                "glossary_import",
                {"payload": {"version": 1, "entries": []}, "replace_custom": "false"},
            )
            self.assertFalse(bad_bool_import["ok"])

            bad_bool_export = controller._apply_glossary_command(
                dummy_app, "glossary_export", {"include_builtin": 1}
            )
            self.assertFalse(bad_bool_export["ok"])

            too_long_preview = controller._apply_glossary_command(
                dummy_app,
                "glossary_preview",
                {"text": "a" * 1001, "from_code": "en", "to_code": "zh"},
            )
            self.assertFalse(too_long_preview["ok"])
            self.assertIn("1000", too_long_preview["error"])

    def test_upsert_previous_key_punctuation_tweak_and_full_capacity_rename(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            store.upsert_custom_entry(
                {
                    "category": "fps",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "Rush B",
                    "target": "冲B",
                }
            )
            # Tweaking trailing punctuation/spaces with previous_key keeps entry intact
            tweaked = store.upsert_custom_entry(
                {
                    "category": "fps",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "  Rush   B!! ",
                    "target": "快冲B点",
                },
                previous_key=("en", "zh", "Rush B"),
            )
            self.assertEqual(tweaked.target, "快冲B点")
            self.assertEqual(store.snapshot()["custom_count"], 1)
            self.assertEqual(store.match_exact("Rush B", "en", "zh").translated, "快冲B点")

            # At MAX_CUSTOM_ENTRIES capacity, renaming via previous_key succeeds in place
            bulk = [
                {
                    "category": "general",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": f"cap-term-{i}",
                    "target": f"满容词条-{i}",
                }
                for i in range(MAX_CUSTOM_ENTRIES)
            ]
            store.import_payload({"version": 1, "entries": bulk}, replace_custom=True)
            self.assertEqual(store.snapshot()["custom_count"], MAX_CUSTOM_ENTRIES)

            renamed = store.upsert_custom_entry(
                {
                    "category": "general",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "cap-term-renamed",
                    "target": "已重命名词条",
                },
                previous_key=("en", "zh", "cap-term-0"),
            )
            self.assertEqual(renamed.source, "cap-term-renamed")
            self.assertEqual(store.snapshot()["custom_count"], MAX_CUSTOM_ENTRIES)
            self.assertIsNone(store.match_exact("cap-term-0", "en", "zh"))
            self.assertEqual(
                store.match_exact("cap-term-renamed", "en", "zh").translated,
                "已重命名词条",
            )

    def test_trailing_punctuation_entry_matches_exact_and_in_sentence(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            store.upsert_custom_entry(
                {
                    "category": "fps",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "Hold B!",
                    "target": "守住B点",
                }
            )
            self.assertEqual(store.match_exact("Hold B", "en", "zh").translated, "守住B点")
            self.assertEqual(store.match_exact("Hold B!", "en", "zh").translated, "守住B点")

            in_sent = store.apply_terms("Please hold B now", "en", "zh")
            self.assertIsNotNone(in_sent)
            self.assertEqual(in_sent.translated, "Please 守住B点 now")
            # Right ASCII word boundary still applies after stripping trailing punctuation
            self.assertIsNone(store.apply_terms("Please hold B2 now", "en", "zh"))

    def test_save_oserror_rolls_back_memory_state_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")
            store.upsert_custom_entry(
                {
                    "category": "fps",
                    "from_code": "en",
                    "to_code": "zh",
                    "source": "Smoke mid",
                    "target": "中路封烟",
                }
            )
            # Warm cache before failing mutations
            self.assertEqual(store.match_exact("Smoke mid", "en", "zh").translated, "中路封烟")

            real_save = store.save

            def _failing_save() -> None:
                raise OSError("disk full")

            store.save = _failing_save  # type: ignore[method-assign]
            try:
                with self.assertRaises(OSError):
                    store.set_enabled(False)
                self.assertTrue(store.enabled)
                self.assertEqual(store.match_exact("Smoke mid", "en", "zh").translated, "中路封烟")

                with self.assertRaises(OSError):
                    store.set_enabled_categories(["moba"])
                self.assertEqual(store.enabled_categories, ("general", "fps", "moba"))

                with self.assertRaises(OSError):
                    store.upsert_custom_entry(
                        {
                            "category": "fps",
                            "from_code": "en",
                            "to_code": "zh",
                            "source": "Flash A",
                            "target": "A点闪光",
                        }
                    )
                self.assertEqual(store.snapshot()["custom_count"], 1)
                self.assertIsNone(store.match_exact("Flash A", "en", "zh"))

                with self.assertRaises(OSError):
                    store.delete_custom_entry("en", "zh", "Smoke mid")
                self.assertEqual(store.snapshot()["custom_count"], 1)
                self.assertEqual(store.match_exact("Smoke mid", "en", "zh").translated, "中路封烟")

                with self.assertRaises(OSError):
                    store.import_payload(
                        {
                            "version": 1,
                            "entries": [
                                {
                                    "category": "moba",
                                    "from_code": "en",
                                    "to_code": "zh",
                                    "source": "Baron now",
                                    "target": "立刻大龙",
                                }
                            ],
                        },
                        replace_custom=True,
                    )
                self.assertEqual(store.snapshot()["custom_count"], 1)
                self.assertEqual(store.match_exact("Smoke mid", "en", "zh").translated, "中路封烟")
            finally:
                store.save = real_save  # type: ignore[method-assign]

    def test_exact_only_prevents_korean_and_japanese_single_char_false_positives(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GlossaryStore(Path(tmp) / "glossary.json")

            # Standalone exact calls still match
            self.assertEqual(store.match_exact("적!", "ko", "zh").translated, "敌人")
            self.assertEqual(store.match_exact("敵！", "ja", "zh").translated, "敌人")
            self.assertEqual(store.match_exact("右", "ja", "zh").translated, "右边")
            self.assertEqual(store.match_exact("左", "ja", "zh").translated, "左边")

            # Everyday in-sentence uses must NOT be corrupted by single-char replacements
            self.assertIsNone(store.apply_terms("본 적 있어", "ko", "zh"))
            self.assertIsNone(store.apply_terms("素敵なゲームだね", "ja", "zh"))
            self.assertIsNone(store.apply_terms("左右を確認する", "ja", "zh"))

            # Multi-char tactical phrases still match cleanly inside sentences
            ja_hit = store.apply_terms("右側に敵いるよ", "ja", "zh")
            self.assertIsNotNone(ja_hit)
            self.assertIn("右边", ja_hit.translated)
            self.assertIn("有敌人", ja_hit.translated)


class WebRuntimeGlossaryCommandTests(unittest.TestCase):
    """Tests for DesktopController._apply_glossary_command and _parse_bool_arg."""

    def _make_controller(self, tmp_dir: str):
        from types import SimpleNamespace
        from app.web_runtime import DesktopController

        store = GlossaryStore(Path(tmp_dir) / "glossary.json")
        fake_app = SimpleNamespace(glossary_store=store)
        controller = object.__new__(DesktopController)
        raw_apply = controller._apply_glossary_command
        controller._apply_glossary_command = lambda action, data: raw_apply(  # type: ignore[method-assign]
            fake_app, action, data
        )
        return controller, store

    def test_glossary_list_returns_entries_and_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, _store = self._make_controller(tmp)
            res = ctrl._apply_glossary_command(
                "glossary_list",
                {"category": "fps", "from_code": "en", "to_code": "zh", "query": "cover"},
            )
            self.assertTrue(res["ok"])
            self.assertIn("snapshot", res)
            self.assertTrue(len(res["entries"]) >= 1)
            self.assertTrue(all(e["category"] == "fps" for e in res["entries"]))

    def test_glossary_set_enabled_valid_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, store = self._make_controller(tmp)
            res_ok = ctrl._apply_glossary_command("glossary_set_enabled", {"enabled": False})
            self.assertTrue(res_ok["ok"])
            self.assertFalse(store.snapshot()["enabled"])

            for bad in ("false", "true", 1, 0, None):
                res_bad = ctrl._apply_glossary_command("glossary_set_enabled", {"enabled": bad})
                self.assertFalse(res_bad["ok"])

    def test_glossary_set_categories_valid_and_non_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, store = self._make_controller(tmp)
            res_ok = ctrl._apply_glossary_command(
                "glossary_set_categories", {"categories": ["fps"]}
            )
            self.assertTrue(res_ok["ok"])
            self.assertEqual(store.snapshot()["enabled_categories"], ["fps"])

            for bad in ("fps", {"fps": True}, None, 123):
                res_bad = ctrl._apply_glossary_command(
                    "glossary_set_categories", {"categories": bad}
                )
                self.assertFalse(res_bad["ok"])

    def test_glossary_upsert_and_previous_key_rename(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, store = self._make_controller(tmp)
            res_add = ctrl._apply_glossary_command(
                "glossary_upsert",
                {
                    "entry": {
                        "category": "fps",
                        "from_code": "en",
                        "to_code": "zh",
                        "source": "drop awp",
                        "target": "发狙",
                    }
                },
            )
            self.assertTrue(res_add["ok"])
            self.assertEqual(store.snapshot()["custom_count"], 1)

            res_ren = ctrl._apply_glossary_command(
                "glossary_upsert",
                {
                    "previous_key": {
                        "from_code": "en",
                        "to_code": "zh",
                        "source": "drop awp",
                    },
                    "entry": {
                        "category": "fps",
                        "from_code": "en",
                        "to_code": "zh",
                        "source": "drop sniper",
                        "target": "发大狙",
                    },
                },
            )
            self.assertTrue(res_ren["ok"])
            self.assertEqual(store.snapshot()["custom_count"], 1)
            self.assertIsNone(store.match_exact("drop awp", "en", "zh"))
            self.assertEqual(store.match_exact("drop sniper", "en", "zh").translated, "发大狙")

    def test_glossary_upsert_rejects_non_dict_entry_and_previous_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, _store = self._make_controller(tmp)
            self.assertFalse(
                ctrl._apply_glossary_command("glossary_upsert", {"entry": "bad"})["ok"]
            )
            self.assertFalse(
                ctrl._apply_glossary_command(
                    "glossary_upsert",
                    {
                        "entry": {
                            "category": "fps",
                            "from_code": "en",
                            "to_code": "zh",
                            "source": "hi",
                            "target": "嗨",
                        },
                        "previous_key": "not-a-dict",
                    },
                )["ok"]
            )

    def test_glossary_delete_normal_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, _store = self._make_controller(tmp)
            ctrl._apply_glossary_command(
                "glossary_upsert",
                {
                    "entry": {
                        "category": "general",
                        "from_code": "en",
                        "to_code": "zh",
                        "source": "glhf",
                        "target": "玩得开心",
                    }
                },
            )
            res_del = ctrl._apply_glossary_command(
                "glossary_delete",
                {"from_code": "en", "to_code": "zh", "source": "glhf"},
            )
            self.assertTrue(res_del["ok"])
            self.assertTrue(res_del["deleted"])

            res_missing = ctrl._apply_glossary_command(
                "glossary_delete",
                {"from_code": "en", "to_code": "zh", "source": "glhf"},
            )
            self.assertFalse(res_missing["ok"])
            self.assertIn("未找到", res_missing["error"])

    def test_glossary_import_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, store = self._make_controller(tmp)
            payload = {
                "version": 1,
                "entries": [
                    {
                        "category": "moba",
                        "from_code": "en",
                        "to_code": "zh",
                        "source": "blue buff",
                        "target": "蓝buff",
                    }
                ],
            }
            res_imp = ctrl._apply_glossary_command(
                "glossary_import", {"payload": payload, "replace_custom": True}
            )
            self.assertTrue(res_imp["ok"])
            self.assertEqual(res_imp["stats"]["added"], 1)
            self.assertEqual(store.snapshot()["custom_count"], 1)

            res_exp = ctrl._apply_glossary_command(
                "glossary_export", {"include_builtin": False}
            )
            self.assertTrue(res_exp["ok"])
            self.assertEqual(len(res_exp["payload"]["entries"]), 1)

    def test_glossary_import_and_export_reject_non_bool(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, _store = self._make_controller(tmp)
            self.assertFalse(
                ctrl._apply_glossary_command(
                    "glossary_import",
                    {"payload": {"version": 1, "entries": []}, "replace_custom": "false"},
                )["ok"]
            )
            self.assertFalse(
                ctrl._apply_glossary_command(
                    "glossary_export", {"include_builtin": 1}
                )["ok"]
            )
            self.assertFalse(
                ctrl._apply_glossary_command(
                    "glossary_list", {"include_builtin": "true"}
                )["ok"]
            )

    def test_glossary_preview_normal_and_too_long(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, _store = self._make_controller(tmp)
            res = ctrl._apply_glossary_command(
                "glossary_preview",
                {"text": "cover left", "from_code": "en", "to_code": "zh"},
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["result"]["exact_hit"])
            self.assertEqual(res["result"]["translated"], "架住左边")

            res_long = ctrl._apply_glossary_command(
                "glossary_preview",
                {"text": "a" * 1001, "from_code": "en", "to_code": "zh"},
            )
            self.assertFalse(res_long["ok"])

    def test_glossary_save_oserror_returns_error_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, store = self._make_controller(tmp)
            original_save = store.save

            def _boom():
                raise OSError("disk full")

            store.save = _boom  # type: ignore[method-assign]
            try:
                res = ctrl._apply_glossary_command(
                    "glossary_set_enabled", {"enabled": False}
                )
            finally:
                store.save = original_save  # type: ignore[method-assign]

            self.assertFalse(res["ok"])
            self.assertIn("保存术语库文件失败", res["error"])
            self.assertTrue(store.snapshot()["enabled"])

    def test_glossary_unknown_action_returns_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, _store = self._make_controller(tmp)
            res = ctrl._apply_glossary_command("glossary_nonexistent", {})
            self.assertFalse(res["ok"])

    def test_parse_bool_arg_strict(self):
        from app.web_runtime import DesktopController

        self.assertTrue(DesktopController._parse_bool_arg({"x": True}, "x", False))
        self.assertFalse(DesktopController._parse_bool_arg({"x": False}, "x", True))
        self.assertTrue(DesktopController._parse_bool_arg({}, "x", True))
        for bad in ("true", "false", 1, 0, []):
            with self.assertRaises(ValueError):
                DesktopController._parse_bool_arg({"x": bad}, "x", False)


if __name__ == "__main__":
    unittest.main()
