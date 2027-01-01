"""Validate trusted ESM slot entry points without evaluating plugin code."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

# The VM linker resolves named and star re-exports, even in cyclic graphs.
# Only linking is permitted: evaluating the module would run untrusted code.
_LINK_MODULE = r"""
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {fileURLToPath, pathToFileURL} = require("node:url");
const root = process.argv[1] + path.sep;
const modules = new Map();
function load(file) {
    const real = fs.realpathSync(file);
    if (!real.startsWith(root) || !/\.m?js$/i.test(real) || !fs.statSync(real).isFile())
        throw new Error("Invalid module path");
    if (modules.has(real)) return modules.get(real);
    const source = fs.readFileSync(real, "utf8");
    const mod = new vm.SourceTextModule(source, {identifier: pathToFileURL(real).href});
    modules.set(real, mod);
    return mod;
}
async function main() {
    const entry = load(process.argv[2]);
    await entry.link((specifier, parent) => {
        if (!/^\.{1,2}\//.test(specifier)) throw new Error("Non-local import");
        return load(fileURLToPath(new URL(specifier, parent.identifier)));
    });
    const names = Object.getOwnPropertyNames(entry.namespace);
    process.stdout.write(names.includes("register") ? "register" : names.includes("default") ? "default" : "missing");
}
main().catch(err => {
    process.stderr.write(String(err.message).slice(0, 400));
    process.exitCode = err instanceof SyntaxError ? 1 : err.code === "ENOENT" ? 3 : 2;
});
"""

_COMMENTS_AND_STRINGS = re.compile(
    r"""//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`"""
)


def _link_module(root: Path, path: Path) -> tuple[str, str]:
    node = shutil.which("node")
    if not node:
        return "unknown", "Node.js unavailable"
    try:
        result = subprocess.run(
            [node, "--no-warnings", "--experimental-vm-modules", "-e", _LINK_MODULE, str(root), str(path)],
            capture_output=True, encoding="utf-8", errors="replace", timeout=3, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return "unknown", str(exc)
    if result.returncode:
        kind = {1: "syntax", 3: "missing_import"}.get(result.returncode, "unknown")
        return kind, result.stderr.strip()[:400]
    return result.stdout, ""


def _missing_register(kind: str, text: str) -> bool:
    if kind in {"register", "missing"}:
        return kind == "missing"
    # Linking cannot reveal the value of a default binding. Reject clearly
    # invalid literals, leaving computed objects for the runtime SDK check.
    code = _COMMENTS_AND_STRINGS.sub(lambda match: " " * len(match[0]), text)
    if re.search(r"\bexport\s+default\s*\{\s*\}", code):
        return True
    if kind == "default":
        literal = re.search(r"\bexport\s+default\s*\{", code)
        return bool(literal and not re.search(r"\bregister\b|\.\.\.|\[|\\u", text[literal.end():]))
    # Without a linker, accept potential re-exports and dynamic defaults.
    return not re.search(r"\bexport\s*(?:\*|default\b|[^;]*?\bregister\b)", code)


def validate_slot_module(root: Path, entry: str, warnings: list[str]) -> str | None:
    try:
        path = (root / entry).resolve()
        if Path(entry).is_absolute() or ".." in Path(entry).parts or root not in path.parents or not path.is_file():
            return f"ui_slot entry does not exist inside the pack: {entry}"
        if path.suffix.lower() not in {".mjs", ".js"}:
            return f"ui_slot entry must be a .mjs or .js file: {entry}"
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError, RuntimeError) as exc:
        return f"ui_slot entry could not be read ({entry}): {exc}"
    kind, detail = _link_module(root, path)
    if kind == "syntax":
        return f"ui_slot syntax error in {entry}: {detail}"
    if kind == "missing_import":
        return f"ui_slot missing import in {entry}: {detail}"
    if kind == "unknown":
        warnings.append(f"Could not fully validate ui_slot module {entry}: {detail}")
    if _missing_register(kind, text):
        return f"ui_slot entry {entry} must export register(sdk)"
    return None
