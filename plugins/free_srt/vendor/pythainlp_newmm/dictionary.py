"""Default newmm word trie, loaded like ``pythainlp.corpus.thai_words``."""

from functools import lru_cache
from pathlib import Path

from .trie import Trie


@lru_cache(maxsize=1)
def word_dict_trie() -> Trie:
    text = (Path(__file__).resolve().parent / "words_th.txt").read_text(encoding="utf-8-sig")
    return Trie(frozenset(filter(None, text.splitlines())))
