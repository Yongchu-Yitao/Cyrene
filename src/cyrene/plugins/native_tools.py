"""Seed Cyrene's canonical editable Plugins into the user data directory."""

from __future__ import annotations

import importlib.resources
import json
import logging
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Any

logger = logging.getLogger(__name__)

USER_STANDALONE_PLUGIN_NAMES = frozenset({"Glob", "Grep", "Edit", "Trash", "ask_user"})
CORE_PLUGIN_NAMES = frozenset({"Bash", "Read", "Write"})

_CANONICAL_PACKAGE = "cyrene.plugins.builtin"
_FROZEN_CANONICAL_RELATIVE = (
    Path("builtin_plugin_sources") / "cyrene" / "plugins" / "builtin"
)
_UPSTREAM_MANIFEST_RELATIVE = Path(".upstream-hashes.json")
_UPSTREAM_MANIFEST_VERSION = 1
_SEED_CACHE_RELATIVE = Path(".seed-stat-cache.json")
_SEED_CACHE_VERSION = 1
_RACY_STAT_WINDOW_NS = 50_000_000
_CANONICAL_FILE_RENAMES = MappingProxyType(
    {
        "cyrene_system_prompt/prompt.py": "cyrene_system_prompt/system_prompt.py",
    }
)
_LEGACY_CANONICAL_PACK_HASHES = MappingProxyType(
    {
        # ``pinned_topbar_context`` shipped as an installable example before it
        # became a first-party editable PluginPack. Adopt only the exact legacy
        # example bytes; any local edit or extra source remains user-owned.
        "pinned_topbar_context": frozenset(
            {
                (
                    "README.md",
                    "8866d74dcbbd16f47d0ef291b4a6459cfb233f7a58747867d7a732d6962b6299",
                ),
                (
                    "__init__.py",
                    "bf08985679c5ddcd7097a4e48d131a9aeb111bd87d6626f14873ca902de78f86",
                ),
                (
                    "context.py",
                    "93778d412e6a1542d46b64d9724123edbe711f799e93d7f040b4151ed5e7572b",
                ),
            }
        ),
    }
)
_SEED_LOCK = threading.RLock()
_CANONICAL_CACHE_LOCK = threading.RLock()
_CANONICAL_CACHE_KEY: tuple[Any, ...] | None = None
_CANONICAL_CACHE_ROOT: str = ""
_CANONICAL_CACHE_CHECKED_AT: float = 0.0
_CANONICAL_CACHE_TTL_SECONDS = 1.0
_CANONICAL_CACHE_FILES: Mapping[str, bytes] | None = None
_CANONICAL_CACHE_HASHES: Mapping[str, str] | None = None
_USER_FILE_HASH_CACHE: dict[str, tuple[tuple[int, ...], str, Path]] = {}
_MAX_USER_FILE_HASH_CACHE = 4096

@dataclass(frozen=True, slots=True)
class BuiltinPluginSeedResult:
    """Canonical files created, upgraded, or preserved during one seed."""

    directory: Path
    created: tuple[Path, ...]
    updated: tuple[Path, ...]
    existing: tuple[Path, ...]
    manifest: Path
    removed: tuple[Path, ...] = ()
    diagnostics: tuple[str, ...] = ()


def _canonical_root():
    if getattr(sys, "frozen", False):
        root = Path(str(getattr(sys, "_MEIPASS", "") or ""))
        canonical = root / _FROZEN_CANONICAL_RELATIVE
        if not canonical.is_dir():
            raise RuntimeError(
                "frozen canonical Plugin directory is missing: "
                f"{canonical}"
            )
        return canonical
    return importlib.resources.files(_CANONICAL_PACKAGE)


def is_bundled_plugin_entry(name: str) -> bool:
    entry = _canonical_root().joinpath(name)
    return entry.is_file() or entry.is_dir()


def _scan_canonical_directory(root_path: Path) -> tuple[tuple[str, int, int], ...]:
    """Return a deterministic stat signature for all seedable files under *root_path*."""
    entries: list[tuple[str, int, int]] = []

    def visit(directory: str, prefix: str) -> None:
        with os.scandir(directory) as iterator:
            children = sorted(iterator, key=lambda item: item.name)
        for child in children:
            name = child.name
            if name == "__pycache__" or name.endswith((".pyc", ".pyo")):
                continue
            if child.is_dir(follow_symlinks=True):
                visit(child.path, f"{prefix}{name}/")
                continue
            if not child.is_file(follow_symlinks=True):
                continue
            if not prefix and name == "__init__.py":
                continue
            info = child.stat(follow_symlinks=True)
            entries.append((f"{prefix}{name}", info.st_mtime_ns, info.st_size))

    visit(str(root_path), "")
    return tuple(entries)


