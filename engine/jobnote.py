"""Job-note core library: one note per job under a ``Jobs/`` folder.

* strict subset parser for the schema's YAML front matter (stdlib only; the repo
  has no YAML dependency) that fails closed with file name and line;
* front-matter surgery: only the touched ``key:`` lines change, the rest of the
  file (unknown keys, comments, body, line endings) stays byte-identical;
* atomic write (temp file + fsync + os.replace) with a revision check so a
  concurrent edit is detected and refused, never overwritten blind;
* an in-memory index over ``Jobs/*.md`` (no index file to drift);
* ``J-###`` id allocation claimed with an exclusive-create lock file;
* the dedupe key (normalized company | normalized title | canonical URL).

Subset grammar (anything else is a parse error): top-level ``key: value`` lines,
``#`` comment / blank lines; values are plain or quoted ("..." / '...') scalars,
integers/floats, true/false, empty/null, ``[a, b]`` flow lists, or a block list
of ``  - item`` lines under a bare ``key:``. Dates stay strings (YYYY-MM-DD).
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from engine import safename, schema
from engine.tracker import normalize

FENCE = "---"


class JobNoteError(Exception):
    """Base class."""


class FrontMatterError(JobNoteError):
    def __init__(self, path, line: int, msg: str):
        self.path, self.line, self.msg = str(path), line, msg
        super().__init__(f"{self.path}:{line}: {msg}")


class ConflictError(JobNoteError):
    """The note changed on disk since it was read."""


# ---------------------------------------------------------------- parsing

_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:[ \t]+(.*)|[ \t]*)$")
_INT_RE = re.compile(r"^-?\d+$")
_FLOAT_RE = re.compile(r"^-?\d+(?:\.\d+)?[eE][+-]?\d+$|^-?\d+\.\d+$")
_BARE_BAD = re.compile(r"""^[\[\]{}&*!|>%@`"'#,?-]|: |\s#|:$""")


def _lines(text: str) -> list[str]:
    """Split on \\n only (keeping ends); str.splitlines would also cut on U+2028 etc."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def _split_block(text: str) -> tuple[list[str], int, int] | None:
    """Return (all_lines_with_ends, 0, close_idx) or None if no leading fence.

    close_idx is -1 when the block is never closed."""
    lines = _lines(text)
    if not lines or lines[0].rstrip("\r\n") != FENCE:
        return None
    for i in range(1, len(lines)):
        if lines[i].rstrip("\r\n") == FENCE:
            return lines, 0, i
    return lines, 0, -1


def _strip_comment(s: str) -> str:
    """Drop a trailing ' # comment' outside quotes."""
    q, esc, prev, skip = None, False, "", False   # prev: last non-space char outside quotes
    for i, ch in enumerate(s):
        if skip:
            skip = False
            continue
        if q:
            if esc:
                esc = False
            elif ch == "\\" and q == '"':
                esc = True
            elif ch == q:
                if q == "'" and s[i + 1:i + 2] == "'":
                    skip = True   # doubled apostrophe stays inside the string
                else:
                    q, prev = None, ch
            continue
        if ch in "\"'" and prev in ("", "[", ","):
            q = ch
        elif ch == "#" and (i == 0 or s[i - 1] in " \t"):
            return s[:i].rstrip()
        elif ch not in " \t":
            prev = ch
    return s.rstrip()


def _unquote(tok: str, path, ln: int):
    if tok[0] == '"':
        if len(tok) < 2 or tok[-1] != '"':
            raise FrontMatterError(path, ln, "unterminated double-quoted string")
        out, i, body = [], 0, tok[1:-1]
        esc = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "r": "\r"}
        while i < len(body):
            c = body[i]
            if c == "\\":
                i += 1
                if i >= len(body) or body[i] not in esc:
                    raise FrontMatterError(path, ln, "bad escape in double-quoted string")
                out.append(esc[body[i]])
            elif c == '"':
                raise FrontMatterError(path, ln, "stray quote inside double-quoted string")
            else:
                out.append(c)
            i += 1
        return "".join(out)
    if len(tok) < 2 or tok[-1] != "'":
        raise FrontMatterError(path, ln, "unterminated single-quoted string")
    body = tok[1:-1]
    if re.search(r"(?<!')'(?!')", body):
        raise FrontMatterError(path, ln, "stray quote inside single-quoted string")
    return body.replace("''", "'")


def _scalar(tok: str, path, ln: int):
    tok = tok.strip()
    if tok == "" or tok in ("~", "null"):
        return None
    if tok[0] in "\"'":
        return _unquote(tok, path, ln)
    if tok in ("true", "false"):
        return tok == "true"
    if _INT_RE.match(tok):
        return int(tok)
    if _FLOAT_RE.match(tok):
        return float(tok)
    if tok[0] in "[{&*!|>%@`":
        raise FrontMatterError(path, ln, f"unsupported YAML construct {tok[:1]!r} (quote the value)")
    if tok == "-" or tok.startswith(("- ", "? ", "-\t")):
        raise FrontMatterError(path, ln, "unsupported YAML construct (nested sequence/complex key); quote the value")
    if ": " in tok or ":\t" in tok or tok.endswith(":"):
        raise FrontMatterError(path, ln, "unquoted ': ' in value (quote it)")
    return tok


def _flow_list(tok: str, path, ln: int) -> list:
    if not tok.endswith("]"):
        raise FrontMatterError(path, ln, "unterminated [list]")
    inner, items, cur, q, esc, skip = tok[1:-1], [], [], None, False, False
    for i, ch in enumerate(inner):
        if skip:
            skip = False
            cur.append(ch)
            continue
        if q:
            cur.append(ch)
            if esc:
                esc = False
            elif ch == "\\" and q == '"':
                esc = True
            elif ch == q:
                if q == "'" and inner[i + 1:i + 2] == "'":
                    skip = True
                else:
                    q = None
        elif ch in "\"'" and not "".join(cur).strip():
            q = ch
            cur.append(ch)
        elif ch == ",":
            items.append("".join(cur))
            cur = []
        elif ch in "[]":
            raise FrontMatterError(path, ln, "nested lists are not supported")
        else:
            cur.append(ch)
    if q:
        raise FrontMatterError(path, ln, "unterminated quote in [list]")
    tail = "".join(cur)
    if tail.strip() or items:
        items.append(tail)
    out = []
    for it in items:
        if not it.strip():
            raise FrontMatterError(path, ln, "empty item in [list]")
        out.append(_scalar(it, path, ln))
    return out


def parse_front_matter(text: str, path="<text>") -> tuple[dict, int]:
    """Parse the leading ``---`` block. Returns (fields, body_start_line_index).

    Raises FrontMatterError (file name + 1-based line) on anything malformed."""
    blk = _split_block(text)
    if blk is None:
        raise FrontMatterError(path, 1, "no front matter (file must start with '---')")
    lines, _, close = blk
    if close < 0:
        raise FrontMatterError(path, 1, "front matter is never closed (missing second '---')")
    fields: dict = {}
    i = 1
    while i < close:
        raw = lines[i].rstrip("\r\n")
        ln = i + 1
        if not raw.strip() or raw.lstrip().startswith("#"):
            i += 1
            continue
        if raw[0] in " \t":
            raise FrontMatterError(path, ln, "unexpected indentation (not under a key)")
        m = _KEY_RE.match(raw)
        if not m:
            raise FrontMatterError(path, ln, f"not a 'key: value' line: {raw[:60]!r}")
        key, val = m.group(1), m.group(2)
        if key in fields:
            raise FrontMatterError(path, ln, f"duplicate key {key!r}")
        val = _strip_comment(val) if val is not None else ""
        if val == "":
            # maybe a block list
            items, j = [], i + 1
            while j < close:
                nxt = lines[j].rstrip("\r\n")
                if not nxt.strip() or nxt.lstrip().startswith("#"):
                    j += 1
                    continue
                if re.match(r"^[ \t]+-([ \t]|$)", nxt):
                    item = _strip_comment(nxt.lstrip()[1:].strip())
                    if item == "":
                        raise FrontMatterError(path, j + 1, "empty list item")
                    items.append(_scalar(item, path, j + 1))
                    j += 1
                elif nxt[0] in " \t":
                    raise FrontMatterError(path, j + 1, "unsupported nested/indented value")
                else:
                    break
            fields[key] = items if items else None
            i = j if items else i + 1
            continue
        fields[key] = _flow_list(val, path, ln) if val.startswith("[") else _scalar(val, path, ln)
        i += 1
    return fields, close + 1


# ---------------------------------------------------------------- serializing

def format_value(v) -> str:
    """Render a Python value as a one-line YAML value the parser reads back."""
    if v is None or v == "":
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v != v or v in (float("inf"), float("-inf")):
        raise JobNoteError("cannot serialize non-finite number")
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_fmt_item(x) for x in v) + "]"
    if isinstance(v, str):
        return _fmt_str(v)
    raise JobNoteError(f"cannot serialize {type(v).__name__}")


