"""Cue rules: SRT parsing and serialization, cue validation, manual split, cue issues."""

import os
import re

from .segmentation import SegmentationConfig, display_length, grapheme_units, split_text


SRT_TIMESTAMP_RE = re.compile(
    r"^(\d{2,}):(\d{2}):(\d{2}),(\d{3})\s+-->\s+"
    r"(\d{2,}):(\d{2}):(\d{2}),(\d{3})$"
)
SPLIT_EDGE_MS = 500


def timestamp_to_ms(parts):
    hours, minutes, seconds, millis = (int(value) for value in parts)
    if minutes > 59 or seconds > 59:
        raise ValueError("Invalid SRT timestamp")
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def ms_to_timestamp(value):
    value = max(0, int(value))
    hours, remainder = divmod(value, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


def parse_srt(content, repair_invalid_ranges=False):
    blocks = re.split(r"\n\s*\n", content.replace("\r\n", "\n").strip()) if content.strip() else []
    cues = []
    for position, block in enumerate(blocks, 1):
        lines = block.splitlines()
        if len(lines) < 3:
            raise ValueError(f"Subtitle block {position} is incomplete")
        try:
            int(lines[0].strip())
        except ValueError as error:
            raise ValueError(f"Subtitle block {position} has an invalid number") from error
        match = SRT_TIMESTAMP_RE.match(lines[1].strip())
        if not match:
            raise ValueError(f"Subtitle block {position} has an invalid timestamp")
        start_ms = timestamp_to_ms(match.groups()[:4])
        end_ms = timestamp_to_ms(match.groups()[4:])
        if end_ms <= start_ms and repair_invalid_ranges:
            end_ms = start_ms + 500
        cues.append({"start_ms": start_ms, "end_ms": end_ms, "text": "\n".join(lines[2:])})
    return validate_cues(cues)


def cues_from_json(value):
    """Coerce untrusted JSON into cues; timing and text rules are checked separately."""

    if not isinstance(value, list):
        raise ValueError("Cues must be a list")
    cues = []
    for position, cue in enumerate(value, 1):
        if not isinstance(cue, dict):
            raise ValueError(f"Subtitle block {position} must be an object")
        start_ms, end_ms, text = cue.get("start_ms"), cue.get("end_ms"), cue.get("text")
        if not all(type(ms) is int and ms >= 0 for ms in (start_ms, end_ms)):
            raise ValueError(f"Subtitle block {position} has an invalid timestamp")
        if not isinstance(text, str):
            raise ValueError(f"Subtitle block {position} text must be text")
        cues.append({"start_ms": start_ms, "end_ms": end_ms, "text": text})
    return cues


def validate_cues(cues):
    """Return cues with tidy text, or raise for the first cue that cannot be saved.

    Blank lines are dropped from cue text because SRT reads them as a cue boundary.
    Lines split exactly as ``parse_srt`` splits them, so every line break kind round-trips.
    """

    if not cues:
        raise ValueError("SRT content is empty")
    validated = []
    for position, cue in enumerate(cues, 1):
        if cue["end_ms"] <= cue["start_ms"]:
            raise ValueError(f"Subtitle block {position} must end after it starts")
        text = "\n".join(line.strip() for line in cue["text"].splitlines() if line.strip())
        if not text:
            raise ValueError(f"Subtitle block {position} has no text")
        validated.append({**cue, "text": text})
    return validated


def serialize_srt(cues):
    return "\n\n".join(
        f"{index}\n{ms_to_timestamp(cue['start_ms'])} --> {ms_to_timestamp(cue['end_ms'])}\n{cue['text'].strip()}"
        for index, cue in enumerate(cues, 1)
    ) + "\n"


def serialize_txt(cues):
    """Return plain text with one normalized subtitle cue per line."""
    return "\n".join(
        " ".join(cue["text"].split())
        for cue in cues
    ) + "\n"


def split_cue(cue, ratio=None, at_ms=None):
    """Cut one cue in two at a break point near the caret ``ratio`` or playback ``at_ms``.

    The caret picks the text cut when given, else the playback position does. The cut
    time is the playback position when it lies inside the cue, else the text cut's
    share of the cue, and always stays ``SPLIT_EDGE_MS`` away from both ends.
    """

    start_ms, end_ms = cue["start_ms"], cue["end_ms"]
    lower, upper = start_ms + SPLIT_EDGE_MS, end_ms - SPLIT_EDGE_MS
    if upper <= lower:
        raise ValueError("ช่วงเวลาสั้นเกินไปสำหรับการแยก")
    playback = at_ms if at_ms is not None and lower < at_ms < upper else None
    if ratio is None:
        ratio = (playback - start_ms) / (end_ms - start_ms) if playback is not None else 0.5
    parts = split_text(cue["text"], ratio)
    if parts is None:
        raise ValueError("ไม่พบจุดแบ่งที่ปลอดภัยสำหรับข้อความนี้")
    left, right, text_ratio = parts
    target = playback if playback is not None else round(start_ms + (end_ms - start_ms) * text_ratio)
    cut = min(upper, max(lower, target))
    return [
        {"start_ms": start_ms, "end_ms": cut, "text": left},
        {"start_ms": cut, "end_ms": end_ms, "text": right},
    ]


def check_cues(cues, config=None):
    """Return each cue's display length and the cue issues the editor shows."""

    config = config or SegmentationConfig()
    results = []
    for index, cue in enumerate(cues):
        text = cue["text"]
        seconds = (cue["end_ms"] - cue["start_ms"]) / 1000
        length = display_length(text)
        lines = text.split("\n")
        issues = []

        def report(kind, key, message):
            issues.append({"type": kind, "key": key, "text": message})

        if cue["end_ms"] <= cue["start_ms"]:
            report("error", "time", "เวลาสิ้นสุดต้องมากกว่าเวลาเริ่ม")
        if index and cue["start_ms"] < cues[index - 1]["end_ms"]:
            report("error", "overlap", "เวลาซ้อนกับบรรทัดก่อนหน้า")
        if not text.strip():
            report("error", "empty", "ไม่มีข้อความ")
        if len(lines) > config.max_lines:
            report("warning", "lines", f"เกิน {config.max_lines} บรรทัด")
        if any(len(grapheme_units(line)) > config.max_line_chars for line in lines):
            report("warning", "lineLength", f"มีบรรทัดยาวเกิน {config.max_line_chars} ตัวอักษร")
        if length > config.max_cue_chars:
            report("warning", "length", f"ข้อความยาวเกิน {config.max_cue_chars} ตัวอักษร")
        if seconds > 0 and length / seconds > config.max_chars_per_second:
            report("warning", "speed", f"อ่านเร็ว {round(length / seconds)} ตัวอักษร/วินาที")
        if seconds * 1000 > config.hard_max_duration_ms:
            report("warning", "duration", f"แสดงนานเกิน {config.hard_max_duration_ms // 1000} วินาที")
        results.append({"display_length": length, "issues": issues})
    return results


def write_srt_atomic(path, content):
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as destination:
        destination.write(content)
    os.replace(temporary, path)
