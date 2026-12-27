"""Filesystem primitives with reliability guarantees.

* **Atomic writes** — data goes to a temporary file in the destination
  directory, is flushed (optionally fsync'd) and then ``os.replace``'d over
  the target.  Readers see either the old file or the new one, never a torn
  write, even if sanstr is killed mid-way.  Permission bits are preserved.
* **Byte-exact round trips** — text is decoded with ``surrogateescape``, so
  invalid UTF-8 bytes survive a decode → edit → encode cycle unchanged.
* **Binary detection** — a NUL byte in the first 8 KiB marks a file binary
  (the heuristic git and grep use); binary files are never edited.
* **Deterministic, safe walks** — sorted order, VCS directories skipped,
  symlinked directories not followed (no cycles), and the output directory
  excluded when it lives inside the input.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Iterable, Iterator, List, Optional, Sequence, Tuple

from .automata.glob import Glob, compile_glob

SKIP_DIRS = frozenset({".git", ".hg", ".svn", ".bzr", "_darcs", "__pycache__", ".sanstr-trash"})
BINARY_SNIFF = 8192


def is_binary(sample: bytes) -> bool:
    return b"\0" in sample[:BINARY_SNIFF]


def atomic_write(path: Path, data: bytes, *, like: Optional[Path] = None, durable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".sanstr-tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            if durable:
                f.flush()
                os.fsync(f.fileno())
        src_mode = like if like is not None and like.exists() else (path if path.exists() else None)
        if src_mode is not None:
            shutil.copymode(str(src_mode), tmp)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class AtomicWriter:
    """Context manager for streaming atomic writes."""

    def __init__(self, path: Path, like: Optional[Path] = None, durable: bool = False) -> None:
        self.path, self.like, self.durable = path, like, durable

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, self.tmp = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".sanstr-tmp", dir=str(self.path.parent))
        self.f = os.fdopen(fd, "wb")
        return self.f

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None and self.durable:
                self.f.flush()
                os.fsync(self.f.fileno())
        finally:
            self.f.close()
        if exc_type is not None:
            try:
                os.unlink(self.tmp)
            except OSError:
                pass
            return False
        ref = self.like if self.like is not None and self.like.exists() else (self.path if self.path.exists() else None)
        if ref is not None:
            shutil.copymode(str(ref), self.tmp)
        os.replace(self.tmp, str(self.path))
        return False


def copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(src), str(dst))


def same_path(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def walk(root: Path, include: Sequence[str] = (), exclude: Sequence[str] = (),
         skip: Iterable[Path] = (), hidden: bool = True) -> Iterator[Tuple[str, Path]]:
    """Yield ``(relative posix path, absolute path)`` for regular files."""
    inc: List[Glob] = [compile_glob(g) for g in include]
    exc: List[Glob] = [compile_glob(g) for g in exclude]
    skip_resolved = {p.resolve() for p in skip}
    root = Path(root)
    for dirpath, dirnames, filenames in os.walk(str(root), followlinks=False):
        d = Path(dirpath)
        rel_dir = d.relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        keep = []
        for name in sorted(dirnames):
            full = d / name
            if name in SKIP_DIRS or (not hidden and name.startswith(".")):
                continue
            if skip_resolved and full.resolve() in skip_resolved:
                continue
            if any(g.matches_path(rel_dir + name) for g in exc):
                continue
            keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            if not hidden and name.startswith("."):
                continue
            if name.endswith(".sanstr-tmp"):
                continue
            rel = rel_dir + name
            full = d / name
            try:
                st = full.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if inc and not any(g.matches_path(rel) for g in inc):
                continue
            if exc and any(g.matches_path(rel) for g in exc):
                continue
            yield rel, full


def case_insensitive_fs(directory: Path) -> bool:
    """Probe whether ``directory`` lives on a case-insensitive filesystem."""
    d = Path(directory).absolute()
    while not d.is_dir() and d != d.parent:
        d = d.parent
    try:
        fd, probe = tempfile.mkstemp(prefix=".sanstr-CaseProbe-", dir=str(d))
    except OSError:  # read-only: assume the platform default, erring on the safe side
        import sys
        return sys.platform in ("darwin", "win32")
    directory = d
    os.close(fd)
    try:
        return os.path.exists(os.path.join(str(directory), os.path.basename(probe).swapcase()))
    finally:
        os.unlink(probe)
