"""Installed external skill storage and prompt helpers owned by the Skills pack."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import stat as stat_module
import subprocess
import tempfile
import threading
import zipfile
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cyrene.config import TEMP_DIR
from cyrene.localization import localized
from cyrene.platform.settings_store import get as get_setting, set_ as set_setting

_SKILLS_DIR: Path | None = None
_SKILL_DISK_CACHE_LOCK = threading.Lock()
_SKILL_DISK_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
_ALLOWED_SKILL_EXTENSIONS = {".md", ".txt", ".prompt", ".json", ".yaml", ".yml"}
_READABLE_RESOURCE_EXTENSIONS = _ALLOWED_SKILL_EXTENSIONS | {
    ".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".ts", ".toml", ".ini", ".cfg", ".sql", ".csv",
}
_ALLOWED_ARCHIVE_EXTENSIONS = {".zip"}
_MAX_SKILL_FILE_BYTES = 256 * 1024
_MAX_SKILL_ARCHIVE_BYTES = 8 * 1024 * 1024
_MAX_SKILL_ARCHIVE_ENTRIES = 200
_MAX_SKILL_TREE_BYTES = 32 * 1024 * 1024
_MAX_MANAGED_FILES = 32


def normalize_skill_scope(value: Any, *, default: str = "global") -> str:
    raw = str(value or "").strip().lower()
    if raw in {"project", "global"}:
        return raw
    return default


def normalize_skill_origin(value: Any, *, default: str = "external") -> str:
    raw = str(value or "").strip().lower()
    if raw in {"learned", "external"}:
        return raw
    return default


def skill_visible_for_project(skill: dict[str, Any], project_id: str | None) -> bool:
    pid = str(project_id or "").strip()
    scope = normalize_skill_scope(skill.get("scope"), default="global")
    if scope != "project":
        return True
    skill_pid = str(skill.get("project_id") or "").strip()
    return bool(pid) and skill_pid == pid


def validate_script_syntax(relative_path: str, content: str) -> str | None:
    """Return a syntax error description for Python/shell attachments, or None."""
    suffix = Path(str(relative_path or "")).suffix.lower()
    source = str(content or "")
    if "\x00" in source:
        return "File contains null bytes."
    if suffix == ".py":
        try:
            ast.parse(source)
        except SyntaxError as exc:
            line_no = f" (line {exc.lineno})" if exc.lineno else ""
            return f"Python syntax error{line_no}: {exc.msg}"
    elif suffix in {".sh", ".bash"}:
        try:
            checked = subprocess.run(
                ["/bin/sh", "-n"],
                input=source,
                text=True,
                capture_output=True,
                timeout=5,
                check=False,
            )
        except Exception:
            return None
        if checked.returncode != 0:
            detail = (checked.stderr or checked.stdout or "invalid shell syntax").strip()
            return f"Shell syntax error: {detail[:240]}"
    return None


def _normalize_relative_attachment_path(raw_path: str) -> Path | None:
    text = str(raw_path or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or text.startswith("~"):
        return None
    if any(ord(ch) < 32 for ch in text):
        return None
    rel = Path(text)
    if rel.is_absolute() or not rel.parts:
        return None
    for part in rel.parts:
        if part in {"", ".", ".."}:
            return None
        if len(part.encode("utf-8", errors="surrogatepass")) > 120:
            return None
    if rel.as_posix().lower() == "skill.md":
        return None
    return rel


def _invalidate_disk_cache_prefix(path: Path) -> None:
    prefix = str(path.resolve(strict=False))
    with _SKILL_DISK_CACHE_LOCK:
        for key in list(_SKILL_DISK_CACHE):
            if key == prefix or key.startswith(prefix + os.sep):
                _SKILL_DISK_CACHE.pop(key, None)


def _skill_message(
    en: str,
    zh: str,
    *,
    language: Any = None,
    **values: Any,
) -> str:
    return localized(en, zh, language=language or "en", **values)


def _is_probably_text(raw: bytes) -> bool:
    if not raw:
        return True
    if b"\x00" in raw:
        return False
    sample = raw[:4096]
    printable = 0
    for byte in sample:
        # ASCII control chars (excluding whitespace) or DEL
        if byte < 32 and byte not in (9, 10, 13) or byte == 127:
            continue
        printable += 1
    return (printable / max(1, len(sample))) >= 0.85


def validate_skill_file(
    source_path: Path,
    *,
    language: Any = None,
) -> str | None:
    suffix = source_path.suffix.lower()
    if suffix not in _ALLOWED_SKILL_EXTENSIONS:
        allowed = ", ".join(sorted(_ALLOWED_SKILL_EXTENSIONS))
        return _skill_message(
            "Unsupported skill file type: {suffix}; allowed: {allowed}",
            "不支持的技能文件类型：{suffix}；允许的类型：{allowed}",
            language=language,
            suffix=suffix or "(none)",
            allowed=allowed,
        )
    try:
        stat = source_path.stat()
    except OSError:
        return _skill_message(
            "Unable to read skill file metadata.",
            "无法读取技能文件元数据。",
            language=language,
        )
    if stat.st_size > _MAX_SKILL_FILE_BYTES:
        return _skill_message(
            "The skill file is too large; maximum {limit} KB.",
            "技能文件过大；最大允许 {limit} KB。",
            language=language,
            limit=_MAX_SKILL_FILE_BYTES // 1024,
        )
    try:
        raw = source_path.read_bytes()[:4096]
    except OSError:
        return _skill_message(
            "Unable to read the skill file.",
            "无法读取技能文件。",
            language=language,
        )
    if not _is_probably_text(raw):
        return _skill_message(
            "The skill file must be plain text.",
            "技能文件必须是纯文本。",
            language=language,
        )
    return None


def _find_skill_entrypoint(root: Path) -> Path | None:
    direct = root / "SKILL.md"
    if direct.exists() and direct.is_file():
        return direct
    matches = sorted(
        path for path in root.rglob("*")
        if path.is_file() and path.name.lower() == "skill.md"
    )
    if not matches:
        return None
    return min(matches, key=lambda path: (len(path.relative_to(root).parts), str(path).lower()))


def validate_skill_directory(
    source_path: Path,
    *,
    language: Any = None,
) -> str | None:
    if not source_path.exists() or not source_path.is_dir():
        return _skill_message(
            "The skill directory does not exist.",
            "技能目录不存在。",
            language=language,
        )
    entrypoint = _find_skill_entrypoint(source_path)
    if entrypoint is None:
        return _skill_message(
            "The skill directory must contain SKILL.md.",
            "技能目录必须包含 SKILL.md。",
            language=language,
        )
    root = entrypoint.parent.resolve()
    total_size = 0
    try:
        for child in root.rglob("*"):
            if child.is_symlink():
                return _skill_message(
                    "The skill directory contains a symbolic link: {path}",
                    "技能目录包含符号链接：{path}",
                    language=language,
                    path=child.relative_to(root),
                )
            if not child.is_file():
                continue
            resolved = child.resolve()
            if resolved != root and root not in resolved.parents:
                return _skill_message(
                    "The skill directory contains a path outside the skill root.",
                    "技能目录包含技能根目录之外的路径。",
                    language=language,
                )
            total_size += child.stat().st_size
            if total_size > _MAX_SKILL_TREE_BYTES:
                return _skill_message(
                    "The skill directory is too large; maximum {limit} MB.",
                    "技能目录过大；最大允许 {limit} MB。",
                    language=language,
                    limit=_MAX_SKILL_TREE_BYTES // (1024 * 1024),
                )
    except OSError:
        return _skill_message(
            "Unable to inspect the skill directory.",
            "无法检查技能目录。",
            language=language,
        )
    return validate_skill_file(entrypoint, language=language)


def validate_skill_archive(
    source_path: Path,
    *,
    language: Any = None,
) -> str | None:
    if source_path.suffix.lower() not in _ALLOWED_ARCHIVE_EXTENSIONS:
        allowed = ", ".join(sorted(_ALLOWED_ARCHIVE_EXTENSIONS))
        return _skill_message(
            "Unsupported archive type: {suffix}; allowed: {allowed}",
            "不支持的压缩包类型：{suffix}；允许的类型：{allowed}",
            language=language,
            suffix=source_path.suffix.lower() or "(none)",
            allowed=allowed,
        )
    try:
        stat = source_path.stat()
    except OSError:
        return _skill_message(
            "Unable to read skill archive metadata.",
            "无法读取技能压缩包元数据。",
            language=language,
        )
    if stat.st_size > _MAX_SKILL_ARCHIVE_BYTES:
        return _skill_message(
            "The skill archive is too large; maximum {limit} MB.",
            "技能压缩包过大；最大允许 {limit} MB。",
            language=language,
            limit=_MAX_SKILL_ARCHIVE_BYTES // (1024 * 1024),
        )
    try:
        with zipfile.ZipFile(source_path) as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_SKILL_ARCHIVE_ENTRIES:
                return _skill_message(
                    "The skill archive has too many files; maximum {limit}.",
                    "技能压缩包文件过多；最大允许 {limit} 个。",
                    language=language,
                    limit=_MAX_SKILL_ARCHIVE_ENTRIES,
                )
            has_skill_md = False
            total_uncompressed = 0
            for info in infos:
                parts = Path(info.filename).parts
                if info.is_dir():
                    continue
                if any(part == ".." for part in parts) or Path(info.filename).is_absolute():
                    return _skill_message(
                        "The skill archive contains unsafe paths.",
                        "技能压缩包包含不安全路径。",
                        language=language,
                    )
                # Unix zip symlinks can escape after extraction even when the
                # stored filename itself is relative.
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    return _skill_message(
                        "The skill archive contains symbolic links.",
                        "技能压缩包包含符号链接。",
                        language=language,
                    )
                if info.file_size > _MAX_SKILL_TREE_BYTES:
                    return _skill_message(
                        "The skill archive contains an oversized file.",
                        "技能压缩包包含过大的文件。",
                        language=language,
                    )
                total_uncompressed += info.file_size
                if total_uncompressed > _MAX_SKILL_TREE_BYTES:
                    return _skill_message(
                        "The skill archive expands beyond {limit} MB.",
                        "技能压缩包解压后超过 {limit} MB。",
                        language=language,
                        limit=_MAX_SKILL_TREE_BYTES // (1024 * 1024),
                    )
                if Path(info.filename).name.lower() == "skill.md":
                    has_skill_md = True
            if not has_skill_md:
                return _skill_message(
                    "The skill archive must contain SKILL.md.",
                    "技能压缩包必须包含 SKILL.md。",
                    language=language,
                )
    except zipfile.BadZipFile:
        return _skill_message(
            "The ZIP archive is invalid.",
            "ZIP 压缩包无效。",
            language=language,
        )
    except OSError:
        return _skill_message(
            "Unable to read the skill archive.",
            "无法读取技能压缩包。",
            language=language,
        )
    return None


def skills_storage_dir() -> Path:
    if _SKILLS_DIR is None:
        raise RuntimeError("cyrene_skills storage is not initialized")
    _SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    return _SKILLS_DIR


def configure_skills_storage(directory: str | Path | None) -> None:
    """Bind installed Skill storage to the active Plugin data directory."""

    global _SKILLS_DIR
    _SKILLS_DIR = (
        Path(directory).expanduser().resolve()
        if directory is not None
        else None
    )


def skill_settings_records() -> list[dict[str, Any]]:
    raw = get_setting("installed_skills", [])
    return raw if isinstance(raw, list) else []


def save_skill_settings_records(records: list[dict[str, Any]]) -> None:
    set_setting("installed_skills", records)


def slugify_skill_id(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        return "skill"
    # Replace runs of non-word characters (whitespace, punctuation, separators)
    # with a single dash. \w with re.UNICODE preserves CJK and other Unicode letters.
    slug = re.sub(r"[^\w]+", "-", value, flags=re.UNICODE).strip("-")
    # For pure ASCII, lowercase as standard; for mixed content (e.g. Chinese + English),
    # keep original case since ASCII part is short enough to be readable.
    if all(ord(c) < 128 for c in slug):
        slug = slug.lower()
    return slug or "skill"


def unique_skill_id(base_id: str, records: list[dict[str, Any]]) -> str:
    existing = {str(record.get("id") or "").strip() for record in records}
    if base_id not in existing:
        return base_id
    suffix = 2
    while f"{base_id}-{suffix}" in existing:
        suffix += 1
    return f"{base_id}-{suffix}"


def read_skill_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""


def _skill_entrypoint(stored_path: Path) -> Path | None:
    if stored_path.is_file():
        return stored_path
    if stored_path.is_dir():
        return _find_skill_entrypoint(stored_path)
    return None


def _resolve_stored_skill_path(path_value: Any) -> Path:
    """Resolve the canonical Plugin-owned path persisted in settings."""

    return Path(str(path_value or "").strip()).expanduser().resolve(strict=False)


_FRONTMATTER = re.compile(r"^(?:\ufeff)?---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|$)", re.M | re.S)


def _parse_frontmatter_field(text: str, field: str) -> str | None:
    """Extract a simple `field: value` from YAML frontmatter (---...---) at the start of text."""
    header = _FRONTMATTER.match(text)
    if not header:
        return None
    block = header.group(1)
    for line in block.splitlines():
        line_stripped = line.strip()
        if line_stripped.startswith(f"{field}:"):
            raw = line_stripped[len(field) + 1:].strip()
            if raw.startswith('"'):
                try:
                    return str(json.loads(raw))
                except ValueError:
                    pass
            val = raw.strip('"').strip("'")
            if val:
                return val
    return None


def extract_skill_summary(path: Path) -> tuple[str, str, str]:
    text = read_skill_text(path)
    fm_name = _parse_frontmatter_field(text, "name")
    fm_desc = _parse_frontmatter_field(text, "description")
    lines: list[str] | None = None
    if fm_name:
        name = fm_name
    else:
        lines = [line.rstrip() for line in text.splitlines()]
        name = path.parent.name if path.stem.lower() == "skill" else path.stem
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                name = stripped.lstrip("#").strip() or name
                break
    desc = fm_desc or ""
    if not desc:
        if lines is None:
            lines = [line.rstrip() for line in text.splitlines()]
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped == "---":
                continue
            if stripped.startswith("#"):
                continue
            desc = stripped
            break
    if not desc:
        desc = "External skill file"
    return name, desc, text


def _skill_content_hash(root: Path) -> str:
    """Return a deterministic hash for one immutable installed Skill tree."""
    digest = hashlib.sha256()
    if root.is_file():
        digest.update(root.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(root.read_bytes())
        return digest.hexdigest()
    for child in sorted(path for path in root.rglob("*") if path.is_file()):
        if child.is_symlink():
            raise ValueError(f"skill contains a symbolic link: {child.relative_to(root)}")
        relative = child.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(child.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _copy_skill_tree(source: Path, destination: Path) -> None:
    """Copy a Skill without following links or retaining a surrounding repo."""
    if source.is_file():
        shutil.copy2(source, destination)
        return
    destination.mkdir(parents=True, exist_ok=False)
    for child in sorted(source.rglob("*")):
        if child.is_symlink():
            raise ValueError(f"skill contains a symbolic link: {child.relative_to(source)}")
        relative = child.relative_to(source)
        target = destination / relative
        if child.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif child.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(child, target)


def _scan_skill_directory(
    stored_path: Path,
) -> tuple[Path | None, os.stat_result | None, list[dict[str, Any]], int, tuple[Any, ...]]:
    """Single-pass os.scandir walk collecting files, entrypoint, and stat signature."""
    root_str = str(stored_path)
    direct_entry: Path | None = None
    direct_stat: os.stat_result | None = None
    fallback_candidates: list[tuple[tuple[int, str], Path, os.stat_result]] = []
    file_entries: list[tuple[tuple[str, ...], dict[str, Any], tuple[str, int, int]]] = []
    total_size = 0

    stack = [root_str]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        st = entry.stat(follow_symlinks=True)
                    except OSError:
                        continue
                    mode = st.st_mode
                    if stat_module.S_ISDIR(mode):
                        stack.append(entry.path)
                    elif stat_module.S_ISREG(mode):
                        rel = os.path.relpath(entry.path, root_str)
                        parts = Path(rel).parts
                        size = st.st_size
                        total_size += size
                        file_entries.append((
                            parts,
                            {"path": rel, "name": entry.name, "size": size},
                            (rel, st.st_mtime_ns, size),
                        ))
                        if entry.name == "SKILL.md" and current == root_str:
                            direct_entry = Path(entry.path)
                            direct_stat = st
                        elif direct_entry is None and entry.name.lower() == "skill.md":
                            fallback_candidates.append(
                                ((len(parts), entry.path.lower()), Path(entry.path), st)
                            )
        except OSError:
            continue

    if direct_entry is not None:
        entrypoint = direct_entry
        entry_stat = direct_stat
    elif fallback_candidates:
        _, entrypoint, entry_stat = min(fallback_candidates, key=lambda item: item[0])
    else:
        return None, None, [], 0, ()

    file_entries.sort(key=lambda item: item[0])
    files = [item[1] for item in file_entries]
    signature = tuple(item[2] for item in file_entries)
    return entrypoint, entry_stat, files, total_size, signature


def _read_skill_disk_metadata(
    stored_path: Path,
    *,
    need_content_hash: bool,
) -> dict[str, Any] | None:
    try:
        root_stat = stored_path.stat()
    except OSError:
        return None

    stored_key = str(stored_path)
    is_dir = stat_module.S_ISDIR(root_stat.st_mode)
    if is_dir:
        entrypoint, entry_stat, files, total_size, sig_files = _scan_skill_directory(stored_path)
        if entrypoint is None or entry_stat is None:
            return None
        signature: tuple[Any, ...] = ("dir", str(entrypoint), sig_files)
    elif stat_module.S_ISREG(root_stat.st_mode):
        entrypoint = stored_path
        entry_stat = root_stat
        files = [{"path": stored_path.name, "name": stored_path.name, "size": root_stat.st_size}]
        total_size = root_stat.st_size
        signature = (
            "file",
            root_stat.st_dev,
            root_stat.st_ino,
            root_stat.st_mtime_ns,
            root_stat.st_size,
        )
    else:
        return None

    with _SKILL_DISK_CACHE_LOCK:
        cached = _SKILL_DISK_CACHE.get(stored_key)
    if cached is not None and cached[0] == signature:
        meta = cached[1]
        if not need_content_hash or meta.get("content_hash"):
            return meta

    name, desc, preview = extract_skill_summary(entrypoint)
    computed_hash = _skill_content_hash(stored_path) if need_content_hash else ""
    meta = {
        "name": name,
        "desc": desc,
        "preview": preview,
        "updated_at": datetime.fromtimestamp(entry_stat.st_mtime, tz=timezone.utc).isoformat(),
        "size_bytes": total_size,
        "entrypoint_path": str(entrypoint),
        "entrypoint_name": entrypoint.name,
        "is_dir": is_dir,
        "files": tuple(files),
        "content_hash": computed_hash,
    }
    with _SKILL_DISK_CACHE_LOCK:
        if len(_SKILL_DISK_CACHE) >= 512:
            _SKILL_DISK_CACHE.clear()
        _SKILL_DISK_CACHE[stored_key] = (signature, meta)
    return meta


def skill_payload_from_record(record: dict[str, Any]) -> dict[str, Any] | None:
    stored_path = _resolve_stored_skill_path(record.get("stored_path"))
    recorded_hash = str(record.get("content_hash") or "")
    meta = _read_skill_disk_metadata(stored_path, need_content_hash=not recorded_hash)
    if meta is None:
        return None
    origin = normalize_skill_origin(record.get("origin"), default="external")
    scope = normalize_skill_scope(record.get("scope"), default="global")
    project_id = str(record.get("project_id") or "").strip() if scope == "project" else ""
    learned_from = record.get("learned_from") if isinstance(record.get("learned_from"), dict) else None
    raw_tags = record.get("tags") if isinstance(record.get("tags"), list) else []
    tags = list(dict.fromkeys([
        origin,
        *(str(tag).strip() for tag in raw_tags if str(tag).strip()),
    ]))
    return {
        "id": str(record.get("id") or ""),
        "name": meta["name"],
        "desc": meta["desc"],
        "enabled": bool(record.get("enabled", True)),
        "installed": True,
        "installed_at": str(record.get("installed_at") or ""),
        "updated_at": str(record.get("updated_at") or meta["updated_at"]),
        "size_bytes": meta["size_bytes"],
        "source_path": str(record.get("source_path") or ""),
        "stored_path": str(stored_path),
        "entrypoint_path": meta["entrypoint_path"],
        "file_name": stored_path.name,
        "entrypoint_name": meta["entrypoint_name"],
        "source_kind": str(record.get("source_kind") or ("directory" if meta["is_dir"] else "file")),
        "files": [dict(item) for item in meta["files"]],
        "preview": meta["preview"],
        "origin": origin,
        "scope": scope,
        "project_id": project_id,
        "learned_from": dict(learned_from) if learned_from else None,
        "tags": tags,
        "version": origin,
        "author": "agent" if origin == "learned" else "user",
        "agent_visible": bool(record.get("enabled", True)),
        "content_hash": recorded_hash or meta["content_hash"],
        "source_url": str(record.get("source_url") or ""),
        "source_commit": str(record.get("source_commit") or ""),
        "source_subdir": str(record.get("source_subdir") or ""),
    }


def build_skills(project_id: str | None = None) -> list[dict[str, Any]]:
    skills: list[dict[str, Any]] = []
    for record in skill_settings_records():
        payload = skill_payload_from_record(record)
        # Only the management catalog may enumerate all projects (None).
        if payload is not None and (project_id is None or skill_visible_for_project(payload, project_id)):
            skills.append(payload)
    skills.sort(key=lambda item: (item.get("name") or "").lower())
    return skills


def _missing_project(language: Any) -> dict[str, Any]:
    return {"ok": False, "code": "project_required", "error": _skill_message(
        "Select a project for this skill.", "请为此技能选择项目。", language=language,
    )}


def install_skill_from_path(
    source_path: Path,
    *,
    source_metadata: dict[str, Any] | None = None,
    replace_id: str = "",
    scope: str = "global",
    project_id: str = "",
    origin: str = "external",
    learned_from: dict[str, Any] | None = None,
    language: Any = None,
) -> dict[str, Any]:
    if not source_path.exists():
        return {
            "ok": False,
            "code": "invalid_skill_source",
            "error": _skill_message(
                "The skill source path is invalid.",
                "技能来源路径无效。",
                language=language,
            ),
        }
    records = skill_settings_records()
    normalized_scope = normalize_skill_scope(scope)
    normalized_pid = str(project_id or "").strip() if normalized_scope == "project" else ""
    if normalized_scope == "project" and not normalized_pid:
        return _missing_project(language)

    def same_scope(record: dict[str, Any]) -> bool:
        return normalize_skill_scope(record.get("scope")) == normalized_scope and (
            normalized_scope == "global" or record.get("project_id") == normalized_pid
        )

    source_resolved = str(source_path.resolve())
    for record in records:
        if not replace_id and same_scope(record) and str(record.get("source_path") or "").strip() == source_resolved:
            return {"ok": True, "skill": skill_payload_from_record(record), "already_installed": True}

    source_kind = "file"
    source_suffix = source_path.suffix
    if source_path.is_dir():
        validation_error = validate_skill_directory(
            source_path,
            language=language,
        )
        source_kind = "directory"
        source_suffix = ""
    elif source_path.is_file() and source_path.suffix.lower() in _ALLOWED_ARCHIVE_EXTENSIONS:
        validation_error = validate_skill_archive(
            source_path,
            language=language,
        )
        source_kind = "archive"
        source_suffix = ""
    elif source_path.is_file():
        validation_error = validate_skill_file(source_path, language=language)
    else:
        return {
            "ok": False,
            "code": "invalid_skill_source",
            "error": _skill_message(
                "The skill source path is invalid.",
                "技能来源路径无效。",
                language=language,
            ),
        }
    if validation_error:
        return {
            "ok": False,
            "code": "invalid_skill_source",
            "error": validation_error,
        }

    base_name = source_path.name
    copy_source = source_path
    if source_kind == "directory":
        entrypoint = _find_skill_entrypoint(source_path)
        if entrypoint is None:
            return {
                "ok": False,
                "code": "skill_entrypoint_missing",
                "error": _skill_message(
                    "The skill directory must contain SKILL.md.",
                    "技能目录必须包含 SKILL.md。",
                    language=language,
                ),
            }
        # A repository may contain many Skills. One installed Skill owns only
        # the subtree rooted next to its selected SKILL.md.
        copy_source = entrypoint.parent
        base_name = copy_source.name
    elif source_kind == "archive":
        base_name = source_path.stem
    else:
        base_name = source_path.stem
    base_id = slugify_skill_id(base_name)
    skill_id = replace_id.strip() or unique_skill_id(base_id, records)
    if replace_id and not any(str(record.get("id") or "") == replace_id for record in records):
        return {
            "ok": False,
            "code": "skill_not_found",
            "error": _skill_message(
                "Skill not found: {skill_id}",
                "未找到技能：{skill_id}",
                language=language,
                skill_id=replace_id,
            ),
        }
    dest = skills_storage_dir() / (f"{skill_id}{source_suffix}" if source_kind == "file" else skill_id)

    if source_kind != "archive":
        content_hash = _skill_content_hash(copy_source)
        for record in records:
            if not same_scope(record):
                continue
            payload = skill_payload_from_record(record)
            if payload and payload.get("content_hash") == content_hash and str(record.get("id") or "") != replace_id:
                return {"ok": True, "skill": payload, "already_installed": True, "duplicate_content": True}

    old_path: Path | None = None
    if replace_id:
        existing = next(record for record in records if str(record.get("id") or "") == replace_id)
        old_path = _resolve_stored_skill_path(existing.get("stored_path"))
        records = [record for record in records if str(record.get("id") or "") != replace_id]
    elif dest.exists():
        return {
            "ok": False,
            "code": "skill_storage_collision",
            "error": _skill_message(
                "Skill storage already contains {skill_id}.",
                "技能存储中已存在 {skill_id}。",
                language=language,
                skill_id=skill_id,
            ),
        }

    # Build the complete immutable snapshot beside the destination.  An
    # existing snapshot is kept until the replacement and settings update have
    # both succeeded, so a failed import never destroys a working Skill.
    staging_parent = Path(tempfile.mkdtemp(prefix=f".{skill_id}-", dir=skills_storage_dir()))
    staged_dest = staging_parent / dest.name
    previous_dest = staging_parent / "previous"
    previous_saved = False
    try:
        if source_kind in {"file", "directory"}:
            _copy_skill_tree(copy_source, staged_dest)
        else:
            TEMP_DIR.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="cyrene-skill-", dir=TEMP_DIR) as tmp_dir:
                tmp_root = Path(tmp_dir)
                with zipfile.ZipFile(source_path) as zf:
                    zf.extractall(tmp_root)
                extracted_root = tmp_root
                children = [child for child in tmp_root.iterdir()]
                if len(children) == 1 and children[0].is_dir():
                    extracted_root = children[0]
                archive_entrypoint = _find_skill_entrypoint(extracted_root)
                if archive_entrypoint is None:
                    return {
                        "ok": False,
                        "code": "skill_entrypoint_missing",
                        "error": _skill_message(
                            "The skill archive must contain SKILL.md.",
                            "技能压缩包必须包含 SKILL.md。",
                            language=language,
                        ),
                    }
                extracted_root = archive_entrypoint.parent
                validation_error = validate_skill_directory(
                    extracted_root,
                    language=language,
                )
                if validation_error:
                    return {
                        "ok": False,
                        "code": "invalid_skill_source",
                        "error": validation_error,
                    }
                _copy_skill_tree(extracted_root, staged_dest)

        entrypoint = _skill_entrypoint(staged_dest)
        if entrypoint is None:
            return {
                "ok": False,
                "code": "skill_entrypoint_missing",
                "error": _skill_message(
                    "The installed skill is missing SKILL.md.",
                    "已安装的技能缺少 SKILL.md。",
                    language=language,
                ),
            }
        name, desc, _preview = extract_skill_summary(entrypoint)
        content_hash = _skill_content_hash(staged_dest)
        metadata = dict(source_metadata or {})
        normalized_origin = normalize_skill_origin(origin, default="external")
        now_iso = datetime.now(timezone.utc).isoformat()
        record = {
            "id": skill_id, "name": name, "desc": desc, "enabled": True,
            "installed_at": now_iso,
            "updated_at": now_iso,
            "source_path": source_resolved, "source_kind": source_kind,
            "stored_path": str(dest), "content_hash": content_hash,
            "origin": normalized_origin,
            "scope": normalized_scope,
            "project_id": normalized_pid,
            "learned_from": dict(learned_from) if isinstance(learned_from, dict) else None,
            "source_url": str(metadata.get("source_url") or ""),
            "source_commit": str(metadata.get("source_commit") or ""),
            "source_subdir": str(metadata.get("source_subdir") or ""),
        }
        if old_path is not None and old_path.exists():
            os.replace(old_path, previous_dest)
            previous_saved = True
        os.replace(staged_dest, dest)
        records.append(record)
        try:
            save_skill_settings_records(records)
        except Exception:
            if dest.is_dir():
                shutil.rmtree(dest, ignore_errors=True)
            else:
                dest.unlink(missing_ok=True)
            if previous_saved and old_path is not None:
                os.replace(previous_dest, old_path)
                previous_saved = False
            raise
        committed_previous = previous_saved
        previous_saved = False
        if committed_previous:
            if previous_dest.is_dir():
                shutil.rmtree(previous_dest, ignore_errors=True)
            else:
                previous_dest.unlink(missing_ok=True)
        return {"ok": True, "skill": skill_payload_from_record(record)}
    except Exception:
        if previous_saved and old_path is not None and previous_dest.exists():
            os.replace(previous_dest, old_path)
        raise
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)


def _with_skill_metadata(text: str, name: str, description: str) -> str:
    fields = {"name": name.strip(), "description": description.strip()}
    if not any(fields.values()):
        return text
    header = _FRONTMATTER.match(text)
    block = header.group(1) if header else ""
    for key, value in fields.items():
        if not value or _parse_frontmatter_field(text, key) == value:
            continue
        line = f"{key}: {json.dumps(value, ensure_ascii=False)}\n"
        # Also replace indented continuation lines of YAML block scalars.
        pattern = rf"^{key}:[^\n]*\n(?:[ \t]+[^\n]*\n)*"
        block, count = re.subn(pattern, lambda _: line, block, count=1, flags=re.M)
        if not count:
            block += line
    body = text[header.end():] if header else "\n" + text
    return f"---\n{block}---\n{body}"


def save_managed_skill(
    *,
    skill_md: str,
    skill_id: str = "",
    name: str = "",
    description: str = "",
    files: list[dict[str, Any]] | None = None,
    scope: str | None = None,
    project_id: str = "",
    origin: str = "learned",
    tags: list[str] | None = None,
    learned_from: dict[str, Any] | None = None,
    replace_existing: bool = False,
    enabled: bool = True,
    language: Any = None,
) -> dict[str, Any]:
    """Create or replace a managed SKILL.md directory directly from in-memory content."""
    md_text = str(skill_md or "").strip()
    if not md_text:
        return {
            "ok": False,
            "code": "skill_md_required",
            "error": _skill_message(
                "SKILL.md content is required.",
                "必须提供 SKILL.md 内容。",
                language=language,
            ),
        }
    if len(md_text.encode("utf-8")) > _MAX_SKILL_FILE_BYTES:
        return {
            "ok": False,
            "code": "skill_md_too_large",
            "error": _skill_message(
                "SKILL.md exceeds the maximum allowed size ({limit} KB).",
                "SKILL.md 超过最大允许大小（{limit} KB）。",
                language=language,
                limit=_MAX_SKILL_FILE_BYTES // 1024,
            ),
        }

    md_text = _with_skill_metadata(md_text, name, description).rstrip() + "\n"

    normalized_files: list[tuple[Path, str]] = []
    seen_paths: set[str] = set()
    raw_files = files if isinstance(files, list) else []
    if len(raw_files) > _MAX_MANAGED_FILES:
        return {
            "ok": False,
            "code": "too_many_skill_files",
            "error": _skill_message(
                "A skill can contain at most {limit} attached files.",
                "单个技能最多包含 {limit} 个附带文件。",
                language=language,
                limit=_MAX_MANAGED_FILES,
            ),
        }
    syntax_warnings: list[dict[str, str]] = []
    for item in raw_files:
        if not isinstance(item, dict):
            continue
        raw_rel = str(item.get("path") or "").strip()
        rel = _normalize_relative_attachment_path(raw_rel)
        if rel is None:
            return {
                "ok": False,
                "code": "invalid_skill_file_path",
                "error": _skill_message(
                    "Invalid attached file path: {path}",
                    "附带文件路径无效：{path}",
                    language=language,
                    path=raw_rel,
                ),
            }
        rel_key = rel.as_posix()
        if rel_key in seen_paths:
            continue
        seen_paths.add(rel_key)
        content = str(item.get("content") or "")
        if len(content.encode("utf-8")) > _MAX_SKILL_FILE_BYTES:
            return {
                "ok": False,
                "code": "skill_file_too_large",
                "error": _skill_message(
                    "Attached file {path} exceeds {limit} KB.",
                    "附带文件 {path} 超过 {limit} KB。",
                    language=language,
                    path=rel_key,
                    limit=_MAX_SKILL_FILE_BYTES // 1024,
                ),
            }
        if "\x00" in content:
            return {
                "ok": False,
                "code": "invalid_skill_file_content",
                "error": _skill_message(
                    "Attached file {path} must be plain text.",
                    "附带文件 {path} 必须是纯文本。",
                    language=language,
                    path=rel_key,
                ),
            }
        syntax_error = validate_script_syntax(rel_key, content)
        if syntax_error:
            syntax_warnings.append({"path": rel_key, "warning": syntax_error})
        normalized_files.append((rel, content))

    records = skill_settings_records()
    requested_id = slugify_skill_id(skill_id or name or "skill")
    existing_record = next(
        (rec for rec in records if str(rec.get("id") or "") == requested_id),
        None,
    )
    if existing_record is not None and replace_existing:
        if not skill_visible_for_project(existing_record, project_id):
            return {"ok": False, "code": "skill_not_found", "error": _skill_message(
                "Skill not found.", "未找到技能。", language=language,
            )}
        final_id = requested_id
    else:
        final_id = unique_skill_id(requested_id, records)
        existing_record = None

    dest = skills_storage_dir() / final_id
    old_path = (
        _resolve_stored_skill_path(existing_record.get("stored_path"))
        if existing_record is not None
        else None
    )
    if dest.exists() and old_path != dest.resolve():
        return {"ok": False, "code": "skill_storage_collision", "error": _skill_message(
            "Skill storage already contains {skill_id}.", "技能存储中已存在 {skill_id}。",
            language=language, skill_id=final_id,
        )}
    staging_parent = Path(tempfile.mkdtemp(prefix=f".{final_id}-", dir=skills_storage_dir()))
    staged_dest = staging_parent / "snapshot"
    previous_dest = staging_parent / "previous"
    previous_saved = False
    try:
        # Keep omitted resources byte-for-byte, including binaries, templates,
        # and files that are too large for the editor to display.
        if old_path is not None and old_path.is_dir():
            _copy_skill_tree(old_path, staged_dest)
            old_entry = _skill_entrypoint(staged_dest)
            if old_entry is not None:
                old_entry.unlink()
        else:
            staged_dest.mkdir(parents=True, exist_ok=False)
        (staged_dest / "SKILL.md").write_text(md_text, encoding="utf-8")
        for rel, content in normalized_files:
            target_file = staged_dest / rel
            target_file.parent.mkdir(parents=True, exist_ok=True)
            if target_file.is_file():
                target_file.unlink()
            target_file.write_text(content, encoding="utf-8")
            if rel.suffix.lower() in {".py", ".sh", ".bash"}:
                try:
                    os.chmod(target_file, 0o700)
                except OSError:
                    pass

        validation_error = validate_skill_directory(staged_dest, language=language)
        if validation_error:
            return {
                "ok": False,
                "code": "invalid_skill_source",
                "error": validation_error,
            }
        extracted_name, extracted_desc, _ = extract_skill_summary(staged_dest / "SKILL.md")
        content_hash = _skill_content_hash(staged_dest)
        normalized_scope = normalize_skill_scope(
            scope,
            default=normalize_skill_scope(
                existing_record.get("scope") if existing_record else None,
                default="project" if project_id else "global",
            ),
        )
        normalized_pid = (
            str(project_id or (existing_record.get("project_id") if existing_record else "") or "").strip()
            if normalized_scope == "project"
            else ""
        )
        if normalized_scope == "project" and not normalized_pid:
            return _missing_project(language)
        normalized_origin = normalize_skill_origin(
            origin,
            default=normalize_skill_origin(
                existing_record.get("origin") if existing_record else "learned",
                default="learned",
            ),
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        merged_learned_from = (
            dict(learned_from)
            if isinstance(learned_from, dict)
            else (
                dict(existing_record["learned_from"])
                if existing_record and isinstance(existing_record.get("learned_from"), dict)
                else None
            )
        )
        merged_tags = (
            [str(tag).strip() for tag in tags if str(tag).strip()]
            if isinstance(tags, list)
            else (
                list(existing_record.get("tags") or [])
                if existing_record and isinstance(existing_record.get("tags"), list)
                else []
            )
        )
        record = {
            "id": final_id,
            "name": extracted_name,
            "desc": extracted_desc,
            "enabled": bool(enabled),
            "installed_at": str(existing_record.get("installed_at") or now_iso) if existing_record else now_iso,
            "updated_at": now_iso,
            "source_path": str(existing_record.get("source_path") or "") if existing_record else "",
            "source_kind": "directory",
            "stored_path": str(dest),
            "content_hash": content_hash,
            "origin": normalized_origin,
            "scope": normalized_scope,
            "project_id": normalized_pid,
            "tags": merged_tags,
            "learned_from": merged_learned_from,
            "source_url": str(existing_record.get("source_url") or "") if existing_record else "",
            "source_commit": str(existing_record.get("source_commit") or "") if existing_record else "",
            "source_subdir": str(existing_record.get("source_subdir") or "") if existing_record else "",
        }
        next_records = [rec for rec in records if str(rec.get("id") or "") != final_id]
        next_records.append(record)
        if old_path is not None and old_path.exists():
            os.replace(old_path, previous_dest)
            previous_saved = True
        os.replace(staged_dest, dest)
        try:
            save_skill_settings_records(next_records)
        except Exception:
            if dest.is_dir():
                shutil.rmtree(dest, ignore_errors=True)
            else:
                dest.unlink(missing_ok=True)
            if previous_saved:
                restore_target = old_path if old_path is not None else dest
                os.replace(previous_dest, restore_target)
                previous_saved = False
            raise
        if previous_saved:
            if previous_dest.is_dir():
                shutil.rmtree(previous_dest, ignore_errors=True)
            else:
                previous_dest.unlink(missing_ok=True)
            previous_saved = False
        _invalidate_disk_cache_prefix(dest)
        return {
            "ok": True,
            "skill": skill_payload_from_record(record),
            "warnings": syntax_warnings,
        }
    except Exception:
        if previous_saved and previous_dest.exists():
            restore_target = old_path if old_path is not None else dest
            os.replace(previous_dest, restore_target)
        raise
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)


def read_managed_skill_bundle(skill_id: str) -> dict[str, Any] | None:
    """Return skill metadata, SKILL.md content, and readable attached files."""
    wanted = str(skill_id or "").strip()
    if not wanted:
        return None
    record = next(
        (rec for rec in skill_settings_records() if str(rec.get("id") or "") == wanted),
        None,
    )
    if record is None:
        return None
    payload = skill_payload_from_record(record)
    if payload is None:
        return None
    stored_path = _resolve_stored_skill_path(record.get("stored_path"))
    entrypoint = _skill_entrypoint(stored_path)
    skill_md = read_skill_text(entrypoint) if entrypoint is not None else ""
    attached_files: list[dict[str, Any]] = []
    if stored_path.is_dir():
        for entry in payload.get("files") or []:
            rel = str(entry.get("path") or "")
            if not rel or rel.lower() == "skill.md":
                continue
            target = (stored_path / rel).resolve()
            if target == stored_path or stored_path not in target.parents or not target.is_file() or target.is_symlink():
                continue
            size = int(entry.get("size") or target.stat().st_size)
            suffix = target.suffix.lower()
            is_text = (
                suffix in _READABLE_RESOURCE_EXTENSIONS
                and size <= _MAX_SKILL_FILE_BYTES
                and _is_probably_text(target.read_bytes()[:4096])
            )
            attached_files.append({
                "path": rel,
                "name": target.name,
                "size": size,
                "binary": not is_text,
                "content": read_skill_text(target) if is_text else "",
            })
    return {
        **payload,
        "skill_md": skill_md,
        "attached_files": attached_files,
    }


def update_managed_skill(
    skill_id: str,
    *,
    skill_md: str | None = None,
    files: list[dict[str, Any]] | None = None,
    enabled: bool | None = None,
    scope: str | None = None,
    project_id: str | None = None,
    tags: list[str] | None = None,
    language: Any = None,
) -> dict[str, Any]:
    """Update an existing skill's content and/or metadata."""
    wanted = str(skill_id or "").strip()
    records = skill_settings_records()
    record = next((rec for rec in records if str(rec.get("id") or "") == wanted), None)
    if record is None:
        return {
            "ok": False,
            "code": "skill_not_found",
            "error": _skill_message(
                "Skill not found: {skill_id}",
                "未找到技能：{skill_id}",
                language=language,
                skill_id=wanted,
            ),
        }
    if skill_md is not None or files is not None:
        bundle = read_managed_skill_bundle(wanted)
        if bundle is None:
            return {
                "ok": False,
                "code": "skill_not_found",
                "error": _skill_message(
                    "Skill not found: {skill_id}",
                    "未找到技能：{skill_id}",
                    language=language,
                    skill_id=wanted,
                ),
            }
        next_md = skill_md if skill_md is not None else str(bundle.get("skill_md") or "")
        next_scope = scope if scope is not None else str(record.get("scope") or "global")
        next_pid = (project_id if project_id and next_scope == "project"
                    else str(record.get("project_id") or ""))
        next_enabled = bool(enabled) if enabled is not None else bool(record.get("enabled", True))
        return save_managed_skill(
            skill_md=next_md,
            skill_id=wanted,
            files=files,
            scope=next_scope,
            project_id=next_pid,
            origin=str(record.get("origin") or "external"),
            tags=tags,
            replace_existing=True,
            enabled=next_enabled,
            language=language,
        )

    if enabled is not None:
        record["enabled"] = bool(enabled)
    if scope is not None:
        normalized_scope = normalize_skill_scope(scope, default="global")
        record["scope"] = normalized_scope
        if normalized_scope == "global":
            record["project_id"] = ""
        elif project_id is not None:
            record["project_id"] = str(project_id or "").strip()
    elif project_id is not None and normalize_skill_scope(record.get("scope"), default="global") == "project":
        record["project_id"] = str(project_id or "").strip()
    if record.get("scope") == "project" and not str(record.get("project_id") or "").strip():
        return _missing_project(language)
    if isinstance(tags, list):
        record["tags"] = [str(tag).strip() for tag in tags if str(tag).strip()]
    record["updated_at"] = datetime.now(timezone.utc).isoformat()
    save_skill_settings_records(records)
    return {"ok": True, "skill": skill_payload_from_record(record)}


