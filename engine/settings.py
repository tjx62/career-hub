#!/usr/bin/env python3
"""Career Settings.md parser (plan D6) — the user's control plane, read-only to all tools.

Parses the fenced ```yaml block in SecondBrain/Career/Career Settings.md with a tiny
subset parser (lists + one flat map, stdlib only — no PyYAML). The whole engine treats
settings as fail-closed: a malformed block raises SettingsError and sync-vault / ingest
abort rather than proceed with `never_work_for` treated as empty, so an excluded employer
can never resurface because of a typo.

Recognized subset (the first three are required, the last two optional):
    dream_companies: []        # or: dream_companies: \n  - Name\n  - Name
    never_work_for: []         # hard exclude; wins all ties
    tier_overrides: {}         # or: tier_overrides: \n  Company: dream|boost|normal|hold|avoid

    queue_sort: max            # optional: max | mid | min of the posted pay range (default max)
    queue_size: 15             # optional: whole number 1..100, jobs in the Dashboard queue (default 15)

Unknown keys, wrong types, duplicate keys, unknown tier values and non-fenced YAML all raise.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

ALLOWED_KEYS = ("dream_companies", "never_work_for", "tier_overrides", "queue_sort", "queue_size")
REQUIRED_KEYS = ("dream_companies", "never_work_for", "tier_overrides")
QUEUE_SORTS = ("max", "mid", "min")
DEFAULT_QUEUE_SORT = "max"
DEFAULT_QUEUE_SIZE = 15
SCALAR_KEYS = ("queue_sort", "queue_size")
ALLOWED_TIERS = ("dream", "boost", "normal", "hold", "avoid")
LIST_KEYS = ("dream_companies", "never_work_for")

FENCE_RE = re.compile(r"^\s*```ya?ml\s*$", re.I)


class SettingsError(ValueError):
    """Raised when Career Settings.md is missing, malformed or unsafe (fail closed)."""


@dataclass(frozen=True)
class Settings:
    dream_companies: tuple[str, ...] = ()
    never_work_for: tuple[str, ...] = ()
    tier_overrides: dict[str, str] = None  # type: ignore[assignment]
    queue_sort: str = DEFAULT_QUEUE_SORT
    queue_size: int = DEFAULT_QUEUE_SIZE

    def __post_init__(self):
        if self.tier_overrides is None:
            object.__setattr__(self, "tier_overrides", {})

    @property
    def is_default(self) -> bool:
        return not (self.dream_companies or self.never_work_for or self.tier_overrides) \
            and self.queue_sort == DEFAULT_QUEUE_SORT and self.queue_size == DEFAULT_QUEUE_SIZE

    # --- queries used by the engine -------------------------------------------
    def tier(self, company: str) -> str:
        """Resolution order: never_work_for -> tier_overrides -> dream list -> normal."""
        c = company.casefold().strip()
        for n in self.never_work_for:
            if _same_company(n, c):
                return "never"
        for n, t in self.tier_overrides.items():
            if _same_company(n, c):
                return t
        for n in self.dream_companies:
            if _same_company(n, c):
                return "dream"
        return "normal"

    RANK = {"dream": 0, "boost": 1, "normal": 2, "hold": 3, "avoid": 4, "never": 99}

    @property
    def rank(self):
        return self.RANK


def _same_company(a: str, b: str) -> bool:
    """Same employer, ignoring case, accents and punctuation. Non-Latin names compare as
    themselves (a name with no ASCII letters must still be excludable: fail closed)."""
    def norm(s: str) -> str:
        s = unicodedata.normalize("NFKD", s)
        s = "".join(ch for ch in s if not unicodedata.combining(ch))
        return re.sub(r"[\W_]+", "", s.casefold())
    return bool(norm(a)) and norm(a) == norm(b)


def _extract_fence(text: str) -> str:
    starts = [i for i, line in enumerate(text.splitlines(), 1) if FENCE_RE.match(line)]
    if not starts:
        raise SettingsError("no ```yaml fenced block found in Career Settings.md")
    if len(starts) > 1:
        raise SettingsError(f"{len(starts)} ```yaml blocks found; expected exactly one")
    lines = text.splitlines()
    body = []
    for line in lines[starts[0]:]:
        if line.strip() == "```":
            break
        body.append(line)
    else:
        raise SettingsError("```yaml block is not closed")
    if not body:
        raise SettingsError("```yaml block is empty")
    return "\n".join(body)


def _parse_fenced(yaml_text: str) -> dict:
    out: dict = {}
    current_key = None
    for raw in yaml_text.splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        is_indented = raw[0] in (" ", "\t")
        is_list_item = raw.lstrip().startswith("- ")
        if is_indented or is_list_item:
            item = raw.strip()
            if item.startswith("- "):
                if current_key is None:
                    raise SettingsError(f"list item before any key: {item!r}")
                if not isinstance(out.get(current_key), list):
                    raise SettingsError(f"{current_key} expects a map, got a list item {item!r}")
                out[current_key].append(_plain_scalar(item[2:]))
                continue
            if current_key is None:
                raise SettingsError(f"unexpected indented line: {raw!r}")
            if not isinstance(out.get(current_key), dict):
                raise SettingsError(f"{current_key} expects a list, got a map line {item!r}")
            m2 = re.match(r"^([^:#]+):\s*(.+)$", item)
            if not m2:
                raise SettingsError(f"malformed map line under {current_key}: {raw!r}")
            k, v = m2.group(1).strip(), m2.group(2).strip()
            if current_key in LIST_KEYS:
                raise SettingsError(f"{current_key} expects a list, got a map entry {item!r}")
            if v.lower() not in ALLOWED_TIERS:
                raise SettingsError(
                    f"tier {v!r} not in {ALLOWED_TIERS} (vocabulary: dream, boost, normal, hold, avoid)")
            if k in out[current_key]:
                raise SettingsError(f"duplicate map key under {current_key}: {k!r}")
            out[current_key][k] = _plain_scalar(v)
            continue
        # top-level "key: value"
        m = re.match(r"^(\S+):\s*(.*)$", raw.strip())
        if not m:
            raise SettingsError(f"unparseable line: {raw!r}")
        key, val = m.group(1), m.group(2)
        if key not in ALLOWED_KEYS:
            raise SettingsError(f"unknown settings key {key!r} (allowed: {ALLOWED_KEYS})")
        if key in out:
            raise SettingsError(f"duplicate settings key {key!r}")
        if val == "" and key in SCALAR_KEYS:
            raise SettingsError(f"{key} needs a value (or delete the line to use the default)")
        if val == "":
            out[key] = [] if key in LIST_KEYS else {}
            current_key = key  # items may follow
        elif key in SCALAR_KEYS:
            out[key] = _plain_scalar(val)
            current_key = None
        elif val == "[]":
            out[key] = []
            current_key = None
        elif val == "{}":
            out[key] = {}
            current_key = None
        else:
            raise SettingsError(f"unsupported inline value for {key}: {val!r}")
    if current_key is not None:
        pass  # key left open with no items = empty list
    missing = [k for k in REQUIRED_KEYS if k not in out]
    if missing:
        raise SettingsError(f"missing required keys: {missing}")
    for k in ("dream_companies", "never_work_for"):
        if not isinstance(out.get(k), list):
            raise SettingsError(f"{k} must be a list")
    if not isinstance(out.get("tier_overrides"), dict):
        raise SettingsError("tier_overrides must be a map")
    if "queue_sort" in out and out["queue_sort"] not in QUEUE_SORTS:
        raise SettingsError(f"queue_sort {out['queue_sort']!r} not in {QUEUE_SORTS} "
                            "(max = top of the posted range, mid = middle, min = bottom)")
    if "queue_size" in out:
        raw = out["queue_size"]
        if not re.fullmatch(r"\d{1,4}", raw) or not 1 <= int(raw) <= 100:
            raise SettingsError(f"queue_size {raw!r} must be a whole number from 1 to 100")
        out["queue_size"] = int(raw)
    return out


def _plain_scalar(s: str) -> str:
    s = s.strip()
    if s[:1] in ("'", '"'):
        close = s.find(s[0], 1)
        if close < 0:
            raise SettingsError(f"unterminated quoted value: {s!r}")
        rest = s[close + 1:].strip()
        if rest and not rest.startswith("#"):
            raise SettingsError(f"unexpected text after a quoted value: {s!r}")
        if "\\" in s[1:close] and s[0] == '"':
            raise SettingsError(f"escape sequences in {s!r} are not supported; write the name plainly")
        return s[1:close]
    # an unquoted scalar ends at a YAML comment (" #"): "- Acme # no consulting" is Acme
    val = re.split(r"\s+#", s, maxsplit=1)[0].strip()
    if re.search(r":(\s|$)", val) or val.startswith("- "):
        raise SettingsError(f"{val!r} looks like a mapping, not a company name; quote it if the colon is part of the name")
    if val[:1] in ("[", "{", "&", "*", "!", "|", ">"):
        raise SettingsError(f"unsupported value {val!r}: use one plain company name per line")
    return val


def parse_settings_text(text: str) -> Settings:
    body = _extract_fence(text)
    data = _parse_fenced(body)
    return Settings(
        dream_companies=tuple(data["dream_companies"]),
        never_work_for=tuple(data["never_work_for"]),
        tier_overrides=dict(data["tier_overrides"]),
        queue_sort=data.get("queue_sort", DEFAULT_QUEUE_SORT),
        queue_size=data.get("queue_size", DEFAULT_QUEUE_SIZE),
    )


def parse_settings(path: Path) -> Settings:
    return parse_settings_text(Path(path).read_text(encoding="utf-8"))
