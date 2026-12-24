"""
Local Blackboard GUI v3.7 (scripts/gui.py)
Obsidian Glass Single-Column Floating HUD for Web/Cloud LLMs (100% Python stdlib).

New in v3.7:
- Guided 3-step Side-Branch Debug lighting (① Copy Debug Pack -> ② Unpack & Resume -> ③ Squash Net Diff back to main)

New in v3.6:
- First-class Linux desktop UX: dynamic CJK/monospace font detection, X11/Wayland HiDPI scaling (Xft.dpi / GDK_SCALE)
- Wayland/X11 resilient clipboard sync (wl-copy/wl-paste, xclip, xsel fallback alongside Tk clipboard)
- Cross-platform window icon (blackboard.png via iconphoto on Linux/macOS, blackboard.ico on Windows) + StartupWMClass=TwinTub
- Detached xdg-open / gio open helper and friendly missing python3-tk diagnostics on Linux
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Optional

try:
    import tkinter as tk
    from tkinter import filedialog, font as tkfont, messagebox, ttk
except ImportError:
    sys.stderr.write(
        "[Twin-Tub] 未检测到 Python tkinter 图形库。\n"
        "Linux 请安装对应系统包后重试：\n"
        "  Ubuntu/Debian: sudo apt install python3-tk\n"
        "  Fedora/RHEL:   sudo dnf install python3-tkinter\n"
        "  Arch/Manjaro:  sudo pacman -S tk\n"
    )
    raise SystemExit(1)

# Ensure sibling runner.py can be imported regardless of cwd
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import runner  # noqa: E402

APP_VERSION = "v3.7"

# Platform-tuned crisp UI & monospace fonts (refined dynamically after Tk init on Linux/macOS)
UI_FONT = "Microsoft YaHei UI" if os.name == "nt" else ("PingFang SC" if sys.platform == "darwin" else "Sans")
MONO_FONT = "Consolas" if os.name == "nt" else ("Menlo" if sys.platform == "darwin" else "DejaVu Sans Mono")

# Obsidian Glass Palette (restrained, high-contrast, low visual fatigue)
BG_MAIN = "#090d16"
BG_SURFACE = "#101726"
BG_INPUT = "#060a12"
BORDER_SUBTLE = "#1e293b"
BORDER_STRONG = "#334155"
FG_TEXT = "#e2e8f0"
FG_MUTED = "#8fa1b8"
ACCENT_CYAN = "#38bdf8"
ACCENT_BLUE = "#2563eb"
ACCENT_GREEN = "#10b981"
ACCENT_INDIGO = "#6366f1"
ACCENT_PURPLE = "#a78bfa"
ACCENT_AMBER = "#f59e0b"
ACCENT_RED = "#ef4444"
BTN_DARK = "#192234"
BTN_DARK_ACTIVE = "#24324d"
SCROLL_THUMB = "#25334a"
SCROLL_THUMB_ACTIVE = "#3a4f73"
ALPHA_TRANSLUCENT = 0.93


def set_win_app_id(app_id: str = "FreeBoard.LocalBlackboard.HUD.3") -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def enable_win_hidpi() -> None:
    """Enables crisp native DPI rendering on Windows BEFORE tk.Tk() is created."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def resolve_platform_fonts(root: tk.Tk) -> tuple[str, str]:
    """Selects the sharpest installed CJK-capable UI and monospace fonts on Linux/macOS."""
    global UI_FONT, MONO_FONT
    if os.name == "nt":
        return UI_FONT, MONO_FONT
    try:
        available = set(tkfont.families(root))
    except Exception:
        return UI_FONT, MONO_FONT

    if sys.platform == "darwin":
        ui_candidates = ("PingFang SC", "Hiragino Sans GB", "SF Pro Text", "Helvetica Neue", "Arial")
        mono_candidates = ("Menlo", "SF Mono", "Monaco", "Courier New")
    else:
        ui_candidates = (
            "Noto Sans CJK SC",
            "Noto Sans CJK",
            "Source Han Sans SC",
            "WenQuanYi Micro Hei",
            "Ubuntu",
            "Cantarell",
            "Noto Sans",
            "DejaVu Sans",
            "Liberation Sans",
        )
        mono_candidates = (
            "JetBrains Mono",
            "Noto Sans Mono CJK SC",
            "Fira Code",
            "Ubuntu Mono",
            "DejaVu Sans Mono",
            "Liberation Mono",
            "monospace",
        )

    for cand in ui_candidates:
        if cand in available:
            UI_FONT = cand
            break
    for cand in mono_candidates:
        if cand in available:
            MONO_FONT = cand
            break
    return UI_FONT, MONO_FONT


def apply_linux_hidpi(root: tk.Tk) -> None:
    """Applies clean Tk DPI scaling on Linux HiDPI displays (Xft.dpi / GDK_SCALE / QT_SCALE_FACTOR)."""
    if not sys.platform.startswith("linux"):
        return
    dpi: Optional[float] = None
    for env_key in ("GDK_SCALE", "QT_SCALE_FACTOR"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            try:
                scale = float(raw)
                if 1.05 <= scale <= 4.0:
                    dpi = 96.0 * scale
                    break
            except ValueError:
                pass
    if dpi is None and shutil.which("xrdb"):
        try:
            out = subprocess.check_output(
                ["xrdb", "-query"], text=True, stderr=subprocess.DEVNULL, timeout=1.0
            )
            m = re.search(r"Xft\.dpi:\s*([0-9]+(?:\.[0-9]+)?)", out)
            if m:
                val = float(m.group(1))
                if 105.0 <= val <= 384.0:
                    dpi = val
        except Exception:
            pass
    if dpi is not None:
        try:
            root.tk.call("tk", "scaling", dpi / 72.0)
        except Exception:
            pass


def _linux_clipboard_write(text: str) -> None:
    """Best-effort Linux clipboard persistence via wl-copy / xclip / xsel."""
    if not sys.platform.startswith("linux"):
        return
    cmds: list[list[str]] = []
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        cmds.append(["wl-copy"])
    if shutil.which("xclip"):
        cmds.append(["xclip", "-selection", "clipboard"])
    elif shutil.which("xsel"):
        cmds.append(["xsel", "--clipboard", "--input"])
    for cmd in cmds:
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            if proc.stdin is not None:
                proc.stdin.write(text.encode("utf-8"))
                proc.stdin.close()
            return
        except Exception:
            continue


def _linux_clipboard_read() -> Optional[str]:
    """Best-effort Linux clipboard fallback via wl-paste / xclip / xsel."""
    if not sys.platform.startswith("linux"):
        return None
    cmds: list[list[str]] = []
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        cmds.append(["wl-paste", "--no-newline"])
    if shutil.which("xclip"):
        cmds.append(["xclip", "-o", "-selection", "clipboard"])
    elif shutil.which("xsel"):
        cmds.append(["xsel", "--clipboard", "--output"])
    for cmd in cmds:
        try:
            out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=1.5)
            return out.decode("utf-8", errors="replace")
        except Exception:
            continue
    return None


def open_path(path: Path) -> None:
    """Cross-platform helper to open a folder or file in the OS default viewer."""
    target = str(path.resolve())
    try:
        if os.name == "nt":
            os.startfile(target)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target], start_new_session=True)
        else:
            opener = shutil.which("xdg-open") or shutil.which("gio")
            if opener and Path(opener).name == "gio":
                cmd = [opener, "open", target]
            elif opener:
                cmd = [opener, target]
            else:
                raise FileNotFoundError("未找到 xdg-open 或 gio，请安装 xdg-utils")
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    except Exception as exc:
        messagebox.showerror("打开失败", f"无法打开路径:\n{target}\n\n{exc}")


def apply_win11_dark_chrome(root: tk.Tk) -> None:
    """Enables native Windows 11 dark titlebar & rounded corners using stdlib ctypes (no-op on other OSes)."""
    if os.name != "nt":
        return
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()
        dwm = ctypes.windll.dwmapi
        dark_val = ctypes.c_int(1)
        for attr in (20, 19):
            res = dwm.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_int(attr),
                ctypes.byref(dark_val),
                ctypes.sizeof(dark_val),
            )
            if res == 0:
                break
        round_pref = ctypes.c_int(2)
        dwm.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_int(33),
            ctypes.byref(round_pref),
            ctypes.sizeof(round_pref),
        )
    except Exception:
        pass