def _read_canonical_tree() -> tuple[Mapping[str, bytes], Mapping[str, str]]:
    """Read and hash the canonical Plugin tree, cached across unchanged calls."""
    global _CANONICAL_CACHE_KEY, _CANONICAL_CACHE_ROOT, _CANONICAL_CACHE_CHECKED_AT
    global _CANONICAL_CACHE_FILES, _CANONICAL_CACHE_HASHES

    frozen = bool(getattr(sys, "frozen", False))
    root = _canonical_root()
    root_path = Path(root) if isinstance(root, (str, os.PathLike)) else None
    root_str = str(root_path) if root_path is not None else ""
    now = time.monotonic()
    if root_str:
        with _CANONICAL_CACHE_LOCK:
            if (
                _CANONICAL_CACHE_ROOT == root_str
                and _CANONICAL_CACHE_FILES is not None
                and _CANONICAL_CACHE_HASHES is not None
                and (frozen or (now - _CANONICAL_CACHE_CHECKED_AT) < _CANONICAL_CACHE_TTL_SECONDS)
            ):
                return _CANONICAL_CACHE_FILES, _CANONICAL_CACHE_HASHES

    cache_key: tuple[Any, ...] | None = None
    have_warm_cache = False
    if root_str:
        with _CANONICAL_CACHE_LOCK:
            have_warm_cache = (
                _CANONICAL_CACHE_FILES is not None
                and _CANONICAL_CACHE_HASHES is not None
            )
    if frozen and root_path is not None:
        cache_key = ("frozen", root_str)
    elif root_path is not None and root_path.is_dir() and have_warm_cache:
        cache_key = ("source", root_str, _scan_canonical_directory(root_path))

    if cache_key is not None and have_warm_cache:
        with _CANONICAL_CACHE_LOCK:
            if (
                _CANONICAL_CACHE_KEY == cache_key
                and _CANONICAL_CACHE_FILES is not None
                and _CANONICAL_CACHE_HASHES is not None
            ):
                _CANONICAL_CACHE_ROOT = root_str
                _CANONICAL_CACHE_CHECKED_AT = now
                return _CANONICAL_CACHE_FILES, _CANONICAL_CACHE_HASHES

    files: dict[str, bytes] = {}
    hashes: dict[str, str] = {}
    scanned_stats: list[tuple[str, int, int]] | None = (
        [] if (not frozen and root_path is not None and root_path.is_dir() and cache_key is None) else None
    )

    def visit(directory, parts: tuple[str, ...]) -> None:
        for child in sorted(directory.iterdir(), key=lambda item: item.name):
            if child.name == "__pycache__" or child.name.endswith((".pyc", ".pyo")):
                continue
            relative_parts = (*parts, child.name)
            if child.is_dir():
                visit(child, relative_parts)
                continue
            if not child.is_file():
                continue
            # ``cyrene.plugins.builtin`` needs this marker to be a resource
            # package, but the user's top-level Plugin directory does not.
            if not parts and child.name == "__init__.py":
                continue
            relative = Path(*relative_parts)
            if relative.is_absolute() or ".." in relative.parts:
                raise RuntimeError(f"invalid canonical Plugin path: {relative}")
            key = relative.as_posix()
            if scanned_stats is not None:
                st = os.stat(child)
                scanned_stats.append((key, st.st_mtime_ns, st.st_size))
            raw = child.read_bytes()
            files[key] = raw
            hashes[key] = _content_hash(raw)

    visit(root, ())
    if scanned_stats is not None:
        cache_key = ("source", root_str, tuple(scanned_stats))
    if not files:
        raise RuntimeError("canonical Plugin directory contains no seedable files")
    missing_standalone = sorted(
        {"edit.py", "glob.py", "grep.py", "trash.py", "ask_user.py"} - files.keys()
    )
    if missing_standalone:
        raise RuntimeError(
            "canonical standalone Plugins are incomplete: "
            + ", ".join(missing_standalone)
        )
    frozen_files = MappingProxyType(files)
    frozen_hashes = MappingProxyType(hashes)
    if cache_key is not None:
        with _CANONICAL_CACHE_LOCK:
            _CANONICAL_CACHE_KEY = cache_key
            _CANONICAL_CACHE_ROOT = root_str
            _CANONICAL_CACHE_CHECKED_AT = time.monotonic()
            _CANONICAL_CACHE_FILES = frozen_files
            _CANONICAL_CACHE_HASHES = frozen_hashes
    return frozen_files, frozen_hashes


def _default_collect_canonical_files() -> Mapping[str, bytes]:
    files, _hashes = _read_canonical_tree()
    return files


def _collect_canonical_files() -> Mapping[str, bytes]:
    """Read the canonical Plugin tree without importing any Plugin module."""

    return _default_collect_canonical_files()


_ORIGINAL_COLLECT_CANONICAL_FILES = _collect_canonical_files


def _canonical_files_and_hashes() -> tuple[Mapping[str, bytes], Mapping[str, str] | None]:
    if _collect_canonical_files is _ORIGINAL_COLLECT_CANONICAL_FILES:
        return _read_canonical_tree()
    return _collect_canonical_files(), None


