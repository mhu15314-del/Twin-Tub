"""
Local Blackboard Runner v2.9 (scripts/runner.py)
Centralized zero-pollution execution engine for Web/Cloud LLMs.

New in v2.3:
- WorkspaceContext encapsulation (concurrency-safe for future multi-tab/Web UI, 100% backward-compatible globals)
- Line-anchored <<<BB_END>>> parser (prevents mid-line truncation when code mentions <<<BB_END>>>) + _board/ write block + overwrite & external-cwd risk reporting
- Multi-inspect accumulation in _board/context_dump.md + automatic stale dump cleanup on new runs (protects 32K contexts)
- Streaming read_files probe with binary sniff, per-line & total char caps (prevents OOM / context blowup)
- Unique per-video 2x2 contact sheet filenames + automatic preview pruning
- POSIX process-group kill (start_new_session + os.killpg) & background log FD cleanup

Core capabilities:
- Multi-stage orchestration (`stages`: serial between stages, serial/parallel + max_workers inside)
- Cross-folder execution (`cwd` absolute path + `watch_dirs` auto-Diff & media inspection)
- Cross-folder read-only Inspect Probe (`type: "inspect"`, actions: list_tree / read_files / media_probe -> _board/context_dump.md)
- Python environment substitution (`{python}` placeholder + per-task `python` override)
- Task flags: `confirm`, `background`, `continue_on_error`, `timeout_sec`
- Auto-folded Diff (>10 files/dir), folded tree.txt (depth<=3, >20 files), pure-Python image dims + ffprobe/ffmpeg 2x2 preview
- Auto-pruned logs (latest 30) & append-only history.jsonl
"""

from __future__ import annotations

import argparse
import concurrent.futures
import difflib
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
LOCAL_PREFS_PATH = Path.home() / ".local_blackboard.json"

MAX_LOGS = 30
MAX_PREVIEWS = 20
FOLD_DIFF_THRESHOLD = 10
FOLD_TREE_THRESHOLD = 20
TREE_MAX_DEPTH = 3
TAIL_LINES = 45
READ_FILE_MAX_LINE_CHARS = 2000
READ_FILE_MAX_TOTAL_CHARS = 24000
READ_FILE_MAX_COUNT_LINES = 50000
SUMMARY_BUDGET_CHARS_32K = 10000
DEBUG_PACK_BUDGET_CHARS = 12000
DEBUG_LOG_TAIL_LINES = 90
SIDEBRANCH_DIFF_BUDGET_CHARS = 3000

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".avi"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac"}
IGNORED_TOP_DIRS = {"_board", ".git", "__pycache__", ".venv", "venv", "node_modules"}


class WorkspaceContext:
    """Encapsulates all paths for a single workspace so multi-workspace / Web UI callers never race on globals."""

    def __init__(self, root: str | Path) -> None:
        self.root_dir: Path = Path(root).resolve()
        self.board_dir: Path = self.root_dir / "_board"
        self.inbox_path: Path = self.board_dir / "inbox.json"
        self.last_failed_inbox_path: Path = self.board_dir / "last_failed_inbox.json"
        self.latest_md_path: Path = self.board_dir / "latest.md"
        self.context_dump_path: Path = self.board_dir / "context_dump.md"
        self.sidebranch_diff_path: Path = self.board_dir / "sidebranch_diff.md"
        self.history_path: Path = self.board_dir / "history.jsonl"
        self.tree_path: Path = self.board_dir / "tree.txt"
        self.bg_pids_path: Path = self.board_dir / "background_pids.json"
        self.logs_dir: Path = self.board_dir / "logs"
        self.previews_dir: Path = self.board_dir / "previews"

    def is_external_path(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.root_dir)
            return False
        except ValueError:
            return True

    def resolve_task_cwd(self, task: dict[str, Any]) -> Path:
        cwd_raw = str(task.get("cwd") or ".").strip()
        p = Path(cwd_raw)
        return p.resolve() if p.is_absolute() else (self.root_dir / p).resolve()

    def ensure_board_dirs(self) -> None:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.previews_dir.mkdir(parents=True, exist_ok=True)

    def ensure_media_dirs(self) -> list[str]:
        created = []
        for name in ("assets", "work", "out"):
            p = self.root_dir / name
            if not p.exists():
                p.mkdir(parents=True, exist_ok=True)
                created.append(name)
        return created


# Active workspace context + backward-compatible module globals (updated via set_root_dir)
_DEFAULT_ROOT = SCRIPT_DIR.parent if SCRIPT_DIR.name == "_board" else Path.cwd()
_CTX: WorkspaceContext = WorkspaceContext(_DEFAULT_ROOT)

ROOT_DIR: Path = _CTX.root_dir
BOARD_DIR: Path = _CTX.board_dir
INBOX_PATH: Path = _CTX.inbox_path
LAST_FAILED_INBOX_PATH: Path = _CTX.last_failed_inbox_path
LATEST_MD_PATH: Path = _CTX.latest_md_path
CONTEXT_DUMP_PATH: Path = _CTX.context_dump_path
SIDEBRANCH_DIFF_PATH: Path = _CTX.sidebranch_diff_path
HISTORY_PATH: Path = _CTX.history_path
TREE_PATH: Path = _CTX.tree_path
BG_PIDS_PATH: Path = _CTX.bg_pids_path
LOGS_DIR: Path = _CTX.logs_dir
PREVIEWS_DIR: Path = _CTX.previews_dir


def get_context(ctx: Optional[WorkspaceContext] = None) -> WorkspaceContext:
    return ctx if ctx is not None else _CTX


def set_root_dir(root: str | Path) -> Path:
    global _CTX, ROOT_DIR, BOARD_DIR, INBOX_PATH, LAST_FAILED_INBOX_PATH, LATEST_MD_PATH, CONTEXT_DUMP_PATH, SIDEBRANCH_DIFF_PATH
    global HISTORY_PATH, TREE_PATH, BG_PIDS_PATH, LOGS_DIR, PREVIEWS_DIR
    _CTX = WorkspaceContext(root)
    ROOT_DIR = _CTX.root_dir
    BOARD_DIR = _CTX.board_dir
    INBOX_PATH = _CTX.inbox_path
    LAST_FAILED_INBOX_PATH = _CTX.last_failed_inbox_path
    LATEST_MD_PATH = _CTX.latest_md_path
    CONTEXT_DUMP_PATH = _CTX.context_dump_path
    SIDEBRANCH_DIFF_PATH = _CTX.sidebranch_diff_path
    HISTORY_PATH = _CTX.history_path
    TREE_PATH = _CTX.tree_path
    BG_PIDS_PATH = _CTX.bg_pids_path
    LOGS_DIR = _CTX.logs_dir
    PREVIEWS_DIR = _CTX.previews_dir
    return ROOT_DIR


def default_python_executable() -> str:
    """Returns a sensible default Python command for the current OS."""
    if os.name == "nt":
        return "python"
    return "python3" if shutil.which("python3") else "python"


