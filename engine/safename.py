"""Safe note file names (CH-17).

A note name must be valid on Windows (NTFS) and on phones, or Windows git / Obsidian and the
WSL clone disagree about the file name (``:`` becomes a private-use character under WSL).
``safe_stem`` turns a company or role into a readable, portable file stem."""
from __future__ import annotations

import re
import unicodedata

# characters that are illegal in a Windows file name; ":", "/", "\\" and "|" read as separators
_SEPARATORS = ":/\\|"
_DROPPED = '<>"?*'
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_SEP_RUN = re.compile(r"(\s*)[:/\\|]+(\s*)")
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in "123456789¹²³"),
             *(f"LPT{i}" for i in "123456789¹²³")}
_PUA = re.compile("[\ue000-\uf8ff]")     # what WSL stores a Windows-illegal character as


def is_reserved(stem: str) -> bool:
    """Windows device names are reserved with or without an extension (``CON``, ``nul.txt``)."""
    return stem.split(".", 1)[0].rstrip(" ").upper() in _RESERVED


def safe_stem(name: str) -> str:
    """Readable, portable file stem: ``Re:Build Manufacturing`` -> ``Re-Build Manufacturing``.

    Replaces ``< > : " / \\ | ? *`` and control characters, strips trailing dots and spaces
    and avoids reserved device names. Never returns an empty string."""
    s = unicodedata.normalize("NFC", name or "")
    s = _PUA.sub("-", s)                      # a WSL-mangled ":" etc. is a separator too
    s = _CONTROL.sub(" ", s)
    s = "".join(ch for ch in s if ch not in _DROPPED)
    # "A: B" -> "A - B"; "A:B" -> "A-B"; "A / B" -> "A - B"
    s = _SEP_RUN.sub(lambda m: " - " if (m.group(1) or m.group(2)) else "-", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    s = s.lstrip(" ")
    if not s:
        return "_"
    if is_reserved(s):
        head, dot, rest = s.partition(".")
        s = head.rstrip(" ") + "_" + dot + rest
    return s


def is_safe_stem(stem: str) -> bool:
    return safe_stem(stem) == unicodedata.normalize("NFC", stem or "")


def is_safe_filename(filename: str) -> bool:
    """True for ``Name.md`` when ``Name`` is already a safe stem (the extension is kept)."""
    stem = filename[:-3] if filename.casefold().endswith(".md") else filename
    return is_safe_stem(stem)


def unsafe_reason(stem: str) -> str | None:
    """One short phrase saying what is wrong with the stem, or None when it is safe."""
    if is_safe_stem(stem):
        return None
    bad = sorted({c for c in stem if c in _SEPARATORS + _DROPPED})
    if bad:
        return "contains " + " ".join(bad)
    if _PUA.search(stem):
        return "contains a private-use character (a Windows-illegal one stored by WSL)"
    if _CONTROL.search(stem):
        return "contains a control character"
    if stem != stem.strip(" .") or stem.endswith((" ", ".")):
        return "ends with a dot or space"
    if is_reserved(stem):
        return "is a reserved Windows name"
    return "is not in its portable form"


def name_variants(name: str) -> set[str]:
    """The original name and its safe stem, for matching a renamed note to its company."""
    return {name, safe_stem(name)}