_SAFE_ITEM = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9 ._/@+=%&?~-]*$")


def _fmt_item(x) -> str:
    # inside [..] only conservative plain strings stay bare; everything else is quoted
    if isinstance(x, str):
        bare = (_SAFE_ITEM.match(x) and x == x.strip() and x.casefold() not in _YAML_WORDS
                and not _INT_RE.match(x) and not _FLOAT_RE.match(x) and not _YAML_NUM.match(x))
        return x if bare else _dq(x)
    return format_value(x) or "null"


def _dq(s: str) -> str:
    esc = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")
    return f'"{esc}"'


def _fmt_str(s: str) -> str:
    plain_ok = (
        s == s.strip()
        and not _BARE_BAD.search(s)
        and "\n" not in s and "\t" not in s and "\r" not in s
        and s.casefold() not in _YAML_WORDS
        and not _INT_RE.match(s) and not _FLOAT_RE.match(s) and not _YAML_NUM.match(s)
        and not re.search("[\u0085\u2028\u2029]", s)
    )
    return s if plain_ok else _dq(s)


# words/numbers other YAML readers (Obsidian) would turn into null/bool/number
_YAML_WORDS = {"~", "null", "true", "false", "yes", "no", "on", "off", "y", "n", ".nan", ".inf", "-.inf", "+.inf"}
_YAML_NUM = re.compile(r"^[-+]?(?:0[xX][0-9a-fA-F_]+|0[oO]?[0-7_]+|[\d_]+(?:\.\d*)?(?:[eE][-+]?\d+)?|\.\d+)$")