def _content_hash(content: bytes) -> str:
    return sha256(content).hexdigest()


class _SeedFileHashes:
    """Reuse reads within one synchronization, only while file identity is stable."""

    def __init__(
        self,
        *,
        use_process_cache: bool = False,
        persistent_cache: dict[str, tuple[tuple[int, ...], str]] | None = None,
        root_prefix: str = "",
        now_ns: int = 0,
    ) -> None:
        self._hashes: dict[Path, tuple[tuple[int, ...], str]] = {}
        self._use_process_cache = use_process_cache
        self._persistent_cache = persistent_cache
        self._root_prefix = root_prefix
        self._now_ns = now_ns

    @staticmethod
    def _identity_from_stat(path: Path, info: os.stat_result) -> tuple[int, ...]:
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"Not a regular plugin file: {path}")
        return (
            info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns,
        )

    @classmethod
    def _identity(cls, path: Path) -> tuple[int, ...]:
        return cls._identity_from_stat(path, path.lstat())

    def _relative_for(self, path_key: str) -> str | None:
        if self._persistent_cache is None or not self._root_prefix:
            return None
        if not path_key.startswith(self._root_prefix):
            return None
        rel = path_key[len(self._root_prefix):]
        return rel if os.sep == "/" else rel.replace(os.sep, "/")

    def _persistent_lookup(self, rel: str | None, before: tuple[int, ...]) -> str | None:
        if rel is None or self._persistent_cache is None:
            return None
        if (self._now_ns - max(before[4], before[5])) <= _RACY_STAT_WINDOW_NS:
            return None
        entry = self._persistent_cache.get(rel)
        if entry is not None and entry[0] == before:
            return entry[1]
        return None

    def _persistent_record(self, rel: str | None, before: tuple[int, ...], digest: str) -> None:
        if rel is not None and self._persistent_cache is not None:
            self._persistent_cache[rel] = (before, digest)

    def digest_str(self, path_str: str, pre_stat: os.stat_result) -> tuple[str, Path]:
        if not stat.S_ISREG(pre_stat.st_mode):
            raise OSError(f"Not a regular plugin file: {path_str}")
        before = (
            pre_stat.st_dev, pre_stat.st_ino, pre_stat.st_mode, pre_stat.st_size,
            pre_stat.st_mtime_ns, pre_stat.st_ctime_ns,
        )
        if self._use_process_cache:
            shared = _USER_FILE_HASH_CACHE.get(path_str)
            if shared is not None and shared[0] == before:
                return shared[1], shared[2]
        path_obj = Path(path_str)
        return self.digest(path_obj, pre_stat=pre_stat), path_obj

    def digest(self, path: Path, *, pre_stat: os.stat_result | None = None) -> str:
        before = (
            self._identity_from_stat(path, pre_stat)
            if pre_stat is not None
            else self._identity(path)
        )
        cached = self._hashes.get(path)
        if cached is not None and cached[0] == before:
            return cached[1]
        path_key = str(path)
        if self._use_process_cache:
            shared = _USER_FILE_HASH_CACHE.get(path_key)
            if shared is not None and shared[0] == before:
                self._hashes[path] = (shared[0], shared[1])
                return shared[1]
        rel = self._relative_for(path_key)
        persisted = self._persistent_lookup(rel, before)
        if persisted is not None:
            self._hashes[path] = (before, persisted)
            if self._use_process_cache:
                if len(_USER_FILE_HASH_CACHE) >= _MAX_USER_FILE_HASH_CACHE:
                    _USER_FILE_HASH_CACHE.clear()
                _USER_FILE_HASH_CACHE[path_key] = (before, persisted, path)
            return persisted
        digest = _content_hash(path.read_bytes())
        if self._identity(path) != before:
            # Never use an unstable read to authorize replacing a user's file.
            self._hashes.pop(path, None)
            if self._use_process_cache:
                _USER_FILE_HASH_CACHE.pop(path_key, None)
            if rel is not None and self._persistent_cache is not None:
                self._persistent_cache.pop(rel, None)
            raise OSError(f"Plugin file changed while reading: {path}")
        self._hashes[path] = (before, digest)
        self._persistent_record(rel, before, digest)
        if self._use_process_cache:
            if len(_USER_FILE_HASH_CACHE) >= _MAX_USER_FILE_HASH_CACHE:
                _USER_FILE_HASH_CACHE.clear()
            _USER_FILE_HASH_CACHE[path_key] = (before, digest, path)
        return digest


def _path_present(path: Path) -> bool:
    """Return true for normal paths and dangling symlinks alike."""

    return path.exists() or path.is_symlink()