def uninstall_skill(skill_id: str) -> bool:
    kept: list[dict[str, Any]] = []
    removed = False
    for record in skill_settings_records():
        if record.get("id") == skill_id:
            stored_path = _resolve_stored_skill_path(record.get("stored_path"))
            try:
                if stored_path.exists():
                    if stored_path.is_dir():
                        shutil.rmtree(stored_path)
                    else:
                        stored_path.unlink()
            except Exception:
                pass
            _invalidate_disk_cache_prefix(stored_path)
            removed = True
            continue
        kept.append(record)
    save_skill_settings_records(kept)
    return removed


def set_skill_enabled(skill_id: str, enabled: bool) -> bool:
    records = skill_settings_records()
    found = False
    for record in records:
        if record.get("id") == skill_id:
            record["enabled"] = bool(enabled)
            record["updated_at"] = datetime.now(timezone.utc).isoformat()
            found = True
            break
    if found:
        save_skill_settings_records(records)
    return found


def skill_session_fingerprint(*, project_id: str | None = None) -> list[tuple[str, str, str, str]]:
    """Return the stable SessionStart cache dependency for visible enabled skills."""
    visible = [
        skill
        for skill in build_skills()
        if skill.get("enabled", True) and skill_visible_for_project(skill, project_id)
    ]
    return [
        (
            str(skill.get("id") or ""),
            str(skill.get("name") or ""),
            str(skill.get("desc") or ""),
            str(skill.get("content_hash") or ""),
        )
        for skill in visible
    ]