def _render_line(key: str, v) -> str:
    sv = format_value(v)
    return f"{key}: {sv}" if sv else f"{key}:"


def render_new(fields: dict, body: str = "", newline: str = "\n") -> str:
    keys = [k for k in schema.FIELD_ORDER if k in fields] + [k for k in fields if k not in schema.FIELD_ORDER]
    head = newline.join([FENCE] + [_render_line(k, fields[k]) for k in keys] + [FENCE]) + newline
    return head + body


# ---------------------------------------------------------------- surgery

def apply_updates(text: str, updates: dict, path="<text>") -> str:
    """Return ``text`` with only the given front-matter keys changed/added.

    Parses first (fails closed on malformed front matter). A replaced key keeps
    its position; a new key goes just before the closing fence. Everything else,
    including the body and line endings, is untouched."""
    parse_front_matter(text, path)
    lines, _, close = _split_block(text)
    nl = "\r\n" if lines[0].endswith("\r\n") else "\n"
    # locate each key's line span
    spans: dict[str, tuple[int, int]] = {}
    i = 1
    while i < close:
        m = _KEY_RE.match(lines[i].rstrip("\r\n"))
        if m:
            j = i + 1
            if _strip_comment(m.group(2) or "") == "":   # bare `key:` may own a block list
                while j < close:
                    if re.match(r"^[ \t]+-([ \t]|\r?\n|$)", lines[j]):
                        j += 1
                        continue
                    k = j  # blank/comment lines (any indent) are inside the list only when another item follows; they go with it when it is replaced
                    while k < close and (not lines[k].strip() or lines[k].lstrip().startswith("#")):
                        k += 1
                    if k > j and k < close and re.match(r"^[ \t]+-([ \t]|\r?\n|$)", lines[k]):
                        j = k
                        continue
                    break
            spans[m.group(1)] = (i, j)
            i = j
        else:
            i += 1
    out = list(lines)
    appended: list[str] = []
    for key, v in sorted(updates.items(), key=lambda kv: spans.get(kv[0], (10**9, 0))[0], reverse=True):
        new = _render_line(key, v) + nl
        if key in spans:
            a, b = spans[key]
            out[a:b] = [new]
        else:
            appended.append(new)
    if appended:
        order = {k: n for n, k in enumerate(schema.FIELD_ORDER)}
        appended.sort(key=lambda s: order.get(s.split(":", 1)[0], 10**6))
        idx = next(i for i in range(1, len(out)) if out[i].rstrip("\r\n") == FENCE)
        out[idx:idx] = appended
    return "".join(out)