def _bytecode_cache_only_pack(path: Path) -> bool:
    """Return true when an unmanaged pack contains generated bytecode only.

    An interrupted development refresh can remove a new pack's sources after
    Python has imported it, leaving only ``__pycache__`` behind.  Treating that
    generated shell as a user PluginPack permanently blocks canonical seeding
    on the next startup.  Keep the exception deliberately narrow: any source,
    metadata, symlink, or other user-owned entry still preserves the collision.
    """

    if not path.is_dir() or path.is_symlink():
        return False
    try:
        entries = tuple(path.iterdir())
    except OSError:
        return False
    if not entries:
        return False
    for entry in entries:
        if entry.name != "__pycache__" or not entry.is_dir() or entry.is_symlink():
            return False
        try:
            cached_entries = tuple(entry.iterdir())
        except OSError:
            return False
        if any(
            cached.is_symlink()
            or not cached.is_file()
            or cached.suffix not in {".pyc", ".pyo"}
            for cached in cached_entries
        ):
            return False
    return True


def _load_manifest(manifest: Path) -> tuple[dict[str, str], set[str]]:
    """Read upstream hashes and deleted tombstones in a single JSON parse."""
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}, set()
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return {}, set()
    raw_files = payload.get("files")
    hashes = (
        {
            str(relative): str(digest)
            for relative, digest in raw_files.items()
            if isinstance(relative, str)
            and isinstance(digest, str)
            and len(digest) == 64
        }
        if isinstance(raw_files, dict)
        else {}
    )
    raw_deleted = payload.get("deleted", ())
    deleted = (
        {
            item
            for raw_item in raw_deleted
            if (item := str(raw_item or "").strip())
            and len(Path(item).parts) == 1
            and item not in {".", ".."}
        }
        if isinstance(raw_deleted, list)
        else set()
    )
    return hashes, deleted


def _load_upstream_hashes(manifest: Path) -> dict[str, str]:
    hashes, _deleted = _load_manifest(manifest)
    return hashes


def _load_deleted_contributions(manifest: Path) -> set[str]:
    _hashes, deleted = _load_manifest(manifest)
    return deleted


def _migrate_canonical_file_renames(
    root: Path,
    canonical_files: Mapping[str, bytes],
    previous_hashes: dict[str, str],
) -> None:
    """Move user-owned files when a canonical Plugin file is renamed.

    Moving the existing bytes before synchronization preserves local edits. The
    old upstream hash follows the file, so an unmodified file remains eligible
    for normal upgrades while a customized file remains protected.
    """

    for old_relative, new_relative in _CANONICAL_FILE_RENAMES.items():
        if (
            old_relative not in previous_hashes
            or old_relative in canonical_files
            or new_relative not in canonical_files
        ):
            continue
        old_target = root / old_relative
        new_target = root / new_relative
        if _path_present(old_target) and not _path_present(new_target):
            if old_target.is_file() and not old_target.is_symlink():
                new_target.parent.mkdir(parents=True, exist_ok=True)
                old_target.replace(new_target)
            else:
                continue
        if not _path_present(old_target):
            previous_hashes[new_relative] = previous_hashes.pop(old_relative)


def _regular_pack_hashes(pack: Path) -> frozenset[tuple[str, str]] | None:
    """Return a stable source signature, rejecting links and special files."""

    if not pack.is_dir() or pack.is_symlink():
        return None
    values: set[tuple[str, str]] = set()
    try:
        entries = tuple(pack.rglob("*"))
    except OSError:
        return None
    for entry in entries:
        relative = entry.relative_to(pack)
        if entry.is_symlink():
            return None
        if "__pycache__" in relative.parts or entry.suffix in {".pyc", ".pyo"}:
            continue
        if entry.is_dir():
            continue
        if not entry.is_file():
            return None
        try:
            values.add((relative.as_posix(), _content_hash(entry.read_bytes())))
        except OSError:
            return None
    return frozenset(values)


def _promote_legacy_canonical_packs(
    root: Path,
    canonical_files: Mapping[str, bytes],
    previous_hashes: Mapping[str, str],
) -> list[str]:
    """Retire unchanged example installs promoted to first-party packs."""

    diagnostics: list[str] = []
    for pack_name, legacy_hashes in _LEGACY_CANONICAL_PACK_HASHES.items():
        prefix = f"{pack_name}/"
        if not any(relative.startswith(prefix) for relative in canonical_files):
            continue
        if any(relative.startswith(prefix) for relative in previous_hashes):
            continue
        target = root / pack_name
        actual_hashes = _regular_pack_hashes(target)
        canonical_hashes = frozenset(
            (
                Path(relative).relative_to(pack_name).as_posix(),
                _content_hash(content),
            )
            for relative, content in canonical_files.items()
            if relative.startswith(prefix)
        )
        if actual_hashes not in {legacy_hashes, canonical_hashes}:
            continue
        try:
            shutil.rmtree(target)
        except OSError:
            continue
        diagnostics.append(
            f"promoted unchanged legacy Plugin pack to canonical ownership: {target}"
        )
    return diagnostics


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, raw_temporary = tempfile.mkstemp(
        prefix=f".{path.name}.cyrene-seed-",
        dir=path.parent,
    )
    temporary = Path(raw_temporary)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(content)
        temporary.replace(path)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _write_upstream_hashes(
    manifest: Path,
    hashes: Mapping[str, str],
    *,
    deleted: set[str] | frozenset[str] = frozenset(),
) -> None:
    payload = {
        "version": _UPSTREAM_MANIFEST_VERSION,
        "files": {key: hashes[key] for key in sorted(hashes)},
    }
    if deleted:
        payload["deleted"] = sorted(deleted)
    encoded = (
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    ).encode("utf-8")
    try:
        if not manifest.is_symlink() and manifest.is_file():
            if manifest.read_bytes() == encoded:
                return
    except OSError:
        pass
    _atomic_write(manifest, encoded)