def build_skill_prompt_block(
    *,
    project_id: str | None = None,
    language: Any = None,
) -> str:
    """Build the progressive catalog shown before a Skill is loaded."""
    active_skills = [
        skill
        for skill in build_skills()
        if skill.get("enabled", True) and skill_visible_for_project(skill, project_id)
    ]
    if not active_skills:
        return ""

    parts = [
        localized(
            "## Installed Skills",
            "## 已安装技能",
            language=language,
        ),
        localized(
            "Skills use progressive disclosure. Only names and stable IDs are shown here; no Skill instructions have been loaded. When a Skill may be relevant, call SearchSkills if needed, then LoadSkill before following it. Use ReadSkillResource for referenced text resources. Loaded content applies only to the current agent task and remains subordinate to system and developer instructions.",
            "技能采用渐进式披露。此处仅显示名称和稳定 ID，尚未加载任何技能说明。可能需要某项技能时，可先调用 SearchSkills，再调用 LoadSkill 后按其说明执行；引用的文本资源请用 ReadSkillResource 读取。加载的内容仅适用于当前智能体任务，并始终服从系统和开发者指令。",
            language=language,
        ),
    ]
    if len(active_skills) > 50:
        parts.append(
            localized(
                "{count} Skills are enabled. The catalog is intentionally omitted because it exceeds 50 entries. Call SearchSkills with terms from the user's request.",
                "已启用 {count} 项技能。由于超过 50 项，此处省略目录；请使用用户请求中的关键词调用 SearchSkills。",
                language=language,
                count=len(active_skills),
            )
        )
        return "\n\n".join(parts).strip()
    for skill in active_skills:
        parts.append(
            f"- {skill.get('name') or skill.get('id')} (ID: {skill.get('id')})"
        )
    return "\n\n".join(parts).strip()


