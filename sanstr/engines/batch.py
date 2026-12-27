"""Apply a :class:`Replacer` to files and directory trees.

Per file the cheapest correct path is taken:

1. ``bytes.count`` / ``bytes.replace`` on the raw bytes (single literal) — no
   decoding at all;
2. otherwise decode once (UTF-8 + surrogateescape), substitute, encode once;
3. files above ``stream_threshold`` with literal rules are streamed in
   chunks with bounded hold-back (constant memory).

Unchanged files are never rewritten (their mtimes are preserved).  Writes are
atomic.  Directory runs can fan out over processes with ``jobs > 1``; results
come back in input order, so output and reports are deterministic.
"""

from __future__ import annotations

import os
import shutil
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from ..errors import PlanError, SanstrError
from ..fs import AtomicWriter, atomic_write, copy_file, is_binary, is_within, same_path, walk
from ..strings import unified_diff
from .replace import Replacer, read_chunks

STREAM_THRESHOLD = 32 * 1024 * 1024
CHUNK = 1024 * 1024


@dataclass
class FileResult:
    rel: str
    replacements: int = 0
    status: str = "unchanged"   # changed | unchanged | binary | copied | error
    diff: Optional[str] = None
    error: Optional[str] = None


@dataclass
class Report:
    results: List[FileResult] = field(default_factory=list)

    @property
    def changed(self) -> List[FileResult]:
        return [r for r in self.results if r.status == "changed"]

    @property
    def replacements(self) -> int:
        return sum(r.replacements for r in self.results)

    @property
    def errors(self) -> List[FileResult]:
        return [r for r in self.results if r.status == "error"]


@dataclass
class _Task:
    rel: str
    src: str
    dst: str
    in_place: bool
    dry_run: bool
    want_diff: bool
    mirror: bool
    backup: Optional[str]
    encoding: str
    stream_threshold: int


def _process(task: _Task, rep: Replacer) -> FileResult:
    src, dst = Path(task.src), Path(task.dst)
    res = FileResult(task.rel)
    try:
        size = src.stat().st_size
        if size > task.stream_threshold and rep.streamable and not task.want_diff:
            return _process_stream(task, rep, res)
        data = src.read_bytes()
        if is_binary(data):
            res.status = "binary"
            if task.mirror and not task.dry_run:
                copy_file(src, dst)
            return res
        fast = rep.sub_bytes(data) if task.encoding.lower().replace("-", "") in ("utf8",) else None
        if fast is not None:
            new, n = fast
        else:
            text = data.decode(task.encoding, "surrogateescape")
            new_text, n = rep.sub(text)
            new = new_text.encode(task.encoding, "surrogateescape") if n else data
        res.replacements = n
        if n:
            res.status = "changed"
            if task.want_diff:
                a = data.decode(task.encoding, "replace").splitlines(keepends=True)
                b = new.decode(task.encoding, "replace").splitlines(keepends=True)
                res.diff = "".join(unified_diff(a, b, f"a/{task.rel}", f"b/{task.rel}"))
            if not task.dry_run:
                if task.in_place and task.backup:
                    shutil.copy2(str(src), str(src) + task.backup)
                atomic_write(dst, new, like=src)
        elif task.mirror and not task.dry_run:
            copy_file(src, dst)
            res.status = "copied"
    except (OSError, SanstrError, UnicodeError) as e:
        res.status = "error"
        res.error = getattr(e, "strerror", None) or str(e)
    return res


def _process_stream(task: _Task, rep: Replacer, res: FileResult) -> FileResult:
    src, dst = Path(task.src), Path(task.dst)
    with open(src, "rb") as f:
        if is_binary(f.read(8192)):
            res.status = "binary"
            if task.mirror and not task.dry_run:
                copy_file(src, dst)
            return res
    stats = {}
    if task.dry_run:
        with open(src, "rb") as f:
            for _ in rep.stream(read_chunks(f, CHUNK, task.encoding), stats):
                pass
    else:
        if task.in_place and task.backup:
            shutil.copy2(str(src), str(src) + task.backup)
        with open(src, "rb") as f, AtomicWriter(dst, like=src) as out:
            for piece in rep.stream(read_chunks(f, CHUNK, task.encoding), stats):
                out.write(piece.encode(task.encoding, "surrogateescape"))
    res.replacements = stats.get("replacements", 0)
    res.status = "changed" if res.replacements else ("copied" if task.mirror else "unchanged")
    return res


_WORKER_REP: Optional[Replacer] = None


def _init_worker(rep: Replacer) -> None:
    global _WORKER_REP
    _WORKER_REP = rep


def _worker(task: _Task) -> FileResult:
    assert _WORKER_REP is not None
    return _process(task, _WORKER_REP)


def replace_paths(rep: Replacer, input_path: Path, output_path: Optional[Path], *, in_place: bool = False,
                  dry_run: bool = False, diff: bool = False, include: Sequence[str] = (),
                  exclude: Sequence[str] = (), backup: Optional[str] = None, jobs: int = 1,
                  only_changed: bool = False, encoding: str = "utf-8",
                  stream_threshold: int = STREAM_THRESHOLD) -> Report:
    input_path = Path(input_path)
    if not input_path.exists():
        raise PlanError(f"input not found: {input_path}")
    if output_path is None and not in_place:
        raise PlanError("no output given", hint="pass --output PATH, or --in-place to edit files where they are")
    if output_path is not None and same_path(input_path, output_path):
        in_place = True
    tasks: List[_Task] = []
    if input_path.is_file():
        dst = input_path if in_place else Path(output_path)
        if not in_place and dst.is_dir():
            dst = dst / input_path.name
        tasks.append(_Task(input_path.name, str(input_path), str(dst), in_place, dry_run, diff, False, backup,
                           encoding, stream_threshold))
    else:
        out_root = input_path if in_place else Path(output_path)
        if not in_place and out_root.exists() and not out_root.is_dir():
            raise PlanError(f"output {out_root} is a file but the input is a directory")
        skip = [] if in_place else ([out_root] if is_within(out_root, input_path) else [])
        mirror = not in_place and not only_changed
        for rel, full in walk(input_path, include, exclude, skip=skip):
            if backup and rel.endswith(backup):
                continue
            tasks.append(_Task(rel, str(full), str(out_root / rel), in_place, dry_run, diff, mirror, backup,
                               encoding, stream_threshold))
    report = Report()
    if jobs == 0:
        jobs = os.cpu_count() or 1
    if jobs > 1 and len(tasks) > 1:
        with ProcessPoolExecutor(max_workers=jobs, initializer=_init_worker, initargs=(rep,)) as ex:
            report.results = list(ex.map(_worker, tasks, chunksize=max(1, len(tasks) // (jobs * 8))))
    else:
        report.results = [_process(t, rep) for t in tasks]
    return report
