import unittest

from freesrt.segmentation import display_length, split_text
from freesrt.subtitles import check_cues, cues_from_json, parse_srt, serialize_srt, split_cue, validate_cues
from freesrt.thai_words import word_end_offsets


def issue_keys(result):
    return [issue["key"] for issue in result["issues"]]


class SplitTextTestCase(unittest.TestCase):
    def test_thai_split_conserves_text_without_ellipsis(self):
        source = "กำลังทดสอบการแบ่งคำบรรยาย"
        left, right, _ = split_text(source, 0.4)
        self.assertEqual(left + right, source)
        self.assertNotIn("...", left + right)

    def test_split_follows_requested_ratio(self):
        source = "one two three four five six seven eight"
        early = split_text(source, 0.25)
        late = split_text(source, 0.75)
        self.assertLess(early[2], late[2])
        self.assertEqual(f"{early[0]} {early[1]}", source)
        self.assertEqual(f"{late[0]} {late[1]}", source)

    def test_thai_split_lands_on_dictionary_word_end(self):
        source = "สุดท้ายตั้งรัธผ่านและกรอกยันยันอีกครั้งให้เหมือนกัน"
        left, right, _ = split_text(source)
        self.assertEqual(left + right, source)
        self.assertIn(len(left), word_end_offsets(source))

    def test_split_keeps_hyphenated_word_whole(self):
        left, right, _ = split_text("ต่อมาใส่ e-mail ที่ใช้งานประจำ")
        self.assertEqual(left, "ต่อมาใส่ e-mail")
        self.assertEqual(right, "ที่ใช้งานประจำ")

    def test_single_grapheme_cannot_split(self):
        self.assertIsNone(split_text("กำ"))

    def test_display_length_keeps_thai_spacing_mark_attached(self):
        self.assertEqual(display_length("กำ"), 1)

    def test_flag_is_one_grapheme_that_never_splits(self):
        self.assertEqual(display_length("🇹🇭🇯🇵"), 2)
        self.assertIsNone(split_text("🇹🇭"))
        self.assertEqual(split_text("🇹🇭🇯🇵")[:2], ("🇹🇭", "🇯🇵"))


class SplitCueTestCase(unittest.TestCase):
    cue = {"start_ms": 0, "end_ms": 4_000, "text": "one two three four"}

    def test_split_time_follows_text_ratio_without_playback_position(self):
        first, second = split_cue(self.cue)
        self.assertEqual((first["text"], second["text"]), ("one two", "three four"))
        self.assertEqual(first["start_ms"], 0)
        self.assertEqual(first["end_ms"], second["start_ms"])
        self.assertEqual(second["end_ms"], 4_000)
        self.assertEqual(first["end_ms"], round(4_000 * 8 / 18))

    def test_playback_position_sets_split_time_and_text_ratio(self):
        first, second = split_cue(self.cue, at_ms=3_000)
        self.assertEqual(first["end_ms"], 3_000)
        self.assertEqual((first["text"], second["text"]), ("one two three", "four"))

    def test_caret_ratio_wins_over_playback_for_text(self):
        first, second = split_cue(self.cue, ratio=0.2, at_ms=3_000)
        self.assertEqual((first["text"], second["text"]), ("one", "two three four"))
        self.assertEqual(first["end_ms"], 3_000)

    def test_playback_position_near_edge_is_ignored(self):
        first, _ = split_cue(self.cue, at_ms=200)
        self.assertEqual(first["end_ms"], round(4_000 * 8 / 18))

    def test_split_time_keeps_half_second_from_each_edge(self):
        cue = {"start_ms": 0, "end_ms": 1_200, "text": "one two three four five six seven eight"}
        first, second = split_cue(cue, ratio=0.1)
        self.assertEqual(first["text"], "one")
        self.assertEqual((first["end_ms"], second["start_ms"]), (500, 500))

    def test_too_short_cue_is_rejected(self):
        with self.assertRaises(ValueError):
            split_cue({"start_ms": 0, "end_ms": 900, "text": "one two"})

    def test_unsplittable_text_is_rejected(self):
        with self.assertRaises(ValueError):
            split_cue({"start_ms": 0, "end_ms": 4_000, "text": "ก"})


class CheckCuesTestCase(unittest.TestCase):
    def test_clean_cue_reports_display_length_and_no_issues(self):
        [result] = check_cues([{"start_ms": 0, "end_ms": 2_000, "text": "กำลัง ทดสอบ"}])
        self.assertEqual(result, {"display_length": display_length("กำลัง ทดสอบ"), "issues": []})

    def test_errors_for_time_overlap_and_empty_text(self):
        results = check_cues([
            {"start_ms": 0, "end_ms": 2_000, "text": "first"},
            {"start_ms": 1_500, "end_ms": 1_000, "text": "  "},
        ])
        self.assertEqual(issue_keys(results[1]), ["time", "overlap", "empty"])
        self.assertTrue(all(issue["type"] == "error" for issue in results[1]["issues"]))

    def test_warnings_for_lines_length_speed_and_duration(self):
        text = "\n".join(["ก" * 36, "ข" * 20, "ค" * 20])
        [result] = check_cues([{"start_ms": 0, "end_ms": 8_000, "text": text}])
        self.assertEqual(issue_keys(result), ["lines", "lineLength", "length", "duration"])
        [fast] = check_cues([{"start_ms": 0, "end_ms": 1_000, "text": "abcdefghijklmnopqrstuvwxyz"}])
        self.assertEqual(issue_keys(fast), ["speed"])
        self.assertTrue(all(issue["type"] == "warning" for issue in result["issues"] + fast["issues"]))


class ValidateCuesTestCase(unittest.TestCase):
    def test_every_line_break_kind_survives_an_srt_round_trip(self):
        for text in ("first\r\rsecond", "first\r\n\r\nsecond", "first\u2028\u2028second", "first\n \nsecond"):
            with self.subTest(text=text):
                cues = validate_cues([{"start_ms": 0, "end_ms": 1000, "text": text}])
                written = serialize_srt(cues).replace("\r\n", "\n").replace("\r", "\n")
                self.assertEqual(parse_srt(written), cues)
                self.assertEqual(cues[0]["text"], "first\nsecond")


class CuesFromJsonTestCase(unittest.TestCase):
    def test_accepts_cue_objects(self):
        cues = cues_from_json([{"start_ms": 1, "end_ms": 2, "text": "a", "extra": True}])
        self.assertEqual(cues, [{"start_ms": 1, "end_ms": 2, "text": "a"}])

    def test_rejects_malformed_cues(self):
        for value in (
            "not a list",
            [None],
            [{"start_ms": "1", "end_ms": 2, "text": "a"}],
            [{"start_ms": True, "end_ms": 2, "text": "a"}],
            [{"start_ms": -1, "end_ms": 2, "text": "a"}],
            [{"start_ms": 1, "end_ms": 2, "text": 3}],
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                cues_from_json(value)


if __name__ == "__main__":
    unittest.main()