class BlackboardGUI:
    def __init__(self, root: tk.Tk, initial_root: Optional[Path] = None) -> None:
        self.root = root
        self.prefs = runner.load_local_prefs()

        chosen = self._resolve_initial_root(initial_root)
        runner.set_root_dir(chosen)
        self.prefs["last_root"] = str(runner.ROOT_DIR)
        runner.save_local_prefs(self.prefs)

        self.root.geometry("500x720")
        self.root.minsize(440, 560)
        self.root.configure(bg=BG_MAIN)

        self.pipeline: dict[str, Any] = {"fail_fast": True, "stages": []}
        self.list_entries: list[dict[str, Any]] = []
        self.last_run_result: Optional[dict[str, Any]] = None
        self.preview_paths: list[str] = []
        self.last_added_cleanable: list[str] = []
        self._photo_ref: Optional[Any] = None
        self.session_tokens: int = 0
        self._counted_token_hashes: set[str] = set()
        self.token_budget: int = int(self.prefs.get("token_budget") or 32000)
        self.is_topmost: bool = bool(self.prefs.get("always_on_top", False))
        self.is_translucent: bool = bool(self.prefs.get("translucent_mode", True))
        self.side_branch_mode: bool = False
        self.side_branch_patched: bool = False
        self.side_branch_green: bool = False
        self.sidebranch_baselines: dict[str, Optional[str]] = {}

        self.is_running = False
        self.stop_event = threading.Event()
        self.proc_holder: dict[str, Any] = {"procs": []}
        self.log_queue: queue.Queue[str] = queue.Queue()

        self._setup_styles()
        self._build_ui()
        self._apply_window_icon()
        apply_win11_dark_chrome(self.root)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._apply_topmost_state()
        self._apply_translucent_state()
        self._update_window_title()
        self.refresh_all()
        self._poll_log_queue()

    def _resolve_initial_root(self, initial_root: Optional[Path]) -> Path:
        if initial_root and initial_root.exists():
            return initial_root.resolve()
        saved = str(self.prefs.get("last_root") or "").strip()
        if saved and Path(saved).exists() and Path(saved).resolve() != _THIS_DIR:
            return Path(saved).resolve()
        if _THIS_DIR.name == "_board":
            return _THIS_DIR.parent.resolve()
        cwd = Path.cwd().resolve()
        if cwd == _THIS_DIR:
            return Path.home().resolve()
        return cwd

    def _setup_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TNotebook", background=BG_MAIN, borderwidth=0, tabmargins=(0, 2, 0, 0))
        style.configure(
            "TNotebook.Tab",
            background=BG_SURFACE,
            foreground=FG_MUTED,
            padding=(11, 5),
            borderwidth=0,
            font=(UI_FONT, 9, "bold"),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", BTN_DARK)],
            foreground=[("selected", ACCENT_CYAN)],
        )
        style.configure(
            "Treeview",
            background=BG_INPUT,
            foreground=FG_TEXT,
            fieldbackground=BG_INPUT,
            rowheight=24,
            borderwidth=0,
            font=(MONO_FONT, 9),
        )
        style.configure(
            "Treeview.Heading",
            background=BG_SURFACE,
            foreground=FG_MUTED,
            relief="flat",
            font=(UI_FONT, 9, "bold"),
        )
        style.configure(
            "TCombobox",
            fieldbackground=BG_INPUT,
            background=BTN_DARK,
            foreground=FG_TEXT,
            arrowcolor=ACCENT_CYAN,
            borderwidth=0,
        )
        # Sleek 9px dark slim scrollbar (no arrows, harmonious Obsidian tones)
        style.layout(
            "Dark.Vertical.TScrollbar",
            [
                (
                    "Vertical.Scrollbar.trough",
                    {
                        "sticky": "ns",
                        "children": [
                            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"}),
                        ],
                    },
                )
            ],
        )
        style.configure(
            "Dark.Vertical.TScrollbar",
            troughcolor=BG_INPUT,
            background=SCROLL_THUMB,
            bordercolor=BG_INPUT,
            lightcolor=SCROLL_THUMB,
            darkcolor=SCROLL_THUMB,
            relief="flat",
            borderwidth=0,
            gripcount=0,
            width=9,
        )
        style.map(
            "Dark.Vertical.TScrollbar",
            background=[("active", SCROLL_THUMB_ACTIVE), ("pressed", ACCENT_CYAN)],
        )

    def _mk_scrolled_text(
        self,
        parent: tk.Widget,
        fg: str = FG_TEXT,
        font_size: int = 9,
        height: Optional[int] = None,
    ) -> tuple[tk.Frame, tk.Text]:
        frame = tk.Frame(parent, bg=BG_INPUT, highlightthickness=1, highlightbackground=BORDER_SUBTLE)
        sb = ttk.Scrollbar(frame, orient="vertical", style="Dark.Vertical.TScrollbar")
        sb.pack(side="right", fill="y", padx=(1, 1), pady=1)
        kwargs: dict[str, Any] = {
            "bg": BG_INPUT,
            "fg": fg,
            "insertbackground": ACCENT_CYAN,
            "selectbackground": ACCENT_BLUE,
            "selectforeground": "#ffffff",
            "font": (MONO_FONT, font_size),
            "relief": "flat",
            "bd": 0,
            "wrap": "word",
            "padx": 6,
            "pady": 4,
            "yscrollcommand": sb.set,
        }
        if height is not None:
            kwargs["height"] = height
        txt = tk.Text(frame, **kwargs)
        txt.pack(side="left", fill="both", expand=True)
        sb.config(command=txt.yview)
        return frame, txt

    def _update_window_title(self) -> None:
        self.root.title(f"Local Blackboard {APP_VERSION} — {runner.ROOT_DIR.name}")
        if hasattr(self, "lbl_root_path"):
            self.lbl_root_path.config(text=str(runner.ROOT_DIR))

    def _mk_btn(
        self,
        parent: tk.Widget,
        text: str,
        cmd: Any,
        bg: str = BTN_DARK,
        fg: str = FG_TEXT,
        padx: int = 8,
        pady: int = 5,
        bold: bool = False,
        font_size: int = 9,
        active_bg: Optional[str] = None,
    ) -> tk.Button:
        font = (UI_FONT, font_size, "bold") if bold else (UI_FONT, font_size)
        abg = active_bg or (BTN_DARK_ACTIVE if bg == BTN_DARK else bg)
        return tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg,
            fg=fg,
            activebackground=abg,
            activeforeground=fg,
            relief="flat",
            bd=0,
            padx=padx,
            pady=pady,
            cursor="hand2",
            font=font,
        )

    def _build_ui(self) -> None:
        # === Main Single-Column Container (no redundant bottom status bar) ===
        container = tk.Frame(self.root, bg=BG_MAIN, padx=10, pady=8)
        container.pack(fill="both", expand=True)

        # === Zone 1: Obsidian Header Card (Row 1 merges live status + quick switches) ===
        env_card = tk.Frame(
            container,
            bg=BG_SURFACE,
            padx=9,
            pady=8,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        env_card.pack(fill="x", pady=(0, 8))

        # Row 1: Live Status (replaces redundant title + bottom bar) + Pin + Translucent + Token Meter
        r1 = tk.Frame(env_card, bg=BG_SURFACE)
        r1.pack(fill="x")

        self.btn_token_meter = self._mk_btn(
            r1,
            f"📊 ~0/{self.token_budget // 1000}k ↺",
            self.on_reset_tokens,
            bg=BG_INPUT,
            fg=ACCENT_CYAN,
            padx=7,
            pady=2,
            font_size=9,
        )
        self.btn_token_meter.pack(side="right")

        self.btn_translucent = self._mk_btn(
            r1, "💧 半透", self.on_toggle_translucent, bg=BTN_DARK, fg=FG_TEXT, padx=7, pady=2, font_size=9
        )
        self.btn_translucent.pack(side="right", padx=(0, 4))

        self.btn_topmost = self._mk_btn(
            r1, "📌 置顶", self.on_toggle_topmost, bg=BTN_DARK, fg=FG_TEXT, padx=7, pady=2, font_size=9
        )
        self.btn_topmost.pack(side="right", padx=(0, 4))

        self.lbl_status = tk.Label(
            r1,
            text="就绪",
            bg=BG_SURFACE,
            fg=ACCENT_CYAN,
            font=(UI_FONT, 9, "bold"),
            anchor="w",
        )
        self.lbl_status.pack(side="left", fill="x", expand=True, padx=(0, 6))

        # Row 2: Workspace Path + Switch/Open
        r2 = tk.Frame(env_card, bg=BG_SURFACE)
        r2.pack(fill="x", pady=(6, 0))

        self.lbl_root_path = tk.Label(
            r2,
            text=str(runner.ROOT_DIR),
            bg=BG_INPUT,
            fg=FG_TEXT,
            font=(MONO_FONT, 9),
            anchor="w",
            padx=7,
            pady=4,
        )
        self.lbl_root_path.pack(side="left", fill="x", expand=True, padx=(0, 5))

        self._mk_btn(r2, "📂 切换", self.on_switch_dir, bg=BTN_DARK, padx=8, pady=3, font_size=9).pack(
            side="left", padx=(0, 4)
        )
        self._mk_btn(r2, "📁 打开", lambda: open_path(runner.ROOT_DIR), bg=BTN_DARK, padx=8, pady=3, font_size=9).pack(
            side="left"
        )

        # Row 3: Python + Silent/32K Toggles + Starter Prompt
        r3 = tk.Frame(env_card, bg=BG_SURFACE)
        r3.pack(fill="x", pady=(6, 0))

        tk.Label(r3, text="Py:", bg=BG_SURFACE, fg=FG_MUTED, font=(UI_FONT, 9)).pack(side="left", padx=(0, 4))

        default_py = runner.default_python_executable()
        presets = list(self.prefs.get("python_presets") or [default_py])
        selected_py = str(self.prefs.get("selected_python") or default_py)
        if selected_py not in presets:
            presets.insert(0, selected_py)

        self.python_var = tk.StringVar(value=selected_py)
        self.cmb_python = ttk.Combobox(r3, textvariable=self.python_var, values=presets, width=12, font=(MONO_FONT, 9))
        self.cmb_python.pack(side="left", fill="x", expand=True, padx=(0, 3))
        self.cmb_python.bind("<<ComboboxSelected>>", lambda _e: self._save_python_pref())
        self.cmb_python.bind("<FocusOut>", lambda _e: self._save_python_pref())

        self._mk_btn(r3, "+", self.on_add_python, bg=BTN_DARK, padx=7, pady=2, font_size=9).pack(
            side="left", padx=(0, 6)
        )

        self.silent_unpack_var = tk.BooleanVar(value=bool(self.prefs.get("silent_unpack", True)))
        tk.Checkbutton(
            r3,
            text="静默",
            variable=self.silent_unpack_var,
            command=self._save_silent_pref,
            bg=BG_SURFACE,
            fg=FG_MUTED,
            selectcolor=BG_INPUT,
            activebackground=BG_SURFACE,
            activeforeground=ACCENT_CYAN,
            font=(UI_FONT, 9),
            cursor="hand2",
            bd=0,
            highlightthickness=0,
        ).pack(side="left", padx=(0, 4))

        self.compact_32k_var = tk.BooleanVar(value=bool(self.prefs.get("compact_summary_32k", True)))
        tk.Checkbutton(
            r3,
            text="32K",
            variable=self.compact_32k_var,
            command=self._save_compact_pref,
            bg=BG_SURFACE,
            fg=FG_MUTED,
            selectcolor=BG_INPUT,
            activebackground=BG_SURFACE,
            activeforeground=ACCENT_CYAN,
            font=(UI_FONT, 9),
            cursor="hand2",
            bd=0,
            highlightthickness=0,
        ).pack(side="left", padx=(0, 6))

        self.btn_starter = self._mk_btn(
            r3, "✨ 开局Prompt", self.on_copy_starter_prompt, bg=ACCENT_AMBER, fg="#090d16", padx=8, pady=2, font_size=9, bold=True
        )
        self.btn_starter.pack(side="right")

        # === Zone 2: Hero 3-Step Main Loop (① 解包 -> ② 执行/停止 -> ③ 摘要 + 短反馈) ===
        hero = tk.Frame(container, bg=BG_MAIN)
        hero.pack(fill="x", pady=(0, 8))
        hero.columnconfigure(0, weight=3)
        hero.columnconfigure(1, weight=3)
        hero.columnconfigure(2, weight=3)
        hero.columnconfigure(3, weight=2)

        self._mk_btn(
            hero,
            "① 📥 解包",
            self.on_paste_bundle,
            bg=ACCENT_BLUE,
            fg="#ffffff",
            bold=True,
            padx=8,
            pady=9,
            font_size=10,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 5))

        self.btn_run_all = self._mk_btn(
            hero,
            "② ▶ 执行",
            self.on_run_or_stop,
            bg=ACCENT_GREEN,
            fg="#ffffff",
            bold=True,
            padx=8,
            pady=9,
            font_size=10,
        )
        self.btn_run_all.grid(row=0, column=1, sticky="ew", padx=(0, 5))

        self._mk_btn(
            hero,
            "③ 📄 摘要",
            self.on_copy_full_summary,
            bg=ACCENT_INDIGO,
            fg="#ffffff",
            bold=True,
            padx=8,
            pady=9,
            font_size=10,
        ).grid(row=0, column=2, sticky="ew", padx=(0, 5))

        self._mk_btn(
            hero,
            "📋 短反馈",
            self.on_copy_short_feedback,
            bg=BTN_DARK,
            fg=ACCENT_PURPLE,
            bold=True,
            padx=6,
            pady=9,
            font_size=9,
        ).grid(row=0, column=3, sticky="ew")

        # === Zone 4 (packed side="bottom" BEFORE notebook so it is ALWAYS visible!) ===
        self.debug_dock = tk.Frame(
            container,
            bg=BG_SURFACE,
            padx=8,
            pady=7,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        self.debug_dock.pack(side="bottom", fill="x", pady=(8, 0))

        dbg_head = tk.Frame(self.debug_dock, bg=BG_SURFACE)
        dbg_head.pack(fill="x", pady=(0, 5))
        tk.Label(
            dbg_head,
            text="🩹 支线排障 & 恢复",
            bg=BG_SURFACE,
            fg=FG_TEXT,
            font=(UI_FONT, 9, "bold"),
        ).pack(side="left")
        self.lbl_debug_badge = tk.Label(
            dbg_head,
            text="主线正常",
            bg=BG_SURFACE,
            fg=FG_MUTED,
            font=(UI_FONT, 9),
        )
        self.lbl_debug_badge.pack(side="right")

        self.lbl_debug_guide = tk.Label(
            self.debug_dock,
            text="",
            bg="#131c2e",
            fg=FG_TEXT,
            font=(UI_FONT, 8),
            anchor="w",
            justify="left",
            wraplength=440,
            padx=6,
            pady=4,
        )

        self.dbg_btns = tk.Frame(self.debug_dock, bg=BG_SURFACE)
        self.dbg_btns.pack(fill="x")
        for c in range(3):
            self.dbg_btns.columnconfigure(c, weight=1)

        self.btn_debug_pack = self._mk_btn(
            self.dbg_btns, "🩹 排障包", self.on_copy_debug_pack, bg=BTN_DARK, bold=True, padx=6, pady=5, font_size=9
        )
        self.btn_debug_pack.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self.btn_restore_failed = self._mk_btn(
            self.dbg_btns, "↩ 恢复队列", self.on_restore_failed_queue, bg=BTN_DARK, padx=6, pady=5, font_size=9
        )
        self.btn_restore_failed.grid(row=0, column=1, sticky="ew", padx=2)

        self.btn_clean_added = self._mk_btn(
            self.dbg_btns, "🧹 清理", self.on_clean_added_files, bg=BTN_DARK, padx=6, pady=5, font_size=9
        )
        self.btn_clean_added.grid(row=0, column=2, sticky="ew", padx=(4, 0))

        # === Zone 3: Unified Compact Single-Column Tab Deck ===
        self.notebook = ttk.Notebook(container)
        self.notebook.pack(fill="both", expand=True)

        # Tab 0: Queue + Compact Detail + Aux Tools
        tab_queue = tk.Frame(self.notebook, bg=BG_MAIN)
        self.notebook.add(tab_queue, text="队列 (0)")

        q_head = tk.Frame(tab_queue, bg=BG_MAIN)
        q_head.pack(fill="x", padx=2, pady=(6, 4))
        tk.Label(
            q_head,
            text="待执行流水线 (inbox.json)",
            bg=BG_MAIN,
            fg=FG_MUTED,
            font=(UI_FONT, 9, "bold"),
        ).pack(side="left")
        self.lbl_queue_stats = tk.Label(
            q_head, text="0 阶段 / 0 任务", bg=BG_MAIN, fg=ACCENT_CYAN, font=(UI_FONT, 9)
        )
        self.lbl_queue_stats.pack(side="right")

        list_frame = tk.Frame(tab_queue, bg=BG_INPUT, highlightthickness=1, highlightbackground=BORDER_SUBTLE)
        list_frame.pack(fill="both", expand=True, padx=2)
        sb = ttk.Scrollbar(list_frame, orient="vertical", style="Dark.Vertical.TScrollbar")
        sb.pack(side="right", fill="y", padx=(1, 1), pady=1)
        self.lst_queue = tk.Listbox(
            list_frame,
            bg=BG_INPUT,
            fg=FG_TEXT,
            selectbackground=ACCENT_BLUE,
            selectforeground="#ffffff",
            font=(MONO_FONT, 10),
            relief="flat",
            bd=0,
            highlightthickness=0,
            yscrollcommand=sb.set,
        )
        self.lst_queue.pack(side="left", fill="both", expand=True, padx=5, pady=4)
        sb.config(command=self.lst_queue.yview)
        self.lst_queue.bind("<<ListboxSelect>>", self.on_select_queue_item)

        self.txt_detail = tk.Text(
            tab_queue,
            height=4,
            bg=BG_INPUT,
            fg=FG_MUTED,
            font=(MONO_FONT, 9),
            relief="flat",
            wrap="word",
            padx=6,
            pady=4,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        self.txt_detail.pack(fill="x", padx=2, pady=(6, 6))
        self.txt_detail.config(state="disabled")

        aux_row = tk.Frame(tab_queue, bg=BG_MAIN)
        aux_row.pack(fill="x", padx=2, pady=(0, 2))
        for c in range(4):
            aux_row.columnconfigure(c, weight=1)

        self.btn_run_stage = self._mk_btn(
            aux_row, "▶ 跑选中", self.on_run_selected_stage, bg=BTN_DARK, padx=5, pady=4, font_size=9
        )
        self.btn_run_stage.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self._mk_btn(aux_row, "🔄 刷新", self.refresh_all, bg=BTN_DARK, padx=5, pady=4, font_size=9).grid(
            row=0, column=1, sticky="ew", padx=2
        )
        self._mk_btn(aux_row, "🗑 清空", self.on_clear_queue, bg=BTN_DARK, padx=5, pady=4, font_size=9).grid(
            row=0, column=2, sticky="ew", padx=2
        )
        self._mk_btn(aux_row, "📁 初始化", self.on_init_media_dirs, bg=BTN_DARK, padx=5, pady=4, font_size=9).grid(
            row=0, column=3, sticky="ew", padx=(4, 0)
        )

        # Tab 1: Live Console & latest.md (sleek dark scrollbars)
        tab_live = tk.Frame(self.notebook, bg=BG_MAIN)
        self.notebook.add(tab_live, text="输出 & 摘要")

        v_pane = tk.PanedWindow(tab_live, orient="vertical", bg=BG_MAIN, sashwidth=5, sashrelief="flat")
        v_pane.pack(fill="both", expand=True, padx=2, pady=4)

        f_console = tk.Frame(v_pane, bg=BG_MAIN)
        v_pane.add(f_console, minsize=95)
        tk.Label(
            f_console,
            text="实时输出",
            bg=BG_MAIN,
            fg=FG_MUTED,
            font=(UI_FONT, 9, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 3))
        con_wrap, self.txt_console = self._mk_scrolled_text(f_console, fg="#cbd5e1", font_size=9)
        con_wrap.pack(fill="both", expand=True)

        f_latest = tk.Frame(v_pane, bg=BG_MAIN)
        v_pane.add(f_latest, minsize=110)
        latest_head = tk.Frame(f_latest, bg=BG_MAIN)
        latest_head.pack(fill="x", pady=(4, 3))
        tk.Label(
            latest_head,
            text="执行摘要 (点蓝字打开)",
            bg=BG_MAIN,
            fg=FG_MUTED,
            font=(UI_FONT, 9, "bold"),
        ).pack(side="left")
        self._mk_btn(
            latest_head,
            "打开 md",
            lambda: open_path(runner.LATEST_MD_PATH) if runner.LATEST_MD_PATH.exists() else None,
            bg=BTN_DARK,
            padx=7,
            pady=1,
            font_size=9,
        ).pack(side="right")
        lat_wrap, self.txt_latest = self._mk_scrolled_text(f_latest, fg=FG_TEXT, font_size=9)
        lat_wrap.pack(fill="both", expand=True)

        # Tab 2: Visual Preview
        tab_preview = tk.Frame(self.notebook, bg=BG_MAIN)
        self.notebook.add(tab_preview, text="预览")

        prev_top = tk.Frame(tab_preview, bg=BG_MAIN)
        prev_top.pack(fill="x", padx=2, pady=5)
        self.preview_var = tk.StringVar(value="")
        self.cmb_preview = ttk.Combobox(prev_top, textvariable=self.preview_var, state="readonly", font=(MONO_FONT, 9))
        self.cmb_preview.pack(side="left", padx=(0, 5), fill="x", expand=True)
        self.cmb_preview.bind("<<ComboboxSelected>>", lambda _e: self._render_selected_preview())
        self._mk_btn(prev_top, "打开文件夹", self.on_open_preview_file, bg=BTN_DARK, padx=8, pady=2, font_size=9).pack(
            side="left"
        )

        self.lbl_preview_canvas = tk.Label(
            tab_preview,
            text="暂无预览图像或视频接触表",
            bg=BG_INPUT,
            fg=FG_MUTED,
            font=(UI_FONT, 9),
        )
        self.lbl_preview_canvas.pack(fill="both", expand=True, padx=2, pady=(0, 2))

        # Tab 3: Compact History Ledger
        tab_hist = tk.Frame(self.notebook, bg=BG_MAIN)
        self.notebook.add(tab_hist, text="历史")

        cols = ("time", "id", "status", "elapsed")
        self.tree_hist = ttk.Treeview(tab_hist, columns=cols, show="headings")
        headers = {
            "time": ("时间", 96),
            "id": ("任务 ID", 155),
            "status": ("状态", 78),
            "elapsed": ("耗时", 58),
        }
        for col, (label, width) in headers.items():
            self.tree_hist.heading(col, text=label)
            self.tree_hist.column(col, width=width, anchor="w")

        hsb = ttk.Scrollbar(tab_hist, orient="vertical", command=self.tree_hist.yview, style="Dark.Vertical.TScrollbar")
        self.tree_hist.configure(yscrollcommand=hsb.set)
        self.tree_hist.pack(side="left", fill="both", expand=True, padx=(2, 0), pady=4)
        hsb.pack(side="right", fill="y", padx=(1, 2), pady=4)
        self.tree_hist.bind("<Double-1>", self.on_open_history_log)

    # --- Helpers & Window Chrome ---

    def _set_status(self, msg: str, color: str = FG_MUTED) -> None:
        self.lbl_status.config(text=msg, fg=color)

    def _save_silent_pref(self) -> None:
        self.prefs["silent_unpack"] = bool(self.silent_unpack_var.get())
        runner.save_local_prefs(self.prefs)

    def _save_compact_pref(self) -> None:
        self.prefs["compact_summary_32k"] = bool(self.compact_32k_var.get())
        runner.save_local_prefs(self.prefs)

    def _apply_topmost_state(self) -> None:
        try:
            self.root.attributes("-topmost", self.is_topmost)
        except Exception:
            pass
        if hasattr(self, "btn_topmost"):
            self.btn_topmost.config(
                text="📌 已置顶" if self.is_topmost else "📌 置顶",
                bg=ACCENT_AMBER if self.is_topmost else BTN_DARK,
                fg="#090d16" if self.is_topmost else FG_TEXT,
            )

    def on_toggle_topmost(self) -> None:
        self.is_topmost = not self.is_topmost
        self.prefs["always_on_top"] = self.is_topmost
        runner.save_local_prefs(self.prefs)
        self._apply_topmost_state()
        self._set_status("已置顶" if self.is_topmost else "取消置顶", ACCENT_CYAN)

    def _apply_translucent_state(self) -> None:
        try:
            self.root.attributes("-alpha", ALPHA_TRANSLUCENT if self.is_translucent else 1.0)
        except Exception:
            pass
        if hasattr(self, "btn_translucent"):
            self.btn_translucent.config(
                text="💧 半透" if self.is_translucent else "💧 实色",
                bg="#16324a" if self.is_translucent else BTN_DARK,
                fg=ACCENT_CYAN if self.is_translucent else FG_MUTED,
            )

    def on_toggle_translucent(self) -> None:
        self.is_translucent = not self.is_translucent
        self.prefs["translucent_mode"] = self.is_translucent
        runner.save_local_prefs(self.prefs)
        self._apply_translucent_state()
        self._set_status(
            f"半透 {int(ALPHA_TRANSLUCENT * 100)}%" if self.is_translucent else "100% 不透明",
            ACCENT_CYAN,
        )

    def _add_session_tokens(self, text: str, force_main: bool = False, tag: str = "") -> int:
        if force_main and self.side_branch_mode:
            self.side_branch_mode = False
            self.side_branch_patched = False
            self.side_branch_green = False
        if self.side_branch_mode:
            self._update_token_meter()
            return 0
        digest = hashlib.sha1(f"{tag}\x00{text}".encode("utf-8", errors="replace")).hexdigest()
        if digest in self._counted_token_hashes:
            self._update_token_meter()
            return 0
        self._counted_token_hashes.add(digest)
        delta = runner.estimate_tokens(text)
        self.session_tokens += delta
        self._update_token_meter()
        return delta

    def _update_token_meter(self) -> None:
        if not hasattr(self, "btn_token_meter"):
            return
        k_used = self.session_tokens / 1000.0
        k_cap = max(1, self.token_budget // 1000)
        if self.side_branch_mode:
            fg = "#ffffff"
            bg = "#7c3aed"
            label = f"🩹 支线 ~{k_used:.1f}k"
        else:
            ratio = self.session_tokens / max(1, self.token_budget)
            if ratio >= 0.85:
                fg = "#ffffff"
                bg = ACCENT_RED
                label = f"⚠️ {k_used:.1f}k/{k_cap}k ↺"
            elif ratio >= 0.70:
                fg = "#090d16"
                bg = ACCENT_AMBER
                label = f"📊 {k_used:.1f}k/{k_cap}k ↺"
            else:
                fg = ACCENT_CYAN
                bg = BG_INPUT
                label = f"📊 ~{k_used:.1f}k/{k_cap}k ↺"
        self.btn_token_meter.config(text=label, fg=fg, bg=bg, activebackground=bg, activeforeground=fg)
        self._update_debug_dock_visuals()
        self._update_starter_btn_visuals()

    def _is_fresh_session(self) -> bool:
        return (
            self.session_tokens == 0
            and not self.pipeline.get("stages")
            and not runner.LATEST_MD_PATH.exists()
        )

    def _update_starter_btn_visuals(self) -> None:
        if not hasattr(self, "btn_starter"):
            return
        if self._is_fresh_session():
            self.btn_starter.config(
                text="✨ 开局Prompt",
                bg=ACCENT_AMBER,
                fg="#090d16",
                activebackground="#d97706",
                activeforeground="#090d16",
                font=(UI_FONT, 9, "bold"),
            )
        else:
            self.btn_starter.config(
                text="📖 开局Prompt",
                bg="#12263a",
                fg=ACCENT_CYAN,
                activebackground="#1d3b58",
                activeforeground="#ffffff",
                font=(UI_FONT, 9),
            )

    def _update_debug_dock_visuals(self) -> None:
        if not hasattr(self, "debug_dock"):
            return
        last_failed = bool(self.last_run_result and self.last_run_result.get("overall") == "FAILED")
        has_bk = runner.has_last_failed_pipeline()
        has_queued = bool(self.pipeline.get("stages"))

        border = BORDER_SUBTLE
        badge_txt, badge_fg = "主线正常", FG_MUTED
        guide_txt, guide_bg, guide_fg = "", "#131c2e", FG_TEXT
        dbg_txt, dbg_bg, dbg_fg = "🩹 排障包", BTN_DARK, FG_TEXT
        rst_txt, rst_bg, rst_fg = "↩ 恢复队列", BTN_DARK, FG_TEXT

        if self.side_branch_mode and self.side_branch_green:
            border = ACCENT_GREEN
            badge_txt, badge_fg = "✅ 步骤 ③/3：已跑绿，回主线", ACCENT_GREEN
            guide_txt = "③ 支线修通！点上方「③ 📄 摘要」自动带净改动 Diff 回归主线（试错已抹平）"
            guide_bg, guide_fg = "#0d261e", "#6ee7b7"
            dbg_txt, dbg_bg, dbg_fg = "🩹 排障包", BTN_DARK, FG_MUTED
        elif self.side_branch_mode and self.side_branch_patched and has_bk and not has_queued:
            border = ACCENT_AMBER
            badge_txt, badge_fg = "⚡ 步骤 ②/3：补丁已落盘", ACCENT_AMBER
            guide_txt = "② 点下方「↩ 恢复队列」→ 再点「② ▶ 执行」续跑失败阶段"
            guide_bg, guide_fg = "#271d0b", "#fcd34d"
            dbg_txt, dbg_bg, dbg_fg = "🩹 重拷排障", BTN_DARK, FG_MUTED
            rst_txt, rst_bg, rst_fg = "② ↩ 恢复队列", ACCENT_AMBER, "#090d16"
        elif self.side_branch_mode and self.side_branch_patched and has_queued:
            border = ACCENT_CYAN
            badge_txt, badge_fg = "⚡ 步骤 ②/3：队列已就绪", ACCENT_CYAN
            guide_txt = "② 点上方「② ▶ 执行」跑绿后，再点「③ 📄 摘要」带净 Diff 回主线"
            guide_bg, guide_fg = "#0e2236", "#7dd3fc"
            dbg_txt, dbg_bg, dbg_fg = "🩹 重拷排障", BTN_DARK, FG_MUTED
        elif self.side_branch_mode:
            border = "#8b5cf6"
            badge_txt, badge_fg = "🟣 步骤 ②/3：新窗口修 Bug 中", "#c4b5fd"
            guide_txt = "已冻结主线计数！把排障包贴给新网页窗口，拿到补丁后点「① 📥 解包」"
            guide_bg, guide_fg = "#1c1330", "#ddd6fe"
            dbg_txt, dbg_bg, dbg_fg = "🩹 重拷排障", "#7c3aed", "#ffffff"
            if has_bk:
                rst_bg, rst_fg = "#24324d", ACCENT_AMBER
        elif last_failed:
            border = ACCENT_RED
            badge_txt, badge_fg = "❌ 步骤 ①/3：开支线修 Bug", ACCENT_RED
            guide_txt = "① 点「复制排障包」贴给新窗口修（不污染 32K 主线）→ ② 回来解包续跑 → ③ 带净 Diff 回主线"
            guide_bg, guide_fg = "#2a1215", "#fca5a5"
            dbg_txt, dbg_bg, dbg_fg = "① 🩹 复制排障包", ACCENT_RED, "#ffffff"
            if has_bk:
                rst_bg, rst_fg = "#24324d", ACCENT_AMBER
        elif has_bk:
            border = ACCENT_AMBER
            badge_txt, badge_fg = "⚠️ 有失败断点待恢复", ACCENT_AMBER
            guide_txt = "检测到未完成的失败断点，点「↩ 恢复队列」可从失败阶段直接续跑"
            guide_bg, guide_fg = "#271d0b", "#fcd34d"
            rst_txt, rst_bg, rst_fg = "↩ 恢复队列", ACCENT_AMBER, "#090d16"

        self.debug_dock.config(highlightbackground=border)
        if hasattr(self, "lbl_debug_badge"):
            self.lbl_debug_badge.config(text=badge_txt, fg=badge_fg)
        if hasattr(self, "lbl_debug_guide"):
            if guide_txt:
                self.lbl_debug_guide.config(text=guide_txt, bg=guide_bg, fg=guide_fg)
                if not self.lbl_debug_guide.winfo_ismapped():
                    self.lbl_debug_guide.pack(fill="x", pady=(0, 6), before=self.dbg_btns)
            else:
                if self.lbl_debug_guide.winfo_ismapped():
                    self.lbl_debug_guide.pack_forget()
        if hasattr(self, "btn_debug_pack"):
            self.btn_debug_pack.config(text=dbg_txt, bg=dbg_bg, fg=dbg_fg, activebackground=dbg_bg, activeforeground=dbg_fg)
        if hasattr(self, "btn_restore_failed"):
            self.btn_restore_failed.config(text=rst_txt, bg=rst_bg, fg=rst_fg, activebackground=rst_bg, activeforeground=rst_fg)

    def on_reset_tokens(self) -> None:
        if self.side_branch_mode:
            self.side_branch_mode = False
            self.side_branch_patched = False
            self.side_branch_green = False
            self._update_token_meter()
            self._set_status("已退出支线模式", ACCENT_CYAN)
            return
        self.session_tokens = 0
        self._counted_token_hashes.clear()
        self._update_token_meter()
        self._set_status("Token 计数已清零", ACCENT_CYAN)

    def _save_python_pref(self) -> None:
        default_py = runner.default_python_executable()
        val = self.python_var.get().strip() or default_py
        presets = list(self.prefs.get("python_presets") or [default_py])
        if val not in presets:
            presets.insert(0, val)
        self.prefs["python_presets"] = presets[:12]
        self.prefs["selected_python"] = val
        self.cmb_python["values"] = self.prefs["python_presets"]
        runner.save_local_prefs(self.prefs)

    def _copy_to_clipboard(self, text: str, status_msg: str) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update()
        except Exception:
            pass
        _linux_clipboard_write(text)
        self._set_status(status_msg, ACCENT_CYAN)

    def _set_detail_text(self, text: str) -> None:
        self.txt_detail.config(state="normal")
        self.txt_detail.delete("1.0", "end")
        self.txt_detail.insert("1.0", text)
        self.txt_detail.config(state="disabled")

    def _poll_log_queue(self) -> None:
        try:
            chunks = []
            while True:
                chunks.append(self.log_queue.get_nowait())
        except queue.Empty:
            pass
        if chunks:
            self.txt_console.insert("end", "".join(chunks))
            self.txt_console.see("end")
        self.root.after(80, self._poll_log_queue)

    # --- Refresh Views ---

    def refresh_all(self) -> None:
        self._refresh_queue()
        self._refresh_latest_md()
        self._refresh_history()
        self._refresh_previews()

    def _refresh_queue(self) -> None:
        self.pipeline = runner.load_inbox_pipeline()
        stages = self.pipeline.get("stages", [])
        self.lst_queue.delete(0, "end")
        self.list_entries = []

        total_tasks = 0
        for s_idx, st in enumerate(stages):
            mode = st.get("mode", "serial")
            badge = f"并行×{st.get('max_workers', 3)}" if mode == "parallel" else "串行"
            tasks = st.get("tasks", [])
            total_tasks += len(tasks)
            self.lst_queue.insert("end", f"▸ [阶段 {s_idx + 1}] {st.get('name')} ({badge}, {len(tasks)}项)")
            self.list_entries.append({"kind": "stage", "stage_idx": s_idx, "stage": st})

            for t in tasks:
                t_type = str(t.get("type", "cmd")).lower()
                flags = []
                if t_type == "inspect":
                    flags.append("🔍")
                if t.get("confirm"):
                    flags.append("⚠️")
                if t.get("background"):
                    flags.append("🌙")
                flag_str = f" [{''.join(flags)}]" if flags else ""
                title = t.get("title") or t.get("id") or "untitled"
                self.lst_queue.insert("end", f"   • {title}{flag_str}")
                self.list_entries.append({"kind": "task", "stage_idx": s_idx, "stage": st, "task": t})

        try:
            self.notebook.tab(0, text=f"队列 ({total_tasks})")
        except Exception:
            pass

        status_note = str(self.pipeline.get("status_note") or "").strip()
        if stages and status_note:
            self.lbl_queue_stats.config(text=f"⚠️ 断点: {len(stages)}段/{total_tasks}项", fg=ACCENT_AMBER)
            self._set_detail_text(f"⚠️ {status_note}\n修完脚本直接点「② ▶ 执行」从断点续跑。")
        else:
            self.lbl_queue_stats.config(text=f"{len(stages)} 阶段 / {total_tasks} 任务", fg=ACCENT_CYAN)
        if not stages:
            extra_hint = "\n检测到失败断点，可点下方「↩ 恢复队列」续跑。" if runner.has_last_failed_pipeline() else ""
            if self._is_fresh_session():
                self._set_detail_text(
                    "✨ 新环境就绪：先点上方亮起的「✨ 开局Prompt」发给 AI，再点「① 📥 解包」粘贴回复。" + extra_hint
                )
            else:
                self._set_detail_text(
                    "当前无待执行任务。点「① 📥 解包」粘贴 AI 回复，或点「📖 开局Prompt」重新发开局协议。" + extra_hint
                )
        self._update_starter_btn_visuals()

        if hasattr(self, "btn_restore_failed"):
            has_bk = runner.has_last_failed_pipeline()
            self.btn_restore_failed.config(
                bg=ACCENT_AMBER if has_bk else BTN_DARK,
                fg="#090d16" if has_bk else FG_MUTED,
                state="normal" if has_bk else "disabled",
            )
        if hasattr(self, "btn_clean_added"):
            cnt = len(self.last_added_cleanable)
            self.btn_clean_added.config(
                text=f"🧹 清理({cnt})" if cnt else "🧹 清理",
                bg=ACCENT_AMBER if cnt else BTN_DARK,
                fg="#090d16" if cnt else FG_MUTED,
                state="normal" if cnt else "disabled",
            )
        self._update_debug_dock_visuals()

    def _resolve_link_target(self, raw_token: str) -> Optional[Path]:
        tok = raw_token.strip()
        if not tok or len(tok) > 300:
            return None
        m_ext = re.match(r"^\[(.+?)\]/(.+)$", tok)
        if m_ext:
            cand = (Path(m_ext.group(1)) / m_ext.group(2)).resolve()
            return cand if cand.exists() else None
        p = Path(tok)
        cand = p.resolve() if p.is_absolute() else (runner.ROOT_DIR / p).resolve()
        if cand.exists() and (cand.is_file() or cand.is_dir()):
            return cand
        return None

    def _refresh_latest_md(self) -> None:
        self.txt_latest.delete("1.0", "end")
        for tag in list(self.txt_latest.tag_names()):
            if tag.startswith("filelink_"):
                self.txt_latest.tag_delete(tag)

        if not runner.LATEST_MD_PATH.exists():
            self.txt_latest.insert("1.0", "（尚未运行流水线，运行后在此显示 _board/latest.md）")
            return

        text = runner.LATEST_MD_PATH.read_text(encoding="utf-8", errors="replace")
        self.txt_latest.insert("1.0", text)

        link_idx = 0
        for line_no, line in enumerate(text.splitlines(), 1):
            for m in re.finditer(r"`([^`\n]+)`", line):
                target = self._resolve_link_target(m.group(1))
                if target is None:
                    continue
                tag_name = f"filelink_{link_idx}"
                link_idx += 1
                start_pos = f"{line_no}.{m.start(1)}"
                end_pos = f"{line_no}.{m.end(1)}"
                self.txt_latest.tag_add(tag_name, start_pos, end_pos)
                self.txt_latest.tag_config(tag_name, foreground=ACCENT_CYAN, underline=True)
                self.txt_latest.tag_bind(tag_name, "<Button-1>", lambda _e, p=target: open_path(p))
                self.txt_latest.tag_bind(tag_name, "<Enter>", lambda _e: self.txt_latest.config(cursor="hand2"))
                self.txt_latest.tag_bind(tag_name, "<Leave>", lambda _e: self.txt_latest.config(cursor=""))

    def _refresh_history(self) -> None:
        for row_id in self.tree_hist.get_children():
            self.tree_hist.delete(row_id)
        self._hist_items = runner.load_history(limit=80)
        for idx, item in enumerate(self._hist_items):
            t_short = str(item.get("time", ""))[-8:]
            self.tree_hist.insert(
                "",
                "end",
                iid=str(idx),
                values=(
                    t_short,
                    item.get("id", ""),
                    item.get("status", ""),
                    f"{item.get('elapsed_s', '')}s",
                ),
            )

    def _refresh_previews(self) -> None:
        found: list[str] = []
        if self.last_run_result:
            for p in self.last_run_result.get("previews", []):
                if p not in found:
                    found.append(p)
        if runner.PREVIEWS_DIR.exists():
            for p in sorted(runner.PREVIEWS_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                if p.is_file() and p.suffix.lower() in runner.IMAGE_EXTS:
                    rel = p.relative_to(runner.ROOT_DIR).as_posix()
                    if rel not in found:
                        found.append(rel)
        self.preview_paths = found
        self.cmb_preview["values"] = found
        if found:
            self.preview_var.set(found[0])
            self._render_selected_preview()
        else:
            self.preview_var.set("")
            self._photo_ref = None
            self.lbl_preview_canvas.config(image="", text="暂无预览图像或视频接触表")

    def _render_selected_preview(self) -> None:
        rel = self.preview_var.get().strip()
        if not rel:
            return
        full = (runner.ROOT_DIR / rel).resolve()
        if not full.exists():
            self.lbl_preview_canvas.config(image="", text=f"文件不存在: {rel}")
            return
        try:
            from PIL import Image, ImageTk  # type: ignore

            with Image.open(full) as img:
                img.thumbnail((440, 320))
                self._photo_ref = ImageTk.PhotoImage(img)
            self.lbl_preview_canvas.config(image=self._photo_ref, text="")
        except Exception:
            if full.suffix.lower() in {".png", ".gif"}:
                try:
                    self._photo_ref = tk.PhotoImage(file=str(full))
                    self.lbl_preview_canvas.config(image=self._photo_ref, text="")
                    return
                except Exception:
                    pass
            self._photo_ref = None
            self.lbl_preview_canvas.config(
                image="",
                text=f"已检测到图片: {rel}\n（点击上方「系统打开」查看）",
            )

    # --- Top Bar Handlers ---

    def on_switch_dir(self) -> None:
        if self.is_running:
            messagebox.showwarning("正在执行", "请先等待或停止当前流水线，再切换工作目录。")
            return
        chosen = filedialog.askdirectory(title="选择项目工作目录", initialdir=str(runner.ROOT_DIR))
        if not chosen:
            return
        runner.set_root_dir(chosen)
        self.prefs["last_root"] = str(runner.ROOT_DIR)
        runner.save_local_prefs(self.prefs)
        self.last_run_result = None
        self.last_added_cleanable = []
        self.side_branch_mode = False
        self.sidebranch_baselines = {}
        self.session_tokens = 0
        self._counted_token_hashes.clear()
        self._update_window_title()
        self.refresh_all()
        self._set_status(f"工作区: {runner.ROOT_DIR.name}", ACCENT_CYAN)

    def on_add_python(self) -> None:
        chosen = filedialog.askopenfilename(
            title="选择 Python 可执行文件",
            filetypes=[("Python", "python*.exe python*"), ("All Files", "*.*")],
        )
        if not chosen:
            return
        self.python_var.set(chosen)
        self._save_python_pref()
        self._set_status(f"Python: {Path(chosen).name}", ACCENT_CYAN)

    def on_copy_starter_prompt(self) -> None:
        prompt = runner.build_ai_starter_prompt(python_exe=self.python_var.get().strip() or "python")
        tok = self._add_session_tokens(prompt, force_main=True, tag="starter")
        note = f"(+{tok} tok)" if tok > 0 else "(已计入，不重复累加)"
        self._copy_to_clipboard(prompt, f"已复制开局 Prompt {note}")

    def on_copy_short_feedback(self) -> None:
        diff_cnt = 0
        if self.sidebranch_baselines:
            _, diff_cnt = runner.build_sidebranch_net_diff(self.sidebranch_baselines)
            self.sidebranch_baselines.clear()
        extras: list[str] = []
        if self.last_run_result:
            overall = self.last_run_result["overall"]
            elapsed = self.last_run_result["elapsed_s"]
            if self.last_run_result.get("dumped_context"):
                extras.append("_board/context_dump.md")
            if diff_cnt > 0:
                extras.append("_board/sidebranch_diff.md")
            extra_str = (" 和 " + "、".join(extras)) if extras else ""
            msg = f"跑完了 [{overall}, {elapsed:.2f}s]，请读 _board/latest.md{extra_str}"
        else:
            if runner.CONTEXT_DUMP_PATH.exists():
                extras.append("_board/context_dump.md")
            if diff_cnt > 0:
                extras.append("_board/sidebranch_diff.md")
            extra_str = (" 和 " + "、".join(extras)) if extras else ""
            msg = f"本地执行已完成，请读 _board/latest.md{extra_str}"
        tok = self._add_session_tokens(msg, force_main=True, tag="short")
        diff_note = f" +Diff({diff_cnt})" if diff_cnt else ""
        tok_note = f" (+{tok} tok)" if tok > 0 else " (不重复计数)"
        self._copy_to_clipboard(msg, f"已复制短反馈{tok_note}{diff_note}")

    def on_copy_full_summary(self) -> None:
        diff_md = ""
        diff_cnt = 0
        if self.sidebranch_baselines:
            diff_cap = runner.SIDEBRANCH_DIFF_BUDGET_CHARS if self.compact_32k_var.get() else 20000
            diff_md, diff_cnt = runner.build_sidebranch_net_diff(self.sidebranch_baselines, max_chars=diff_cap)
            self.sidebranch_baselines.clear()
        max_chars = runner.SUMMARY_BUDGET_CHARS_32K if self.compact_32k_var.get() else None
        full_text, was_trunc = runner.build_full_summary_text(
            max_chars=max_chars,
            sidebranch_diff_md=diff_md,
        )
        if full_text is None:
            messagebox.showinfo("暂无摘要", "尚未找到 _board/latest.md，请先执行一次流水线。")
            return
        tok = self._add_session_tokens(full_text, force_main=True, tag="summary")
        tags: list[str] = []
        if diff_cnt > 0:
            tags.append(f"+Diff({diff_cnt})")
        if was_trunc:
            tags.append("32K截断")
        extra_tag = (" " + " ".join(tags)) if tags else ""
        tok_label = f"+{tok} tok" if tok > 0 else "同内容不重复计数"
        self._copy_to_clipboard(full_text, f"已复制摘要 ({tok_label}{extra_tag})")

    def on_copy_debug_pack(self) -> None:
        py_exe = self.python_var.get().strip() or "python"
        pack, note = runner.build_debug_sidequest_pack(
            last_run_result=self.last_run_result,
            python_exe=py_exe,
        )
        if pack is None:
            messagebox.showinfo("无需排障", note)
            return
        self.side_branch_mode = True
        self.side_branch_patched = False
        self.side_branch_green = False
        self._update_token_meter()
        self._update_debug_dock_visuals()
        self._copy_to_clipboard(pack, "🩹 已复制排障包（步骤 ①/3 完成，请贴给新窗口）")

    def on_paste_bundle(self) -> None:
        if self.is_running:
            messagebox.showwarning("正在执行", "当前有任务正在执行，请完成后再解包入队。")
            return
        raw = ""
        try:
            raw = self.root.clipboard_get()
        except Exception:
            raw = _linux_clipboard_read() or ""
        if not raw:
            raw = _linux_clipboard_read() or ""
        if not raw:
            messagebox.showwarning("剪贴板为空", "未读取到剪贴板文本，请先复制 AI 的回复内容。")
            return

        parsed = runner.parse_bundle_text(raw)
        files = parsed.get("files", [])
        patches = parsed.get("patches", [])
        patch_errors = parsed.get("patch_errors", [])
        already_applied = parsed.get("already_applied_patches", [])
        rejected = parsed.get("rejected_paths", [])
        syntax_warnings = parsed.get("syntax_warnings", [])
        non_work_overwrites = parsed.get("non_work_overwrites", [])
        external_cwds = parsed.get("external_cwds", [])
        inbox = parsed.get("inbox")
        inbox_err = parsed.get("inbox_error")

        if not files and not patches and not inbox and not rejected and not inbox_err and not patch_errors and not already_applied:
            messagebox.showinfo(
                "未识别到解包内容",
                "剪贴板中未检测到 <<<BB_FILE>>>、<<<BB_PATCH>>> 或 <<<BB_INBOX>>> 区块，\n"
                "也不是合法的 inbox.json 格式。\n\n"
                "提示：可先点击「📖 开局」发给网页 AI，教会它打包格式。",
            )
            return

        if already_applied and not files and not patches and inbox is None and not rejected and not inbox_err and not patch_errors:
            applied_str = "、".join(already_applied)
            resume_hint = "；可点下方「↩ 恢复队列」续跑" if runner.has_last_failed_pipeline() else ""
            msg = f"ℹ️ 补丁已应用，已跳过 ({applied_str}){resume_hint}"
            self._set_status("ℹ️ 补丁已应用过，已跳过", ACCENT_CYAN)
            self.log_queue.put(f"[Unpack] {msg}\n")
            self.notebook.select(1)
            return

        paste_tok = self._add_session_tokens(raw, tag="paste")
        paste_tok_note = f"约 +{paste_tok} tok" if paste_tok > 0 else "同内容不重复计数"

        summary_lines = [f"目标工作区: {runner.ROOT_DIR}（{paste_tok_note}）", ""]
        if files:
            summary_lines.append(f"将整文件写入 {len(files)} 个文件:")
            for rel, content in files:
                existed = "覆盖" if (runner.ROOT_DIR / rel).exists() else "新建"
                summary_lines.append(f"  - [{existed}] {rel} ({len(content.splitlines())} 行)")
            summary_lines.append("")

        if patches:
            summary_lines.append(f"将局部修补 {len(patches)} 个文件 (<<<BB_PATCH>>>):")
            for pt in patches:
                summary_lines.append(
                    f"  - [补丁] {pt['rel']} ({pt['hunks']} 处替换，+{pt['added']}/-{pt['removed']} 行)"
                )
            summary_lines.append("")

        if patch_errors:
            summary_lines.append(f"⚠️ {len(patch_errors)} 处局部补丁匹配失败（未应用）:")
            for pe in patch_errors:
                summary_lines.append(f"  - [PATCH ERR] {pe}")
            summary_lines.append("")

        if syntax_warnings:
            summary_lines.append(f"⚠️ 语法预检发现 {len(syntax_warnings)} 处异常:")
            for sw in syntax_warnings:
                summary_lines.append(f"  - [SYNTAX] {sw}")
            summary_lines.append("")

        if inbox is not None:
            st_cnt = len(inbox.get("stages", [])) if isinstance(inbox.get("stages"), list) else 1
            old_cnt = len(self.pipeline.get("stages", []))
            overwrite_note = f"（将覆盖旧队列 {old_cnt} 个阶段）" if old_cnt > 0 else ""
            summary_lines.append(f"将更新任务队列: _board/inbox.json（{st_cnt} 个阶段）{overwrite_note}")
            summary_lines.append("")

        if inbox_err:
            summary_lines.append(f"⚠️ inbox JSON 解析错误: {inbox_err}")
            summary_lines.append("")

        if non_work_overwrites:
            summary_lines.append(f"⚠️ 将覆盖 {len(non_work_overwrites)} 个非 work/ 已有文件（需确认）:")
            for ov in non_work_overwrites:
                summary_lines.append(f"  - [OVERWRITE] {ov}")
            summary_lines.append("")

        if external_cwds:
            summary_lines.append(f"⚠️ 队列包含 {len(external_cwds)} 个跨工作区 cwd 任务（需确认）:")
            for ec in external_cwds:
                summary_lines.append(f"  - [EXTERNAL CWD] {ec}")
            summary_lines.append("")

        if rejected:
            summary_lines.append(f"🛡️ 已拦截 {len(rejected)} 个越界或受保护路径:")
            for rp in rejected:
                summary_lines.append(f"  - [BLOCKED] {rp}")
            summary_lines.append("")

        if not files and not patches and inbox is None:
            messagebox.showerror("解包被拦截或无效", "\n".join(summary_lines))
            return

        has_anomalies = bool(
            rejected or syntax_warnings or inbox_err or patch_errors or non_work_overwrites or external_cwds
        )
        if self.silent_unpack_var.get() and not has_anomalies:
            if self.side_branch_mode:
                runner.capture_sidebranch_baselines(parsed, self.sidebranch_baselines)
            written, updated_inbox = runner.apply_parsed_bundle(parsed)
            if self.side_branch_mode and written:
                self.side_branch_patched = True
                self.side_branch_green = False
            self.refresh_all()
            self._update_debug_dock_visuals()
            msg_parts = []
            if patches:
                msg_parts.append(f"补丁{len(patches)}")
            if files:
                msg_parts.append(f"写{len(files)}文件")
            if updated_inbox:
                msg_parts.append("入队")
            if already_applied:
                msg_parts.append(f"跳过{len(already_applied)}")
            if written and not updated_inbox and not self.pipeline.get("stages"):
                self.notebook.select(1)
            elif updated_inbox:
                self.notebook.select(0)
            short_st = "⚡ " + " / ".join(msg_parts)
            self._set_status(short_st, ACCENT_GREEN)
            if written:
                resume_tip = "（可点下方「↩ 恢复队列」续跑）" if (not updated_inbox and runner.has_last_failed_pipeline()) else ""
                self.log_queue.put(f"[Unpack] {short_st} -> {', '.join(written)}{resume_tip}\n")
            return

        summary_lines.append("确认安全写入当前工作区吗？")
        if not messagebox.askyesno("确认解包入队（人工审批）", "\n".join(summary_lines)):
            self._set_status("已取消解包", FG_MUTED)
            return

        if self.side_branch_mode:
            runner.capture_sidebranch_baselines(parsed, self.sidebranch_baselines)
        written, updated_inbox = runner.apply_parsed_bundle(parsed)
        if self.side_branch_mode and written:
            self.side_branch_patched = True
            self.side_branch_green = False
        self.refresh_all()
        self._update_debug_dock_visuals()
        msg_parts = []
        if written:
            msg_parts.append(f"写{len(written)}文件")
        if updated_inbox:
            msg_parts.append("入队")
            self.notebook.select(0)
        short_st = "✓ " + " / ".join(msg_parts)
        self._set_status(short_st, ACCENT_GREEN)
        if written:
            self.log_queue.put(f"[Unpack] {short_st} -> {', '.join(written)}\n")

    # --- Queue & Execution Handlers ---

    def on_select_queue_item(self, _event: Any = None) -> None:
        sel = self.lst_queue.curselection()
        if not sel:
            return
        idx = sel[0]
        if idx >= len(self.list_entries):
            return
        entry = self.list_entries[idx]
        if entry["kind"] == "stage":
            st = entry["stage"]
            mode = st.get("mode", "serial")
            txt = f"阶段: {st.get('name')}\n模式: {mode} (workers={st.get('max_workers', 1)}) | 任务数: {len(st.get('tasks', []))}"
            self._set_detail_text(txt)
        else:
            t = entry["task"]
            t_type = str(t.get("type", "cmd")).lower()
            if t_type == "inspect":
                txt = f"🔍 探针 ({t.get('action', 'list_tree')}) | ID: {t.get('id')}\n路径: {t.get('paths')}"
            else:
                py_exe = str(t.get("python") or self.python_var.get() or "python")
                cmd_preview = str(t.get("command") or "").replace("{python}", py_exe)
                txt = f"ID: {t.get('id')} | cwd: {runner.resolve_task_cwd(t)}\n命令: {cmd_preview}"
            self._set_detail_text(txt)

    def on_run_or_stop(self) -> None:
        if self.is_running:
            self.on_stop_all()
        else:
            self.on_run_all()

    def on_run_all(self) -> None:
        stages = self.pipeline.get("stages", [])
        if not stages:
            messagebox.showinfo("队列为空", "当前 _board/inbox.json 没有待执行任务。")
            return
        self._start_pipeline(stages, remaining_after=[])

    def on_run_selected_stage(self) -> None:
        stages = self.pipeline.get("stages", [])
        if not stages:
            messagebox.showinfo("队列为空", "当前没有待执行阶段。")
            return
        sel = self.lst_queue.curselection()
        if not sel:
            messagebox.showinfo("未选中", "请先在队列列表中选中一个阶段或任务。")
            return
        stage_idx = self.list_entries[sel[0]]["stage_idx"]
        chosen_stage = stages[stage_idx]
        other_stages = [s for i, s in enumerate(stages) if i != stage_idx]
        self._start_pipeline([chosen_stage], remaining_after=other_stages)

    def _start_pipeline(self, stages_to_run: list[dict[str, Any]], remaining_after: list[dict[str, Any]]) -> None:
        if self.is_running:
            messagebox.showwarning("正在执行", "已有流水线在运行中。")
            return
        self._save_python_pref()
        self.is_running = True
        self.stop_event.clear()
        self.proc_holder = {"procs": []}
        self.btn_run_all.config(text="⏹ 停止", bg=ACCENT_RED, activebackground=ACCENT_RED)
        self.btn_run_stage.config(state="disabled")
        self.txt_console.delete("1.0", "end")
        self.notebook.select(1)
        self._set_status("执行中...", ACCENT_AMBER)

        fail_fast = bool(self.pipeline.get("fail_fast", True))
        default_py = self.python_var.get().strip() or "python"

        def gui_confirm(task: dict[str, Any]) -> bool:
            ev = threading.Event()
            holder = {"ok": False}

            def ask() -> None:
                holder["ok"] = messagebox.askyesno(
                    "高风险任务确认",
                    f"任务: {task.get('title', task.get('id'))}\n"
                    f"目录: {runner.resolve_task_cwd(task)}\n"
                    f"命令:\n{task.get('command')}\n\n"
                    "确认执行吗？",
                )
                ev.set()

            self.root.after(0, ask)
            ev.wait()
            return holder["ok"]

        def worker() -> None:
            res = runner.run_pipeline(
                stages_to_run,
                fail_fast=fail_fast,
                default_python=default_py,
                on_output=lambda s: self.log_queue.put(s),
                proc_holder=self.proc_holder,
                stop_event=self.stop_event,
                confirm_cb=gui_confirm,
            )
            final_remaining = res["remaining_stages"] + remaining_after
            if res["overall"] in ("FAILED", "STOPPED") and final_remaining:
                runner.save_last_failed_pipeline(final_remaining, fail_fast=fail_fast, status_note=res.get("status_note", ""))
                runner.save_inbox_pipeline([], fail_fast=fail_fast)
            else:
                runner.save_inbox_pipeline(final_remaining, fail_fast=fail_fast)
                if res["overall"] == "SUCCESS" and not final_remaining:
                    runner.clear_last_failed_pipeline()
            self.root.after(0, lambda: self._on_pipeline_finished(res))

        threading.Thread(target=worker, daemon=True).start()

    def _on_pipeline_finished(self, res: dict[str, Any]) -> None:
        self.is_running = False
        self.last_run_result = res
        self.last_added_cleanable = list(res.get("added_cleanable") or [])
        self.btn_run_all.config(text="② ▶ 执行", bg=ACCENT_GREEN, activebackground=ACCENT_GREEN)
        self.btn_run_stage.config(state="normal")
        self.refresh_all()

        overall = res["overall"]
        elapsed = res["elapsed_s"]
        if self.side_branch_mode:
            self.side_branch_green = (overall == "SUCCESS")
        else:
            self.side_branch_green = False
        color = ACCENT_GREEN if overall == "SUCCESS" else (ACCENT_AMBER if overall == "STOPPED" else ACCENT_RED)
        self._update_debug_dock_visuals()
        self._set_status(f"{overall} ({elapsed:.2f}s)", color)

    def _apply_window_icon(self) -> None:
        try:
            here = Path(__file__).resolve().parent
            if os.name == "nt":
                ico = here / "blackboard.ico"
                if ico.exists():
                    self.root.iconbitmap(default=str(ico))
            else:
                png = here / "blackboard.png"
                if png.exists():
                    self._icon_photo = tk.PhotoImage(file=str(png))
                    self.root.iconphoto(True, self._icon_photo)
        except Exception:
            pass

    def on_close(self) -> None:
        self.stop_event.set()
        for p in list(self.proc_holder.get("procs", [])):
            try:
                runner._kill_proc_tree(p)
            except Exception:
                try:
                    p.terminate()
                except Exception:
                    pass
        try:
            self.root.destroy()
        except Exception:
            pass
        os._exit(0)

    def on_stop_all(self) -> None:
        if not self.is_running:
            return
        self.stop_event.set()
        for proc in list(self.proc_holder.get("procs", [])):
            runner._kill_proc_tree(proc)
        self.log_queue.put("\n[用户手动中止] 正在终止所有子进程...\n")
        self._set_status("正在停止...", ACCENT_RED)

    def on_clear_queue(self) -> None:
        if self.is_running:
            return
        if messagebox.askyesno("清空队列", "确定要清空 _board/inbox.json 中的所有待执行任务吗？"):
            runner.save_inbox_pipeline([], fail_fast=True)
            self.refresh_all()
            self._set_status("已清空队列", FG_MUTED)

    def on_init_media_dirs(self) -> None:
        if self.is_running:
            messagebox.showwarning("正在执行", "请先等待或停止当前流水线，再执行初始化。")
            return
        created = runner.ensure_media_dirs()
        # 清理黑板临时运行状态（保留 in/ work/ out/ 及历史日志 logs/ history.jsonl）
        transient_paths = [
            runner.LATEST_MD_PATH,
            runner.CONTEXT_DUMP_PATH,
            getattr(runner, "SIDEBRANCH_DIFF_PATH", runner.BOARD_DIR / "sidebranch_diff.md"),
        ]
        for p in transient_paths:
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        try:
            runner.clear_last_failed_pipeline()
        except Exception:
            pass
        runner.save_inbox_pipeline([], fail_fast=True)

        self.last_run_result = None
        self.last_added_cleanable = []
        self.side_branch_mode = False
        self.sidebranch_baselines.clear()
        self.session_tokens = 0
        self._counted_token_hashes.clear()
        if hasattr(self, "txt_console"):
            self.txt_console.delete("1.0", "end")

        self.refresh_all()
        self._update_token_meter()
        if created:
            self._set_status(f"已初始化({','.join(created)})，摘要与计数已清零", ACCENT_GREEN)
        else:
            self._set_status("黑板已初始化（摘要、队列与计数已清零）", ACCENT_GREEN)

    def on_restore_failed_queue(self) -> None:
        if self.is_running:
            return
        restored = runner.restore_last_failed_pipeline()
        if restored:
            self.refresh_all()
            self.notebook.select(0)
            self._update_debug_dock_visuals()
            self._set_status(f"已恢复 {restored} 阶段（请点「② ▶ 执行」续跑）", ACCENT_AMBER)
        else:
            messagebox.showinfo("无备份队列", "当前工作区没有可恢复的失败队列备份。")

    def on_clean_added_files(self) -> None:
        if self.is_running or not self.last_added_cleanable:
            return
        preview = "\n".join(f"  - {p}" for p in self.last_added_cleanable[:15])
        if len(self.last_added_cleanable) > 15:
            preview += f"\n  ... 等共 {len(self.last_added_cleanable)} 个文件"
        if not messagebox.askyesno(
            "确认清理本次新增文件",
            f"将仅删除本次执行在 work/ 与 out/ 下新建的 {len(self.last_added_cleanable)} 个文件：\n\n{preview}\n\n确认清理吗？",
        ):
            return
        deleted, errs = runner.cleanup_added_files(self.last_added_cleanable)
        self.last_added_cleanable = []
        self.refresh_all()
        if errs:
            messagebox.showwarning("部分清理失败", "\n".join(errs))
        self._set_status(f"🧹 已清理 {deleted} 文件", ACCENT_GREEN)

    def on_open_preview_file(self) -> None:
        rel = self.preview_var.get().strip()
        target_dir: Path
        if rel:
            full = (runner.ROOT_DIR / rel).resolve()
            previews_dir = (runner.BOARD_DIR / "previews").resolve()
            out_dir = (runner.ROOT_DIR / "out").resolve()
            try:
                in_previews = full.is_relative_to(previews_dir)
            except Exception:
                in_previews = str(full).startswith(str(previews_dir))
            if in_previews and out_dir.exists():
                target_dir = out_dir
            elif full.exists():
                target_dir = full.parent if full.is_file() else full
            else:
                target_dir = out_dir if out_dir.exists() else runner.ROOT_DIR
        else:
            out_dir = (runner.ROOT_DIR / "out").resolve()
            target_dir = out_dir if out_dir.exists() else runner.ROOT_DIR
        open_path(target_dir)

    def on_open_history_log(self, _event: Any = None) -> None:
        sel = self.tree_hist.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx < len(self._hist_items):
            log_rel = self._hist_items[idx].get("log")
            if log_rel:
                full = (runner.ROOT_DIR / log_rel).resolve()
                if full.exists():
                    open_path(full)


def main() -> None:
    set_win_app_id()
    enable_win_hidpi()
    parser = argparse.ArgumentParser(description=f"Local Blackboard GUI {APP_VERSION}")
    parser.add_argument("--root", type=str, default=None, help="Initial workspace root directory")
    args = parser.parse_args()

    initial_root = Path(args.root).resolve() if args.root else None
    tk_root = tk.Tk(className="TwinTub")
    apply_linux_hidpi(tk_root)
    resolve_platform_fonts(tk_root)
    BlackboardGUI(tk_root, initial_root=initial_root)
    tk_root.mainloop()


if __name__ == "__main__":
    main()
