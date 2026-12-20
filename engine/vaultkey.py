"""One canonical key per vault, whichever side of Windows/WSL the engine runs from.

The same vault is `C:\\Vaults\\Career` from Windows Python and
`/mnt/c/Vaults/Career` from WSL. Per-vault state (sync ledger, `vaults/<hash>` dirs) is keyed
by this canonical form so both sides share it. Drive paths become `win:c:/vaults/career`
(lower-cased: NTFS is case-insensitive). Every other path (native Linux/macOS, UNC, network) keeps its
resolved path, so a COPY of a vault in another folder still gets its own key.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path

_WIN_DRIVE = re.compile(r"^(?:\\\\\?\\|//\?/)?([A-Za-z]):(?:[\\/]|$)")
_WSL_MOUNT = re.compile(r"^/mnt/([A-Za-z])(?:/|$)")


def _drive_and_rest(raw: str) -> tuple[str, str] | None:
    m = _WIN_DRIVE.match(raw)
    if m:
        rest = re.sub(r"^(?:\\\\\?\\|//\?/)?[A-Za-z]:", "", raw)
    else:
        m = _WSL_MOUNT.match(raw)
        if not m:
            return None
        rest = raw[len("/mnt/") + 1:]
    parts = [p for p in re.split(r"[\\/]+", rest) if p and p != "."]
    return m.group(1).lower(), "/".join(parts)


def canonical_str(raw: str) -> str:
    """Canonical key of an already-resolved path string (pure; testable for either path form)."""
    dr = _drive_and_rest(raw)
    if dr is None:
        return raw
    return f"win:{dr[0]}:/{dr[1].lower()}"


def raw_forms(raw: str) -> list[str]:
    """The raw path spellings an older engine may have keyed by for the same location."""
    dr = _drive_and_rest(raw)
    if dr is None:
        return [raw]
    d, rest = dr
    return [f"/mnt/{d}/{rest}" if rest else f"/mnt/{d}",
            f"{d.upper()}:\\" + rest.replace("/", "\\"), f"{d.upper()}:/{rest}"]


def resolved_str(vault) -> str:
    s = str(vault)
    foreign = _WSL_MOUNT.match(s) if os.name == "nt" else _WIN_DRIVE.match(s)
    if foreign:
        return s          # the other side's spelling cannot be resolved here
    return str(Path(vault).resolve())


def canonical_key(vault) -> str:
    return canonical_str(resolved_str(vault))


def vault_id(vault) -> str:
    return hashlib.sha256(canonical_key(vault).encode("utf-8")).hexdigest()[:10]


def legacy_ids(vault, extra_raw=()) -> list[str]:
    """Old `vaults/<hash>` names (hash of the raw path) that mean this vault."""
    raw = resolved_str(vault)
    seen = []
    for f in [raw] + raw_forms(raw) + [g for r in extra_raw for g in [r] + raw_forms(r)]:
        h = hashlib.sha256(f.encode("utf-8")).hexdigest()[:10]
        if h not in seen:
            seen.append(h)
    return seen


def merge_state_dirs(vaults_dir: Path, vault, extra_raw=()) -> list[str]:
    """Fold old per-vault state dirs into the canonical one. Never deletes data: files absent
    in the target are moved, byte-identical duplicates are dropped, a differing file is kept
    beside the target (the old one moves in as `<name>.other-<id>`). Returns human-readable report lines."""
    new = vault_id(vault)
    report: list[str] = []
    for old in legacy_ids(vault, extra_raw):
        if old == new:
            continue
        src = vaults_dir / old
        if not src.is_dir():
            continue
        dst = vaults_dir / new
        for f in sorted(p for p in src.rglob("*") if p.is_file()):
            rel = f.relative_to(src)
            t = dst / rel
            if not t.exists():
                t.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(t))
            elif t.read_bytes() == f.read_bytes():
                f.unlink()
            else:
                alt = t.with_name(t.name + f".other-{old}")
                n = 1
                while alt.exists():          # never overwrite an earlier kept copy
                    alt = t.with_name(t.name + f".other-{old}-{n}")
                    n += 1
                shutil.move(str(f), str(alt))
                report.append(f"vault state conflict: {rel.as_posix()} differs between vaults/{old} and "
                              f"vaults/{new}; kept both (copy: {alt.name})")
        for d in sorted((p for p in src.rglob("*") if p.is_dir()), reverse=True) + [src]:
            try:
                d.rmdir()          # only removes empty dirs
            except OSError:
                pass
    return report