def _load_seed_stat_cache(
    root: Path,
) -> tuple[
    dict[str, tuple[tuple[int, ...], str]],
    dict[str, tuple[tuple[tuple[str, int, int, int, int], ...], str]],
]:
    cache_path = root / _SEED_CACHE_RELATIVE
    try:
        if cache_path.is_symlink():
            return {}, {}
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}, {}
    if not isinstance(payload, dict) or payload.get("version") != _SEED_CACHE_VERSION:
        return {}, {}
    raw_files = payload.get("files")
    files: dict[str, tuple[tuple[int, ...], str]] = {}
    if isinstance(raw_files, dict):
        for rel, entry in raw_files.items():
            if (
                isinstance(rel, str)
                and isinstance(entry, list)
                and len(entry) == 7
                and all(isinstance(v, int) for v in entry[:6])
                and isinstance(entry[6], str)
                and len(entry[6]) == 64
            ):
                files[rel] = (tuple(entry[:6]), entry[6])
    raw_py = payload.get("py_signatures")
    py_sigs: dict[str, tuple[tuple[tuple[str, int, int, int, int], ...], str]] = {}
    if isinstance(raw_py, dict):
        for entry_name, entry in raw_py.items():
            if not isinstance(entry_name, str) or not isinstance(entry, dict):
                continue
            digest = entry.get("digest")
            raw_snap = entry.get("snapshot")
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or not isinstance(raw_snap, list)
                or not raw_snap
            ):
                continue
            rows: list[tuple[str, int, int, int, int]] = []
            valid = True
            for row in raw_snap:
                if (
                    isinstance(row, list)
                    and len(row) == 5
                    and isinstance(row[0], str)
                    and all(isinstance(v, int) for v in row[1:])
                ):
                    rows.append((row[0], row[1], row[2], row[3], row[4]))
                else:
                    valid = False
                    break
            if valid and rows:
                py_sigs[entry_name] = (tuple(rows), digest)
    return files, py_sigs


def _save_seed_stat_cache(
    root: Path,
    files: Mapping[str, tuple[tuple[int, ...], str]],
    py_signatures: Mapping[str, tuple[tuple[tuple[str, int, int, int, int], ...], str]],
) -> None:
    cache_path = root / _SEED_CACHE_RELATIVE
    payload = {
        "version": _SEED_CACHE_VERSION,
        "files": {key: [*ident, digest] for key, (ident, digest) in sorted(files.items())},
        "py_signatures": {
            key: {
                "digest": digest,
                "snapshot": [list(row) for row in snap],
            }
            for key, (snap, digest) in sorted(py_signatures.items())
        },
    }
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        if not cache_path.is_symlink() and cache_path.is_file():
            if cache_path.read_bytes() == encoded:
                return
    except OSError:
        pass
    try:
        _atomic_write(cache_path, encoded)
    except OSError:
        pass


def _record_written_stat_cache(
    path: Path,
    relative: str,
    digest: str,
    persistent_files: dict[str, tuple[tuple[int, ...], str]],
) -> None:
    try:
        identity = _SeedFileHashes._identity(path)
    except OSError:
        persistent_files.pop(relative, None)
        return
    persistent_files[relative] = (identity, digest)


def _stage_new_pack(
    root: Path,
    pack_name: str,
    files: Mapping[str, bytes],
) -> bool:
    """Publish one new pack only after every canonical file is on disk."""

    staging = Path(
        tempfile.mkdtemp(
            prefix=f".{pack_name}.cyrene-seed-",
            dir=root,
        )
    )
    published = False
    try:
        prefix = f"{pack_name}/"
        for relative, content in sorted(files.items()):
            if not relative.startswith(prefix):
                continue
            destination = staging / Path(relative).relative_to(pack_name)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        target = root / pack_name
        if _path_present(target):
            return False
        staging.rename(target)
        published = True
        return True
    finally:
        if not published:
            shutil.rmtree(staging, ignore_errors=True)