# ---------------------------------------------------------------- notes + io

def revision(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Note:
    path: Path
    fields: dict
    rev: str
    text: str

    @property
    def raw(self) -> bytes:
        return self.text.encode("utf-8")

    @property
    def id(self) -> str:
        return str(self.fields.get("id") or "")

    @property
    def body(self) -> str:
        lines, _, close = _split_block(self.text)
        return "".join(lines[close + 1:])

    def dedupe_key(self) -> tuple[str, str, str]:
        g = lambda k: str(self.fields.get(k) or "")
        return dedupe_key(g("company"), g("role"), g("url"))


def read_note(path) -> Note:
    p = Path(path)
    data = p.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise FrontMatterError(p, 1, f"not valid UTF-8: {e}") from None
    if text.startswith("\ufeff"):
        raise FrontMatterError(p, 1, "UTF-8 BOM before front matter")
    fields, _ = parse_front_matter(text, p)
    return Note(p, fields, revision(data), text)


def atomic_write(path, data: bytes, expect: bytes | None = None) -> None:
    """Write via temp file in the same folder + fsync + os.replace.

    ``expect``: the bytes the target must still hold; checked after the temp
    file is durable, right before the rename (ConflictError if it changed)."""
    p = Path(path)
    tmp = p.with_name(f"{p.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
    try:
        # private from the first byte (a 0600 note must not sit in a 0644 temp file)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if expect is not None and p.read_bytes() != expect:
            raise ConflictError(f"{p.name}: changed on disk while being written")
        try:   # an existing note keeps its permissions; a new file gets the usual 0666 & ~umask
            mode = os.stat(p).st_mode & 0o777
        except OSError:
            um = os.umask(0)
            os.umask(um)
            mode = 0o666 & ~um
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, p)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


_PATH_LOCKS: dict[str, threading.Lock] = {}
_PATH_LOCKS_GUARD = threading.Lock()


def _path_lock(p: Path) -> threading.Lock:
    with _PATH_LOCKS_GUARD:
        return _PATH_LOCKS.setdefault(str(p.resolve()), threading.Lock())


LOCK_STALE_SECONDS = 60.0
LOCK_WAIT_SECONDS = 15.0


@contextlib.contextmanager
def _process_lock(p: Path):
    """Cross-PROCESS writer lock for one note: an exclusive-create dotfile beside it
    (``.<name>.lock``, never matched by the vault's backup allowlist). A lock older than
    LOCK_STALE_SECONDS is taken to belong to a crashed writer and broken. Cooperating writers
    (CLI runs, Hermes) queue here; an external editor is still caught by the revision check."""
    lock = p.with_name(f".{p.name}.lock")
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS:
                    lock.unlink()
                    continue
            except FileNotFoundError:
                continue       # released between our attempt and the stat: try again
            except OSError:
                pass           # cannot inspect or remove it: fall through to the deadline
            if time.monotonic() > deadline:
                raise ConflictError(f"{p.name}: another process is writing it (lock {lock.name}); try again")
            time.sleep(0.02)
    try:
        yield
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def update_note(path, updates: dict | Callable[[Note], dict], expected_rev: str | None = None) -> Note:
    """Change front-matter keys of an existing note, atomically.

    ``expected_rev``: the revision the caller read; if the file differs, raise
    ConflictError at once. Without it, read-modify-write is re-applied once if
    the file changes under us between read and replace, then refused.
    Writers of this engine (threads and processes) queue on a per-note lock; an editor that
    does not take it (Obsidian, a sync tool) is caught by the revision check, except for the
    microseconds between that final re-check and os.replace."""
    p = Path(path)
    with _path_lock(p), _process_lock(p):
        return _update_locked(p, updates, expected_rev)


def _update_locked(p: Path, updates, expected_rev) -> Note:
    attempts = 1 if expected_rev else 2
    for _ in range(attempts):
        note = read_note(p)
        if expected_rev and note.rev != expected_rev:
            raise ConflictError(f"{p.name}: changed on disk since it was read (revision mismatch)")
        ups = updates(note) if callable(updates) else updates
        new_text = apply_updates(note.text, ups, p)
        parse_front_matter(new_text, p)  # never commit a note we could not read back
        new = new_text.encode("utf-8")
        try:
            atomic_write(p, new, expect=note.raw)  # re-checked right before the rename
        except ConflictError:
            if expected_rev:
                raise
            continue
        return read_note(p)
    raise ConflictError(f"{p.name}: kept changing while being written; refusing to overwrite")


def create_note(path, fields: dict, body: str = "") -> Note:
    """Create a new note; refuse if the file exists. Atomic (link, not overwrite)."""
    create_note_bytes(path, render_new(fields, body).encode("utf-8"))
    return read_note(path)


def create_note_bytes(path, data: bytes) -> None:
    """Create a file with exactly these bytes; JobNoteError if it already exists. A failed
    fallback write never leaves a truncated file behind."""
    p = Path(path)
    tmp = p.with_name(f"{p.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, p)
        except FileExistsError:
            raise JobNoteError(f"{p.name}: already exists") from None
        except OSError:  # filesystem without hard links: exclusive create, never overwrite
            try:
                fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
            except FileExistsError:
                raise JobNoteError(f"{p.name}: already exists") from None
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
            except BaseException:
                try:
                    p.unlink()      # we created it a moment ago: never leave a truncated file
                except OSError:
                    pass
                raise
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- dedupe + names

def canonical_url(url: str) -> str:
    return (url or "").strip().rstrip("/")


def dedupe_key(company: str, role: str, url: str) -> tuple[str, str, str]:
    return (normalize(company or ""), normalize(role or ""), canonical_url(url))


_BAD_NAME = re.compile(r'[\\/:*?"<>|#^\[\]\x00-\x1f]')


def note_filename(job_id: str, company: str, role: str, limit: int = 80) -> str:
    """``J-042 Company - Role.md`` capped at ``limit`` chars including ``.md``.

    Cosmetic part is sanitized for Windows/Obsidian; cut on a word edge."""
    clean = lambda s: re.sub(r"\s+", " ", _BAD_NAME.sub(" ", safename.safe_stem(s) if (s or "").strip() else "")).strip(" .")
    stem = f"{job_id} {clean(company)} - {clean(role)}".rstrip(" -")
    room = limit - len(".md")
    if len(stem) > room:
        stem = stem[:room].rstrip(" .-")
    # file-system limit is in bytes (255 per name, with room for ".tmp-<pid>-<hex>")
    while len(stem.encode("utf-8")) > 150:
        stem = stem[:-1].rstrip(" .-")
    return stem + ".md"


# ---------------------------------------------------------------- index

@dataclass
class Index:
    jobs_dir: Path
    notes: list[Note] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)      # unreadable / malformed notes
    problems: list[str] = field(default_factory=list)    # schema violations
    duplicate_ids: dict[str, list[Path]] = field(default_factory=dict)

    def by_id(self, job_id: str) -> Note | None:
        return next((n for n in self.notes if n.id == job_id), None)

    def max_number(self) -> int:
        return max((schema.id_number(n.id) or 0 for n in self.notes), default=0)

    def find_duplicate(self, company: str, role: str, url: str) -> Note | None:
        k = dedupe_key(company, role, url)
        return next((n for n in self.notes if n.dedupe_key() == k), None)

    def similar(self, company: str, role: str) -> list[Note]:
        """Same company+title, different url: warn only (as today)."""
        c, r = normalize(company), normalize(role)
        return [n for n in self.notes if n.dedupe_key()[:2] == (c, r)]


def list_job_files(d) -> list[Path]:
    """Every J-*.md directly in d. Unlike Path.glob, a directory that cannot be read raises
    (an unreadable Jobs/ must never look like an empty pipeline)."""
    d = Path(d)
    try:
        names = os.listdir(d)
    except FileNotFoundError:
        return []           # no Jobs/ yet is an empty pipeline; any other failure raises
    return sorted(d / n for n in names if n.startswith("J-") and n.casefold().endswith(".md"))


def build_index(jobs_dir, strict: bool = False) -> Index:
    """Read every ``J-*.md`` in jobs_dir. ``strict`` raises on the first malformed note."""
    d = Path(jobs_dir)
    idx = Index(d)
    for p in list_job_files(d):
        try:
            n = read_note(p)
        except (FrontMatterError, OSError) as e:
            if strict:
                raise
            idx.errors.append(str(e) if isinstance(e, FrontMatterError) else f"{p}: {e.__class__.__name__}: {e}")
            continue
        idx.notes.append(n)
        for pr in schema.validate(n.fields):
            idx.problems.append(f"{p.name}: {pr}")
        nid = n.fields.get("id")
        if nid and not (p.name.startswith(f"{nid} ") or p.name == f"{nid}.md"):
            idx.problems.append(f"{p.name}: file name does not start with its id {nid!r} "
                                "(rename the file or fix `id`)")
    seen: dict[str, list[Path]] = {}
    for n in idx.notes:
        if n.id:
            seen.setdefault(n.id, []).append(n.path)
    idx.duplicate_ids = {k: v for k, v in seen.items() if len(v) > 1}
    return idx


# ---------------------------------------------------------------- id allocation

def _lock_high_water(ld: Path) -> int:
    best = 0
    for f in ld.glob("J-*"):
        n = schema.id_number(f.name)
        if n:
            best = max(best, n)
    return best


def next_number(index: Index, locks_dir, floor: int = 0) -> int:
    """The number `allocate_id` would try first (read-only): above every note, every id this
    machine ever claimed (the lock files outlive deleted/archived notes) and ``floor``
    (e.g. the migrated counter), so an id is never handed out twice."""
    ld = Path(locks_dir)
    return max(index.max_number(), _lock_high_water(ld) if ld.is_dir() else 0, floor) + 1


def allocate_id(index: Index, locks_dir, floor: int = 0) -> str:
    """Next J-### = max(notes, claimed ids, floor)+1, claimed with an exclusive-create lock file.

    The lock blocks two local writers; two machines can still collide offline
    (``check`` reports duplicate ids)."""
    ld = Path(locks_dir)
    ld.mkdir(parents=True, exist_ok=True)
    n = next_number(index, ld, floor)
    while True:
        jid = schema.format_id(n)
        try:
            fd = os.open(ld / jid, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            n += 1
            continue
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return jid
