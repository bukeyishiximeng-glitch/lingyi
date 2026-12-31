"""Game tactical glossary storage, phrase matcher, and TranslationProvider wrapper."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import threading
from typing import Any
import uuid

from pipeline.mt import SUPPORTED_LANGUAGES


GLOSSARY_CATEGORIES: dict[str, str] = {
    "general": "通用",
    "fps": "FPS",
    "moba": "MOBA",
}
BUILTIN_GLOSSARY_PATH: Path = Path(__file__).with_name("game_glossary.json")
MAX_CUSTOM_ENTRIES = 1000
MAX_TERM_LENGTH = 120

_VALID_LANGUAGE_CODES: frozenset[str] = frozenset(SUPPORTED_LANGUAGES.values())
_WHITESPACE_RE = re.compile(r"\s+")
_TRAILING_PUNCT_RE = re.compile(r"[\s.!?,。！？，]+$")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")


def _is_ascii_alnum(ch: str) -> bool:
    """Return True when a single character is an ASCII letter or digit."""

    return ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ("0" <= ch <= "9")


def _strip_trailing_punct(text: str) -> str:
    """Collapse whitespace and strip common trailing sentence punctuation."""

    if not text:
        return ""
    collapsed = _WHITESPACE_RE.sub(" ", text).strip()
    if not collapsed:
        return ""
    return _TRAILING_PUNCT_RE.sub("", collapsed).strip()


def normalize_phrase(text: str) -> str:
    """Normalize a phrase into a canonical matching key.

    Strips outer whitespace, collapses internal whitespace, removes common
    sentence-ending punctuation (`. ! ? , 。 ！ ？ ，`), and lowercases text.
    """

    return _strip_trailing_punct(text).lower()


@dataclass(frozen=True)
class GlossaryEntry:
    """Single directional glossary entry (builtin or user custom)."""

    category: str
    from_code: str
    to_code: str
    source: str
    target: str
    note: str = ""
    builtin: bool = False
    enabled: bool = True
    exact_only: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize entry into a plain dict suitable for JSON/WebView APIs."""

        return {
            "category": self.category,
            "from_code": self.from_code,
            "to_code": self.to_code,
            "source": self.source,
            "target": self.target,
            "note": self.note,
            "builtin": self.builtin,
            "enabled": self.enabled,
            "exact_only": self.exact_only,
        }


@dataclass(frozen=True)
class GlossaryMatchResult:
    """Result returned by glossary exact-match or in-sentence term replacement."""

    translated: str
    exact_hit: bool
    hits: tuple[dict[str, str], ...]


@dataclass(frozen=True)
class _CompiledPairRules:
    """Cached matcher state for one active `(from_code, to_code)` pair."""

    exact_map: dict[str, GlossaryEntry]
    ordered_entries: tuple[GlossaryEntry, ...]
    pattern: re.Pattern[str] | None


def _entry_key(from_code: str, to_code: str, source: str) -> tuple[str, str, str]:
    """Return canonical deduplication key `(from_code, to_code, normalized_source)`."""

    return (
        from_code.strip().lower(),
        to_code.strip().lower(),
        normalize_phrase(source),
    )


def _entry_hit(entry: GlossaryEntry) -> dict[str, str]:
    """Build a hit metadata record for UI display and diagnostics."""

    return {
        "source": entry.source,
        "target": entry.target,
        "category": entry.category,
        "origin": "builtin" if entry.builtin else "custom",
    }


