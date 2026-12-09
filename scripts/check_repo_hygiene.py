#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Repository hygiene checks for source, metadata, and git refs."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

WORD_EDGE = r"(?<![A-Za-z0-9_])"
WORD_TAIL = r"(?![A-Za-z0-9_])"


def marker(*parts: str) -> str:
    return "".join(parts)


def word_marker(*parts: str) -> re.Pattern[str]:
    return re.compile(WORD_EDGE + re.escape(marker(*parts)) + WORD_TAIL, re.IGNORECASE)


def text_marker(*parts: str) -> re.Pattern[str]:
    return re.compile(re.escape(marker(*parts)), re.IGNORECASE)


FORBIDDEN_TEXT_PATTERNS = [
    word_marker("a", "i"),
    re.compile(WORD_EDGE + "a" + r"\." + "i" + r"\." + WORD_TAIL, re.IGNORECASE),
    re.compile(WORD_EDGE + "a" + r"[\s_-]*" + "i" + r"[\s_-]*assisted" + WORD_TAIL, re.IGNORECASE),
    word_marker("l", "l", "m"),
    word_marker("ag", "ent"),
    word_marker("ag", "ents"),
    word_marker("ag", "enti"),
    text_marker("cl", "aude"),
    re.compile(
        re.escape(marker("cl", "aude")) + r"[\s_-]+" + re.escape(marker("co", "de")),
        re.IGNORECASE,
    ),
    text_marker("co", "dex"),
    text_marker("anth", "ropic"),
    text_marker("open", "a", "i"),
    text_marker("chat", "g", "pt"),
    text_marker("co", "pilot"),
    text_marker("git", "lab"),
    text_marker("fp", "yga"),
    text_marker("home", ".", "arpa"),
    word_marker("c", "es"),
    re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9_.-]+", re.IGNORECASE),
    re.compile(r"/home/[A-Za-z0-9_.-]+", re.IGNORECASE),
]

FORBIDDEN_PATH_PARTS = {
    "." + "a" + "i",
    ".ag" + "ent",
    ".cl" + "aude",
    ".co" + "dex",
    ".ag" + "ents",
    marker("fp", "yga"),
}

SKIP_SUFFIXES = {
    ".cf",
    ".ghw",
    ".png",
    ".jpg",
    ".jpeg",
    ".pdf",
    ".qdb",
    ".qpg",
    ".qtl",
    ".vcd",
    ".wlf",
}

VHDL_SUFFIXES = {".vhd", ".vhdl"}
SCRIPT_SUFFIXES = {".py", ".do", ".yml", ".yaml"}
COPYRIGHT_PATTERN = re.compile(r"Copyright\s+20[0-9]{2}\s+LogiMentor")

# Deprecated public names. Every Markdown line, and every comment in src/, that
# names one must say on the same line that it is deprecated, so that no document
# presents a deprecated name as current. VHDL identifiers are case-insensitive,
# so the names are matched in any case, as whole identifiers. History is not
# checked: older revisions predate the deprecation.
DEPRECATED_NAMES = ("C_LM_ROUND_NEAREST", "C_LM_ROUND_INF")
DEPRECATED_NAME_PATTERN = re.compile(
    WORD_EDGE + "(" + "|".join(re.escape(name) for name in DEPRECATED_NAMES) + ")" + WORD_TAIL,
    re.IGNORECASE,
)
DEPRECATED_WORD_PATTERN = re.compile(WORD_EDGE + "deprecated" + WORD_TAIL, re.IGNORECASE)

OUTPUT_DIR_NAMES = {
    "__pycache__",
    ".xil",
    "incremental_db",
    "lm_math_fi_lib",
    "output_files",
    "work",
    "xsim.dir",
}

OUTPUT_FILE_NAMES = {
    "modelsim.ini",
    "transcript",
    "vivado.jou",
    "vivado.log",
    "vsim.wlf",
}

