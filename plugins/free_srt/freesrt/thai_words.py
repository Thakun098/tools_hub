"""Thai word boundaries from PyThaiNLP's dictionary-based ``newmm`` tokenizer.

Thai is written without spaces between words, so subtitle line and cue breaks
need a dictionary to avoid cutting inside a word.  The tokenizer is vendored
under ``vendor/`` (see ``scripts/vendor_pythainlp.py``) because plugins run in
the Hub's frozen interpreter, which has no third-party packages of its own.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import sys

_VENDOR_DIR = Path(__file__).resolve().parent.parent / "vendor"
if _VENDOR_DIR.is_dir() and str(_VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(_VENDOR_DIR))

from pythainlp_newmm import segment  # noqa: E402


@lru_cache(maxsize=2048)
def word_end_offsets(text: str) -> frozenset[int]:
    """Return the character offsets at which a word ends in ``text``."""

    offsets = set()
    position = 0
    for token in segment(text):
        position += len(token)
        offsets.add(position)
    return frozenset(offsets)