def _parse_entry(raw: Any, *, builtin: bool) -> GlossaryEntry:
    """Validate and parse a raw dict into a `GlossaryEntry`.

    Raises `ValueError` when required fields, language codes, category, or
    length limits are invalid.
    """

    if not isinstance(raw, dict):
        raise ValueError("术语词条必须为对象")

    category = str(raw.get("category", "")).strip().lower()
    if category not in GLOSSARY_CATEGORIES:
        raise ValueError(f"无效术语分类: {category!r}")

    from_code = str(raw.get("from_code", "")).strip().lower()
    to_code = str(raw.get("to_code", "")).strip().lower()
    if from_code not in _VALID_LANGUAGE_CODES:
        raise ValueError(f"不支持的源语言代码: {from_code!r}")
    if to_code not in _VALID_LANGUAGE_CODES:
        raise ValueError(f"不支持的目标语言代码: {to_code!r}")
    if from_code == to_code:
        raise ValueError("源语言与目标语言不能相同")

    raw_source = raw.get("source")
    raw_target = raw.get("target")
    if not isinstance(raw_source, str) or not isinstance(raw_target, str):
        raise ValueError("源术语和目标译文必须为字符串")

    source = _WHITESPACE_RE.sub(" ", raw_source).strip()
    target = _WHITESPACE_RE.sub(" ", raw_target).strip()
    if not source or not normalize_phrase(source):
        raise ValueError("源术语不能为空")
    if not target:
        raise ValueError("目标译文不能为空")
    if len(source) > MAX_TERM_LENGTH:
        raise ValueError(f"源术语长度不能超过 {MAX_TERM_LENGTH} 个字符")
    if len(target) > MAX_TERM_LENGTH:
        raise ValueError(f"目标译文长度不能超过 {MAX_TERM_LENGTH} 个字符")

    raw_note = raw.get("note", "")
    if raw_note is None:
        note = ""
    elif isinstance(raw_note, str):
        note = _WHITESPACE_RE.sub(" ", raw_note).strip()
    else:
        raise ValueError("备注必须为字符串")
    if len(note) > MAX_TERM_LENGTH:
        raise ValueError(f"备注长度不能超过 {MAX_TERM_LENGTH} 个字符")

    raw_enabled = raw.get("enabled", True)
    if not isinstance(raw_enabled, bool):
        raise ValueError("enabled 字段必须为布尔值")

    raw_exact_only = raw.get("exact_only", False)
    if not isinstance(raw_exact_only, bool):
        raise ValueError("exact_only 字段必须为布尔值")

    return GlossaryEntry(
        category=category,
        from_code=from_code,
        to_code=to_code,
        source=source,
        target=target,
        note=note,
        builtin=builtin,
        enabled=raw_enabled,
        exact_only=raw_exact_only,
    )


def _build_entry_fragment(source: str) -> str:
    """Build a boundary-aware regex fragment for one glossary source phrase.

    Strips trailing sentence punctuation first so in-sentence matching stays
    consistent with `normalize_phrase` / `match_exact`, and applies ASCII
    word-boundary lookarounds only when the core phrase starts/ends with ASCII
    alphanumeric characters.
    """

    core = _strip_trailing_punct(source) or source
    parts = core.split(" ")
    if len(parts) > 1:
        body = r"\s+".join(re.escape(part) for part in parts)
    else:
        body = re.escape(core)
    prefix = r"(?<![A-Za-z0-9])" if _is_ascii_alnum(core[0]) else ""
    suffix = r"(?![A-Za-z0-9])" if _is_ascii_alnum(core[-1]) else ""
    return f"{prefix}{body}{suffix}"


def _choose_placeholder_prefix(text: str) -> str:
    """Pick a placeholder token prefix guaranteed not to appear in `text`."""

    upper = text.upper()
    prefix = "LYTERM"
    suffix_idx = 0
    while prefix in upper:
        suffix_idx += 1
        prefix = f"LYTERM{suffix_idx}X"
    return prefix


