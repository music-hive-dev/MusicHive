"""Japanese lyrics in Latin letters (romaji), shown in small print under each line.

The reading of kanji needs a dictionary: the pykakasi package. Without it there
is no romaji, and the setting says so.

Lyrics count as Japanese when any line has kana (hiragana or katakana): kanji
alone could just as well be Chinese, which this would read wrongly.
"""

import re

try:
    import pykakasi
except ImportError:  # the lyrics show as they are
    pykakasi = None

_KANA = re.compile(r"[぀-ヿｦ-ﾟ]")  # hiragana, katakana, half-width katakana
_JAPANESE = re.compile(r"[぀-ヿｦ-ﾟ㐀-䶿一-鿿]")  # …and kanji
_converter = None  # made when first needed: loading its dictionary takes a moment


def available() -> bool:
    return pykakasi is not None


def is_japanese(lines: list[str]) -> bool:
    return any(_KANA.search(line) for line in lines)


def romaji_of(line: str) -> str:
    """The line in romaji (Hepburn), or "" if it has nothing Japanese in it."""
    global _converter
    if pykakasi is None or not _JAPANESE.search(line):
        return ""
    if _converter is None:
        _converter = pykakasi.kakasi()
    words = [part.get("hepburn") or part.get("orig") or "" for part in _converter.convert(line)]
    return " ".join(" ".join(word.split()) for word in words if word.strip())


def romaji_lines(lines: list[str]) -> list[str]:
    """Each line's romaji ("" where there is none); all "" unless the lyrics are Japanese."""
    if pykakasi is None or not is_japanese(lines):
        return [""] * len(lines)
    return [romaji_of(line) for line in lines]
