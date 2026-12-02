"""Rebuild ``vendor/pythainlp_newmm`` from the pinned PyThaiNLP release.

The Hub runs plugins inside its own frozen interpreter, which has no third-party
packages and only the standard-library modules the Hub itself imports.  Importing
``pythainlp`` loads every subpackage, including ``zoneinfo`` users that the Hub
does not ship, so FreeSRT vendors only the ``newmm`` word tokenizer: three
upstream modules with their imports made package-relative, plus the word list.

Run with the interpreter that has the pinned ``pythainlp`` installed:

    venv\\Scripts\\python.exe scripts\\vendor_pythainlp.py
"""

from __future__ import annotations

import glob
import importlib
import importlib.metadata
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pythainlp
from pythainlp.tokenize import word_tokenize

PLUGIN_DIR = Path(__file__).resolve().parent.parent
VENDOR_DIR = PLUGIN_DIR / "vendor"
PACKAGE = "pythainlp_newmm"
PACKAGE_DIR = VENDOR_DIR / PACKAGE
PINNED_VERSION = "5.4.0"
SOURCE_DIR = Path(pythainlp.__file__).resolve().parent

MODULES = {
    "tokenize/newmm.py": "newmm.py",
    "tokenize/tcc_p.py": "tcc_p.py",
    "util/trie.py": "trie.py",
}
IMPORT_REWRITES = {
    "from pythainlp.util import Trie": "from .trie import Trie",
    "from pythainlp.tokenize import word_dict_trie": "from .dictionary import word_dict_trie",
    "from pythainlp.tokenize.tcc_p import tcc_pos_array": "from .tcc_p import tcc_pos_array",
}
MODIFIED_NOTICE = (
    "# Vendored from PyThaiNLP {version} ({source}) by FreeSRT's scripts/vendor_pythainlp.py.\n"
    "# Modified: pythainlp imports rewritten as package-relative imports.\n"
)
DICTIONARY_MODULE = '''"""Default newmm word trie, loaded like ``pythainlp.corpus.thai_words``."""

from functools import lru_cache
from pathlib import Path

from .trie import Trie


@lru_cache(maxsize=1)
def word_dict_trie() -> Trie:
    text = (Path(__file__).resolve().parent / "words_th.txt").read_text(encoding="utf-8-sig")
    return Trie(frozenset(filter(None, text.splitlines())))
'''
INIT_MODULE = (
    '"""PyThaiNLP {version} newmm Thai word tokenizer (Apache-2.0), vendored for FreeSRT."""\n\n'
    "from .newmm import segment\n\n"
    '__all__ = ["segment"]\n'
)

CHILD_CHECK = """
import sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from freesrt.thai_words import word_end_offsets
assert not any(name == "pythainlp" or name.startswith("pythainlp.") for name in sys.modules)
assert word_end_offsets("ฉันชอบกินข้าวผัด") == frozenset({3, 6, 9, 16}), word_end_offsets("ฉันชอบกินข้าวผัด")
print("vendored newmm imports without site-packages")
"""


def _vendor_module(source: Path) -> str:
    text = source.read_text(encoding="utf-8")
    for old, new in IMPORT_REWRITES.items():
        text = text.replace(old, new)
    leftover = re.findall(r"^\s*(?:from|import) pythainlp\b.*$", text, flags=re.MULTILINE)
    if leftover:
        raise SystemExit(f"{source.name} still imports pythainlp: {leftover}")
    relative = source.relative_to(SOURCE_DIR).as_posix()
    return MODIFIED_NOTICE.format(version=PINNED_VERSION, source=f"pythainlp/{relative}") + text


def _sample_texts() -> list[str]:
    samples = [
        "ฉันชอบกินข้าวผัดกับไข่เจียวทุกวัน",
        "ต่อมาใส่ e-mail ที่ใช้งานประจำ 10 หลักค่ะ",
        "วันนี้เราจะมาสอนวิธีสมัครเป็นผู้สอนในอาคารมอสแบบละเอียดทุกขั้นตอนค่ะ",
    ]
    for path in glob.glob(str(PLUGIN_DIR / "**" / "*.original.srt"), recursive=True):
        samples.extend(Path(path).read_text(encoding="utf-8").splitlines())
    return [line for line in samples if re.search("[฀-๿]", line)]


def main() -> int:
    installed = importlib.metadata.version("pythainlp")
    if installed != PINNED_VERSION:
        print(f"pythainlp {installed} is installed; this script pins {PINNED_VERSION}", file=sys.stderr)
        return 1

    shutil.rmtree(VENDOR_DIR, ignore_errors=True)
    PACKAGE_DIR.mkdir(parents=True)
    for source, target in MODULES.items():
        (PACKAGE_DIR / target).write_text(_vendor_module(SOURCE_DIR / source), encoding="utf-8", newline="\n")
    (PACKAGE_DIR / "dictionary.py").write_text(DICTIONARY_MODULE, encoding="utf-8", newline="\n")
    (PACKAGE_DIR / "__init__.py").write_text(INIT_MODULE.format(version=PINNED_VERSION), encoding="utf-8", newline="\n")
    shutil.copyfile(SOURCE_DIR / "corpus" / "words_th.txt", PACKAGE_DIR / "words_th.txt")

    licenses_dir = PLUGIN_DIR / "licenses"
    licenses_dir.mkdir(exist_ok=True)
    license_file = next(f for f in importlib.metadata.distribution("pythainlp").files if f.name == "LICENSE")
    (licenses_dir / "pythainlp-Apache-2.0.txt").write_text(license_file.read_text(encoding="utf-8"), encoding="utf-8")

    sys.path.insert(0, str(VENDOR_DIR))
    vendored = importlib.import_module(PACKAGE)
    samples = _sample_texts()
    mismatches = [text for text in samples if vendored.segment(text) != word_tokenize(text, engine="newmm")]
    if mismatches:
        print(f"vendored newmm differs from pythainlp on {len(mismatches)} texts, e.g. {mismatches[0]!r}", file=sys.stderr)
        return 1
    print(f"vendored newmm matches pythainlp word_tokenize on {len(samples)} Thai texts")

    subprocess.run(
        [sys.executable, "-I", "-S", "-c", CHILD_CHECK, str(VENDOR_DIR), str(PLUGIN_DIR)],
        check=True,
        env={"PYTHONIOENCODING": "utf-8", "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")},
    )
    size_mb = sum(path.stat().st_size for path in VENDOR_DIR.rglob("*") if path.is_file()) / 1_000_000
    print(f"vendor/ rebuilt: {size_mb:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