OUTPUT_SUFFIXES = {
    ".cf",
    ".dcp",
    ".dll",
    ".dylib",
    ".edf",
    ".edif",
    ".exe",
    ".ghw",
    ".jou",
    ".log",
    ".mrp",
    ".o",
    ".obj",
    ".pyc",
    ".pyo",
    ".qdb",
    ".qpf",
    ".qsf",
    ".rpt",
    ".so",
    ".srr",
    ".str",
    ".summary",
    ".twr",
    ".vcd",
    ".wlf",
}

SCAN_SKIP_DIRS = {
    ".git",
    ".venv",
    "build",
    "venv",
}


def run_git_ls_files() -> list[Path]:
    result = run_git(
        "ls-files",
        "--cached",
        "--others",
        "--exclude-standard",
        include_untracked=True,
    )
    return [ROOT / line.strip() for line in result.stdout.splitlines() if line.strip()]


def run_git(*args: str, include_untracked: bool = False) -> subprocess.CompletedProcess[str]:
    command = ["git"]
    if include_untracked:
        command.extend(["-c", "core.excludesFile="])
    command.extend(args)
    return subprocess.run(
        command,
        cwd=ROOT,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )


def run_git_bytes(*args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
    )


def rel(path: Path) -> str:
    return path.resolve().relative_to(ROOT).as_posix()


def display_path(path: Path) -> str:
    try:
        return rel(path)
    except ValueError:
        return str(path)