def _classify_canonical_packs(
    root: Path,
    canonical_files: dict[str, bytes],
    previous_hashes: dict[str, str],
    deleted_contributions: set[str],
    existing: list[Path],
) -> tuple[set[str], set[str], list[str]]:
    canonical_packs = {
        relative[:slash]
        for relative in canonical_files
        if (slash := relative.find("/")) > 0
    }
    baseline_packs = {
        relative[:slash]
        for relative in previous_hashes
        if (slash := relative.find("/")) > 0
    }
    root_str = str(root)
    skipped_packs: set[str] = set()
    new_packs: set[str] = set()
    diagnostics: list[str] = []
    for pack_name in sorted(canonical_packs):
        if pack_name in deleted_contributions:
            skipped_packs.add(pack_name)
            continue
        target_pack_str = os.path.join(root_str, pack_name)
        try:
            pack_stat = os.lstat(target_pack_str)
        except FileNotFoundError:
            new_packs.add(pack_name)
            continue
        except OSError:
            pack_stat = None
        baseline = pack_name in baseline_packs
        safe_directory = pack_stat is not None and stat.S_ISDIR(pack_stat.st_mode)
        if baseline and safe_directory:
            continue
        target_pack = Path(target_pack_str)
        if _bytecode_cache_only_pack(target_pack):
            try:
                shutil.rmtree(target_pack)
            except OSError:
                pass
            else:
                new_packs.add(pack_name)
                diagnostics.append(f"repaired bytecode-only canonical pack shell {target_pack}")
                continue
        skipped_packs.add(pack_name)
        existing.append(target_pack)
        next_reason = "is no longer a regular directory" if baseline else "has no Cyrene upstream-hash baseline"
        diagnostics.append(f"preserved canonical pack collision {target_pack}: {next_reason}; no files were merged")
    return skipped_packs, new_packs, diagnostics


