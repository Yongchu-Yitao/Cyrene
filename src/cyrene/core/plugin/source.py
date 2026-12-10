"""Content identity shared by registry and plugin lifecycle owners."""
from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path

_SIGNATURE_CACHE_LOCK = threading.Lock()
_SIGNATURE_CACHE: dict[str, tuple[tuple[tuple[str, int, int, int, int], ...], str]] = {}
_SIGNATURE_CACHE_LIMIT = 512
# Avoid trusting a stat match for files modified within the last 50ms (guards
# against coarse filesystem clock ticks or tests resetting mtime immediately).
_RACY_STAT_WINDOW_NS = 50_000_000


def _dir_identity(st: os.stat_result) -> tuple[int, int]:
    return (st.st_dev, st.st_ino)


def _collect_py_files(entry: Path) -> list[tuple[str, str, os.stat_result]]:
    """Fast recursive os.scandir walk skipping __pycache__ and symlink cycles."""

    root = str(entry)
    try:
        root_stat = os.stat(root)
    except OSError:
        return []
    if os.path.isfile(root):
        return [(entry.name, root, root_stat)]
    if not os.path.isdir(root):
        return []

    found: list[tuple[str, str, os.stat_result]] = []
    stack: list[tuple[str, str, frozenset[tuple[int, int]]]] = [
        (root, "", frozenset((_dir_identity(root_stat),)))
    ]
    while stack:
        current_dir, prefix, ancestors = stack.pop()
        try:
            entries_cm = os.scandir(current_dir)
        except OSError:
            continue
        with entries_cm as entries:
            for item in entries:
                name = item.name
                if name == "__pycache__":
                    continue
                rel = f"{prefix}/{name}" if prefix else name
                try:
                    is_dir = item.is_dir(follow_symlinks=True)
                except OSError:
                    continue
                if is_dir:
                    try:
                        dir_id = _dir_identity(item.stat(follow_symlinks=True))
                    except OSError:
                        continue
                    if dir_id in ancestors:
                        continue
                    stack.append((item.path, rel, ancestors | {dir_id}))
                elif name.endswith(".py"):
                    try:
                        if item.is_file(follow_symlinks=True):
                            found.append((rel, item.path, item.stat(follow_symlinks=True)))
                    except OSError:
                        continue
    found.sort(key=lambda item: item[0])
    return found


def has_python_source(entry: Path) -> bool:
    """Return whether a directory contains at least one non-cache .py file."""

    root = str(entry)
    try:
        root_stat = os.stat(root)
    except OSError:
        return False
    if not os.path.isdir(root):
        return False
    stack: list[tuple[str, frozenset[tuple[int, int]]]] = [
        (root, frozenset((_dir_identity(root_stat),)))
    ]
    while stack:
        current_dir, ancestors = stack.pop()
        try:
            entries_cm = os.scandir(current_dir)
        except OSError:
            continue
        with entries_cm as entries:
            for item in entries:
                name = item.name
                if name == "__pycache__":
                    continue
                try:
                    if name.endswith(".py") and item.is_file(follow_symlinks=True):
                        return True
                    if item.is_dir(follow_symlinks=True):
                        dir_id = _dir_identity(item.stat(follow_symlinks=True))
                        if dir_id not in ancestors:
                            stack.append((item.path, ancestors | {dir_id}))
                except OSError:
                    continue
    return False


def python_source_signature(entry: Path) -> str | None:
    files = _collect_py_files(entry)
    if not files:
        return None
    cache_key = str(entry)
    stat_snapshot = tuple(
        (rel, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        for rel, _path, st in files
    )
    max_time_ns = max(max(st.st_mtime_ns, st.st_ctime_ns) for _rel, _path, st in files)
    now_ns = time.time_ns()
    cacheable = (now_ns - max_time_ns) > _RACY_STAT_WINDOW_NS
    if cacheable:
        with _SIGNATURE_CACHE_LOCK:
            cached = _SIGNATURE_CACHE.get(cache_key)
            if cached is not None and cached[0] == stat_snapshot:
                return cached[1]
    digest = hashlib.sha256()
    for rel, file_path, _st in files:
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        with open(file_path, "rb") as stream:
            digest.update(stream.read())
        digest.update(b"\0")
    result = digest.hexdigest()
    with _SIGNATURE_CACHE_LOCK:
        if len(_SIGNATURE_CACHE) >= _SIGNATURE_CACHE_LIMIT and cache_key not in _SIGNATURE_CACHE:
            _SIGNATURE_CACHE.pop(next(iter(_SIGNATURE_CACHE)))
        _SIGNATURE_CACHE[cache_key] = (stat_snapshot, result)
    return result


def record_python_source_signature(
    entry: Path,
    stat_snapshot: tuple[tuple[str, int, int, int, int], ...],
    digest: str,
) -> None:
    """Populate the in-memory signature cache from a validated persistent entry."""
    if not stat_snapshot or not isinstance(digest, str) or len(digest) != 64:
        return
    cache_key = str(entry)
    with _SIGNATURE_CACHE_LOCK:
        if len(_SIGNATURE_CACHE) >= _SIGNATURE_CACHE_LIMIT and cache_key not in _SIGNATURE_CACHE:
            _SIGNATURE_CACHE.pop(next(iter(_SIGNATURE_CACHE)))
        _SIGNATURE_CACHE[cache_key] = (stat_snapshot, digest)


def export_python_source_signatures(
    root: Path,
) -> dict[str, tuple[tuple[tuple[str, int, int, int, int], ...], str]]:
    """Return cached python source signatures for direct children of root."""
    prefix = str(root)
    if not prefix.endswith(os.sep):
        prefix += os.sep
    prefix_len = len(prefix)
    exported: dict[str, tuple[tuple[tuple[str, int, int, int, int], ...], str]] = {}
    with _SIGNATURE_CACHE_LOCK:
        for cache_key, (snapshot, digest) in _SIGNATURE_CACHE.items():
            if not cache_key.startswith(prefix):
                continue
            rel = cache_key[prefix_len:]
            if rel and os.sep not in rel and "/" not in rel:
                exported[rel] = (snapshot, digest)
    return exported
