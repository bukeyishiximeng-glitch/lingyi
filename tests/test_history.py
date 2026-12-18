import json
import tempfile
import unittest
from pathlib import Path

from pipeline.history import HistoryStore


class HistoryStoreTests(unittest.TestCase):
    def test_finishes_and_reloads_one_session_with_translations(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.json"
            store = HistoryStore(path)
            session = store.create_session(
                my_language="zh",
                other_language="en",
                started_at="2026-12-16T17:00:00+08:00",
            )
            store.add_entry(
                session,
                speaker="opponent",
                session_time=1.25,
                original="Hello",
                translated="你好",
                source_language="en",
                target_language="zh",
            )
            store.finish_session(
                session,
                ended_at="2026-12-16T17:05:00+08:00",
            )

            reloaded = HistoryStore(path).list_sessions()
            self.assertEqual(len(reloaded), 1)
            record = reloaded[0]
            self.assertEqual(record["started_at"], "2026-12-16T17:00:00+08:00")
            self.assertEqual(record["ended_at"], "2026-12-16T17:05:00+08:00")
            self.assertEqual(record["entries"][0]["translated"], "你好")
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["version"], 1)

    def test_missing_or_invalid_history_file_is_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.json"
            self.assertEqual(HistoryStore(path).list_sessions(), [])
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(HistoryStore(path).list_sessions(), [])


if __name__ == "__main__":
    unittest.main()