class GlossaryStore:
    """Thread-safe manager for builtin and user-custom game tactical glossaries.

    Handles tolerant JSON loading, atomic persistence, category/global toggles,
    custom overrides over builtin entries, and compiled phrase matching.
    """

    def __init__(self, user_path: Path, builtin_path: Path = BUILTIN_GLOSSARY_PATH):
        self.user_path = Path(user_path)
        self.builtin_path = Path(builtin_path)
        self._lock = threading.RLock()
        self._enabled: bool = True
        self._enabled_categories: tuple[str, ...] = tuple(GLOSSARY_CATEGORIES.keys())
        self._builtin_entries: list[GlossaryEntry] = []
        self._custom_entries: list[GlossaryEntry] = []
        self._pair_cache: dict[tuple[str, str], _CompiledPairRules] = {}
        self.load()

    @property
    def enabled(self) -> bool:
        """Whether glossary lookup and replacement are currently active."""

        with self._lock:
            return self._enabled

    @property
    def enabled_categories(self) -> tuple[str, ...]:
        """Tuple of currently enabled glossary category keys."""

        with self._lock:
            return self._enabled_categories

    def _invalidate_cache(self) -> None:
        self._pair_cache.clear()

    def load(self) -> None:
        """Load builtin and user glossary files, falling back safely on errors."""

        with self._lock:
            self._builtin_entries = self._load_builtin_entries()
            enabled = True
            enabled_categories: tuple[str, ...] = tuple(GLOSSARY_CATEGORIES.keys())
            custom_entries: list[GlossaryEntry] = []

            try:
                raw_text = self.user_path.read_text(encoding="utf-8-sig")
                data = json.loads(raw_text)
            except (OSError, ValueError, TypeError):
                data = None

            if isinstance(data, dict):
                raw_enabled = data.get("enabled")
                if isinstance(raw_enabled, bool):
                    enabled = raw_enabled

                raw_categories = data.get("enabled_categories")
                if isinstance(raw_categories, list):
                    deduped: list[str] = []
                    for item in raw_categories:
                        if isinstance(item, str):
                            cat = item.strip().lower()
                            if cat in GLOSSARY_CATEGORIES and cat not in deduped:
                                deduped.append(cat)
                    enabled_categories = tuple(deduped)

                raw_custom = data.get("custom_entries")
                if isinstance(raw_custom, list):
                    custom_by_key: dict[tuple[str, str, str], int] = {}
                    for item in raw_custom:
                        try:
                            parsed = _parse_entry(item, builtin=False)
                        except ValueError:
                            continue
                        key = _entry_key(parsed.from_code, parsed.to_code, parsed.source)
                        if key in custom_by_key:
                            custom_entries[custom_by_key[key]] = parsed
                        elif len(custom_entries) < MAX_CUSTOM_ENTRIES:
                            custom_by_key[key] = len(custom_entries)
                            custom_entries.append(parsed)

            self._enabled = enabled
            self._enabled_categories = enabled_categories
            self._custom_entries = custom_entries
            self._invalidate_cache()

    def _load_builtin_entries(self) -> list[GlossaryEntry]:
        try:
            raw_text = self.builtin_path.read_text(encoding="utf-8-sig")
            data = json.loads(raw_text)
        except (OSError, ValueError, TypeError):
            return []
        if not isinstance(data, dict):
            return []
        raw_entries = data.get("entries")
        if not isinstance(raw_entries, list):
            return []
        entries: list[GlossaryEntry] = []
        seen_keys: dict[tuple[str, str, str], int] = {}
        for item in raw_entries:
            try:
                parsed = _parse_entry(item, builtin=True)
            except ValueError:
                continue
            key = _entry_key(parsed.from_code, parsed.to_code, parsed.source)
            if key in seen_keys:
                entries[seen_keys[key]] = parsed
            else:
                seen_keys[key] = len(entries)
                entries.append(parsed)
        return entries

    def save(self) -> None:
        """Persist user glossary config and custom entries atomically as UTF-8 JSON."""

        with self._lock:
            self.user_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "enabled": self._enabled,
                "enabled_categories": list(self._enabled_categories),
                "custom_entries": [
                    {
                        "category": entry.category,
                        "from_code": entry.from_code,
                        "to_code": entry.to_code,
                        "source": entry.source,
                        "target": entry.target,
                        "note": entry.note,
                        "enabled": entry.enabled,
                        "exact_only": entry.exact_only,
                    }
                    for entry in self._custom_entries
                ],
            }
            encoded = json.dumps(payload, ensure_ascii=False, indent=2)
            temp_path = self.user_path.with_name(
                f".{self.user_path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
            )
            try:
                temp_path.write_text(encoded, encoding="utf-8")
                os.replace(temp_path, self.user_path)
            except Exception:
                temp_path.unlink(missing_ok=True)
                raise

    def set_enabled(self, enabled: bool) -> None:
        """Toggle the global glossary master switch and persist to disk."""

        with self._lock:
            prev_enabled = self._enabled
            self._enabled = bool(enabled)
            self._invalidate_cache()
            try:
                self.save()
            except OSError:
                self._enabled = prev_enabled
                self._invalidate_cache()
                raise

    def set_enabled_categories(self, categories: list[str] | tuple[str, ...]) -> None:
        """Set active glossary categories, validating every category key."""

        if not isinstance(categories, (list, tuple)):
            raise ValueError("enabled_categories 必须为列表或元组")
        normalized: list[str] = []
        for item in categories:
            if not isinstance(item, str):
                raise ValueError(f"无效术语分类: {item!r}")
            cat = item.strip().lower()
            if cat not in GLOSSARY_CATEGORIES:
                raise ValueError(f"无效术语分类: {item!r}")
            if cat not in normalized:
                normalized.append(cat)

        with self._lock:
            prev_categories = self._enabled_categories
            self._enabled_categories = tuple(normalized)
            self._invalidate_cache()
            try:
                self.save()
            except OSError:
                self._enabled_categories = prev_categories
                self._invalidate_cache()
                raise

    def upsert_custom_entry(
        self,
        entry: dict[str, Any],
        previous_key: tuple[str, str, str] | None = None,
    ) -> GlossaryEntry:
        """Insert, overwrite, or atomically rename one user custom entry.

        Entries sharing `(from_code, to_code, normalize_phrase(source))` overwrite
        the previous custom entry in place. When `previous_key` is provided and
        differs from the new normalized key, the old entry is replaced atomically
        inside the lock (including at full `MAX_CUSTOM_ENTRIES` capacity).
        """

        parsed = _parse_entry(entry, builtin=False)
        new_key = _entry_key(parsed.from_code, parsed.to_code, parsed.source)
        prev_norm_key: tuple[str, str, str] | None = None
        if previous_key is not None:
            if not isinstance(previous_key, (tuple, list)) or len(previous_key) != 3:
                raise ValueError("previous_key 格式无效")
            candidate_prev = _entry_key(
                str(previous_key[0]), str(previous_key[1]), str(previous_key[2])
            )
            if candidate_prev[2] and candidate_prev != new_key:
                prev_norm_key = candidate_prev

        with self._lock:
            prev_entries = list(self._custom_entries)
            existing_idx: int | None = None
            prev_idx: int | None = None
            for idx, existing in enumerate(prev_entries):
                existing_key = _entry_key(
                    existing.from_code, existing.to_code, existing.source
                )
                if existing_key == new_key:
                    existing_idx = idx
                elif prev_norm_key is not None and existing_key == prev_norm_key:
                    prev_idx = idx

            updated = list(prev_entries)
            if existing_idx is not None:
                updated[existing_idx] = parsed
                if prev_idx is not None:
                    del updated[prev_idx]
            elif prev_idx is not None:
                # 就地替换旧键，满容量时也允许改键重命名
                updated[prev_idx] = parsed
            else:
                if len(updated) >= MAX_CUSTOM_ENTRIES:
                    raise ValueError(f"自定义术语数量已达上限（{MAX_CUSTOM_ENTRIES} 条）")
                updated.append(parsed)

            self._custom_entries = updated
            self._invalidate_cache()
            try:
                self.save()
            except OSError:
                self._custom_entries = prev_entries
                self._invalidate_cache()
                raise
            return parsed

    def delete_custom_entry(self, from_code: str, to_code: str, source: str) -> bool:
        """Delete a custom entry by language pair and normalized source phrase."""

        key = _entry_key(from_code, to_code, source)
        if not key[2]:
            return False
        with self._lock:
            for idx, existing in enumerate(self._custom_entries):
                if _entry_key(existing.from_code, existing.to_code, existing.source) == key:
                    prev_entries = list(self._custom_entries)
                    del self._custom_entries[idx]
                    self._invalidate_cache()
                    try:
                        self.save()
                    except OSError:
                        self._custom_entries = prev_entries
                        self._invalidate_cache()
                        raise
                    return True
        return False

    def export_payload(self, include_builtin: bool = False) -> dict[str, Any]:
        """Export glossary entries into a versioned JSON-serializable payload."""

        with self._lock:
            entries = self._merged_entries(include_builtin=include_builtin)
            return {
                "version": 1,
                "entries": [entry.to_dict() for entry in entries],
            }

    def import_payload(
        self, payload: dict[str, Any], replace_custom: bool = False
    ) -> dict[str, int]:
        """Validate and import custom entries from a JSON payload.

        Accepts payloads containing an `"entries"` or `"custom_entries"` list.
        Invalid individual items are skipped; malformed top-level payloads raise
        `ValueError`. Returns `{"added": ..., "updated": ..., "skipped": ...}`.
        """

        if not isinstance(payload, dict):
            raise ValueError("导入数据必须为 JSON 对象")
        if "version" in payload:
            version = payload["version"]
            if isinstance(version, bool) or version != 1:
                raise ValueError(f"不支持的术语库版本: {version!r}")

        if "entries" in payload:
            raw_entries = payload["entries"]
        elif "custom_entries" in payload:
            raw_entries = payload["custom_entries"]
        else:
            raise ValueError("导入数据缺少 entries 字段")

        if not isinstance(raw_entries, list):
            raise ValueError("导入词条列表格式无效")

        added = 0
        updated = 0
        skipped = 0

        with self._lock:
            if replace_custom:
                working: list[GlossaryEntry] = []
                index_by_key: dict[tuple[str, str, str], int] = {}
            else:
                working = list(self._custom_entries)
                index_by_key = {
                    _entry_key(e.from_code, e.to_code, e.source): i
                    for i, e in enumerate(working)
                }

            for raw_item in raw_entries:
                try:
                    parsed = _parse_entry(raw_item, builtin=False)
                except ValueError:
                    skipped += 1
                    continue
                key = _entry_key(parsed.from_code, parsed.to_code, parsed.source)
                if key in index_by_key:
                    working[index_by_key[key]] = parsed
                    updated += 1
                elif len(working) < MAX_CUSTOM_ENTRIES:
                    index_by_key[key] = len(working)
                    working.append(parsed)
                    added += 1
                else:
                    skipped += 1

            prev_entries = list(self._custom_entries)
            self._custom_entries = working
            self._invalidate_cache()
            try:
                self.save()
            except OSError:
                self._custom_entries = prev_entries
                self._invalidate_cache()
                raise

        return {"added": added, "updated": updated, "skipped": skipped}

    def _merged_entries(self, *, include_builtin: bool) -> list[GlossaryEntry]:
        """Return custom entries first, followed by non-overridden builtin entries."""

        result = list(self._custom_entries)
        if not include_builtin:
            return result
        custom_keys = {
            _entry_key(e.from_code, e.to_code, e.source) for e in self._custom_entries
        }
        for entry in self._builtin_entries:
            if _entry_key(entry.from_code, entry.to_code, entry.source) not in custom_keys:
                result.append(entry)
        return result

    def list_entries(
        self,
        category: str = "",
        query: str = "",
        from_code: str = "",
        to_code: str = "",
        include_builtin: bool = True,
    ) -> list[dict[str, Any]]:
        """List glossary entries with optional category, language, and text filters."""

        cat_filter = category.strip().lower()
        src_filter = from_code.strip().lower()
        tgt_filter = to_code.strip().lower()
        query_filter = query.strip().lower()

        with self._lock:
            merged = self._merged_entries(include_builtin=include_builtin)

        filtered: list[dict[str, Any]] = []
        for entry in merged:
            if cat_filter and entry.category != cat_filter:
                continue
            if src_filter and entry.from_code != src_filter:
                continue
            if tgt_filter and entry.to_code != tgt_filter:
                continue
            if query_filter:
                haystack = f"{entry.source}\n{entry.target}\n{entry.note}".lower()
                if query_filter not in haystack:
                    continue
            filtered.append(entry.to_dict())
        return filtered

    def snapshot(self) -> dict[str, Any]:
        """Return summary metadata for direct WebView UI rendering."""

        with self._lock:
            return {
                "enabled": self._enabled,
                "enabled_categories": list(self._enabled_categories),
                "categories": dict(GLOSSARY_CATEGORIES),
                "builtin_count": len(self._builtin_entries),
                "custom_count": len(self._custom_entries),
            }

    def _compiled_rules(self, from_code: str, to_code: str) -> _CompiledPairRules:
        """Build or retrieve cached compiled matching rules for a language pair."""

        src = from_code.strip().lower()
        tgt = to_code.strip().lower()
        if not self._enabled or not src or not tgt or src == tgt:
            return _CompiledPairRules(exact_map={}, ordered_entries=(), pattern=None)

        pair = (src, tgt)
        cached = self._pair_cache.get(pair)
        if cached is not None:
            return cached

        # Overlay custom entries onto builtin entries by normalized source key first
        # so custom entries (including disabled ones) take precedence over builtin.
        by_norm: dict[str, GlossaryEntry] = {}
        for entry in self._builtin_entries:
            if entry.from_code == src and entry.to_code == tgt:
                by_norm[normalize_phrase(entry.source)] = entry
        for entry in self._custom_entries:
            if entry.from_code == src and entry.to_code == tgt:
                by_norm[normalize_phrase(entry.source)] = entry

        active_cats = set(self._enabled_categories)
        exact_map = {
            norm: entry
            for norm, entry in by_norm.items()
            if entry.enabled and entry.category in active_cats
        }
        # 标记为 exact_only 的高频单字词仅参与整句精确匹配，避免句内无边界误替换
        in_sentence_entries = [
            item for item in exact_map.values() if not item.exact_only
        ]
        ordered = tuple(
            sorted(
                in_sentence_entries,
                key=lambda item: (
                    -len(_strip_trailing_punct(item.source)),
                    item.builtin,
                    item.source.lower(),
                ),
            )
        )
        if ordered:
            combined = "|".join(_build_entry_fragment(item.source) for item in ordered)
            pattern: re.Pattern[str] | None = re.compile(combined, re.IGNORECASE)
        else:
            pattern = None

        compiled = _CompiledPairRules(
            exact_map=exact_map,
            ordered_entries=ordered,
            pattern=pattern,
        )
        self._pair_cache[pair] = compiled
        return compiled

    def _resolve_match_entry(
        self, matched_text: str, rules: _CompiledPairRules
    ) -> GlossaryEntry | None:
        norm = normalize_phrase(matched_text)
        entry = rules.exact_map.get(norm)
        if entry is not None:
            return entry
        folded = matched_text.casefold()
        for candidate in rules.ordered_entries:
            if candidate.source.casefold() == folded:
                return candidate
        return None

    def match_exact(
        self, text: str, from_code: str, to_code: str
    ) -> GlossaryMatchResult | None:
        """Return an exact whole-utterance glossary match, or `None`."""

        key = normalize_phrase(text)
        if not key:
            return None
        with self._lock:
            rules = self._compiled_rules(from_code, to_code)
            entry = rules.exact_map.get(key)
        if entry is None:
            return None
        return GlossaryMatchResult(
            translated=entry.target,
            exact_hit=True,
            hits=(_entry_hit(entry),),
        )

    def apply_terms(
        self, text: str, from_code: str, to_code: str
    ) -> GlossaryMatchResult | None:
        """Replace in-sentence glossary terms in a single non-overlapping pass.

        Matches longest source phrases first and returns `None` when no terms match.
        """

        if not text or not text.strip():
            return None
        with self._lock:
            rules = self._compiled_rules(from_code, to_code)
            if rules.pattern is None:
                return None

            hits: list[dict[str, str]] = []
            seen_hits: set[tuple[str, str, str, str]] = set()

            def _replace(match: re.Match[str]) -> str:
                entry = self._resolve_match_entry(match.group(0), rules)
                if entry is None:
                    return match.group(0)
                hit = _entry_hit(entry)
                sig = (hit["source"], hit["target"], hit["category"], hit["origin"])
                if sig not in seen_hits:
                    seen_hits.add(sig)
                    hits.append(hit)
                return entry.target

            replaced = rules.pattern.sub(_replace, text)

        if not hits:
            return None
        return GlossaryMatchResult(
            translated=replaced,
            exact_hit=False,
            hits=tuple(hits),
        )

    def lookup(
        self, text: str, from_code: str, to_code: str
    ) -> GlossaryMatchResult | None:
        """Attempt exact whole-utterance match first, then in-sentence term match."""

        exact = self.match_exact(text, from_code, to_code)
        if exact is not None:
            return exact
        return self.apply_terms(text, from_code, to_code)

    def _protect_terms(
        self, text: str, from_code: str, to_code: str
    ) -> tuple[str, str, list[GlossaryEntry], tuple[dict[str, str], ...]] | None:
        """Replace matched phrases with collision-free placeholders for MT wrapping.

        Returns `(protected_text, prefix, placeholder_entries, hits)` or `None`
        when no glossary term matches.
        """

        if not text or not text.strip():
            return None
        with self._lock:
            rules = self._compiled_rules(from_code, to_code)
            if rules.pattern is None:
                return None

            prefix = _choose_placeholder_prefix(text)
            placeholder_entries: list[GlossaryEntry] = []
            hits: list[dict[str, str]] = []
            seen_hits: set[tuple[str, str, str, str]] = set()

            def _replace(match: re.Match[str]) -> str:
                entry = self._resolve_match_entry(match.group(0), rules)
                if entry is None:
                    return match.group(0)
                idx = len(placeholder_entries)
                placeholder_entries.append(entry)
                hit = _entry_hit(entry)
                sig = (hit["source"], hit["target"], hit["category"], hit["origin"])
                if sig not in seen_hits:
                    seen_hits.add(sig)
                    hits.append(hit)
                return f"[[{prefix}{idx}]]"

            protected = rules.pattern.sub(_replace, text)

        if not placeholder_entries:
            return None
        return protected, prefix, placeholder_entries, tuple(hits)

    def preview(
        self,
        text: str,
        from_code: str,
        to_code: str,
        translator: Any = None,
    ) -> dict[str, Any]:
        """Run a live glossary preview for the UI test box.

        When `translator` is provided, exact hits still short-circuit without
        invoking `translator`; partial hits run through `GlossaryProvider`.
        When `translator` is `None`, returns local term replacement preview.
        """

        cleaned = text.strip()
        if not cleaned:
            return {
                "original": "",
                "translated": "",
                "exact_hit": False,
                "used_translator": False,
                "hits": [],
            }

        src = from_code.strip().lower()
        tgt = to_code.strip().lower()
        if src and tgt and src == tgt and src != "auto":
            return {
                "original": cleaned,
                "translated": cleaned,
                "exact_hit": False,
                "used_translator": False,
                "hits": [],
            }

        exact = self.match_exact(cleaned, from_code, to_code)
        if exact is not None:
            return {
                "original": cleaned,
                "translated": exact.translated,
                "exact_hit": True,
                "used_translator": False,
                "hits": list(exact.hits),
            }

        partial = self.apply_terms(cleaned, from_code, to_code)
        hits = list(partial.hits) if partial is not None else []
        if translator is not None:
            provider = GlossaryProvider(translator, self)
            translated = provider.translate(cleaned, from_code, to_code)
            return {
                "original": cleaned,
                "translated": translated,
                "exact_hit": False,
                "used_translator": True,
                "hits": hits,
            }

        return {
            "original": cleaned,
            "translated": partial.translated if partial is not None else cleaned,
            "exact_hit": False,
            "used_translator": False,
            "hits": hits,
        }


