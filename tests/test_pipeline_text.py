import unittest
from pathlib import Path

from pipeline.asr import TranscriptSegment
from pipeline.mt import _split_sentences, translate_text


class PipelineTextTests(unittest.TestCase):
    def test_empty_translation_is_not_sent_to_backend(self) -> None:
        self.assertEqual(
            translate_text("  ", "en", "zh", Path("D:/Codex/game-voice-translator/models/argos")),
            "",
        )

    def test_segments_keep_timestamps_and_text(self) -> None:
        segment = TranscriptSegment(1.25, 2.5, "Hello")
        self.assertEqual((segment.start, segment.end, segment.text), (1.25, 2.5, "Hello"))

    def test_fast_sentence_splitter_handles_bilingual_punctuation(self) -> None:
        self.assertEqual(
            _split_sentences("Hello world. How are you? 你好。世界！"),
            ["Hello world.", "How are you?", "你好。", "世界！"],
        )
        self.assertEqual(_split_sentences("  "), [])


if __name__ == "__main__":
    unittest.main()