def walk_workspace_entries() -> list[Path]:
    entries: list[Path] = []
    stack = [ROOT]
    while stack:
        current = stack.pop()
        try:
            children = list(current.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_dir():
                if child.name in SCAN_SKIP_DIRS:
                    continue
                entries.append(child)
                stack.append(child)
            else:
                entries.append(child)
    return entries


def check_generated_outputs() -> list[str]:
    errors: list[str] = []
    for path in walk_workspace_entries():
        name = path.name.lower()
        if path.is_dir():
            if name in OUTPUT_DIR_NAMES:
                errors.append(f"{rel(path)}/: generated output directory outside build/")
            continue
        if name in OUTPUT_FILE_NAMES or path.suffix.lower() in OUTPUT_SUFFIXES:
            errors.append(f"{rel(path)}: generated output file outside build/")
    return errors


def should_skip(path: Path) -> bool:
    relative = path.resolve().relative_to(ROOT)
    if any(part in FORBIDDEN_PATH_PARTS for part in relative.parts):
        return False
    if path.suffix.lower() in SKIP_SUFFIXES:
        return True
    return False


def should_skip_history_path(path_text: str) -> bool:
    path = Path(path_text)
    if any(part in FORBIDDEN_PATH_PARTS for part in path.parts):
        return False
    return path.suffix.lower() in SKIP_SUFFIXES


def read_text(path: Path, *, skip_known_outputs: bool = True) -> str | None:
    if skip_known_outputs and should_skip(path):
        return None
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")


def check_forbidden_paths(paths: list[Path]) -> list[str]:
    errors: list[str] = []
    for path in paths:
        relative = rel(path)
        errors.extend(find_forbidden_text(f"path {relative}", relative))
        parts = path.resolve().relative_to(ROOT).parts
        for part in parts:
            if part.lower() in FORBIDDEN_PATH_PARTS:
                errors.append(f"{rel(path)}: forbidden local-tool path component '{part}'")
    return errors


def find_forbidden_text(label: str, text: str) -> list[str]:
    errors: list[str] = []
    for pattern in FORBIDDEN_TEXT_PATTERNS:
        for match in pattern.finditer(text):
            errors.append(f"{label}: forbidden repository marker '{match.group(0)}'")
    return errors


def check_forbidden_terms(paths: list[Path]) -> list[str]:
    errors: list[str] = []
    for path in paths:
        text = read_text(path)
        if text is None:
            continue
        errors.extend(find_forbidden_text(display_path(path), text))
    return errors


def check_message_files(paths: list[Path]) -> list[str]:
    errors: list[str] = []
    for path in paths:
        text = read_text(path, skip_known_outputs=False)
        if text is None:
            errors.append(f"{display_path(path)}: message file is not readable")
            continue
        errors.extend(find_forbidden_text(display_path(path), text))
    return errors


def check_current_branch_name() -> list[str]:
    try:
        result = run_git("branch", "--show-current")
    except subprocess.CalledProcessError:
        return []
    branch = result.stdout.strip()
    if not branch:
        return []
    return find_forbidden_text("current branch", branch)


def check_ref_names(all_refs: bool) -> list[str]:
    if not all_refs:
        return check_current_branch_name()
    try:
        result = run_git("for-each-ref", "--format=%(refname)")
    except subprocess.CalledProcessError:
        return []
    errors: list[str] = []
    for refname in result.stdout.splitlines():
        errors.extend(find_forbidden_text(f"git ref {refname}", refname))
    return errors


def check_git_history(all_refs: bool) -> list[str]:
    revisions = ["--all"] if all_refs else ["HEAD"]
    try:
        result = run_git("log", "--format=%H%x00%B%x00END%x00", *revisions)
    except subprocess.CalledProcessError as exc:
        return [f"git history: unable to inspect commit messages ({exc})"]

    errors: list[str] = []
    for record in result.stdout.split("\0END\0"):
        record = record.strip("\0\n")
        if not record:
            continue
        commit_hash, _, message = record.partition("\0")
        errors.extend(find_forbidden_text(f"commit {commit_hash[:12]}", message))
    return errors


def check_git_blob_history(all_refs: bool) -> list[str]:
    revisions = ["--all"] if all_refs else ["HEAD"]
    try:
        result = run_git("rev-list", "--objects", *revisions)
    except subprocess.CalledProcessError as exc:
        return [f"git history: unable to enumerate historical blobs ({exc})"]

    errors: list[str] = []
    scanned_blobs: set[str] = set()
    for line in result.stdout.splitlines():
        object_id, _, historical_path = line.partition(" ")
        historical_path = historical_path.strip()
        if not historical_path:
            continue

        errors.extend(find_forbidden_text(f"historical path {historical_path}", historical_path))
        if should_skip_history_path(historical_path) or object_id in scanned_blobs:
            continue

        try:
            object_type = run_git("cat-file", "-t", object_id).stdout.strip()
        except subprocess.CalledProcessError:
            continue
        if object_type != "blob":
            continue

        scanned_blobs.add(object_id)
        try:
            data = run_git_bytes("cat-file", "-p", object_id).stdout
        except subprocess.CalledProcessError:
            continue
        if b"\0" in data:
            continue

        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("utf-8", errors="replace")
        errors.extend(find_forbidden_text(f"historical blob {object_id[:12]}:{historical_path}", text))

    return errors


def check_spdx_headers(paths: list[Path]) -> list[str]:
    errors: list[str] = []
    for path in paths:
        suffix = path.suffix.lower()
        if suffix not in VHDL_SUFFIXES and suffix not in SCRIPT_SUFFIXES:
            continue
        text = read_text(path)
        if text is None:
            continue
        first_lines = "\n".join(text.splitlines()[:8])
        if "SPDX-License-Identifier: Apache-2.0" not in first_lines:
            errors.append(f"{rel(path)}: missing Apache-2.0 SPDX header")
        if COPYRIGHT_PATTERN.search(first_lines) is None:
            errors.append(f"{rel(path)}: missing LogiMentor copyright header")
    return errors


def vhdl_comment_lines(text: str) -> list[str]:
    """The comment text of each line of a VHDL file, in order: what follows a
    "--" and what lies inside a VHDL-2008 block comment, which may span lines.
    String and character literals are skipped, so that a "--" or "/*" inside
    one starts nothing."""
    comments: list[str] = []
    in_block = False
    for line in text.splitlines():
        parts: list[str] = []
        i = 0
        while i < len(line):
            if in_block:
                end = line.find("*/", i)
                if end < 0:
                    parts.append(line[i:])
                    break
                parts.append(line[i:end])
                in_block = False
                i = end + 2
            elif line.startswith("--", i):
                parts.append(line[i:])
                break
            elif line.startswith("/*", i):
                in_block = True
                i += 2
            elif line[i] == '"':
                # A string literal; "" inside it is an escaped quote.
                i += 1
                while i < len(line):
                    if line[i] == '"':
                        if line.startswith('""', i):
                            i += 2
                            continue
                        break
                    i += 1
                i += 1
            elif line[i] == "'" and i + 2 < len(line) and line[i + 2] == "'":
                i += 3  # a character literal such as '-' or '"'
            else:
                i += 1
        comments.append(" ".join(parts))
    return comments


def check_deprecated_names(paths: list[Path]) -> list[str]:
    errors: list[str] = []
    for path in paths:
        relative = display_path(path)
        suffix = path.suffix.lower()
        markdown = suffix == ".md"
        source = suffix in VHDL_SUFFIXES and relative.startswith("src/")
        if not (markdown or source):
            continue
        text = read_text(path)
        if text is None:
            continue
        # In VHDL only the comments: a declaration or a use of the name in code
        # is not a statement about it.
        lines = vhdl_comment_lines(text) if source else text.splitlines()
        for number, line in enumerate(lines, 1):
            names = sorted({name.upper() for name in DEPRECATED_NAME_PATTERN.findall(line)})
            if names and DEPRECATED_WORD_PATTERN.search(line) is None:
                errors.append(
                    f"{relative}:{number}: names {' and '.join(names)} but does not say "
                    + ("it is" if len(names) == 1 else "they are") + " deprecated"
                )
    return errors


def check_license_file() -> list[str]:
    license_file = ROOT / "LICENSE"
    if not license_file.exists():
        return ["LICENSE: missing Apache-2.0 license file"]
    text = license_file.read_text(encoding="utf-8", errors="replace")
    if "Apache License" not in text or "Version 2.0" not in text:
        return ["LICENSE: does not look like Apache-2.0"]
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths",
        nargs="*",
        help="Optional paths to check. Defaults to git-tracked files.",
    )
    parser.add_argument(
        "--all-refs",
        action="store_true",
        help="Inspect ref names, commit messages, and file blobs reachable from every local ref instead of only HEAD.",
    )
    parser.add_argument(
        "--no-history",
        action="store_true",
        help="Skip branch-name and commit-message checks.",
    )
    parser.add_argument(
        "--message-file",
        action="store_true",
        help="Treat positional paths as commit-message files and scan the repository too.",
    )
    args = parser.parse_args()

    message_files: list[Path] = []
    if args.message_file:
        message_files = [Path(p).resolve() for p in args.paths]
        paths = run_git_ls_files()
    elif args.paths:
        paths = [Path(p).resolve() for p in args.paths]
    else:
        paths = run_git_ls_files()

    paths = [path for path in paths if path.exists()]

    errors: list[str] = []
    errors.extend(check_license_file())
    errors.extend(check_generated_outputs())
    errors.extend(check_forbidden_paths(paths))
    errors.extend(check_forbidden_terms(paths))
    errors.extend(check_message_files(message_files))
    errors.extend(check_spdx_headers(paths))
    errors.extend(check_deprecated_names(paths))
    if not args.no_history:
        errors.extend(check_ref_names(args.all_refs))
        errors.extend(check_git_history(args.all_refs))
        errors.extend(check_git_blob_history(args.all_refs))

    if errors:
        print("Repository hygiene check failed:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1

    print(f"Repository hygiene check passed ({len(paths)} candidate files checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