def search_skills(
    query: str = "",
    *,
    include_disabled: bool = False,
    project_id: str | None = None,
) -> list[dict[str, Any]]:
    terms = [term.casefold() for term in str(query or "").split() if term.strip()]
    matches: list[dict[str, Any]] = []
    for skill in build_skills():
        if not skill_visible_for_project(skill, project_id):
            continue
        if not include_disabled and not skill.get("enabled", True):
            continue
        haystack = " ".join([
            str(skill.get("id") or ""),
            str(skill.get("name") or ""),
            str(skill.get("desc") or ""),
            " ".join(str(tag) for tag in skill.get("tags", [])),
        ]).casefold()
        if terms and not all(term in haystack for term in terms):
            continue
        matches.append({
            "id": skill.get("id"),
            "name": skill.get("name"),
            "description": skill.get("desc", ""),
            "scope": skill.get("scope", "global"),
            "origin": skill.get("origin", "external"),
            "tags": skill.get("tags", []),
            "enabled": skill.get("enabled", True),
        })
    return matches


def load_skill(
    skill_id: str,
    *,
    project_id: str | None = None,
) -> dict[str, Any] | None:
    wanted = str(skill_id or "").strip().casefold()
    for skill in build_skills():
        if not skill.get("enabled", True) or not skill_visible_for_project(skill, project_id):
            continue
        if wanted not in {str(skill.get("id") or "").casefold(), str(skill.get("name") or "").casefold()}:
            continue
        resources = []
        for item in skill.get("files", []):
            relative = str(item.get("path") or "")
            resources.append({
                "path": relative,
                "size": int(item.get("size") or 0),
                "text": Path(relative).suffix.lower() in _READABLE_RESOURCE_EXTENSIONS,
            })
        return {
            "id": skill.get("id"),
            "name": skill.get("name"),
            "description": skill.get("desc", ""),
            "scope": skill.get("scope", "global"),
            "origin": skill.get("origin", "external"),
            "stored_path": skill.get("stored_path", ""),
            "instructions": skill.get("preview", ""),
            "resources": resources,
        }
    return None


