"""Python side of the shared cue-rule fixtures (JS side: test_cue_rule_parity.mjs)."""

import json
import os
import unittest

from freesrt.segmentation import SegmentationConfig, display_length, grapheme_units
from freesrt.subtitles import SRT_TIMESTAMP_RE, ms_to_timestamp, timestamp_to_ms

with open(os.path.join(os.path.dirname(__file__), "cue_rule_fixtures.json"), encoding="utf-8") as handle:
    FIXTURES = json.load(handle)


def parse_timestamp(text):
    match = SRT_TIMESTAMP_RE.match(f"{text} --> {text}")
    if not match:
        return None
    try:
        return timestamp_to_ms(match.groups()[:4])
    except ValueError:
        return None


class CueRuleParityTest(unittest.TestCase):
    def test_limits(self):
        config = SegmentationConfig()
        for name, value in FIXTURES["limits"].items():
            self.assertEqual(getattr(config, name), value, name)

    def test_graphemes(self):
        for case in FIXTURES["graphemes"]:
            self.assertEqual(grapheme_units(case["text"]), case["units"], case["name"])

    def test_display_length(self):
        for case in FIXTURES["display_length"]:
            self.assertEqual(display_length(case["text"]), case["length"], case["text"])

    def test_timestamps(self):
        for case in FIXTURES["timestamps"]:
            self.assertEqual(ms_to_timestamp(case["ms"]), case["text"])
            self.assertEqual(parse_timestamp(case["text"]), case["ms"], case["text"])
        for text in FIXTURES["invalid_timestamps"]:
            self.assertIsNone(parse_timestamp(text), text)


if __name__ == "__main__":
    unittest.main()
