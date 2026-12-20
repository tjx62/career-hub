"""Path resolution for the merged layout (P4).

A *home* is the directory the engine works from. Two layouts exist until the P7 cut-over:

- vault  : the Career vault itself. Marked by a hidden `.career/` folder.
           resume   -> <vault>/Resume          out -> <vault>/Resume/out
           durable machine files (canary phrases, schema, non-sensitive config)
                    -> <vault>/.career/
           local-only machine state (never synced: floor/offers, ingest/board state,
           sync ledger, JD evidence, locks) -> `state_dir`, outside the vault.
- legacy : the old private workspace (career.toml + jobs/ + resume/ + out/).
           Everything stays where it was; state_dir is <ws>/jobs.

Resolution order for `find_home`: explicit flag (--home, or the deprecated --workspace),
$CAREER_VAULT, deprecated $CAREER_HOME, then walk up from the CWD for a `.career/` folder
(vault) or a `career.toml` (legacy). The state dir is $CAREER_STATE_DIR, else
%LOCALAPPDATA%/career-hub, else $XDG_STATE_HOME (~/.local/state)/career-hub.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from engine import vaultkey

DURABLE_DIR = ".career"
CONFLICT_EXTS = (".md", ".base", ".toml", ".txt", ".json")
SKIP_DIRS = {".git", ".obsidian", ".trash"}


def default_state_dir() -> Path:
    env = os.environ.get("CAREER_STATE_DIR")
    if env:
        return Path(env)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "career-hub"
    xdg = os.environ.get("XDG_STATE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".local" / "state") / "career-hub"


def is_vault_root(p: Path) -> bool:
    return (p / DURABLE_DIR).is_dir()


@dataclass(frozen=True)
class Home:
    root: Path
    layout: str  # "vault" | "legacy"
    _state_dir: Path | None = None

    @property
    def is_vault(self) -> bool:
        return self.layout == "vault"

    @property
    def vault_dir(self) -> Path | None:
        """The vault this home *is* (None for a legacy workspace; its vault is career.toml's)."""
        return self.root if self.is_vault else None

    @property
    def durable_dir(self) -> Path:
        """Small synced machine files. Legacy keeps them under jobs/."""
        return self.root / DURABLE_DIR if self.is_vault else self.root / "jobs"

    @property
    def state_dir(self) -> Path:
        """Local-only machine state (ingest/board state, ledger, evidence, locks)."""
        if not self.is_vault:
            return self._state_dir if self._state_dir is not None else self.root / "jobs"
        sd = self._state_dir if self._state_dir is not None else default_state_dir()
        # floor, offers, evidence and agent state must never land in the vault (its git history)
        rs, rv = Path(os.path.realpath(sd)), Path(os.path.realpath(self.root))   # through links too
        repo = Path(os.path.realpath(Path(__file__).resolve().parent.parent))
        if rs == repo or repo in rs.parents:
            raise SystemExit(f"the state dir {sd} is inside the engine checkout (a public repo); "
                             "set CAREER_STATE_DIR to a private folder elsewhere")
        if rs == rv or rv in rs.parents:
            raise SystemExit(f"the state dir {sd} is inside the vault {self.root}; set "
                             "CAREER_STATE_DIR to a folder outside the vault (private data stays local)")
        return sd

    @property
    def resume_dir(self) -> Path:
        return self.root / ("Resume" if self.is_vault else "resume")

    @property
    def out_dir(self) -> Path:
        return self.resume_dir / "out" if self.is_vault else self.root / "out"

    @property
    def canary_file(self) -> Path:
        return self.durable_dir / "canary-phrases.txt"

    @property
    def evidence_dir(self) -> Path:
        if not self.is_vault:
            return self.state_dir / "jd-evidence"
        # one state dir serves every vault on the machine: namespace per-vault state
        # keyed by the canonical vault key, so Windows and WSL see one dir (engine/vaultkey.py).
        # Pure: old dirs are folded in by merge_legacy_state(), which write paths call.
        vdir = self.state_dir / "vaults"
        return vdir / vaultkey.vault_id(self.root) / "jd-evidence"

    def merge_legacy_state(self) -> list[str]:
        """Fold old raw-path `vaults/<hash>` dirs into the canonical one (writes; call from write paths).
        Old spellings are learned from the ledger's raw-path keys too, so case variants are found."""
        if not self.is_vault:
            return []
        extra = []
        try:
            led = json.loads((self.state_dir / ".vault-sync.json").read_text(encoding="utf-8"))
            key = vaultkey.canonical_key(self.root)
            vs_ = led.get("vaults", {})
            extra = [k for k in vs_ if vaultkey.canonical_str(k) == key]
            extra += list(vs_.get(key, {}).get("aliases", []))
        except (OSError, ValueError, AttributeError):
            pass
        return vaultkey.merge_state_dirs(self.state_dir / "vaults", self.root, extra)

    @property
    def tracker_file(self) -> Path:
        return self.root / "jobs" / "tracker.md"

    @property
    def local_config_file(self) -> Path:
        """Comp floor / exclude keywords. Legacy: the workspace career.toml itself."""
        return self.state_dir / "career.toml" if self.is_vault else self.root / "career.toml"

    def config_files(self) -> list[Path]:
        if self.is_vault:
            return [self.durable_dir / "config.toml", self.local_config_file]
        return [self.local_config_file]

    def load_config(self) -> dict:
        """Merged config; later files (the local one) win per top-level table key."""
        cfg: dict = {}
        for f in self.config_files():
            if f.exists():
                loaded = tomllib.loads(f.read_text(encoding="utf-8"))
                if self.is_vault and f == self.durable_dir / "config.toml" and "filters" in loaded:
                    # the vault is committed: a floor / exclude list must live in the local config
                    raise SystemExit(f"{f} has a [filters] table (comp floor / excludes are private): "
                                     f"move it to {self.local_config_file}")
                if self.is_vault and f == self.durable_dir / "config.toml":
                    prob = shared_config_problem(loaded)
                    if prob:
                        raise SystemExit(f"{f}: {prob}; move it to {self.local_config_file}")
                for k, v in loaded.items():
                    if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                        cfg[k] = {**cfg[k], **v}
                    else:
                        cfg[k] = v
        return cfg


SHARED_CONFIG_ALLOWED = {"engine": {"max_pages"}, "jobs": {"save_jd"},
                         "backup": {"auto_commit", "auto_push", "remote"}}


def shared_config_problem(data: dict) -> str | None:
    """The vault's own .career/config.toml is committed and pushed: only these named keys may be in it."""
    for tbl, val in data.items():
        if tbl not in SHARED_CONFIG_ALLOWED or not isinstance(val, dict):
            return f"{tbl!r} is not allowed in the shared config (private values belong in the local config)"
        extra = sorted(set(val) - SHARED_CONFIG_ALLOWED[tbl])
        if extra:
            return f"[{tbl}] key(s) {', '.join(extra)} are not allowed in the shared config (it is backed up)"
        for k, x in val.items():
            ok = (isinstance(x, bool) if k in ("save_jd", "auto_commit", "auto_push")
                  else isinstance(x, int) and not isinstance(x, bool) if k == "max_pages"
                  else isinstance(x, str) and len(x) < 100 and not re.search(r"[@/\\]", x))
            if not ok:
                return f"[{tbl}] {k} has a value that is not allowed in the shared config (it is backed up)"
    return None


def as_home(obj, state_dir: Path | None = None) -> Home:
    """Accept a Home or a bare path (layout auto-detected) so legacy callers keep working."""
    if isinstance(obj, Home):
        return obj
    p = Path(obj)
    return Home(p, "vault" if is_vault_root(p) else "legacy", state_dir)


def _warn(msg: str) -> None:
    print(f"warning: {msg}", file=sys.stderr)


def find_home(arg: str | None = None, home_arg: str | None = None) -> Home:
    """Resolve the home. `arg` is the deprecated --workspace; `home_arg` is --home."""
    def checked(p) -> Home:
        h = as_home(p)
        if not h.is_vault:
            try:    # exact names (a case-insensitive disk would let Jobs/ pass for jobs/)
                names = set(os.listdir(h.root))
            except OSError:
                names = set()
            if "career.toml" not in names and "jobs" not in names:
                raise SystemExit(f"{h.root} is neither a vault (no .career/ folder) nor an old-style "
                                 "workspace (no career.toml or jobs/); pass the vault root")
        return h
    if home_arg:
        return checked(home_arg)
    if arg:
        _warn("--workspace is deprecated; use --home (the vault root)")
        return checked(arg)
    env = os.environ.get("CAREER_VAULT")
    if env:
        return checked(env)
    env = os.environ.get("CAREER_HOME")
    if env:
        _warn("$CAREER_HOME is deprecated; use $CAREER_VAULT (the vault root)")
        return checked(env)
    for base in [Path.cwd(), *Path.cwd().parents]:
        if is_vault_root(base) or (base / "career.toml").exists():
            return as_home(base)
    raise SystemExit("no career home found (pass --home or set CAREER_VAULT, or run inside "
                     "the vault / a directory containing career.toml)")


def find_conflict_copies(root: Path, is_conflict) -> list[Path]:
    """Every conflict-copy note anywhere under `root` (skips .git/.obsidian/.trash)."""
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            if fn.endswith(CONFLICT_EXTS) and is_conflict(Path(fn)):
                out.append(Path(dirpath) / fn)
    return out