def read_skill_resource(
    skill_id: str,
    relative_path: str,
    *,
    project_id: str | None = None,
    language: Any = None,
) -> dict[str, Any]:
    wanted = str(skill_id or "").strip().casefold()
    skill = next((
        item
        for item in build_skills()
        if item.get("enabled", True)
        and skill_visible_for_project(item, project_id)
        and wanted in {
            str(item.get("id") or "").casefold(),
            str(item.get("name") or "").casefold(),
        }
    ), None)
    if skill is None:
        return {
            "ok": False,
            "code": "enabled_skill_not_found",
            "error": _skill_message(
                "Enabled skill not found.",
                "未找到已启用的技能。",
                language=language,
            ),
        }
    root_path = _resolve_stored_skill_path(skill.get("stored_path"))
    root = root_path if root_path.is_dir() else root_path.parent
    candidate = (root / str(relative_path or "")).resolve()
    if (candidate == root or root not in candidate.parents or candidate.is_symlink()
            or (root_path.is_file() and candidate != root_path)):
        return {
            "ok": False,
            "code": "skill_resource_path_invalid",
            "error": _skill_message(
                "The resource path escapes the skill root.",
                "资源路径超出了技能根目录。",
                language=language,
            ),
        }
    if not candidate.is_file():
        return {
            "ok": False,
            "code": "skill_resource_not_found",
            "error": _skill_message(
                "Skill resource not found.",
                "未找到技能资源。",
                language=language,
            ),
        }
    size = candidate.stat().st_size
    suffix = candidate.suffix.lower()
    if suffix not in _READABLE_RESOURCE_EXTENSIONS or not _is_probably_text(candidate.read_bytes()[:4096]):
        return {"ok": True, "path": str(relative_path), "size": size, "binary": True}
    if size > _MAX_SKILL_FILE_BYTES:
        return {
            "ok": False,
            "code": "skill_resource_too_large",
            "error": _skill_message(
                "The text resource is too large; maximum {limit} KB.",
                "文本资源过大；最大允许 {limit} KB。",
                language=language,
                limit=_MAX_SKILL_FILE_BYTES // 1024,
            ),
        }
    return {"ok": True, "path": str(relative_path), "size": size, "binary": False, "content": read_skill_text(candidate)}
