import time
import unittest

from freesrt.segmentation import (
    SegmentationConfig,
    display_length,
    grapheme_units,
    segment_cues,
    split_text,
    wrap_text,
)


class SegmentationTestCase(unittest.TestCase):
    def test_thai_without_spaces_is_split_without_placeholder(self):
        source = "ไทยไม่มีช่องว่าง" * 12
        result = segment_cues([{"start_ms": 0, "end_ms": 10_000, "text": source}], language="th")
        self.assertGreater(len(result.cues), 1)
        self.assertEqual("".join("".join(cue["text"].split()) for cue in result.cues), "".join(source.split()))
        self.assertNotIn("...", "".join(cue["text"] for cue in result.cues))
        for cue in result.cues:
            self.assertLessEqual(display_length(cue["text"]), 70)
            self.assertTrue(all(len(grapheme_units(line)) <= 35 for line in cue["text"].splitlines()))

    def test_english_prefers_natural_line_breaks(self):
        source = "This is a very long subtitle paragraph that should be split across multiple readable subtitle events."
        result = segment_cues([{"start_ms": 0, "end_ms": 6_000, "text": source}], language="en")
        self.assertEqual(len(result.cues), 2)
        self.assertEqual(" ".join(" ".join(cue["text"].replace("\n", " ").split()) for cue in result.cues), source)
        self.assertTrue(any(issue["code"] == "SOFT_WORD_LIMIT" for issue in result.issues))

    def test_combining_marks_are_not_split(self):
        source = "กำลังทดสอบสระและวรรณยุกต์" * 5
        result = segment_cues([{"start_ms": 0, "end_ms": 8_000, "text": source}], language="th")
        self.assertGreater(len(result.cues), 1)
        self.assertEqual("".join("".join(cue["text"].split()) for cue in result.cues), "".join(source.split()))
        self.assertTrue(all(cue["end_ms"] > cue["start_ms"] for cue in result.cues))

    def test_short_text_is_only_wrapped(self):
        source = "one two three four five six seven eight"
        result = segment_cues([{"start_ms": 0, "end_ms": 3_000, "text": source}], language="en")
        self.assertEqual(len(result.cues), 1)
        self.assertEqual(result.cues[0]["text"].replace("\n", " "), source)
        self.assertLessEqual(max(len(line) for line in result.cues[0]["text"].splitlines()), 35)

    def test_unresolvable_timing_is_reported_without_empty_cues(self):
        result = segment_cues([{"start_ms": 0, "end_ms": 9_000, "text": "ก"}], language="th")
        self.assertEqual(len(result.cues), 1)
        self.assertTrue(any(issue["code"] == "SEGMENTATION_UNRESOLVED" for issue in result.issues))
        self.assertTrue(result.cues[0]["text"])

    def test_round_trip_is_idempotent(self):
        source = "A long sentence, with punctuation, that should wrap cleanly across subtitle lines."
        first = segment_cues([{"start_ms": 0, "end_ms": 5_000, "text": source}], language="en")
        second = segment_cues(first.cues, language="en")
        self.assertEqual(first.cues, second.cues)

    def test_config_can_use_stricter_line_limit(self):
        config = SegmentationConfig(max_line_chars=10, max_cue_chars=20)
        wrapped = wrap_text("one two three four", config)
        self.assertTrue(all(len(line) <= 10 for line in wrapped.splitlines()))


    def test_spaces_count_toward_the_hard_visual_line_limit(self):
        source = " ".join(["1234567"] * 9)
        result = segment_cues([{"start_ms": 0, "end_ms": 5_000, "text": source}], language="en")
        self.assertGreater(len(result.cues), 1)
        self.assertTrue(all(
            len(grapheme_units(line)) <= 35
            for cue in result.cues
            for line in cue["text"].splitlines()
        ))
        self.assertEqual(
            "".join("".join(cue["text"].split()) for cue in result.cues),
            "".join(source.split()),
        )

    def test_natural_boundary_stays_near_the_balanced_target(self):
        source = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen"
        result = segment_cues([{"start_ms": 0, "end_ms": 8_000, "text": source}], language="en")
        lengths = [display_length(cue["text"]) for cue in result.cues]
        self.assertGreater(len(lengths), 1)
        self.assertLessEqual(max(lengths) - min(lengths), 20)

    def test_minimum_duration_warning_only_when_actually_unresolved(self):
        source = " ".join(["1234567"] * 9)
        enough_time = segment_cues([{"start_ms": 0, "end_ms": 5_000, "text": source}], language="en")
        self.assertFalse(any(issue["code"] == "MIN_DURATION_UNRESOLVED" for issue in enough_time.issues))
        too_short = segment_cues([{"start_ms": 0, "end_ms": 1_000, "text": source}], language="en")
        self.assertTrue(any(issue["code"] == "MIN_DURATION_UNRESOLVED" for issue in too_short.issues))

    def test_proportional_timing_never_exceeds_hard_duration_when_feasible(self):
        source = "short. " + "longword" * 15
        result = segment_cues([{"start_ms": 0, "end_ms": 20_500, "text": source}], language="en")
        self.assertTrue(all(cue["end_ms"] - cue["start_ms"] <= 7_000 for cue in result.cues))

    def test_wrapped_punctuation_boundary_is_idempotent_at_capacity(self):
        source = "a" * 34 + "." + "b" * 35
        first = segment_cues([{"start_ms": 0, "end_ms": 5_000, "text": source}], language="en")
        second = segment_cues(first.cues, language="en")
        self.assertEqual(first.cues, second.cues)

    def test_reading_speed_violation_is_explicitly_unresolved(self):
        source = "x" * 60
        result = segment_cues([{"start_ms": 0, "end_ms": 2_000, "text": source}], language="en")
        self.assertTrue(any(issue["code"] == "READING_SPEED_UNRESOLVED" for issue in result.issues))

    def test_wrap_balances_lines_instead_of_filling_the_first(self):
        self.assertEqual(wrap_text("Did you remember to drink some water?"), "Did you remember to\ndrink some water?")
        self.assertEqual(
            wrap_text("You don't have to solve everything today"),
            "You don't have to\nsolve everything today",
        )

    def test_intra_word_hyphen_is_not_a_break(self):
        self.assertEqual(
            wrap_text("ต่อมาใส่ e-mail ที่ใช้งานประจำและเถอะราสับที่ติดต่อได้"),
            "ต่อมาใส่ e-mail\nที่ใช้งานประจำและเถอะราสับที่ติดต่อได้",
        )

    def test_spaced_cue_splits_at_spaces_rather_than_inside_a_word(self):
        source = "อืม ไม่เข้าใจเหมือนกัน โอเค เปลี่ยนเรื่องดีกว่า ช่วงนี้ฉันเรียนรู้คำใหม่เยอะเลย"
        result = segment_cues([{"start_ms": 0, "end_ms": 6_000, "text": source}], language="th")
        self.assertEqual(len(result.cues), 2)
        self.assertEqual([word for cue in result.cues for word in cue["text"].split()], source.split())
        self.assertTrue(all(len(grapheme_units(line)) <= 35 for cue in result.cues for line in cue["text"].splitlines()))
        self.assertEqual((result.cues[0]["start_ms"], result.cues[-1]["end_ms"]), (0, 6_000))
        self.assertEqual(result.cues[0]["end_ms"], result.cues[1]["start_ms"])

    def test_forced_thai_cut_never_orphans_a_following_or_leading_vowel(self):
        thai_following = set("ะาๅๆฯ")
        thai_leading = set("เแโใไ")
        source = "สุดท้ายตั้งรัธผ่านและกรอกยันยันอีกครั้งให้เหมือนกัน"
        lines = wrap_text(source).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertNotIn(lines[1][0], thai_following)
        self.assertNotIn(lines[0][-1], thai_leading)
        self.assertGreater(len(grapheme_units(lines[1])), 5)

    def test_thai_without_spaces_wraps_at_a_dictionary_word_boundary(self):
        self.assertEqual(
            wrap_text("สุดท้ายตั้งรัธผ่านและกรอกยันยันอีกครั้งให้เหมือนกัน"),
            "สุดท้ายตั้งรัธผ่านและกรอก\nยันยันอีกครั้งให้เหมือนกัน",
        )
        self.assertEqual(
            wrap_text("วันนี้เราจะมาสอนวิธีสมัครเป็นผู้สอนในอาคารมอสแบบละเอียดทุกขั้นตอนค่ะ"),
            "วันนี้เราจะมาสอนวิธีสมัครเป็นผู้สอนใน\nอาคารมอสแบบละเอียดทุกขั้นตอนค่ะ",
        )

    def test_long_thai_without_spaces_splits_cues_between_words(self):
        source = "ฉันชอบกินข้าวผัดกับไข่เจียวทุกวัน" * 4
        result = segment_cues([{"start_ms": 0, "end_ms": 9_000, "text": source}], language="th")
        self.assertGreater(len(result.cues), 1)
        self.assertEqual("".join(cue["text"].replace("\n", "") for cue in result.cues), source)
        pieces = [line for cue in result.cues for line in cue["text"].splitlines()]
        self.assertTrue(all(line.startswith(("ฉัน", "ชอบ", "กิน", "ข้าว", "ผัด", "กับ", "ไข่", "เจียว", "ทุก", "วัน")) for line in pieces))

    def test_latin_word_is_not_cut_when_a_script_change_is_available(self):
        lines = wrap_text("รับบจัสแดงหน้างในยอบายการคุณครองของบุ่นส่วนบุคคนหรือPrivacyPolicyขึ้นมา").splitlines()
        self.assertTrue(all("Privac" not in line or "Privacy" in line for line in lines))

    def test_thai_sara_am_is_one_display_grapheme(self):
        self.assertEqual(grapheme_units("\u0e01\u0e33"), ["\u0e01\u0e33"])
        self.assertEqual(display_length("\u0e01\u0e33"), 1)

    def test_long_thai_text_splits_and_segments_in_linear_time(self):
        split_text("\u0e44\u0e17\u0e22")  # load the word dictionary outside the timed calls
        source = "\u0e44\u0e17\u0e22\u0e44\u0e21\u0e48\u0e21\u0e35\u0e0a\u0e48\u0e2d\u0e07\u0e27\u0e48\u0e32\u0e07\u0e01\u0e33\u0e25\u0e31\u0e07\u0e17\u0e14\u0e2a\u0e2d\u0e1a\u0e2a\u0e23\u0e30\u0e41\u0e25\u0e30\u0e27\u0e23\u0e23\u0e13\u0e22\u0e38\u0e01\u0e15\u0e4c" * 200

        started = time.perf_counter()
        left, right, _ratio = split_text(source * 2)
        split_seconds = time.perf_counter() - started
        started = time.perf_counter()
        result = segment_cues([{"start_ms": 0, "end_ms": 300_000, "text": source}], language="th")
        segment_seconds = time.perf_counter() - started

        self.assertEqual(left + right, source * 2)
        self.assertEqual("".join("".join(cue["text"].split()) for cue in result.cues), source)
        self.assertLess(split_seconds, 0.5)
        self.assertLess(segment_seconds, 3.0)


if __name__ == "__main__":
    unittest.main()