def load_local_prefs() -> dict[str, Any]:
    default_py = default_python_executable()
    default: dict[str, Any] = {
        "last_root": "",
        "python_presets": [default_py],
        "selected_python": default_py,
        "silent_unpack": True,
        "always_on_top": False,
        "compact_summary_32k": True,
        "token_budget": 32000,
    }
    if not LOCAL_PREFS_PATH.exists():
        return default
    try:
        data = json.loads(LOCAL_PREFS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            default.update(data)
    except Exception:
        pass
    return default


def save_local_prefs(prefs: dict[str, Any]) -> None:
    try:
        LOCAL_PREFS_PATH.write_text(
            json.dumps(prefs, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except Exception:
        pass


def ensure_board_dirs(ctx: Optional[WorkspaceContext] = None) -> None:
    get_context(ctx).ensure_board_dirs()


def ensure_media_dirs(ctx: Optional[WorkspaceContext] = None) -> list[str]:
    return get_context(ctx).ensure_media_dirs()


def format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{num_bytes} B"


def is_external_path(path: Path, ctx: Optional[WorkspaceContext] = None) -> bool:
    return get_context(ctx).is_external_path(path)


def resolve_task_cwd(task: dict[str, Any], ctx: Optional[WorkspaceContext] = None) -> Path:
    return get_context(ctx).resolve_task_cwd(task)


# --- v2.3 Clipboard Bundle Unpacker & AI Starter Prompt ---

# <<<BB_END>>> must sit on its own line so code/docs mentioning <<<BB_END>>> inline never truncate blocks.
_FILE_BLOCK_RE = re.compile(
    r'^[ \t]*<<<BB_FILE\s+path=["\']([^"\']+)["\']\s*>>>[ \t]*\r?\n(.*?)^[ \t]*<<<BB_END>>>[ \t]*(?=\r?\n|$)',
    re.DOTALL | re.MULTILINE,
)
_PATCH_BLOCK_RE = re.compile(
    r'^[ \t]*<<<BB_PATCH\s+path=["\']([^"\']+)["\']\s*>>>[ \t]*\r?\n(.*?)^[ \t]*<<<BB_END>>>[ \t]*(?=\r?\n|$)',
    re.DOTALL | re.MULTILINE,
)
_HUNK_RE = re.compile(
    r"^[ \t]*<<<SEARCH>>>[ \t]*\r?\n(.*?)\r?\n^[ \t]*<<<REPLACE>>>[ \t]*\r?\n(.*?)(?=\r?\n^[ \t]*<<<SEARCH>>>[ \t]*(?:\r?\n|$)|\r?\n\Z|\Z)",
    re.DOTALL | re.MULTILINE,
)
_INBOX_BLOCK_RE = re.compile(
    r"^[ \t]*<<<BB_INBOX>>>[ \t]*\r?\n(.*?)^[ \t]*<<<BB_END>>>[ \t]*(?=\r?\n|$)",
    re.DOTALL | re.MULTILINE,
)


def estimate_tokens(text: str) -> int:
    """
    Conservative zero-dependency rough token estimator for mixed CJK + English/code text.
    CJK chars ~0.80 tokens/char, ASCII/code/other ~0.33 tokens/char.
    """
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f" or "\uff00" <= ch <= "\uffef")
    other = len(text) - cjk
    return max(1, int(round(cjk * 0.80 + other * 0.33)))


def _apply_patch_hunks(original: str, hunks: list[tuple[str, str]]) -> tuple[Optional[str], list[str], int, int, bool]:
    """
    Applies SEARCH/REPLACE hunks strictly (each SEARCH must match uniquely).
    Returns (patched_content_or_None, errors, added_lines, removed_lines, all_already_applied).
    """
    norm_orig = original.replace("\r\n", "\n")
    current = norm_orig
    errors: list[str] = []
    added = 0
    removed = 0
    already_applied_count = 0

    for idx, (search_raw, replace_raw) in enumerate(hunks, 1):
        search = search_raw.replace("\r\n", "\n")
        replace = replace_raw.replace("\r\n", "\n")
        if not search:
            errors.append(f"补丁块 #{idx}: <<<SEARCH>>> 为空")
            continue
        cnt = current.count(search)
        if cnt == 0:
            if replace and replace in current:
                already_applied_count += 1
                errors.append(f"补丁块 #{idx}: 未找到原文，但替换内容已存在（该补丁似乎已应用过）")
            else:
                errors.append(f"补丁块 #{idx}: 未在目标文件中找到匹配片段（请核对缩进与原文）")
            continue
        if cnt > 1:
            errors.append(f"补丁块 #{idx}: 匹配到 {cnt} 处相同片段（不唯一，请补充更多上下文行）")
            continue
        current = current.replace(search, replace, 1)
        removed += len(search.splitlines())
        added += len(replace.splitlines())

    if errors:
        all_already = bool(hunks) and already_applied_count == len(hunks)
        return None, errors, 0, 0, all_already
    return current, [], added, removed, False


def _extract_external_cwds(inbox_data: Optional[dict[str, Any]], ctx: WorkspaceContext) -> list[str]:
    """Returns human-readable warnings for tasks whose cwd resolves outside the workspace root."""
    if not isinstance(inbox_data, dict):
        return []
    tasks_to_check: list[dict[str, Any]] = []
    if isinstance(inbox_data.get("stages"), list):
        for st in inbox_data["stages"]:
            if isinstance(st, dict) and isinstance(st.get("tasks"), list):
                tasks_to_check.extend(t for t in st["tasks"] if isinstance(t, dict))
    elif isinstance(inbox_data.get("tasks"), list):
        tasks_to_check.extend(t for t in inbox_data["tasks"] if isinstance(t, dict))

    warnings: list[str] = []
    for t in tasks_to_check:
        if str(t.get("type", "cmd")).lower() == "inspect":
            continue
        cwd_path = ctx.resolve_task_cwd(t)
        if ctx.is_external_path(cwd_path):
            tid = str(t.get("id") or t.get("title") or "task")
            warnings.append(f"{tid} -> {cwd_path}")
    return warnings


def parse_bundle_text(raw_text: str, ctx: Optional[WorkspaceContext] = None) -> dict[str, Any]:
    """
    Parses a web-LLM reply containing <<<BB_FILE path="...">>>...<<<BB_END>>> and/or <<<BB_INBOX>>>...<<<BB_END>>>
    (or raw inbox JSON). Enforces strict workspace containment (blocks ../, absolute paths, and _board/ writes)
    and reports overwrite / external-cwd risks for human approval.
    """
    wctx = get_context(ctx)
    files: list[tuple[str, str]] = []
    patches: list[dict[str, Any]] = []
    patch_errors: list[str] = []
    already_applied_patches: list[str] = []
    rejected_paths: list[str] = []
    overwritten_files: list[str] = []
    non_work_overwrites: list[str] = []

    for m in _FILE_BLOCK_RE.finditer(raw_text):
        rel_str = m.group(1).strip().replace("\\", "/")
        content = m.group(2)
        p = Path(rel_str)
        norm_parts = [part for part in p.parts if part not in ("", ".")]
        if p.is_absolute() or ".." in p.parts or rel_str.startswith("/") or not norm_parts:
            rejected_paths.append(rel_str)
            continue
        if norm_parts[0] == "_board":
            rejected_paths.append(f"{rel_str} (禁止直接写入 _board/ 内部目录)")
            continue
        target = (wctx.root_dir / p).resolve()
        if wctx.is_external_path(target):
            rejected_paths.append(rel_str)
            continue
        if target.exists():
            overwritten_files.append(rel_str)
            if norm_parts[0] != "work":
                non_work_overwrites.append(rel_str)
        files.append((rel_str, content))

    # Parse <<<BB_PATCH path="...">>> (<<<SEARCH>>> / <<<REPLACE>>>)
    for m in _PATCH_BLOCK_RE.finditer(raw_text):
        rel_str = m.group(1).strip().replace("\\", "/")
        body = m.group(2)
        p = Path(rel_str)
        norm_parts = [part for part in p.parts if part not in ("", ".")]
        if p.is_absolute() or ".." in p.parts or rel_str.startswith("/") or not norm_parts:
            rejected_paths.append(rel_str)
            continue
        if norm_parts[0] == "_board":
            rejected_paths.append(f"{rel_str} (禁止直接修补 _board/ 内部目录)")
            continue
        target = (wctx.root_dir / p).resolve()
        if wctx.is_external_path(target):
            rejected_paths.append(rel_str)
            continue
        if not target.exists() or not target.is_file():
            patch_errors.append(f"{rel_str}: 目标文件不存在，无法打局部补丁")
            continue
        hunks = [(hm.group(1), hm.group(2)) for hm in _HUNK_RE.finditer(body)]
        if not hunks:
            patch_errors.append(f"{rel_str}: 未检测到合法的 <<<SEARCH>>> / <<<REPLACE>>> 区块")
            continue
        try:
            orig_text = target.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            patch_errors.append(f"{rel_str}: 读取原文件失败 ({exc})")
            continue
        patched_text, errs, added_ln, removed_ln, all_already = _apply_patch_hunks(orig_text, hunks)
        if all_already:
            already_applied_patches.append(rel_str)
            continue
        if errs or patched_text is None:
            for e in errs:
                patch_errors.append(f"{rel_str} -> {e}")
            continue
        patches.append(
            {
                "rel": rel_str,
                "content": patched_text,
                "hunks": len(hunks),
                "added": added_ln,
                "removed": removed_ln,
            }
        )
        overwritten_files.append(rel_str)
        if norm_parts[0] != "work":
            non_work_overwrites.append(rel_str)

    inbox_data: Optional[dict[str, Any]] = None
    inbox_error: Optional[str] = None
    m_inbox = _INBOX_BLOCK_RE.search(raw_text)
    if m_inbox:
        try:
            parsed = json.loads(m_inbox.group(1).strip())
            if isinstance(parsed, dict):
                inbox_data = parsed
            else:
                inbox_error = "<<<BB_INBOX>>> 内容必须是 JSON 对象"
        except Exception as exc:
            inbox_error = f"<<<BB_INBOX>>> JSON 解析失败: {exc}"
    elif not files and not patches:
        # Fallback: check if the user copied pure inbox JSON directly
        stripped = raw_text.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict) and ("stages" in parsed or "tasks" in parsed):
                    inbox_data = parsed
            except Exception:
                pass

    syntax_warnings: list[str] = []
    to_check: list[tuple[str, str]] = list(files) + [(pt["rel"], pt["content"]) for pt in patches]
    for rel_str, content in to_check:
        suffix = Path(rel_str).suffix.lower()
        if suffix == ".py":
            try:
                compile(content, rel_str, "exec")
            except SyntaxError as exc:
                lineno = exc.lineno if exc.lineno is not None else "?"
                syntax_warnings.append(f"{rel_str} (第 {lineno} 行): {exc.msg}")
        elif suffix == ".json":
            try:
                json.loads(content)
            except Exception as exc:
                syntax_warnings.append(f"{rel_str}: JSON 语法错误 ({exc})")

    external_cwds = _extract_external_cwds(inbox_data, wctx)

    return {
        "files": files,
        "patches": patches,
        "patch_errors": patch_errors,
        "already_applied_patches": already_applied_patches,
        "rejected_paths": rejected_paths,
        "syntax_warnings": syntax_warnings,
        "overwritten_files": overwritten_files,
        "non_work_overwrites": non_work_overwrites,
        "external_cwds": external_cwds,
        "inbox": inbox_data,
        "inbox_error": inbox_error,
    }


def apply_parsed_bundle(parsed: dict[str, Any], ctx: Optional[WorkspaceContext] = None) -> tuple[list[str], bool]:
    """Writes parsed files safely inside workspace root and updates _board/inbox.json if present."""
    wctx = get_context(ctx)
    wctx.ensure_board_dirs()
    written: list[str] = []
    write_items: list[tuple[str, str]] = list(parsed.get("files", []))
    for pt in parsed.get("patches", []):
        write_items.append((pt["rel"], pt["content"]))
    for rel_str, content in write_items:
        p = Path(rel_str)
        norm_parts = [part for part in p.parts if part not in ("", ".")]
        if not norm_parts or norm_parts[0] == "_board":
            continue
        target = (wctx.root_dir / rel_str).resolve()
        if wctx.is_external_path(target):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(rel_str)

    updated_inbox = False
    inbox = parsed.get("inbox")
    if isinstance(inbox, dict):
        # Normalize & save via pipeline saver
        wctx.inbox_path.write_text(
            json.dumps(inbox, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        pipe = load_inbox_pipeline(ctx=wctx)
        save_inbox_pipeline(pipe["stages"], fail_fast=pipe["fail_fast"], ctx=wctx)
        updated_inbox = True

    return written, updated_inbox


def collect_basic_env_lines(python_exe: str = "python") -> list[str]:
    """Fast, real-time 3-line summary of the user's current OS, selected Python, disk space, and key CLI tools."""
    sys_name = platform.system()
    sys_rel = platform.release()
    arch = platform.machine() or "unknown"
    shell_hint = "shell=cmd.exe, 命令参数请用双引号、避免 bash 语法" if os.name == "nt" else "shell=sh/bash"

    # Resolve selected python version accurately
    py_ver = platform.python_version()
    py_clean = (python_exe or "python").strip()
    if py_clean and py_clean not in ("python", "python3", sys.executable):
        try:
            res = subprocess.run([py_clean, "--version"], capture_output=True, text=True, timeout=2)
            ver_out = (res.stdout or res.stderr or "").strip()
            if ver_out.lower().startswith("python "):
                py_ver = ver_out.split(None, 1)[1].strip()
        except Exception:
            pass
    elif py_clean in ("python", "python3") and Path(sys.executable).stem.lower() != py_clean:
        try:
            res = subprocess.run([py_clean, "--version"], capture_output=True, text=True, timeout=2)
            ver_out = (res.stdout or res.stderr or "").strip()
            if ver_out.lower().startswith("python "):
                py_ver = ver_out.split(None, 1)[1].strip()
        except Exception:
            pass

    cpus = os.cpu_count() or 1
    try:
        free_gb = shutil.disk_usage(ROOT_DIR).free / (1024 ** 3)
        disk_str = f"{free_gb:.1f} GB"
    except Exception:
        disk_str = "unknown"

    tools_status = []
    for tool in ("ffmpeg", "git", "nvidia-smi"):
        mark = "✓" if shutil.which(tool) else "✗"
        tools_status.append(f"{tool}{mark}")

    ws_str = str(ROOT_DIR)
    path_notes = []
    if any(ord(c) > 127 for c in ws_str):
        path_notes.append("含中文路径")
    if " " in ws_str:
        path_notes.append("含空格")
    ws_note = f" ({'、'.join(path_notes)}，读写请用 UTF-8 / 路径加引号)" if path_notes else ""

    return [
        f"- **OS & Shell**: {sys_name} {sys_rel} ({arch}, {shell_hint})",
        f"- **Runtime**: Python {py_ver} (`{py_clean}`) | CPU: {cpus} cores | Disk Free: {disk_str} | Tools: {' '.join(tools_status)}",
        f"- **Workspace**: `{ws_str}`{ws_note}",
    ]


def build_ai_starter_prompt(python_exe: str = "python") -> str:
    """Builds a compact starter prompt for web LLMs + real-time 3-line env info + current workspace tree."""
    env_block = "\n".join(collect_basic_env_lines(python_exe=python_exe))
    tree_snapshot = build_tree_text(ROOT_DIR, max_depth=2).strip()
    return (
        "我们正在通过「Local Blackboard」本地控制台协作。你负责规划、编写脚本与编排多阶段流水线；"
        "我在本地一键解包、审批并执行，然后把极简摘要（_board/latest.md）贴回给你。\n\n"
        "### 1. 输出格式（支持一次打包多个脚本 + 流水线队列）\n"
        "需要写文件或下发任务时，请严格使用以下防撞车定界符，并**务必将整段内容放进单个四个反引号（````text ... ````）代码块中**"
        "（防止网页端 Markdown 渲染吞掉缩进、**、__ 或反斜杠，也方便一键复制）：\n\n"
        "````text\n"
        '<<<BB_FILE path="work/step1.py">>>\n'
        "# 新建文件用 BB_FILE（路径必须是当前工作区内的相对路径，禁止 ../ 或 _board/）\n"
        "<<<BB_END>>>\n\n"
        '<<<BB_PATCH path="work/step1.py">>>\n'
        "<<<SEARCH>>>\n"
        "# 修改已有文件优先用 BB_PATCH 局部替换，省 32K 上下文（SEARCH 须唯一匹配原文）\n"
        "<<<REPLACE>>>\n"
        "# 替换后的新代码\n"
        "<<<BB_END>>>\n\n"
        "<<<BB_INBOX>>>\n"
        '{\n  "fail_fast": true,\n  "stages": [\n'
        '    {"name": "阶段 1（串行）", "mode": "serial", "tasks": [\n'
        '      {"id": "s1", "title": "准备数据", "cwd": ".", "command": "{python} work/step1.py", "timeout_sec": 60}\n'
        "    ]},\n"
        '    {"name": "阶段 2（并行）", "mode": "parallel", "max_workers": 3, "tasks": [\n'
        '      {"id": "p1", "title": "分片 1", "cwd": ".", "command": "{python} work/worker.py --id 1"}\n'
        "    ]}\n"
        "  ]\n}\n"
        "<<<BB_END>>>\n"
        "````\n\n"
        "### 2. 内置零脚本只读探针（可直接写进 tasks）\n"
        '- 查目录树：{"id":"t1","type":"inspect","action":"list_tree","title":"扫目录","paths":["."],"max_depth":3}\n'
        '- 读文件：{"id":"t2","type":"inspect","action":"read_files","title":"读代码","paths":["a.py"],"start_line":1,"max_lines":200}\n'
        '- 媒体体检：{"id":"t3","type":"inspect","action":"media_probe","title":"查素材","paths":["assets"]}\n\n'
        "### 3. 编写铁律\n"
        "- 命令用 `{python}` 代替 python；严禁 `input()` 或 `plt.show()`；强制 UTF-8；出错抛非零退出码。\n"
        "- 耗时较长的脚本请定期 `print(..., flush=True)` 输出进度，避免界面看起来像卡住。\n"
        "- 临时文件写 `work/`，成品写 `out/`；高风险操作加 `\"confirm\": true`。\n\n"
        f"### 4. 当前本机基础环境（实时检测，若需检查特定第三方包请直接写 1 行 Python 探测）\n{env_block}\n\n"
        f"### 5. 当前工作区目录概览\n```text\n{tree_snapshot}\n```\n"
    )


def capture_sidebranch_baselines(
    parsed: dict[str, Any],
    baselines: dict[str, Optional[str]],
    ctx: Optional[WorkspaceContext] = None,
) -> None:
    """
    Records pre-debug file contents once per file before side-branch patches/writes are applied.
    Enables computing a clean net unified diff (original -> final) without messy intermediate attempts.
    """
    wctx = get_context(ctx)
    rel_paths: list[str] = [rel for rel, _ in parsed.get("files", [])] + [
        pt["rel"] for pt in parsed.get("patches", [])
    ]
    for rel_str in rel_paths:
        if rel_str in baselines:
            continue
        target = (wctx.root_dir / rel_str).resolve()
        if wctx.is_external_path(target):
            continue
        if target.exists() and target.is_file():
            try:
                baselines[rel_str] = target.read_text(encoding="utf-8", errors="replace")
            except Exception:
                baselines[rel_str] = ""
        else:
            baselines[rel_str] = None


def build_sidebranch_net_diff(
    baselines: dict[str, Optional[str]],
    max_chars: int = SIDEBRANCH_DIFF_BUDGET_CHARS,
    ctx: Optional[WorkspaceContext] = None,
) -> tuple[str, int]:
    """
    Computes the net unified diff between pre-debug baselines and current workspace files.
    Writes full diff to _board/sidebranch_diff.md and returns (compact_markdown_block, changed_file_count).
    """
    wctx = get_context(ctx)
    if not baselines:
        return "", 0

    full_sections: list[str] = []
    summary_rows: list[str] = []

    for rel_str in sorted(baselines.keys()):
        before = baselines[rel_str]
        target = (wctx.root_dir / rel_str).resolve()
        if wctx.is_external_path(target):
            continue
        after: Optional[str] = None
        if target.exists() and target.is_file():
            try:
                after = target.read_text(encoding="utf-8", errors="replace")
            except Exception:
                after = None

        b_norm = (before or "").replace("\r\n", "\n")
        a_norm = (after or "").replace("\r\n", "\n")
        if before is not None and after is not None and b_norm == a_norm:
            continue
        if before is None and after is None:
            continue

        b_lines = b_norm.splitlines(keepends=True) if before is not None else []
        a_lines = a_norm.splitlines(keepends=True) if after is not None else []
        diff_iter = list(
            difflib.unified_diff(
                b_lines,
                a_lines,
                fromfile=f"a/{rel_str}" if before is not None else "/dev/null",
                tofile=f"b/{rel_str}" if after is not None else "/dev/null",
                n=2,
            )
        )
        if not diff_iter:
            continue
        added = sum(1 for ln in diff_iter if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff_iter if ln.startswith("-") and not ln.startswith("---"))
        kind = "新建" if before is None else ("删除" if after is None else "修改")
        summary_rows.append(f"- `{rel_str}` ({kind}：+{added}/-{removed} 行)")
        full_sections.append("".join(diff_iter).rstrip())

    if not full_sections:
        return "", 0

    wctx.ensure_board_dirs()
    full_diff_text = "\n\n".join(full_sections)
    full_doc = (
        "# Side-Branch Net Diff (支线排障净改动)\n\n"
        + "\n".join(summary_rows)
        + "\n\n```diff\n"
        + full_diff_text
        + "\n```\n"
    )
    wctx.sidebranch_diff_path.write_text(full_doc, encoding="utf-8")

    header = "## Side-Branch Net Diff (支线排障净改动，已合并中间试错)\n" + "\n".join(summary_rows)
    candidate = f"{header}\n\n```diff\n{full_diff_text}\n```"
    if len(candidate) <= max_chars:
        return candidate, len(full_sections)

    avail = max(400, max_chars - len(header) - 140)
    clipped = full_diff_text[:avail].rstrip()
    compact = (
        f"{header}\n\n```diff\n{clipped}\n```\n"
        "> [净 Diff 已按 32K 预算截断，完整内容见 `_board/sidebranch_diff.md`]"
    )
    return compact, len(full_sections)


def build_full_summary_text(
    max_chars: Optional[int] = SUMMARY_BUDGET_CHARS_32K,
    sidebranch_diff_md: str = "",
    ctx: Optional[WorkspaceContext] = None,
) -> tuple[Optional[str], bool]:
    """
    Builds clipboard-ready summary (_board/latest.md + optional sidebranch net diff + optional context_dump + anchor).
    When max_chars is set, preserves latest.md and sidebranch_diff_md first, trimming context_dump.md cleanly.
    Returns (text_or_None, was_truncated).
    """
    wctx = get_context(ctx)
    if not wctx.latest_md_path.exists():
        return None, False

    latest_txt = wctx.latest_md_path.read_text(encoding="utf-8", errors="replace").strip()
    diff_txt = (sidebranch_diff_md or "").strip()
    dump_txt = ""
    if wctx.context_dump_path.exists():
        dump_txt = wctx.context_dump_path.read_text(encoding="utf-8", errors="replace").strip()

    anchor = (
        "> [格式提醒] 需写文件或下发任务时，请继续用单个四反引号（````text ... ````）"
        '包裹 <<<BB_FILE path="...">>>（新建）、<<<BB_PATCH path="...">>>（局部修改，内含 <<<SEARCH>>> / <<<REPLACE>>>）'
        "与 <<<BB_INBOX>>> ... <<<BB_END>>>。"
    )

    was_truncated = False
    if max_chars is not None and max_chars > 500:
        reserve = len(anchor) + 140
        budget = max(400, max_chars - reserve)
        core_len = len(latest_txt) + (len(diff_txt) + 10 if diff_txt else 0)
        if len(latest_txt) > budget:
            latest_txt = latest_txt[: budget - 80] + "\n```\n\n> [32K 省流截断] latest.md 超出预算，完整日志见 _board/logs/。"
            dump_txt = ""
            was_truncated = True
        elif core_len > budget and diff_txt:
            rem_diff = max(300, budget - len(latest_txt) - 20)
            diff_txt = diff_txt[:rem_diff].rstrip() + "\n```\n> [净 Diff 已截断，完整见 _board/sidebranch_diff.md]"
            dump_txt = ""
            was_truncated = True
        elif dump_txt:
            rem = budget - core_len - 20
            if rem <= 200:
                dump_txt = "> [32K 省流截断] context_dump.md 已省略以保护上下文预算，请用更小行范围分片读取。"
                was_truncated = True
            elif len(dump_txt) > rem:
                dump_txt = (
                    dump_txt[: rem - 90]
                    + "\n```\n\n> [32K 省流截断] context_dump.md 超出单次摘要预算已截断，请按行号分片 read_files。"
                )
                was_truncated = True

    parts = [latest_txt]
    if diff_txt:
        parts.append("\n---\n" + diff_txt)
    if dump_txt:
        parts.append("\n---\n" + dump_txt)
    parts.append(anchor)
    return "\n\n".join(parts) + "\n", was_truncated


def _extract_workspace_traceback_snippets(
    log_text: str,
    command: str,
    ctx: WorkspaceContext,
    max_files: int = 2,
    window: int = 40,
) -> list[str]:
    """
    Finds workspace-local source files mentioned in a Python traceback (or fallback command script),
    strictly ignoring stdlib / site-packages / external files.
    Includes full file if <= 150 lines, otherwise +/- `window` lines around the crashing line.
    """
    hits: list[tuple[Path, Optional[int]]] = []
    seen: set[Path] = set()

    for ln in log_text.splitlines():
        m = _TB_FILE_RE.match(ln)
        if not m:
            continue
        raw_p = Path(m.group(1))
        full = raw_p.resolve() if raw_p.is_absolute() else (ctx.root_dir / raw_p).resolve()
        if ctx.is_external_path(full) or not full.exists() or not full.is_file():
            continue
        if full not in seen:
            seen.add(full)
            hits.append((full, int(m.group(2))))
        else:
            # Update to the deepest (latest) frame line number for this file
            hits = [(p, int(m.group(2)) if p == full else lno) for p, lno in hits]

    # Fallback: check if command references a local .py file inside workspace
    if not hits and command:
        for tok in re.findall(r"""[^\s"']+\.py""", command):
            raw_p = Path(tok)
            full = raw_p.resolve() if raw_p.is_absolute() else (ctx.root_dir / raw_p).resolve()
            if not ctx.is_external_path(full) and full.exists() and full.is_file() and full not in seen:
                seen.add(full)
                hits.append((full, None))

    blocks: list[str] = []
    for full, err_lineno in hits[-max_files:]:
        rel = full.relative_to(ctx.root_dir).as_posix()
        try:
            with full.open("rb") as fb:
                if b"\x00" in fb.read(4096):
                    continue
            all_lines = full.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            continue

        total = len(all_lines)
        if total <= 150 or err_lineno is None:
            start_ln, end_ln = 1, min(total, 150)
            scope_note = f"全文，共 {total} 行" if total <= 150 else f"前 150 行，共 {total} 行"
        else:
            start_ln = max(1, err_lineno - window)
            end_ln = min(total, err_lineno + window)
            scope_note = f"报错第 {err_lineno} 行附近：{start_ln}~{end_ln} / 共 {total} 行"

        rendered: list[str] = []
        for i in range(start_ln, end_ln + 1):
            marker = ">>>" if (err_lineno is not None and i == err_lineno) else "   "
            ln_txt = all_lines[i - 1]
            if len(ln_txt) > 500:
                ln_txt = ln_txt[:500] + " ...[截断]"
            rendered.append(f"{marker} {i:4d}: {ln_txt}")

        blocks.append(f"### 出错源码: `{rel}` ({scope_note})\n```python\n" + "\n".join(rendered) + "\n```")
    return blocks


def build_debug_sidequest_pack(
    last_run_result: Optional[dict[str, Any]] = None,
    python_exe: str = "python",
    max_chars: int = DEBUG_PACK_BUDGET_CHARS,
    ctx: Optional[WorkspaceContext] = None,
) -> tuple[Optional[str], str]:
    """
    Builds a self-contained, 32K-safe 'Side-Branch Debug Pack' (支线排障包) for a fresh web LLM window.
    Includes minimal BB_PATCH protocol, anti-interface-drift rule, 3-line env, failed task context,
    Error Digest, last 90 log lines, and workspace-only traceback source snippets.
    Returns (pack_text_or_None, status_or_error_msg).
    """
    wctx = get_context(ctx)
    failed_items: list[dict[str, Any]] = []

    if last_run_result and isinstance(last_run_result.get("results"), list):
        failed_items = [r for r in last_run_result["results"] if r.get("exit_code", 0) != 0]

    # Fallback to latest failed record in history.jsonl (works even after restarting GUI)
    if not failed_items:
        for rec in load_history(limit=30):
            if rec.get("exit_code", 0) != 0:
                log_rel = str(rec.get("log") or "")
                log_txt = ""
                if log_rel:
                    lp = (wctx.root_dir / log_rel).resolve()
                    if lp.exists() and lp.is_file():
                        log_txt = lp.read_text(encoding="utf-8", errors="replace")
                failed_items = [
                    {
                        "id": rec.get("id", "task"),
                        "stage": rec.get("stage", ""),
                        "status": rec.get("status", f"ERR({rec.get('exit_code')})"),
                        "exit_code": rec.get("exit_code", -1),
                        "command": rec.get("command", ""),
                        "log": log_rel,
                        "output": log_txt,
                    }
                ]
                break

    if not failed_items:
        return None, "未检测到失败任务（最近一次运行已成功或尚无失败记录）。"

    primary = failed_items[0]
    raw_out = str(primary.get("output") or "")
    out_lines = raw_out.splitlines()
    tail_lines = out_lines[-DEBUG_LOG_TAIL_LINES:] if out_lines else ["（无标准输出）"]
    tail_block = "\n".join(tail_lines)

    env_block = "\n".join(collect_basic_env_lines(python_exe=python_exe))
    digest_lines = extract_error_digest(failed_items[:2])
    snippets = _extract_workspace_traceback_snippets(raw_out, str(primary.get("command") or ""), wctx)

    header = (
        "【支线排障模式】你是一个临时独立排障专员，只负责把下面这个本地报错修通，修完我会把干净结果带回主线窗口。\n\n"
        "### 1. 输出格式与防漂移铁律\n"
        "- 修改已有代码请用单个四反引号（````text ... ````）包裹 `<<<BB_PATCH path=\"...\">>>`，内含 `<<<SEARCH>>>` / `<<<REPLACE>>>` / `<<<BB_END>>>`（`SEARCH` 必须与下方源码原文完全一致且唯一匹配）。\n"
        "- 如需单步验证修复，可附带仅包含该验证任务的 `<<<BB_INBOX>>>`（不要重写整条主线流水线）。\n"
        "- **防接口漂移铁律**：只修实现 Bug，严禁改动输入/输出路径、CLI 参数和数据结构契约；若万不得已必须修改，请在回复末尾单列一行 `[接口变更] ...` 方便我同步给主线。\n\n"
        f"### 2. 本机实时环境\n{env_block}\n\n"
        "### 3. 失败任务现场\n"
        f"- **Task**: `{primary.get('id')}` (阶段: `{primary.get('stage')}`) -> `{primary.get('status')}`\n"
        f"- **Command**: `{primary.get('command')}`\n"
    )
    if digest_lines:
        header += "\n### 4. Error Digest\n" + "\n".join(digest_lines) + "\n"

    log_section = f"\n### 5. 完整报错日志（最后 {len(tail_lines)} 行）\n```text\n{tail_block}\n```\n"
    code_section = ("\n### 6. 相关源码片段（已自动过滤第三方库）\n" + "\n\n".join(snippets) + "\n") if snippets else ""

    full = header + log_section + code_section
    if len(full) > max_chars:
        # Preserve header + code_section first, trim log_section if needed
        keep_base = len(header) + len(code_section) + 120
        if keep_base < max_chars:
            avail_log = max(800, max_chars - keep_base)
            trimmed_log = tail_block[-avail_log:]
            log_section = f"\n### 5. 报错日志尾部（已按 32K 预算截取末尾）\n```text\n{trimmed_log}\n```\n"
            full = header + log_section + code_section
        else:
            full = full[: max_chars - 60] + "\n```\n\n> [已按 32K 排障预算截断]\n"

    return full, f"已生成支线排障包（{len(full)} 字符，含 {len(snippets)} 个源码片段）"


# --- Pipeline & History ---

def load_inbox_pipeline(ctx: Optional[WorkspaceContext] = None) -> dict[str, Any]:
    wctx = get_context(ctx)
    default = {"fail_fast": True, "stages": [], "status_note": ""}
    if not wctx.inbox_path.exists():
        return default
    try:
        data = json.loads(wctx.inbox_path.read_text(encoding="utf-8"))
    except Exception:
        return default

    if isinstance(data, list):
        return (
            {"fail_fast": True, "stages": [{"name": "默认阶段", "mode": "serial", "max_workers": 1, "tasks": data}]}
            if data
            else default
        )
    if not isinstance(data, dict):
        return default

    fail_fast = bool(data.get("fail_fast", True))
    if isinstance(data.get("stages"), list):
        stages: list[dict[str, Any]] = []
        for idx, st in enumerate(data["stages"], 1):
            if not isinstance(st, dict):
                continue
            tasks = st.get("tasks", [])
            if not isinstance(tasks, list) or not tasks:
                continue
            mode = str(st.get("mode", "serial")).lower()
            if mode not in ("serial", "parallel"):
                mode = "serial"
            max_workers = max(1, int(st.get("max_workers", 3 if mode == "parallel" else 1)))
            stages.append(
                {
                    "name": str(st.get("name") or f"阶段 {idx}"),
                    "mode": mode,
                    "max_workers": max_workers,
                    "tasks": tasks,
                }
            )
        return {"fail_fast": fail_fast, "stages": stages, "status_note": str(data.get("status_note") or "")}

    tasks = data.get("tasks", [])
    if isinstance(tasks, list) and tasks:
        return {
            "fail_fast": fail_fast,
            "stages": [{"name": "默认阶段", "mode": "serial", "max_workers": 1, "tasks": tasks}],
        }
    return default


def save_inbox_pipeline(
    stages: list[dict[str, Any]],
    fail_fast: bool = True,
    status_note: str = "",
    ctx: Optional[WorkspaceContext] = None,
) -> None:
    wctx = get_context(ctx)
    wctx.ensure_board_dirs()
    clean_stages = [s for s in stages if s.get("tasks")]
    payload: dict[str, Any] = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "fail_fast": fail_fast,
        "stages": clean_stages,
    }
    if clean_stages and status_note:
        payload["status_note"] = status_note
    wctx.inbox_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def save_last_failed_pipeline(stages: list[dict[str, Any]], fail_fast: bool = True, status_note: str = "") -> None:
    ensure_board_dirs()
    clean_stages = [s for s in stages if s.get("tasks")]
    if not clean_stages:
        return
    payload: dict[str, Any] = {
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "fail_fast": fail_fast,
        "status_note": status_note,
        "stages": clean_stages,
    }
    LAST_FAILED_INBOX_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def has_last_failed_pipeline() -> bool:
    if not LAST_FAILED_INBOX_PATH.exists():
        return False
    try:
        data = json.loads(LAST_FAILED_INBOX_PATH.read_text(encoding="utf-8"))
        return isinstance(data, dict) and bool(data.get("stages"))
    except Exception:
        return False


def restore_last_failed_pipeline() -> int:
    """Restores _board/last_failed_inbox.json back into _board/inbox.json. Returns stage count."""
    if not LAST_FAILED_INBOX_PATH.exists():
        return 0
    try:
        data = json.loads(LAST_FAILED_INBOX_PATH.read_text(encoding="utf-8"))
    except Exception:
        return 0
    stages = data.get("stages") if isinstance(data, dict) else None
    if not isinstance(stages, list) or not stages:
        return 0
    fail_fast = bool(data.get("fail_fast", True))
    note = str(data.get("status_note") or "已恢复上次失败队列，修复脚本后可直接重跑")
    save_inbox_pipeline(stages, fail_fast=fail_fast, status_note=note)
    return len(stages)


def clear_last_failed_pipeline(ctx: Optional[WorkspaceContext] = None) -> None:
    """Clears stale _board/last_failed_inbox.json after a clean full SUCCESS run."""
    wctx = get_context(ctx)
    try:
        if wctx.last_failed_inbox_path.exists():
            wctx.last_failed_inbox_path.unlink()
    except Exception:
        pass


def cleanup_added_files(rel_paths: list[str]) -> tuple[int, list[str]]:
    """Safely removes newly added files strictly inside work/ or out/ under ROOT_DIR."""
    deleted = 0
    errors: list[str] = []
    allowed_roots = {(ROOT_DIR / "work").resolve(), (ROOT_DIR / "out").resolve()}
    for rel in rel_paths:
        p = (ROOT_DIR / rel).resolve()
        in_allowed = any(ar == p or ar in p.parents for ar in allowed_roots)
        if not in_allowed or not p.exists() or not p.is_file():
            continue
        try:
            p.unlink()
            deleted += 1
        except Exception as exc:
            errors.append(f"{rel}: {exc}")
    return deleted, errors


_TB_FILE_RE = re.compile(r'^\s*File "([^"]+)", line (\d+)(?:, in (.+))?$')
_EXC_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Warning|Exit))(?::\s*(.*))?$")
_MISSING_MOD_RE = re.compile(r"""No module named ['"]([^'"]+)['"]""")


def extract_error_digest(failed_results: list[dict[str, Any]]) -> list[str]:
    """Extracts a compact 3-5 line diagnostic summary for failed tasks."""
    if not failed_results:
        return []
    lines: list[str] = []
    for r in failed_results[:3]:
        out = str(r.get("output") or "")
        out_lines = [ln.rstrip() for ln in out.splitlines() if ln.strip()]
        exc_type = ""
        exc_msg = ""
        last_frame = ""
        missing_mod = ""

        for ln in out_lines:
            m_tb = _TB_FILE_RE.match(ln)
            if m_tb:
                fpath, lineno, func = m_tb.group(1), m_tb.group(2), m_tb.group(3) or ""
                last_frame = f"{fpath}:{lineno}" + (f" ({func})" if func else "")
            m_mod = _MISSING_MOD_RE.search(ln)
            if m_mod:
                missing_mod = m_mod.group(1)

        for ln in reversed(out_lines):
            m_ex = _EXC_LINE_RE.match(ln.strip())
            if m_ex:
                exc_type = m_ex.group(1)
                exc_msg = (m_ex.group(2) or "").strip()
                break

        head = f"- **Task `{r['id']}`** (`{r['stage']}`) -> `{r['status']}`"
        if exc_type:
            detail = f"`{exc_type}`" + (f": {exc_msg[:180]}" if exc_msg else "")
            head += f" | {detail}"
        elif out_lines:
            head += f" | `{out_lines[-1][:180]}`"
        lines.append(head)
        if last_frame:
            lines.append(f"  - **Location**: `{last_frame}`")
        if missing_mod:
            lines.append(f"  - **Missing Dependency**: 未检测到 Python 模块 `{missing_mod}`（请检查所选 Python 环境或先安装依赖）")
    return lines


def load_history(limit: int = 80) -> list[dict[str, Any]]:
    if not HISTORY_PATH.exists():
        return []
    lines = HISTORY_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    items: list[dict[str, Any]] = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except Exception:
            continue
    return list(reversed(items))


def record_background_pid(entry: dict[str, Any]) -> None:
    items: list[dict[str, Any]] = []
    if BG_PIDS_PATH.exists():
        try:
            raw = json.loads(BG_PIDS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                items = raw
        except Exception:
            items = []
    items.append(entry)
    BG_PIDS_PATH.write_text(
        json.dumps(items[-30:], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def snapshot_dir(base_dir: Path, label_prefix: str = "") -> dict[str, tuple[int, float, Path]]:
    snap: dict[str, tuple[int, float, Path]] = {}
    if not base_dir.exists():
        return snap
    is_root = base_dir.resolve() == ROOT_DIR.resolve()
    for dirpath, dirnames, filenames in os.walk(base_dir):
        rel_dir = Path(dirpath).relative_to(base_dir)
        parts = rel_dir.parts
        if is_root and not parts:
            dirnames[:] = [d for d in dirnames if d not in IGNORED_TOP_DIRS]
        else:
            dirnames[:] = [d for d in dirnames if d not in {"__pycache__", ".git", "_board"}]

        for fname in filenames:
            if is_root and not parts and fname == "board_gui.bat":
                continue
            full = Path(dirpath) / fname
            try:
                st = full.stat()
                rel = full.relative_to(base_dir).as_posix()
                key = f"{label_prefix}{rel}" if label_prefix else rel
                snap[key] = (st.st_size, st.st_mtime, full)
            except OSError:
                continue
    return snap


def snapshot_multi(extra_dirs: list[Path]) -> dict[str, tuple[int, float, Path]]:
    merged = snapshot_dir(ROOT_DIR, label_prefix="")
    seen = {ROOT_DIR.resolve()}
    for d in extra_dirs:
        rd = d.resolve()
        if rd in seen or not rd.exists() or not rd.is_dir():
            continue
        seen.add(rd)
        prefix = f"[{rd.as_posix()}]/"
        merged.update(snapshot_dir(rd, label_prefix=prefix))
    return merged


def get_image_dimensions(path: Path) -> Optional[tuple[int, int]]:
    try:
        with path.open("rb") as f:
            head = f.read(32)
            if len(head) >= 24 and head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                w, h = struct.unpack(">II", head[16:24])
                return w, h
            if len(head) >= 10 and head[:6] in (b"GIF87a", b"GIF89a"):
                w, h = struct.unpack("<HH", head[6:10])
                return w, h
            if len(head) >= 26 and head[:2] == b"BM":
                w, h = struct.unpack("<ii", head[18:26])
                return abs(w), abs(h)
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    marker_start = f.read(1)
                    if not marker_start:
                        break
                    while marker_start == b"\xff":
                        marker = f.read(1)
                        if not marker or marker != b"\xff":
                            break
                    else:
                        continue
                    if not marker:
                        break
                    m = marker[0]
                    if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        f.read(3)
                        h, w = struct.unpack(">HH", f.read(4))
                        return w, h
                    elif m in (0xD8, 0xD9, 0x01) or (0xD0 <= m <= 0xD7):
                        continue
                    else:
                        seg_len_bytes = f.read(2)
                        if len(seg_len_bytes) < 2:
                            break
                        seg_len = struct.unpack(">H", seg_len_bytes)[0]
                        f.seek(seg_len - 2, os.SEEK_CUR)
    except Exception:
        pass
    try:
        from PIL import Image  # type: ignore

        with Image.open(path) as img:
            return img.size
    except Exception:
        return None


def inspect_media_file(full: Path, display_key: str) -> tuple[str, Optional[str]]:
    ext = full.suffix.lower()
    if ext in IMAGE_EXTS:
        dims = get_image_dimensions(full)
        preview_rel: Optional[str] = display_key
        if is_external_path(full):
            dest = PREVIEWS_DIR / f"ext_{full.name}"
            try:
                shutil.copy2(full, dest)
                preview_rel = dest.relative_to(ROOT_DIR).as_posix()
            except Exception:
                preview_rel = None
        return (f"{dims[0]}x{dims[1]}" if dims else "image"), preview_rel

    if ext in VIDEO_EXTS or ext in AUDIO_EXTS:
        ffprobe = shutil.which("ffprobe")
        meta_parts: list[str] = []
        duration_sec: Optional[float] = None
        if ffprobe:
            try:
                res = subprocess.run(
                    [
                        ffprobe,
                        "-v",
                        "quiet",
                        "-print_format",
                        "json",
                        "-show_format",
                        "-show_streams",
                        str(full),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if res.returncode == 0:
                    info = json.loads(res.stdout)
                    fmt = info.get("format", {})
                    if fmt.get("duration"):
                        duration_sec = float(fmt["duration"])
                        mins, secs = divmod(int(round(duration_sec)), 60)
                        meta_parts.append(f"{mins:02d}:{secs:02d}")
                    for s in info.get("streams", []):
                        if s.get("codec_type") == "video":
                            w, h = s.get("width"), s.get("height")
                            if w and h:
                                meta_parts.append(f"{w}x{h}")
                            fps_raw = s.get("r_frame_rate", "")
                            if "/" in fps_raw:
                                num, den = fps_raw.split("/", 1)
                                if float(den) > 0:
                                    meta_parts.append(f"{float(num) / float(den):.1f}fps")
                            break
                    for s in info.get("streams", []):
                        if s.get("codec_type") == "audio":
                            meta_parts.append(f"audio:{s.get('codec_name', 'ok')}")
                            break
            except Exception:
                pass

        preview_rel = None
        if ext in VIDEO_EXTS and shutil.which("ffmpeg"):
            safe_stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in full.stem)[:32] or "video"
            short_hash = hashlib.md5(str(full).encode("utf-8", errors="ignore")).hexdigest()[:6]
            preview_path = PREVIEWS_DIR / f"contact_{safe_stem}_{short_hash}.jpg"
            try:
                fps_filter = "fps=1/5"
                if duration_sec and duration_sec > 0.5:
                    step = max(duration_sec / 4.5, 0.25)
                    fps_filter = f"fps=1/{step:.3f}"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-i",
                        str(full),
                        "-vf",
                        f"{fps_filter},scale=480:-1,tile=2x2",
                        "-frames:v",
                        "1",
                        "-q:v",
                        "5",
                        str(preview_path),
                    ],
                    capture_output=True,
                    timeout=20,
                )
                if preview_path.exists() and preview_path.stat().st_size > 0:
                    preview_rel = preview_path.relative_to(ROOT_DIR).as_posix()
            except Exception:
                pass

        return (" | ".join(meta_parts) if meta_parts else ext.lstrip(".")), preview_rel

    return "", None


def compute_diff(
    before: dict[str, tuple[int, float, Path]], after: dict[str, tuple[int, float, Path]]
) -> tuple[list[str], list[str]]:
    added = sorted(k for k in after if k not in before)
    deleted = sorted(k for k in before if k not in after)
    modified = sorted(
        k
        for k in after
        if k in before and (after[k][0] != before[k][0] or abs(after[k][1] - before[k][1]) > 0.01)
    )

    lines: list[str] = []
    previews: list[str] = []

    def format_group(symbol: str, items: list[str], source_snap: dict[str, tuple[int, float, Path]]) -> None:
        by_dir: dict[str, list[str]] = {}
        for key in items:
            parent = key.rsplit("/", 1)[0] if "/" in key else "."
            by_dir.setdefault(parent, []).append(key)

        for parent, files in sorted(by_dir.items()):
            if len(files) > FOLD_DIFF_THRESHOLD:
                total_sz = sum(source_snap[f][0] for f in files)
                exts = sorted({Path(f).suffix.lower() or "(no ext)" for f in files})
                ext_str = ", ".join(exts[:3])
                dir_label = "./" if parent == "." else f"{parent}/"
                lines.append(
                    f"- `{symbol}` `{dir_label}` ({symbol}{len(files)} 个文件 [{ext_str}]，共 {format_size(total_sz)}，已折叠)"
                )
            else:
                for key in files:
                    sz_bytes, _, full_path = source_snap[key]
                    sz = format_size(sz_bytes)
                    extra = ""
                    if symbol in ("+", "~"):
                        meta, prev = inspect_media_file(full_path, key)
                        if meta:
                            extra = f" | {meta}"
                        if prev and prev not in previews:
                            previews.append(prev)
                    lines.append(f"- `{symbol}` `{key}` ({sz}{extra})")

    format_group("+", added, after)
    format_group("~", modified, after)
    format_group("-", deleted, before)

    if not lines:
        lines.append("- （无文件新增、修改或删除）")

    return lines, previews


def build_tree_text(target_dir: Path, max_depth: int = TREE_MAX_DEPTH) -> str:
    if not target_dir.exists():
        return f"[路径不存在] {target_dir}\n"
    out: list[str] = [f"{target_dir}/"]
    is_root = target_dir.resolve() == ROOT_DIR.resolve()

    def walk(current: Path, prefix: str, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = sorted(current.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return

        dirs = [
            e
            for e in entries
            if e.is_dir()
            and not (is_root and depth == 1 and e.name in IGNORED_TOP_DIRS)
            and e.name not in {"__pycache__", ".git"}
        ]
        files = [e for e in entries if e.is_file()]

        if len(files) > FOLD_TREE_THRESHOLD:
            total_sz = sum(f.stat().st_size for f in files if f.exists())
            items_to_show: list[tuple[str, Optional[Path]]] = [(f"{d.name}/", d) for d in dirs]
            items_to_show.append((f"... ({len(files)} 个文件，共 {format_size(total_sz)}，已折叠)", None))
        else:
            items_to_show = [(f"{d.name}/", d) for d in dirs] + [
                (f"{f.name} ({format_size(f.stat().st_size)})", None) for f in files
            ]

        for idx, (label, subdir) in enumerate(items_to_show):
            is_last = idx == len(items_to_show) - 1
            connector = "└── " if is_last else "├── "
            out.append(f"{prefix}{connector}{label}")
            if subdir is not None:
                ext_prefix = "    " if is_last else "│   "
                if depth == max_depth:
                    try:
                        cnt = sum(1 for _ in subdir.iterdir())
                        if cnt > 0:
                            out.append(f"{prefix}{ext_prefix}└── ... ({cnt} 项)")
                    except OSError:
                        pass
                else:
                    walk(subdir, prefix + ext_prefix, depth + 1)

    walk(target_dir, "", 1)
    return "\n".join(out) + "\n"


def generate_compact_tree() -> str:
    text = build_tree_text(ROOT_DIR, max_depth=TREE_MAX_DEPTH)
    TREE_PATH.write_text(text, encoding="utf-8")
    return text


def prune_old_logs(ctx: Optional[WorkspaceContext] = None) -> None:
    wctx = get_context(ctx)
    logs = sorted(wctx.logs_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in logs[MAX_LOGS:]:
        try:
            old.unlink()
        except OSError:
            pass


def prune_old_previews(ctx: Optional[WorkspaceContext] = None) -> None:
    wctx = get_context(ctx)
    if not wctx.previews_dir.exists():
        return
    imgs = sorted(
        (p for p in wctx.previews_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in imgs[MAX_PREVIEWS:]:
        try:
            old.unlink()
        except OSError:
            pass


def _read_file_streaming(full: Path, start_line: int, max_lines: int) -> tuple[bool, str, str]:
    """
    Streams a text file without loading the entire file into RAM.
    Returns (is_binary, body_text, meta_note).
    """
    file_size = full.stat().st_size
    with full.open("rb") as fb:
        head = fb.read(4096)
    if b"\x00" in head:
        return True, "", f"二进制文件（{format_size(file_size)}），已自动跳过。"

    end_target = start_line + max_lines - 1
    collected: list[str] = []
    total_chars = 0
    char_capped = False
    line_idx = 0
    counted_eof = True

    with full.open("r", encoding="utf-8", errors="replace") as ft:
        for line_idx, raw_ln in enumerate(ft, 1):
            if start_line <= line_idx <= end_target and not char_capped:
                ln = raw_ln.rstrip("\r\n")
                if len(ln) > READ_FILE_MAX_LINE_CHARS:
                    ln = ln[:READ_FILE_MAX_LINE_CHARS] + " ...[单行超长已截断]"
                formatted = f"{line_idx:4d}: {ln}"
                if total_chars + len(formatted) > READ_FILE_MAX_TOTAL_CHARS:
                    char_capped = True
                    collected.append(f"... [已达单文件 {READ_FILE_MAX_TOTAL_CHARS} 字符上下文保护上限，后续内容已省略]")
                else:
                    collected.append(formatted)
                    total_chars += len(formatted) + 1
            if line_idx >= max(end_target, READ_FILE_MAX_COUNT_LINES):
                # Stop scanning huge files once we have our slice and hit the scan limit
                counted_eof = False
                break

    actual_end = start_line + len([c for c in collected if not c.startswith("... [")]) - 1
    total_label = f"共 {line_idx} 行" if counted_eof else f"超过 {line_idx} 行，大小 {format_size(file_size)}"
    if not collected:
        meta = f"（空范围或超出文件末尾，{total_label}）"
    else:
        cap_hint = "，触发字符上限截断" if char_capped else ""
        meta = f"（显示第 {start_line}~{actual_end} 行，{total_label}{cap_hint}）"
    return False, "\n".join(collected), meta


def _run_inspect_task(
    task: dict[str, Any],
    emit: Callable[[str], None],
    io_lock: Optional[threading.Lock] = None,
    inspect_state: Optional[dict[str, Any]] = None,
    ctx: Optional[WorkspaceContext] = None,
) -> tuple[int, str, bool]:
    wctx = get_context(ctx)
    action = str(task.get("action") or "list_tree").lower()
    raw_paths = task.get("paths") or []
    if isinstance(raw_paths, str):
        raw_paths = [raw_paths]
    max_depth = int(task.get("max_depth", 3))
    start_line = max(1, int(task.get("start_line", 1)))
    max_lines = max(10, int(task.get("max_lines", 200)))

    task_header: list[str] = [
        f"## Inspect Task: `{task.get('id', 'inspect')}` (`{action}`)",
        f"- **Time**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
    ]
    sections: list[str] = list(task_header)
    summary_lines: list[str] = []

    for rp in raw_paths:
        p = Path(rp)
        full = p.resolve() if p.is_absolute() else (wctx.root_dir / p).resolve()
        if not full.exists():
            emit(f"[Inspect] 路径不存在: {full}\n")
            sections.append(f"### `{full}`\n\n> 路径不存在。\n")
            summary_lines.append(f"MISSING: {full}")
            continue

        if action == "list_tree":
            tree_str = build_tree_text(full, max_depth=max_depth)
            sections.extend([f"### Tree: `{full}`", "```text", tree_str.rstrip(), "```", ""])
            emit(f"[Inspect] 已扫描目录树: {full}\n")
            summary_lines.append(f"TREE OK: {full}")

        elif action == "read_files":
            if full.is_dir():
                sections.append(f"### `{full}`\n\n> 这是一个目录，请使用 `list_tree` 或指定具体文件。\n")
                continue
            try:
                is_bin, numbered, meta = _read_file_streaming(full, start_line, max_lines)
                if is_bin:
                    sections.append(f"### `{full}`\n\n> {meta}\n")
                    summary_lines.append(f"SKIP BINARY: {full}")
                    continue
                sections.extend([f"### File: `{full}` {meta}", "```text", numbered, "```", ""])
                emit(f"[Inspect] 已读取文件: {full} {meta}\n")
                summary_lines.append(f"READ OK: {full} {meta}")
            except Exception as exc:
                sections.append(f"### `{full}`\n\n> 读取失败: {exc}\n")
                summary_lines.append(f"READ ERR: {full}")

        elif action == "media_probe":
            targets = [full] if full.is_file() else sorted(full.iterdir())[:50]
            rows: list[str] = []
            for item in targets:
                if item.is_file() and item.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS | AUDIO_EXTS):
                    meta, _ = inspect_media_file(item, item.name)
                    rows.append(f"- `{item.name}` ({format_size(item.stat().st_size)}{' | ' + meta if meta else ''})")
            sections.extend([f"### Media Probe: `{full}`", *(rows or ["- （未发现多媒体文件）"]), ""])
            emit(f"[Inspect] 已体检 {len(rows)} 个多媒体文件: {full}\n")
            summary_lines.append(f"MEDIA OK: {full} ({len(rows)} files)")

    chunk = "\n".join(sections) + "\n"

    def _write_dump() -> None:
        wctx.ensure_board_dirs()
        if inspect_state is None or not inspect_state.get("initialized"):
            header = f"# Context Dump\n\n"
            wctx.context_dump_path.write_text(header + chunk, encoding="utf-8")
            if inspect_state is not None:
                inspect_state["initialized"] = True
        else:
            with wctx.context_dump_path.open("a", encoding="utf-8") as df:
                df.write("\n" + chunk)

    if io_lock is not None:
        with io_lock:
            _write_dump()
    else:
        _write_dump()

    return 0, "\n".join(summary_lines) or "Inspect done", True


def _kill_proc_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            try:
                pgid = os.getpgid(proc.pid)
                os.killpg(pgid, signal.SIGTERM)
                try:
                    proc.wait(timeout=0.35)
                except subprocess.TimeoutExpired:
                    os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except Exception:
                proc.terminate()
                try:
                    proc.wait(timeout=0.35)
                except subprocess.TimeoutExpired:
                    proc.kill()
    except Exception:
        pass


def _exec_single_task(
    task: dict[str, Any],
    stage_name: str,
    prefix: str,
    default_python: str,
    on_output: Optional[Callable[[str], None]],
    proc_holder: Optional[dict[str, Any]],
    stop_event: Optional[threading.Event],
    confirm_cb: Optional[Callable[[dict[str, Any]], bool]],
    io_lock: threading.Lock,
    inspect_state: Optional[dict[str, Any]] = None,
    ctx: Optional[WorkspaceContext] = None,
) -> dict[str, Any]:
    task_id = str(task.get("id") or f"task_{int(time.time())}")
    title = str(task.get("title") or task_id)
    task_type = str(task.get("type") or "cmd").lower()
    cwd = resolve_task_cwd(task, ctx=ctx)
    is_bg = bool(task.get("background", False))
    needs_confirm = bool(task.get("confirm", False))
    timeout_sec = task.get("timeout_sec")

    py_exe = str(task.get("python") or default_python or default_python_executable()).strip()
    py_quoted = f'"{py_exe}"' if (" " in py_exe and not py_exe.startswith('"')) else py_exe
    raw_command = str(task.get("command") or "").strip()
    command = raw_command.replace("{python}", py_quoted)

    def emit(msg: str) -> None:
        if on_output:
            with io_lock:
                on_output(msg)

    if stop_event and stop_event.is_set():
        return {
            "id": task_id,
            "title": title,
            "stage": stage_name,
            "command": command or f"inspect:{task.get('action')}",
            "status": "SKIPPED",
            "exit_code": -2,
            "elapsed_s": 0.0,
            "log": "",
            "output": "",
            "dumped_context": False,
        }

    if needs_confirm and confirm_cb is not None:
        if not confirm_cb(task):
            emit(f"{prefix}[已跳过] 用户取消了高风险确认任务: {title}\n")
            return {
                "id": task_id,
                "title": title,
                "stage": stage_name,
                "command": command or f"inspect:{task.get('action')}",
                "status": "SKIPPED",
                "exit_code": 0,
                "elapsed_s": 0.0,
                "log": "",
                "output": "用户跳过确认",
                "dumped_context": False,
            }

    ts_label = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in task_id)[:40]
    log_path = LOGS_DIR / f"{ts_label}_{safe_id}.log"
    rel_log = log_path.relative_to(ROOT_DIR).as_posix()
    t0 = time.perf_counter()

    if task_type == "inspect":
        exit_code, out_txt, dumped = _run_inspect_task(
            task, emit, io_lock=io_lock, inspect_state=inspect_state, ctx=ctx
        )
        elapsed = round(time.perf_counter() - t0, 2)
        log_path.write_text(out_txt + "\n", encoding="utf-8")
        return {
            "id": task_id,
            "title": title,
            "stage": stage_name,
            "command": f"inspect:{task.get('action', 'list_tree')}",
            "status": "OK" if exit_code == 0 else f"ERR({exit_code})",
            "exit_code": exit_code,
            "elapsed_s": elapsed,
            "log": rel_log,
            "output": out_txt,
            "dumped_context": dumped,
            "continue_on_error": bool(task.get("continue_on_error", False)),
        }

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"

    if is_bg:
        try:
            popen_kwargs: dict[str, Any] = {
                "cwd": str(cwd),
                "shell": True,
                "stderr": subprocess.STDOUT,
                "env": env,
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            else:
                popen_kwargs["start_new_session"] = True
            with log_path.open("w", encoding="utf-8") as log_file:
                proc = subprocess.Popen(command, stdout=log_file, **popen_kwargs)
            emit(f"{prefix}[后台已启动 PID={proc.pid}] {title} -> 日志: {rel_log}\n")
            record_background_pid(
                {
                    "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "id": task_id,
                    "title": title,
                    "pid": proc.pid,
                    "cwd": str(cwd),
                    "command": command,
                    "log": rel_log,
                }
            )
            return {
                "id": task_id,
                "title": title,
                "stage": stage_name,
                "command": command,
                "status": f"BG(pid={proc.pid})",
                "exit_code": 0,
                "elapsed_s": round(time.perf_counter() - t0, 2),
                "log": rel_log,
                "output": f"后台进程已启动 (PID={proc.pid})，输出持续写入 {rel_log}",
                "dumped_context": False,
            }
        except Exception as exc:
            emit(f"{prefix}[后台启动失败] {exc}\n")
            return {
                "id": task_id,
                "title": title,
                "stage": stage_name,
                "command": command,
                "status": "FAILED",
                "exit_code": -1,
                "elapsed_s": round(time.perf_counter() - t0, 2),
                "log": rel_log,
                "output": str(exc),
                "dumped_context": False,
            }

    output_lines: list[str] = []
    exit_code = -1
    timed_out = False
    proc: Optional[subprocess.Popen[str]] = None
    timer: Optional[threading.Timer] = None

    try:
        fg_kwargs: dict[str, Any] = {
            "cwd": str(cwd),
            "shell": True,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }
        if os.name == "nt":
            fg_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            fg_kwargs["start_new_session"] = True
        proc = subprocess.Popen(command, **fg_kwargs)
        if proc_holder is not None:
            with io_lock:
                proc_holder.setdefault("procs", []).append(proc)

        if timeout_sec and float(timeout_sec) > 0:
            def _on_timeout() -> None:
                nonlocal timed_out
                timed_out = True
                emit(f"\n{prefix}[TIMEOUT] 超过 {timeout_sec}s，已强制终止任务 `{task_id}`\n")
                if proc is not None:
                    _kill_proc_tree(proc)

            timer = threading.Timer(float(timeout_sec), _on_timeout)
            timer.daemon = True
            timer.start()

        assert proc.stdout is not None
        for line in proc.stdout:
            output_lines.append(line)
            emit(f"{prefix}{line}")
        exit_code = proc.wait()
        if timed_out and exit_code == 0:
            exit_code = 124
    except Exception as exc:
        err_line = f"[Runner Error] {exc}\n"
        output_lines.append(err_line)
        emit(f"{prefix}{err_line}")
        exit_code = -1
    finally:
        if timer is not None:
            timer.cancel()
        if proc is not None and proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass
        if proc is not None and proc_holder is not None:
            with io_lock:
                procs = proc_holder.get("procs", [])
                if proc in procs:
                    procs.remove(proc)

    elapsed = round(time.perf_counter() - t0, 2)
    full_output = "".join(output_lines)
    if timed_out:
        full_output += f"\n[TIMEOUT after {timeout_sec}s]\n"
    log_path.write_text(full_output, encoding="utf-8")

    status_str = f"TIMEOUT({timeout_sec}s)" if timed_out else ("OK" if exit_code == 0 else f"ERR({exit_code})")
    return {
        "id": task_id,
        "title": title,
        "stage": stage_name,
        "command": command,
        "status": status_str,
        "exit_code": exit_code,
        "elapsed_s": elapsed,
        "log": rel_log,
        "output": full_output,
        "dumped_context": False,
        "continue_on_error": bool(task.get("continue_on_error", False)),
    }


def collect_extra_watch_dirs(
    stages: list[dict[str, Any]],
    ctx: Optional[WorkspaceContext] = None,
) -> list[Path]:
    wctx = get_context(ctx)
    dirs: list[Path] = []
    for st in stages:
        for t in st.get("tasks", []):
            if str(t.get("type", "cmd")).lower() == "inspect":
                continue
            cwd = resolve_task_cwd(t, ctx=wctx)
            if wctx.is_external_path(cwd) and t.get("watch_cwd", True):
                dirs.append(cwd)
            for wd in t.get("watch_dirs", []) or []:
                p = Path(wd)
                dirs.append(p.resolve() if p.is_absolute() else (wctx.root_dir / p).resolve())
    return dirs


def run_pipeline(
    stages: list[dict[str, Any]],
    fail_fast: bool = True,
    default_python: str = "python",
    on_output: Optional[Callable[[str], None]] = None,
    proc_holder: Optional[dict[str, Any]] = None,
    stop_event: Optional[threading.Event] = None,
    confirm_cb: Optional[Callable[[dict[str, Any]], bool]] = None,
) -> dict[str, Any]:
    ensure_board_dirs()
    io_lock = threading.Lock()
    inspect_state: dict[str, Any] = {"initialized": False}
    if CONTEXT_DUMP_PATH.exists():
        try:
            CONTEXT_DUMP_PATH.unlink()
        except OSError:
            pass
    extra_watch_dirs = collect_extra_watch_dirs(stages)
    before_snap = snapshot_multi(extra_watch_dirs)
    t0 = time.perf_counter()

    all_results: list[dict[str, Any]] = []
    remaining_stages: list[dict[str, Any]] = []
    aborted = False

    def emit(msg: str) -> None:
        if on_output:
            with io_lock:
                on_output(msg)

    for s_idx, stage in enumerate(stages):
        if aborted or (stop_event and stop_event.is_set()):
            remaining_stages.append(stage)
            continue

        s_name = stage.get("name") or f"阶段 {s_idx + 1}"
        mode = stage.get("mode", "serial")
        max_workers = int(stage.get("max_workers", 3 if mode == "parallel" else 1))
        tasks = stage.get("tasks", [])

        mode_label = f"并行×{min(max_workers, len(tasks))}" if mode == "parallel" else "串行"
        emit(f"\n========== [{s_idx + 1}/{len(stages)}] {s_name} ({mode_label}, {len(tasks)} 项) ==========\n")

        if mode == "parallel" and len(tasks) > 1:
            stage_results: list[dict[str, Any]] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                future_map = {
                    pool.submit(
                        _exec_single_task,
                        t,
                        s_name,
                        f"[{t.get('id', f't{i+1}')}] ",
                        default_python,
                        on_output,
                        proc_holder,
                        stop_event,
                        confirm_cb,
                        io_lock,
                        inspect_state,
                    ): t
                    for i, t in enumerate(tasks)
                }
                for fut in concurrent.futures.as_completed(future_map):
                    stage_results.append(fut.result())
            all_results.extend(stage_results)
            failed_hard = [
                r for r in stage_results if r["exit_code"] != 0 and not r.get("continue_on_error", False)
            ]
            if failed_hard and fail_fast:
                aborted = True
                failed_ids = {r["id"] for r in failed_hard}
                retry_tasks = [t for t in tasks if str(t.get("id") or "") in failed_ids] or tasks
                remaining_stages.append({**stage, "tasks": retry_tasks})
                emit(f"\n[Fail-Fast] {s_name} 有 {len(failed_hard)} 项失败，已保留失败任务并中止后续阶段。\n")
        else:
            for t_idx, t in enumerate(tasks):
                if stop_event and stop_event.is_set():
                    aborted = True
                    remaining_stages.append({**stage, "tasks": tasks[t_idx:]})
                    break
                emit(f"\n--- 执行: {t.get('title', t.get('id'))} ---\n")
                res = _exec_single_task(
                    t,
                    s_name,
                    "",
                    default_python,
                    on_output,
                    proc_holder,
                    stop_event,
                    confirm_cb,
                    io_lock,
                    inspect_state,
                )
                all_results.append(res)
                if res["exit_code"] != 0 and fail_fast and not res.get("continue_on_error", False):
                    aborted = True
                    leftover = tasks[t_idx:]
                    if leftover:
                        remaining_stages.append({**stage, "tasks": leftover})
                    emit(f"\n[Fail-Fast] 任务 `{res['id']}` 失败 ({res['status']})，已保留该任务及后续阶段以便修复后重跑。\n")
                    break

    total_elapsed = round(time.perf_counter() - t0, 2)
    after_snap = snapshot_multi(extra_watch_dirs)
    diff_lines, previews = compute_diff(before_snap, after_snap)
    added_cleanable = sorted(
        k
        for k in after_snap
        if k not in before_snap and (k.startswith("work/") or k.startswith("out/"))
    )
    generate_compact_tree()
    prune_old_logs()
    prune_old_previews()

    failed_list = [r for r in all_results if r["exit_code"] != 0]
    dumped_any = any(r.get("dumped_context") for r in all_results)
    if stop_event and stop_event.is_set():
        overall = "STOPPED"
    elif failed_list:
        overall = "FAILED"
    else:
        overall = "SUCCESS"

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with HISTORY_PATH.open("a", encoding="utf-8") as hf:
        for r in all_results:
            rec = {
                "time": now_str,
                "stage": r["stage"],
                "id": r["id"],
                "title": r["title"],
                "command": r["command"],
                "exit_code": r["exit_code"],
                "status": r["status"],
                "elapsed_s": r["elapsed_s"],
                "log": r["log"],
            }
            hf.write(json.dumps(rec, ensure_ascii=False) + "\n")

    focus = failed_list[0] if failed_list else (all_results[-1] if all_results else None)
    tail_text = "（无输出）"
    focus_header = "## Output"
    if focus:
        raw_lines = focus.get("output", "").splitlines()
        truncated = len(raw_lines) > TAIL_LINES
        tail_text = "\n".join(raw_lines[-TAIL_LINES:]) if raw_lines else "（无标准输出）"
        note = f"（最后 {TAIL_LINES} 行，完整见 `{focus['log']}`）" if truncated else ""
        focus_header = f"## Output: `{focus['id']}` {note}".strip()

    md_parts = [
        f"# Latest Pipeline Run: `{overall}` ({total_elapsed:.2f}s)",
        "",
        f"- **Time**: {now_str}",
        f"- **Workspace**: `{ROOT_DIR}`",
        f"- **Executed**: {len(all_results)} tasks | **Failed**: {len(failed_list)} | **Remaining Stages**: {len(remaining_stages)}",
    ]
    if dumped_any:
        md_parts.append("- **Context Dump**: `_board/context_dump.md`（跨目录只读探针已更新）")
    if previews:
        md_parts.append(f"- **Visual Preview**: {', '.join(f'`{p}`' for p in previews[:3])}")

    if failed_list:
        digest = extract_error_digest(failed_list)
        if digest:
            md_parts.extend(["", "## Error Digest", *digest])

    md_parts.extend(["", "## Stage & Task Summary"])
    for r in all_results:
        log_part = f" | log: `{r['log']}`" if r["log"] else ""
        md_parts.append(
            f"- `[{r['status']}]` **{r['stage']}** / `{r['id']}` ({r['elapsed_s']}s) — `{r['command']}`{log_part}"
        )

    md_parts.extend(["", "## File Diff", *diff_lines, "", focus_header, "```text", tail_text, "```", ""])
    LATEST_MD_PATH.write_text("\n".join(md_parts), encoding="utf-8")

    status_note = ""
    if remaining_stages and overall in ("FAILED", "STOPPED"):
        status_note = f"上次执行 {overall}，已保留失败/未完成阶段在队首，修复脚本后可直接重跑"
    return {
        "overall": overall,
        "elapsed_s": total_elapsed,
        "results": all_results,
        "remaining_stages": remaining_stages,
        "status_note": status_note,
        "added_cleanable": added_cleanable,
        "diff_lines": diff_lines,
        "previews": previews,
        "dumped_context": dumped_any,
        "latest_md": LATEST_MD_PATH.read_text(encoding="utf-8"),
    }


def cli_main() -> None:
    parser = argparse.ArgumentParser(description="Local Blackboard CLI Runner v2.9")
    parser.add_argument("--root", type=str, default=None, help="Target workspace root directory")
    parser.add_argument("--python", type=str, default="python", help="Python executable for {python}")
    args = parser.parse_args()
    if args.root:
        set_root_dir(args.root)

    pipe = load_inbox_pipeline()
    stages = pipe["stages"]
    if not stages:
        print(f"当前 {INBOX_PATH} 没有待执行任务。")
        return

    print(f"工作目录: {ROOT_DIR}")
    print(f"发现 {len(stages)} 个阶段（fail_fast={pipe['fail_fast']}）：")
    for i, st in enumerate(stages, 1):
        mode = f"并行×{st['max_workers']}" if st["mode"] == "parallel" else "串行"
        print(f"  [阶段 {i}] {st['name']} ({mode})")
        for t in st["tasks"]:
            t_type = str(t.get("type", "cmd")).lower()
            desc = f"inspect:{t.get('action')} -> {t.get('paths')}" if t_type == "inspect" else t.get("command")
            print(f"     - {t.get('title', t.get('id'))}: {desc}")

    ans = input("\n按 Enter 执行全部阶段，输入 q 退出: ").strip().lower()
    if ans == "q":
        return

    def cli_confirm(task: dict[str, Any]) -> bool:
        resp = input(f"\n[高风险确认] 是否执行 `{task.get('command')}`? (y/N): ").strip().lower()
        return resp in ("y", "yes")

    res = run_pipeline(
        stages,
        fail_fast=pipe["fail_fast"],
        default_python=args.python,
        on_output=lambda s: sys.stdout.write(s),
        confirm_cb=cli_confirm,
    )
    if res["overall"] in ("FAILED", "STOPPED") and res["remaining_stages"]:
        save_last_failed_pipeline(res["remaining_stages"], fail_fast=pipe["fail_fast"], status_note=res.get("status_note", ""))
        save_inbox_pipeline([], fail_fast=pipe["fail_fast"])
    else:
        save_inbox_pipeline(res["remaining_stages"], fail_fast=pipe["fail_fast"])
        if res["overall"] == "SUCCESS" and not res["remaining_stages"]:
            clear_last_failed_pipeline()
    print(f"\n流水线结束: {res['overall']} ({res['elapsed_s']}s) -> 已写入 _board/latest.md")


if __name__ == "__main__":
    cli_main()
