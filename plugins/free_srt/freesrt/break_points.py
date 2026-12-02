"""Where a list of grapheme units may break, and how natural each break is.

A ``BreakPoints`` is built once per unit list.  It joins the text and runs the
Thai word tokenizer once, so scoring every candidate boundary stays linear in
the text length.
"""

from __future__ import annotations

from .thai_words import word_end_offsets


SENTENCE_PUNCTUATION = frozenset(".!?。！？…")
PHRASE_PUNCTUATION = frozenset(",;:，；：、—–…")
# Thai is written without spaces, so a forced cut must at least keep these vowels
# attached to their consonant: following vowels never start a line, leading vowels
# never end one.
_THAI_FOLLOWING_VOWELS = frozenset("ะาๅๆฯ")
_THAI_LEADING_VOWELS = frozenset("เแโใไ")


def _script(char: str) -> str:
    if "฀" <= char <= "๿":
        return "thai"
    if char.isascii() and char.isalnum():
        return "latin"
    return "other"


class BreakPoints:
    """Boundary scores for one grapheme unit list."""

    def __init__(self, units: list[str]):
        self.units = units
        self._thai_word_ends: list[bool] | None = None

    def _is_thai_word_end(self, index: int) -> bool:
        if self._thai_word_ends is None:
            word_ends = word_end_offsets("".join(self.units))
            flags = [0 in word_ends]
            offset = 0
            for unit in self.units:
                offset += len(unit)
                flags.append(offset in word_ends)
            self._thai_word_ends = flags
        return self._thai_word_ends[index]

    def score(self, index: int) -> int:
        """Score a boundary immediately before ``index``."""

        units = self.units
        if index <= 0 or index > len(units):
            return -1
        previous = units[index - 1]
        if previous and previous[-1] in SENTENCE_PUNCTUATION:
            return 6
        if previous and previous[-1] in PHRASE_PUNCTUATION:
            return 5
        if previous.isspace():
            return 4
        if index == len(units):
            return 1
        following = units[index]
        if following[0] in _THAI_FOLLOWING_VOWELS or previous[-1] in _THAI_LEADING_VOWELS:
            return 0
        previous_script, following_script = _script(previous[-1]), _script(following[0])
        if previous_script == following_script == "latin":
            return 0
        if previous_script != following_script and "other" not in (previous_script, following_script):
            return 3
        if previous_script == following_script == "thai" and self._is_thai_word_end(index):
            return 2
        return 1

    def choose(self, start: int, end: int, target: int) -> int:
        """Choose a natural boundary close to target, falling back to graphemes."""

        candidates = list(range(start + 1, end + 1))
        if not candidates:
            return start
        target = max(start + 1, min(target, end))
        search_radius = max(1, (end - start) // 4)
        nearby = [index for index in candidates if abs(index - target) <= search_radius]
        natural = [index for index in nearby if self.score(index) > 1]
        pool = natural or nearby or candidates
        return max(pool, key=lambda index: (self.score(index), -abs(index - target), index))