def _restore_placeholders(
    translated: str, prefix: str, entries: list[GlossaryEntry]
) -> tuple[str, bool]:
    """Restore placeholder tokens in translated text and strip any mangled remnants.

    Returns `(restored_text, all_restored)`. Guarantees no `[[<prefix>...]]` or
    `<prefix>...` artifacts remain in the returned string.
    """

    result = translated
    restored_count = 0
    escaped_prefix = re.escape(prefix)

    for idx, entry in enumerate(entries):
        bracketed_re = re.compile(
            rf"(?:\[\s*\[|【\s*【|\[|【)\s*{escaped_prefix}\s*{idx}\s*(?:\]\s*\]|】\s*】|\]|】)",
            re.IGNORECASE,
        )
        result, count = bracketed_re.subn(lambda _m, t=entry.target: t, result)
        if count > 0:
            restored_count += 1
            continue

        bare_re = re.compile(
            rf"(?<![A-Za-z0-9_\-]){escaped_prefix}\s*{idx}(?![A-Za-z0-9_\-])",
            re.IGNORECASE,
        )
        result, count = bare_re.subn(lambda _m, t=entry.target: t, result)
        if count > 0:
            restored_count += 1

    all_restored = restored_count == len(entries)

    # Strip any corrupted or truncated placeholder remnants so raw tokens never leak.
    remnant_re = re.compile(
        rf"(?:\[\s*\[|【\s*【|\[|【)\s*{escaped_prefix}\s*[A-Za-z0-9_\-]*\s*(?:\]\s*\]|】\s*】|\]|】)|"
        rf"(?:\[\s*\[|【\s*【|\[|【)?\s*{escaped_prefix}(?:\s*\d+|[A-Za-z0-9_\-]*)",
        re.IGNORECASE,
    )
    if remnant_re.search(result):
        result = remnant_re.sub("", result)
        result = _MULTI_SPACE_RE.sub(" ", result).strip()

    return result.strip(), all_restored