def _seed_canonical_directory(root: Path) -> BuiltinPluginSeedResult:
    canonical_files, canonical_hashes = _canonical_files_and_hashes()
    persistent_enabled = canonical_hashes is not None
    root_str = str(root)
    root_prefix = root_str if root_str.endswith(os.sep) else root_str + os.sep
    if persistent_enabled:
        persistent_files, py_signatures = _load_seed_stat_cache(root)
        persistent_before = dict(persistent_files)
        if py_signatures:
            from cyrene.core.plugin.source import record_python_source_signature

            for entry_name, (snap, digest) in py_signatures.items():
                record_python_source_signature(root / entry_name, snap, digest)
    else:
        persistent_files = {}
        py_signatures = {}
        persistent_before = {}
    manifest = root / _UPSTREAM_MANIFEST_RELATIVE
    try:
        manifest_stat = os.lstat(str(manifest))
        manifest_is_regular = stat.S_ISREG(manifest_stat.st_mode)
    except OSError:
        manifest_is_regular = False
    previous_hashes, deleted_contributions = _load_manifest(manifest)
    _migrate_canonical_file_renames(root, canonical_files, previous_hashes)
    promotion_diagnostics = _promote_legacy_canonical_packs(
        root,
        canonical_files,
        previous_hashes,
    )
    file_hashes = _SeedFileHashes(
        use_process_cache=persistent_enabled,
        persistent_cache=persistent_files if persistent_enabled else None,
        root_prefix=root_prefix,
        now_ns=time.time_ns() if persistent_enabled else 0,
    )
    obsolete_relatives = sorted(set(previous_hashes) - set(canonical_files))
    modified_owned_packs: set[str] = set()
    if obsolete_relatives:
        # Only inspect packs that actually have retired files, before upgrades
        # overwrite unmodified baseline files in the main loop.
        obsolete_packs = {
            Path(relative).parts[0]
            for relative in obsolete_relatives
            if len(Path(relative).parts) > 1
        }
        for relative, baseline_hash in previous_hashes.items():
            parts = Path(relative).parts
            if len(parts) <= 1 or parts[0] not in obsolete_packs:
                continue
            target = root / Path(relative)
            if not target.is_file() or target.is_symlink():
                continue
            try:
                if file_hashes.digest(target) != baseline_hash:
                    modified_owned_packs.add(parts[0])
            except OSError:
                modified_owned_packs.add(parts[0])
    next_hashes: dict[str, str] = {}
    created: list[Path] = []
    updated: list[Path] = []
    existing: list[Path] = []
    removed: list[Path] = []

    root.mkdir(parents=True, exist_ok=True)
    diagnostics: list[str] = list(promotion_diagnostics)

    skipped_packs, new_packs, pack_diagnostics = _classify_canonical_packs(
        root, canonical_files, previous_hashes, deleted_contributions, existing
    )
    diagnostics.extend(pack_diagnostics)
    for pack_name in skipped_packs - deleted_contributions:
        prefix = f"{pack_name}/"
        next_hashes.update(
            (relative, digest)
            for relative, digest in previous_hashes.items()
            if relative.startswith(prefix)
        )

    published_packs: set[str] = set()
    for pack_name in sorted(new_packs):
        target_pack = root / pack_name
        if _stage_new_pack(root, pack_name, canonical_files):
            published_packs.add(pack_name)
            for relative, upstream_content in canonical_files.items():
                if Path(relative).parts[0] != pack_name:
                    continue
                target = root / Path(relative)
                created.append(target)
                digest_val = (
                    canonical_hashes[relative]
                    if canonical_hashes is not None
                    else _content_hash(upstream_content)
                )
                next_hashes[relative] = digest_val
                if persistent_enabled:
                    _record_written_stat_cache(target, relative, digest_val, persistent_files)
            continue
        skipped_packs.add(pack_name)
        existing.append(target_pack)
        diagnostics.append(
            f"preserved canonical pack collision {target_pack}: it appeared "
            "while staging; no files were merged"
        )

    use_posix_join = os.sep == "/"
    posix_prefix = root_str + "/" if use_posix_join and not root_str.endswith("/") else root_str
    for relative, upstream_content in canonical_files.items():
        slash = relative.find("/")
        top = relative if slash < 0 else relative[:slash]
        if top in deleted_contributions:
            continue
        if slash >= 0 and (top in skipped_packs or top in published_packs):
            continue
        full_path = (
            posix_prefix + relative
            if use_posix_join
            else os.path.join(root_str, relative)
        )
        upstream_hash = (
            canonical_hashes[relative]
            if canonical_hashes is not None
            else _content_hash(upstream_content)
        )
        previous_hash = previous_hashes.get(relative)

        try:
            target_info = os.lstat(full_path)
        except FileNotFoundError:
            target_info = None
        except OSError:
            target_info = False

        if target_info is None:
            target = Path(full_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with target.open("xb") as stream:
                    stream.write(upstream_content)
            except FileExistsError:
                try:
                    target_info = os.lstat(full_path)
                except OSError:
                    target_info = False
            else:
                created.append(target)
                next_hashes[relative] = upstream_hash
                if persistent_enabled:
                    _record_written_stat_cache(target, relative, upstream_hash, persistent_files)
                continue

        # Top-level files include standalone Plugins and editable support data
        # such as i18n.json. Without a prior baseline, an existing same-name
        # file belongs to the user even when it matches the current default.
        if slash < 0 and previous_hash is None:
            target = Path(full_path)
            existing.append(target)
            diagnostics.append(
                f"preserved unmanaged top-level Plugin file collision: {target}"
            )
            continue

        if not target_info or not stat.S_ISREG(target_info.st_mode):
            existing.append(Path(full_path))
            if previous_hash is not None:
                next_hashes[relative] = previous_hash
            continue
        try:
            existing_hash, target = file_hashes.digest_str(full_path, target_info)
        except OSError:
            existing.append(Path(full_path))
            if previous_hash is not None:
                next_hashes[relative] = previous_hash
            continue

        if existing_hash == upstream_hash:
            existing.append(target)
            next_hashes[relative] = upstream_hash
            continue

        managed = previous_hash is not None and existing_hash == previous_hash
        if managed:
            _atomic_write(target, upstream_content)
            updated.append(target)
            next_hashes[relative] = upstream_hash
            if persistent_enabled:
                _record_written_stat_cache(target, relative, upstream_hash, persistent_files)
            continue

        # The bytes no longer match Cyrene's recorded upstream.  Keep both the
        # user's file and the old baseline so reverting that edit later makes
        # the file safely upgradeable again.
        existing.append(target)
        if previous_hash is not None:
            next_hashes[relative] = previous_hash

    # Retire defaults removed by a newer Cyrene version only when their bytes
    # still match the recorded upstream baseline. User-edited obsolete files are
    # preserved and remain tracked so a later manual revert can retire them.
    for relative in obsolete_relatives:
        if relative in next_hashes:
            continue
        target = root / Path(relative)
        if not _path_present(target):
            continue
        previous_hash = previous_hashes[relative]
        parts = Path(relative).parts
        if parts[0] in deleted_contributions:
            continue
        if len(parts) > 1 and parts[0] in modified_owned_packs:
            existing.append(target)
            next_hashes[relative] = previous_hash
            continue
        if not target.is_file() or target.is_symlink():
            existing.append(target)
            next_hashes[relative] = previous_hash
            continue
        try:
            existing_hash = file_hashes.digest(target)
        except OSError:
            existing.append(target)
            next_hashes[relative] = previous_hash
            continue
        if existing_hash != previous_hash:
            existing.append(target)
            next_hashes[relative] = previous_hash
            continue
        try:
            target.unlink()
        except OSError:
            existing.append(target)
            next_hashes[relative] = previous_hash
            continue
        removed.append(target)
        if persistent_enabled:
            persistent_files.pop(relative, None)
        parent = target.parent
        while parent != root:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    for diagnostic in diagnostics:
        logger.warning("Plugin seed synchronization: %s", diagnostic)
    if not manifest_is_regular or next_hashes != previous_hashes:
        _write_upstream_hashes(
            manifest,
            next_hashes,
            deleted=deleted_contributions,
        )
    if persistent_enabled and persistent_files != persistent_before:
        _save_seed_stat_cache(root, persistent_files, py_signatures)
    return BuiltinPluginSeedResult(
        directory=root,
        created=tuple(created),
        updated=tuple(updated),
        existing=tuple(existing),
        manifest=manifest,
        removed=tuple(removed),
        diagnostics=tuple(diagnostics),
    )


def seed_builtin_plugin_directory(
    directory: str | Path | None = None,
) -> BuiltinPluginSeedResult:
    """Synchronize unmodified canonical defaults into a user Plugin directory.

    A hidden upstream-hash manifest lets later Cyrene versions update files
    that still match the last shipped default.  Any user-modified file is left
    byte-for-byte intact.  Missing files are supplemented only inside new or
    manifest-managed canonical contributions; unmanaged collisions are kept
    intact and reported.
    """

    if directory is None:
        from cyrene.core.plugin.registry import default_plugin_impl_directory

        root = default_plugin_impl_directory()
    else:
        root = Path(directory).expanduser().resolve()
    with _SEED_LOCK:
        return _seed_canonical_directory(root)


def restore_builtin_plugin(
    directory: str | Path,
    contribution_name: str,
) -> BuiltinPluginSeedResult:
    """Restore one bundled Plugin pack that was previously removed.

    The operation only clears Cyrene's explicit tombstone. Normal seeding
    collision and user-edit protections still apply, so an unrelated
    same-named user directory is never overwritten.
    """

    root = Path(directory).expanduser().resolve()
    normalized = str(contribution_name or "").strip()
    if (
        not normalized
        or len(Path(normalized).parts) != 1
        or normalized in {".", ".."}
    ):
        raise ValueError("Plugin contribution name must be one top-level entry")
    with _SEED_LOCK:
        canonical_files = _collect_canonical_files()
        canonical_entries = {Path(relative).parts[0] for relative in canonical_files}
        if normalized not in canonical_entries:
            raise ValueError(f"Bundled Plugin pack is unavailable: {normalized}")
        root.mkdir(parents=True, exist_ok=True)
        manifest = root / _UPSTREAM_MANIFEST_RELATIVE
        hashes = _load_upstream_hashes(manifest)
        deleted = _load_deleted_contributions(manifest)
        if normalized in deleted:
            deleted.remove(normalized)
            _write_upstream_hashes(manifest, hashes, deleted=deleted)
        return _seed_canonical_directory(root)


def mark_builtin_plugin_deleted(
    directory: str | Path,
    contribution_name: str,
) -> bool:
    """Persist an explicit top-level tombstone for one canonical contribution.

    The marker is intentionally separate from absence on disk: missing files
    are normally repaired by seeding, while only a user-authorized deletion is
    allowed to suppress a built-in contribution on later startups/upgrades.
    """

    root = Path(directory).expanduser().resolve()
    normalized = str(contribution_name or "").strip()
    if (
        not normalized
        or len(Path(normalized).parts) != 1
        or normalized in {".", ".."}
    ):
        raise ValueError("Plugin contribution name must be one top-level entry")
    with _SEED_LOCK:
        canonical_files = _collect_canonical_files()
        canonical_entries = {Path(relative).parts[0] for relative in canonical_files}
        if normalized not in canonical_entries:
            return False
        root.mkdir(parents=True, exist_ok=True)
        manifest = root / _UPSTREAM_MANIFEST_RELATIVE
        hashes = {
            relative: digest
            for relative, digest in _load_upstream_hashes(manifest).items()
            if Path(relative).parts[0] != normalized
        }
        deleted = _load_deleted_contributions(manifest)
        deleted.add(normalized)
        _write_upstream_hashes(manifest, hashes, deleted=deleted)
        return True


def sync_seed_stat_cache(directory: str | Path) -> None:
    """Persist computed .py source signature snapshots for the next cold start."""
    if _collect_canonical_files is not _ORIGINAL_COLLECT_CANONICAL_FILES:
        return
    root = Path(directory).expanduser().resolve()
    from cyrene.core.plugin.source import export_python_source_signatures

    current_py = export_python_source_signatures(root)
    if not current_py:
        return
    with _SEED_LOCK:
        persistent_files, existing_py = _load_seed_stat_cache(root)
        if current_py != existing_py:
            _save_seed_stat_cache(root, persistent_files, current_py)


__all__ = [
    "BuiltinPluginSeedResult",
    "CORE_PLUGIN_NAMES",
    "USER_STANDALONE_PLUGIN_NAMES",
    "mark_builtin_plugin_deleted",
    "restore_builtin_plugin",
    "seed_builtin_plugin_directory",
    "sync_seed_stat_cache",
]