class GlossaryProvider:
    """`TranslationProvider` decorator integrating `GlossaryStore`.

    Execution order:
    1. Return empty or same-language inputs immediately.
    2. Short-circuit exact whole-utterance glossary hits with zero MT latency.
    3. Protect in-sentence hits with placeholders before calling `inner`, then
       restore targets cleanly with anti-leak fallback if placeholders break.
    4. Pass unmatched utterances directly through to `inner`.
    """

    def __init__(self, inner: Any, store: GlossaryStore):
        self.inner = inner
        self.store = store

    def translate(self, text: str, from_code: str, to_code: str) -> str:
        """Translate text with glossary exact-hit bypass and term protection."""

        cleaned = text.strip()
        if not cleaned:
            return ""

        src = from_code.strip().lower()
        tgt = to_code.strip().lower()
        if src and tgt and src == tgt and src != "auto":
            return cleaned

        if not self.store.enabled:
            return self.inner.translate(cleaned, from_code, to_code)

        exact = self.store.match_exact(cleaned, from_code, to_code)
        if exact is not None:
            return exact.translated

        protected_bundle = self.store._protect_terms(cleaned, from_code, to_code)
        if protected_bundle is None:
            return self.inner.translate(cleaned, from_code, to_code)

        protected_text, prefix, placeholder_entries, _hits = protected_bundle
        translated = str(self.inner.translate(protected_text, from_code, to_code))
        restored, all_restored = _restore_placeholders(
            translated, prefix, placeholder_entries
        )

        if all_restored:
            return restored

        # Fallback: replace any remaining source terms in the translated output;
        # if stripping broken placeholders left nothing, fall back to local replacement.
        if restored:
            fallback = self.store.apply_terms(restored, from_code, to_code)
            return fallback.translated if fallback is not None else restored

        local = self.store.apply_terms(cleaned, from_code, to_code)
        return local.translated if local is not None else cleaned
