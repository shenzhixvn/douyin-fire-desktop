"""
抖音自动续火花 - 桌面管理面板（Modern UI）

功能（与旧版一致）：
- 好友 / 群聊的添加、删除、表情修改，保存到 config.json
- 查看最近一次运行结果（成功 / 失败 / 发送数 / 错误）与当日已发记录
- 扫码登录、Dry Run、正式运行、停止、打开日志目录

界面：侧边导航 + 数据卡片 + 深色主题，纯 tkinter 实现（无额外依赖，打包不受影响）。
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk, messagebox, font as tkfont

import panel_store as ps

APP_VERSION = "1.5.0"


def get_app_dir() -> Path:
    """应用根目录：兼容源码运行与 PyInstaller 打包后的 exe。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent.resolve()
    return Path(__file__).resolve().parent


APP_DIR = get_app_dir()
os.chdir(APP_DIR)
(APP_DIR / "artifacts").mkdir(exist_ok=True)

CONFIG_PATH = APP_DIR / "config.json"
RESULT_PATH = APP_DIR / "artifacts" / "result.json"
HISTORY_PATH = APP_DIR / "artifacts" / "history.json"
LOG_PATH = APP_DIR / "artifacts" / "run.log"

# 登录态 / 配置 / 日志统一基于产物目录绝对路径，避免工作目录漂移导致读写不一致。
os.environ.setdefault("DOUYIN_STORAGE_STATE", str(APP_DIR / "storage-state.json"))
os.environ.setdefault("TASK_CONFIG", str(CONFIG_PATH))
os.environ.setdefault("ARTIFACTS_DIR", str(APP_DIR / "artifacts"))

# 浏览器目录：优先产物目录自带的 ms-playwright；否则回退本机默认缓存，
# 避免打包后 Playwright 把驱动包内的 .local-browsers 当成浏览器目录而找不到 Chromium。
_bundled = APP_DIR / "ms-playwright"
if _bundled.is_dir():
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_bundled)
else:
    _local_cache = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "ms-playwright"
    if _local_cache.is_dir():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_local_cache)

class Theme:
    """深/浅两套配色，set_mode() 在运行时切换。"""

    ACCENT = "#FE2C55"
    ACCENT_HOVER = "#FF4A6B"
    ACCENT_PRESS = "#DF1F45"
    font = "Segoe UI"
    mono = "Consolas"
    mode = "dark"

    DARK = {
        "BG": "#0E1014", "SIDEBAR": "#12151B", "CARD": "#171B22",
        "CARD_2": "#1D222B", "CARD_3": "#232934", "BORDER": "#242A34",
        "TEXT": "#EDEFF3", "TEXT_SUB": "#98A2B3", "MUTED": "#6B7480",
        "CYAN": "#25F4EE", "OK": "#3DDC84", "WARN": "#FFB020", "ERR": "#FF5B62",
        "CONSOLE_BG": "#0A0C10", "CONSOLE_FG": "#C7D0DC",
    }
    LIGHT = {
        "BG": "#F4F6F9", "SIDEBAR": "#FFFFFF", "CARD": "#FFFFFF",
        "CARD_2": "#F1F3F7", "CARD_3": "#E7EBF1", "BORDER": "#E2E6ED",
        "TEXT": "#161A21", "TEXT_SUB": "#57606E", "MUTED": "#8A93A2",
        "CYAN": "#0E8C8D", "OK": "#169C57", "WARN": "#B26B00", "ERR": "#D93A45",
        # 控制台在浅色下也保持深色终端，观感更稳。
        "CONSOLE_BG": "#12161D", "CONSOLE_FG": "#D5DDE8",
    }

    @classmethod
    def set_mode(cls, mode: str) -> None:
        cls.mode = "light" if mode == "light" else "dark"
        for key, value in getattr(cls, cls.mode.upper()).items():
            setattr(cls, key, value)

    @classmethod
    def button_kinds(cls) -> dict:
        dark = cls.mode == "dark"
        return {
            "primary":  {"fill": cls.ACCENT, "hover": cls.ACCENT_HOVER, "press": cls.ACCENT_PRESS,
                         "text": "#FFFFFF", "border": ""},
            "secondary": {"fill": cls.CARD_2, "hover": cls.CARD_3, "press": cls.CARD_2,
                          "text": cls.TEXT, "border": cls.BORDER},
            "ghost":    {"fill": None, "hover": cls.CARD_2, "press": cls.CARD_3,
                         "text": cls.TEXT_SUB, "border": ""},
            "danger":   {"fill": "#2A161B" if dark else "#FDECEF",
                         "hover": "#3A1C23" if dark else "#FBE0E4",
                         "press": "#241318" if dark else "#F6D2D7",
                         "text": cls.ERR, "border": "#43222A" if dark else "#F6D2D7"},
            "cyan":     {"fill": "#0E2C2C" if dark else "#E4F6F6",
                         "hover": "#123636" if dark else "#D5F1F1",
                         "press": "#0B2525" if dark else "#C7ECEC",
                         "text": cls.CYAN, "border": "#1B4646" if dark else "#C7ECEC"},
        }


Theme.set_mode("dark")


STATUS_COLORS = {
    "success": Theme.OK,
    "failed": Theme.ERR,
    "skipped": Theme.MUTED,
    "duplicate": Theme.MUTED,
    "unknown": Theme.MUTED,
}

STATUS_LABEL = {
    "success": "成功",
    "failed": "失败",
    "skipped": "跳过",
    "duplicate": "跳过",
    "unknown": "—",
}

TYPE_LABEL = {"sticker": "表情", "text": "文字", "image": "图片"}


# ════════════════════════════════════════════════════════════════════
#  主题与基础控件
# ════════════════════════════════════════════════════════════════════
def pick_family(root: tk.Misc, candidates: list[str]) -> str:
    available = {f.lower() for f in tkfont.families(root)}
    for name in candidates:
        if name.lower() in available:
            return name
    return "TkDefaultFont"


def round_points(x1: float, y1: float, x2: float, y2: float, r: float) -> list[float]:
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


class RoundedButton(tk.Canvas):
    """自绘圆角按钮：支持 hover / press / disabled，纯 Canvas 无需第三方库。"""

    def __init__(self, master, text: str, command=None, kind: str = "secondary",
                 width: int | None = None, height: int = 38, radius: int = 12,
                 padx: int = 18, font=None, bg: str | None = None):
        kinds = Theme.button_kinds()
        self._palette = dict(kinds.get(kind, kinds["secondary"]))
        base_bg = bg or self._parent_bg(master)
        self._palette["fill"] = self._palette["fill"] or base_bg

        self._font = font or (Theme.font, 10, "bold")
        self._command = command
        self._enabled = True
        self._hover = False

        if width is None:
            measured = tkfont.Font(root=master, font=self._font).measure(text)
            width = max(88, measured + padx * 2)

        super().__init__(master, width=width, height=height, bg=base_bg,
                         highlightthickness=0, bd=0, takefocus=0)
        self._text = text
        self._ch = height
        self._cw = width

        self._shape = self.create_polygon(
            round_points(0.5, 0.5, width - 0.5, height - 0.5, radius),
            smooth=True, splinesteps=24,
            fill=self._palette["fill"],
            outline=self._palette["border"] or self._palette["fill"],
            width=1,
        )
        self._label = self.create_text(width / 2, height / 2, text=text,
                                       fill=self._palette["text"], font=self._font)

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    @staticmethod
    def _parent_bg(master) -> str:
        try:
            return master.cget("bg")
        except tk.TclError:
            return Theme.BG

    # ── 交互 ──
    def _paint(self, color: str) -> None:
        self.itemconfigure(self._shape, fill=color)
        border = self._palette["border"] if color == self._palette["fill"] else color
        self.itemconfigure(self._shape, outline=border or color)

    def _on_enter(self, _e=None):
        self._hover = True
        if self._enabled:
            self._paint(self._palette["hover"])
            self.configure(cursor="hand2")

    def _on_leave(self, _e=None):
        self._hover = False
        self._paint(self._palette["fill"])
        self.configure(cursor="")

    def _on_press(self, _e=None):
        if self._enabled:
            self._paint(self._palette["press"])

    def _on_release(self, event=None):
        if not self._enabled:
            return
        inside = event is None or (0 <= event.x <= self._cw and 0 <= event.y <= self._ch)
        self._paint(self._palette["hover"] if (inside and self._hover) else self._palette["fill"])
        if inside and self._command is not None:
            self._command()

    def set_text(self, text: str) -> None:
        self._text = text
        self.itemconfigure(self._label, text=text)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self._paint(self._palette["fill"] if enabled else Theme.CARD)
        self.itemconfigure(self._label,
                           fill=self._palette["text"] if enabled else Theme.MUTED)


class Card(tk.Frame):
    """带 1px 描边的卡片容器。"""

    def __init__(self, master, bg: str | None = None, border: str | None = None, **kw):
        super().__init__(master, bg=bg or Theme.CARD,
                         highlightbackground=border or Theme.BORDER,
                         highlightcolor=border or Theme.BORDER,
                         highlightthickness=1, bd=0, **kw)


class NavItem(tk.Canvas):
    """侧边导航项：左对齐图标 + 文案，选中态高亮。"""

    def __init__(self, master, text: str, command=None, height: int = 44,
                 width: int = 184, font=None, bg: str | None = None):
        base_bg = bg or Theme.SIDEBAR
        super().__init__(master, width=width, height=height, bg=base_bg,
                         highlightthickness=0, bd=0, takefocus=0)
        self._cw, self._ch = width, height
        self._command = command
        self._font = font or (Theme.font, 10)
        self._active = False
        self._shape = self.create_polygon(
            round_points(0.5, 0.5, width - 0.5, height - 0.5, 10),
            smooth=True, fill=bg, outline=bg,
        )
        self._bar = self.create_polygon(
            round_points(0.5, 12, 3.5, height - 12, 2), smooth=True, fill=bg,
        )
        self._label = self.create_text(18, height / 2, text=text, anchor="w",
                                       fill=Theme.TEXT_SUB, font=self._font)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", lambda e: self._command and self._command())

    def _on_enter(self, _e=None):
        if not self._active:
            self.itemconfigure(self._shape, fill=Theme.CARD)
            self.itemconfigure(self._label, fill=Theme.TEXT)
        self.configure(cursor="hand2")

    def _on_leave(self, _e=None):
        if not self._active:
            self.itemconfigure(self._shape, fill=Theme.SIDEBAR)
            self.itemconfigure(self._label, fill=Theme.TEXT_SUB)
        self.configure(cursor="")

    def set_active(self, active: bool) -> None:
        self._active = active
        if active:
            self.itemconfigure(self._shape, fill=Theme.CARD_2)
            self.itemconfigure(self._label, fill=Theme.TEXT)
            self.itemconfigure(self._bar, fill=Theme.ACCENT)
        else:
            self.itemconfigure(self._shape, fill=Theme.SIDEBAR)
            self.itemconfigure(self._label, fill=Theme.TEXT_SUB)
            self.itemconfigure(self._bar, fill=Theme.SIDEBAR)


class StatCard(Card):
    """概览数字卡片。"""

    def __init__(self, master, caption: str, value: str = "—", accent: str = Theme.ACCENT):
        super().__init__(master)
        inner = tk.Frame(self, bg=Theme.CARD)
        inner.pack(fill=tk.BOTH, expand=True, padx=14, pady=12)

        tk.Frame(inner, bg=accent, width=28, height=3).pack(anchor="w")
        self._value = tk.Label(inner, text=value, bg=Theme.CARD, fg=Theme.TEXT,
                               font=(Theme.font, 19, "bold"), anchor="w")
        self._value.pack(anchor="w", pady=(8, 0))
        tk.Label(inner, text=caption, bg=Theme.CARD, fg=Theme.MUTED,
                 font=(Theme.font, 9), anchor="w").pack(anchor="w")

    def set_value(self, value: str, color: str | None = None) -> None:
        self._value.configure(text=str(value), fg=color or Theme.TEXT)


def styled_entry(master, textvariable=None, width: int = 8, font=None, justify="center") -> tk.Entry:
    return tk.Entry(
        master, textvariable=textvariable, width=width,
        bg=Theme.CARD_2, fg=Theme.TEXT, insertbackground=Theme.TEXT,
        relief="flat", justify=justify, font=font or (Theme.font, 10),
        highlightthickness=1, highlightbackground=Theme.BORDER,
        highlightcolor=Theme.ACCENT, bd=0,
    )


# ════════════════════════════════════════════════════════════════════
#  主面板
# ════════════════════════════════════════════════════════════════════
class DouyinPanel:
    def __init__(self, root: tk.Tk):
        self.root = root
        Theme.font = pick_family(root, [
            "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC",
            "Source Han Sans SC", "Noto Sans CJK SC",
            "WenQuanYi Micro Hei", "Segoe UI", "Arial",
        ])
        Theme.mono = pick_family(root, ["Cascadia Mono", "Consolas", "JetBrains Mono",
                                        "DejaVu Sans Mono", "Courier New"])

        self.root.title("抖音自动续火花 · 管理面板")
        self._load_theme_pref()
        self.root.configure(bg=Theme.BG)
        self.root.geometry("1080x720")
        self.root.minsize(960, 640)
        self._center_window(1080, 720)

        self.data = ps.PanelData()
        self._dirty = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._worker: threading.Thread | None = None
        self._task: asyncio.Future | None = None
        self._running_label: str | None = None

        self._init_styles()
        self._build_ui()
        self.refresh()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── 主题 ──────────────────────────────────────────────────────────
    THEME_PREF_PATH = APP_DIR / "ui.json"

    def _load_theme_pref(self) -> None:
        try:
            raw = json.loads(self.THEME_PREF_PATH.read_text(encoding="utf-8"))
            Theme.set_mode(str(raw.get("theme", "dark")))
        except (OSError, json.JSONDecodeError, ValueError):
            Theme.set_mode("dark")

    def _save_theme_pref(self) -> None:
        try:
            self.THEME_PREF_PATH.write_text(
                json.dumps({"theme": Theme.mode}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def _toggle_theme(self) -> None:
        Theme.set_mode("light" if Theme.mode == "dark" else "dark")
        self._save_theme_pref()
        self._rebuild_ui()

    def _rebuild_ui(self) -> None:
        """切换主题后整体重建（控件颜色在创建时绑定，重建最干净）。"""
        for child in self.root.winfo_children():
            child.destroy()
        self.root.configure(bg=Theme.BG)
        self._init_styles()
        self._build_ui()
        self._render()

    # ── 基础 ──────────────────────────────────────────────────────────
    def _center_window(self, w: int, h: int) -> None:
        try:
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        except tk.TclError:
            pass

    def _init_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("Modern.Treeview",
                        background=Theme.CARD, fieldbackground=Theme.CARD,
                        foreground=Theme.TEXT, rowheight=36, borderwidth=0,
                        font=(Theme.font, 10))
        style.layout("Modern.Treeview", [("Modern.Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Modern.Treeview.Heading",
                        background=Theme.CARD, foreground=Theme.MUTED,
                        font=(Theme.font, 9, "bold"), relief="flat", borderwidth=0,
                        padding=(6, 9))
        style.map("Modern.Treeview.Heading", background=[("active", Theme.CARD_2)])
        style.map("Modern.Treeview",
                  background=[("selected", "#2C3341")],
                  foreground=[("selected", Theme.TEXT)])

        style.configure("Modern.Vertical.TScrollbar",
                        background=Theme.CARD_3, troughcolor=Theme.CARD,
                        bordercolor=Theme.CARD, arrowcolor=Theme.MUTED,
                        relief="flat", borderwidth=0, width=10)
        style.map("Modern.Vertical.TScrollbar",
                  background=[("active", "#323A47")])

        style.configure("Modern.Horizontal.TProgressbar",
                        troughcolor=Theme.CARD, background=Theme.ACCENT,
                        bordercolor=Theme.CARD, lightcolor=Theme.ACCENT,
                        darkcolor=Theme.ACCENT, thickness=4, borderwidth=0)

        style.configure("Modern.TCombobox",
                        fieldbackground=Theme.CARD_2, background=Theme.CARD_2,
                        foreground=Theme.TEXT, arrowcolor=Theme.TEXT_SUB,
                        bordercolor=Theme.BORDER, lightcolor=Theme.BORDER,
                        darkcolor=Theme.BORDER, padding=4)
        style.map("Modern.TCombobox",
                  fieldbackground=[("readonly", Theme.CARD_2)],
                  foreground=[("readonly", Theme.TEXT)])
        self.root.option_add("*TCombobox*Listbox.background", Theme.CARD_2)
        self.root.option_add("*TCombobox*Listbox.foreground", Theme.TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", Theme.ACCENT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")

        style.configure("Modern.TCheckbutton",
                        background=Theme.CARD, foreground=Theme.TEXT,
                        focuscolor=Theme.CARD, font=(Theme.font, 10))
        style.map("Modern.TCheckbutton",
                  background=[("active", Theme.CARD)],
                  foreground=[("disabled", Theme.MUTED)])

    # ── 界面构建 ──────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        self.root.grid_rowconfigure(0, weight=1)
        self.root.grid_columnconfigure(1, weight=1)

        self._build_sidebar()

        main = tk.Frame(self.root, bg=Theme.BG)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_rowconfigure(1, weight=1)
        main.grid_columnconfigure(0, weight=1)

        self._build_header(main)
        self._build_pages(main)
        self._build_actionbar(main)

        self.progress = ttk.Progressbar(self.root, mode="indeterminate",
                                        style="Modern.Horizontal.TProgressbar")
        self.progress.place(relx=0, rely=1.0, anchor="sw", relwidth=1.0)

        self._show_page("friends")

    def _build_sidebar(self) -> None:
        bar = tk.Frame(self.root, bg=Theme.SIDEBAR, width=216)
        bar.grid(row=0, column=0, sticky="nsew")
        bar.grid_propagate(False)
        bar.grid_rowconfigure(2, weight=1)

        # Logo
        logo = tk.Frame(bar, bg=Theme.SIDEBAR)
        logo.grid(row=0, column=0, sticky="ew", padx=18, pady=(22, 6))
        tk.Label(logo, text="🔥", bg=Theme.SIDEBAR, fg=Theme.TEXT,
                 font=(Theme.font, 16)).pack(side=tk.LEFT)
        txt = tk.Frame(logo, bg=Theme.SIDEBAR)
        txt.pack(side=tk.LEFT, padx=(8, 0))
        tk.Label(txt, text="续火花", bg=Theme.SIDEBAR, fg=Theme.TEXT,
                 font=(Theme.font, 13, "bold"), anchor="w").pack(anchor="w")
        tk.Label(txt, text="DOUYIN AUTO FIRE", bg=Theme.SIDEBAR, fg=Theme.MUTED,
                 font=(Theme.mono, 7), anchor="w").pack(anchor="w")

        tk.Frame(bar, bg=Theme.BORDER, height=1).grid(row=1, column=0, sticky="ew",
                                                      padx=16, pady=(14, 14))

        # 导航
        nav = tk.Frame(bar, bg=Theme.SIDEBAR)
        nav.grid(row=2, column=0, sticky="nsew", padx=16)
        self.nav_items: dict[str, NavItem] = {}
        for key, text in (("friends", "👥   好友名单"),
                          ("log", "📜   运行日志"),
                          ("help", "💡   使用说明")):
            item = NavItem(nav, text, command=lambda k=key: self._show_page(k))
            item.pack(fill=tk.X, pady=2)
            self.nav_items[key] = item

        # 主题切换
        theme_row = tk.Frame(bar, bg=Theme.SIDEBAR)
        theme_row.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 6))
        RoundedButton(theme_row, "☀️   浅色模式" if Theme.mode == "dark" else "🌙   深色模式",
                      kind="ghost", height=34, width=184, radius=10,
                      font=(Theme.font, 9),
                      command=self._toggle_theme).pack(fill=tk.X)

        # 底部状态
        foot = tk.Frame(bar, bg=Theme.SIDEBAR)
        foot.grid(row=4, column=0, sticky="ew", padx=18, pady=(6, 18))
        self.side_dot = tk.Label(foot, text="●", bg=Theme.SIDEBAR, fg=Theme.MUTED,
                                 font=(Theme.font, 10))
        self.side_dot.pack(side=tk.LEFT)
        self.side_status = tk.Label(foot, text="未登录", bg=Theme.SIDEBAR,
                                    fg=Theme.TEXT_SUB, font=(Theme.font, 9), anchor="w")
        self.side_status.pack(side=tk.LEFT, padx=(6, 0))
        tk.Label(foot, text=f"v{APP_VERSION}", bg=Theme.SIDEBAR, fg=Theme.MUTED,
                 font=(Theme.mono, 8)).pack(side=tk.RIGHT)

    def _build_header(self, main: tk.Frame) -> None:
        head = tk.Frame(main, bg=Theme.BG)
        head.grid(row=0, column=0, sticky="ew", padx=24, pady=(22, 12))

        titles = tk.Frame(head, bg=Theme.BG)
        titles.pack(side=tk.LEFT)
        self.page_title = tk.Label(titles, text="好友名单", bg=Theme.BG, fg=Theme.TEXT,
                                   font=(Theme.font, 17, "bold"), anchor="w")
        self.page_title.pack(anchor="w")
        self.page_sub = tk.Label(titles, text="", bg=Theme.BG, fg=Theme.MUTED,
                                 font=(Theme.font, 9), anchor="w")
        self.page_sub.pack(anchor="w", pady=(3, 0))

        right = tk.Frame(head, bg=Theme.BG)
        right.pack(side=tk.RIGHT)
        self.header_status = tk.Label(right, text="⚠️ 未登录", bg=Theme.CARD_2,
                                      fg=Theme.TEXT_SUB, font=(Theme.font, 9, "bold"),
                                      padx=12, pady=6)
        self.header_status.pack(side=tk.LEFT, padx=(0, 10))
        RoundedButton(right, "🔄  刷新", command=self._guard(self.refresh, "刷新"),
                      kind="secondary", height=34, radius=10, padx=14,
                      font=(Theme.font, 9, "bold")).pack(side=tk.LEFT)

    def _build_pages(self, main: tk.Frame) -> None:
        self.pages: dict[str, tk.Frame] = {}
        container = tk.Frame(main, bg=Theme.BG)
        container.grid(row=1, column=0, sticky="nsew", padx=24)
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)

        self.pages["friends"] = self._build_friends_page(container)
        self.pages["log"] = self._build_log_page(container)
        self.pages["help"] = self._build_help_page(container)

        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")

    # ── 页面 1：好友名单 ──────────────────────────────────────────────
    def _build_friends_page(self, parent: tk.Frame) -> tk.Frame:
        page = tk.Frame(parent, bg=Theme.BG)

        # 概览卡片
        stats = tk.Frame(page, bg=Theme.BG)
        stats.pack(fill=tk.X)
        for i in range(4):
            stats.grid_columnconfigure(i, weight=1, uniform="stat")

        self.card_total = StatCard(stats, "名单人数", "0", Theme.ACCENT)
        self.card_success = StatCard(stats, "上次成功", "0", Theme.OK)
        self.card_failed = StatCard(stats, "上次失败", "0", Theme.ERR)
        self.card_today = StatCard(stats, "今日已发", "0", Theme.CYAN)
        for i, card in enumerate((self.card_total, self.card_success,
                                  self.card_failed, self.card_today)):
            card.grid(row=0, column=i, sticky="nsew",
                      padx=(0 if i == 0 else 8, 0 if i == 3 else 0))

        # 列表卡片
        body = Card(page)
        body.pack(fill=tk.BOTH, expand=True, pady=(12, 0))

        toolbar = tk.Frame(body, bg=Theme.CARD)
        toolbar.pack(fill=tk.X, padx=14, pady=(12, 6))
        tk.Label(toolbar, text="发送对象", bg=Theme.CARD, fg=Theme.TEXT,
                 font=(Theme.font, 11, "bold")).pack(side=tk.LEFT)
        self.list_hint = tk.Label(toolbar, text="", bg=Theme.CARD, fg=Theme.MUTED,
                                  font=(Theme.font, 9))
        self.list_hint.pack(side=tk.LEFT, padx=(8, 0), pady=(2, 0))

        add_btn = RoundedButton(toolbar, "➕  添加", kind="primary", height=32, radius=9,
                                padx=13, font=(Theme.font, 9, "bold"),
                                command=self._guard(self.add_entry, "添加好友"))
        add_btn.pack(side=tk.RIGHT, padx=(6, 0))

        for text, fn, label in (
            ("📋  拉取名单", self.fetch_friends, "拉取名单"),
            ("✏️  修改", self.edit_entry, "修改表情"),
            ("🗑  删除", self.remove_entries, "删除选中"),
        ):
            RoundedButton(toolbar, text, kind="secondary", height=32, radius=9, padx=12,
                          font=(Theme.font, 9),
                          command=self._guard(fn, label)).pack(side=tk.RIGHT, padx=(6, 0))

        # 底部：间隔设置（先 pack 到底部，避免被表格挤出可视区）
        footer = tk.Frame(body, bg=Theme.CARD)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=14, pady=(10, 12))

        tk.Label(footer, text="发送间隔", bg=Theme.CARD, fg=Theme.TEXT_SUB,
                 font=(Theme.font, 9)).pack(side=tk.LEFT)
        self.interval_min = tk.StringVar(value="60")
        self.interval_max = tk.StringVar(value="60")
        styled_entry(footer, self.interval_min, width=5).pack(side=tk.LEFT, padx=(8, 0), ipady=3)
        tk.Label(footer, text="~", bg=Theme.CARD, fg=Theme.MUTED,
                 font=(Theme.font, 9)).pack(side=tk.LEFT, padx=6)
        styled_entry(footer, self.interval_max, width=5).pack(side=tk.LEFT, ipady=3)
        tk.Label(footer, text="秒", bg=Theme.CARD, fg=Theme.MUTED,
                 font=(Theme.font, 9)).pack(side=tk.LEFT, padx=(6, 0))

        table = tk.Frame(body, bg=Theme.CARD)
        table.pack(fill=tk.BOTH, expand=True, padx=14)

        columns = ("name", "sticker", "mtype", "status", "sent", "today", "error")
        self.tree = ttk.Treeview(table, columns=columns, show="headings",
                                 selectmode="extended", style="Modern.Treeview")
        headings = {
            "name": ("昵称 / 群聊", 165, tk.W),
            "sticker": ("表情 / 内容", 120, tk.W),
            "mtype": ("类型", 60, tk.CENTER),
            "status": ("最近状态", 85, tk.CENTER),
            "sent": ("发送数", 65, tk.CENTER),
            "today": ("今日", 60, tk.CENTER),
            "error": ("错误信息", 190, tk.W),
        }
        for col, (text, width, anchor) in headings.items():
            self.tree.heading(col, text=text, anchor=anchor)
            self.tree.column(col, width=width, minwidth=50, anchor=anchor,
                             stretch=col in ("error", "name"))
        self.tree.tag_configure("success", foreground=Theme.OK)
        self.tree.tag_configure("failed", foreground=Theme.ERR)
        self.tree.tag_configure("gray", foreground=Theme.MUTED)

        vsb = ttk.Scrollbar(table, orient=tk.VERTICAL, command=self.tree.yview,
                            style="Modern.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        return page

    # ── 页面 2：运行日志 ──────────────────────────────────────────────
    def _build_log_page(self, parent: tk.Frame) -> tk.Frame:
        page = tk.Frame(parent, bg=Theme.BG)

        summary_card = Card(page)
        summary_card.pack(fill=tk.X)
        inner = tk.Frame(summary_card, bg=Theme.CARD)
        inner.pack(fill=tk.X, padx=16, pady=14)
        tk.Label(inner, text="最近一次运行", bg=Theme.CARD, fg=Theme.MUTED,
                 font=(Theme.font, 9)).pack(anchor="w")
        self.summary_label = tk.Label(inner, text="暂无记录", bg=Theme.CARD, fg=Theme.TEXT,
                                      font=(Theme.font, 12, "bold"), anchor="w")
        self.summary_label.pack(anchor="w", pady=(4, 0))
        self.yesterday_label = tk.Label(inner, text="", bg=Theme.CARD, fg=Theme.MUTED,
                                        font=(Theme.font, 9), anchor="w")
        self.yesterday_label.pack(anchor="w", pady=(4, 0))

        console_card = Card(page)
        console_card.pack(fill=tk.BOTH, expand=True, pady=(12, 0))

        bar = tk.Frame(console_card, bg=Theme.CARD)
        bar.pack(fill=tk.X, padx=16, pady=(12, 6))
        tk.Label(bar, text="运行日志", bg=Theme.CARD, fg=Theme.TEXT,
                 font=(Theme.font, 11, "bold")).pack(side=tk.LEFT)
        tk.Label(bar, text="artifacts/run.log", bg=Theme.CARD, fg=Theme.MUTED,
                 font=(Theme.mono, 8)).pack(side=tk.LEFT, padx=(8, 0), pady=(3, 0))
        RoundedButton(bar, "📂  日志目录", kind="ghost", height=30, radius=9, padx=10,
                      font=(Theme.font, 9),
                      command=self._guard(self.open_logs, "日志目录")).pack(side=tk.RIGHT)

        wrap = tk.Frame(console_card, bg=Theme.CARD)
        wrap.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 14))

        self.log_text = tk.Text(
            wrap, bg=Theme.CONSOLE_BG, fg=Theme.CONSOLE_FG, insertbackground=Theme.CONSOLE_FG,
            font=(Theme.mono, 9), relief="flat", bd=0, wrap="none",
            padx=12, pady=10, selectbackground="#2C3341", highlightthickness=0,
        )
        vsb = ttk.Scrollbar(wrap, orient=tk.VERTICAL, command=self.log_text.yview,
                            style="Modern.Vertical.TScrollbar")
        self.log_text.configure(yscrollcommand=vsb.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.log_text.tag_configure("err", foreground=Theme.ERR)
        self.log_text.tag_configure("ok", foreground=Theme.OK)
        self.log_text.tag_configure("sep", foreground=Theme.CYAN)
        self.log_text.configure(state=tk.DISABLED)

        return page

    # ── 页面 3：使用说明 ──────────────────────────────────────────────
    def _build_help_page(self, parent: tk.Frame) -> tk.Frame:
        page = tk.Frame(parent, bg=Theme.BG)

        card = Card(page)
        card.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(card, bg=Theme.CARD)
        inner.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(inner, text="三步开始使用", bg=Theme.CARD, fg=Theme.TEXT,
                 font=(Theme.font, 13, "bold")).pack(anchor="w")

        steps = [
            ("1", "扫码登录", "点击「📱 扫码登录」，在弹出的浏览器里用抖音 App 扫码，完成后会生成 storage-state.json。"),
            ("2", "准备名单", "点「📋 拉取名单」从当前账号的会话列表勾选好友，或手动「➕ 添加」，再按需修改表情。"),
            ("3", "先测试再正式", "先跑「🧪 Dry Run」确认能找到每个好友且不真正发送，没问题再点「🚀 正式运行」。"),
        ]
        for num, title, desc in steps:
            row = tk.Frame(inner, bg=Theme.CARD)
            row.pack(fill=tk.X, pady=(14, 0))
            badge = tk.Canvas(row, width=26, height=26, bg=Theme.CARD,
                              highlightthickness=0)
            badge.create_oval(1, 1, 25, 25, fill="#2A161B", outline=Theme.ACCENT, width=1)
            badge.create_text(13, 13, text=num, fill=Theme.ACCENT,
                              font=(Theme.font, 9, "bold"))
            badge.pack(side=tk.LEFT, anchor="n")
            box = tk.Frame(row, bg=Theme.CARD)
            box.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 0))
            tk.Label(box, text=title, bg=Theme.CARD, fg=Theme.TEXT,
                     font=(Theme.font, 10, "bold"), anchor="w").pack(anchor="w")
            tk.Label(box, text=desc, bg=Theme.CARD, fg=Theme.TEXT_SUB,
                     font=(Theme.font, 9), anchor="w", justify="left",
                     wraplength=560).pack(anchor="w", pady=(3, 0))

        tk.Frame(inner, bg=Theme.BORDER, height=1).pack(fill=tk.X, pady=18)

        tips = [
            "• 登录凭证（storage-state.json）与 config.json 都在程序目录下，请勿外传。",
            "• 失败时可到「运行日志」页查看错误；结果与截图保存在 artifacts/ 目录。",
            "• 间隔建议 60 秒以上，频率过高更容易触发抖音风控。",
        ]
        for tip in tips:
            tk.Label(inner, text=tip, bg=Theme.CARD, fg=Theme.MUTED,
                     font=(Theme.font, 9), anchor="w", justify="left").pack(anchor="w", pady=2)

        return page

    # ── 底部操作栏 ────────────────────────────────────────────────────
    def _build_actionbar(self, main: tk.Frame) -> None:
        wrap = tk.Frame(main, bg=Theme.BG)
        wrap.grid(row=2, column=0, sticky="ew", padx=24, pady=(12, 16))

        card = Card(wrap)
        card.pack(fill=tk.X)
        bar = tk.Frame(card, bg=Theme.CARD)
        bar.pack(fill=tk.X, padx=14, pady=10)

        self.btn_login = RoundedButton(bar, "📱  扫码登录", kind="secondary", height=38,
                                       command=self._guard(self.do_login, "扫码登录"))
        self.btn_login.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_dry = RoundedButton(bar, "🧪  Dry Run", kind="cyan", height=38,
                                     command=self._guard(self.do_dry_run, "Dry Run"))
        self.btn_dry.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_stop = RoundedButton(bar, "🛑  停止", kind="danger", height=38,
                                      command=self._guard(self.stop_process, "停止"))
        self.btn_stop.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_save = RoundedButton(bar, "💾  保存配置", kind="secondary", height=38,
                                      command=self._guard(self.save_entries, "保存配置"))
        self.btn_save.pack(side=tk.LEFT)
        self.btn_save.set_enabled(False)

        self.btn_run = RoundedButton(bar, "🚀  正式运行", kind="primary", height=38,
                                     padx=22, font=(Theme.font, 10, "bold"),
                                     command=self._guard(self.do_run, "正式运行"))
        self.btn_run.pack(side=tk.RIGHT)
        RoundedButton(bar, "📂  日志目录", kind="ghost", height=38,
                      command=self._guard(self.open_logs, "日志目录")).pack(side=tk.RIGHT, padx=(0, 8))

    # ── 页面切换 ──────────────────────────────────────────────────────
    PAGE_META = {
        "friends": ("好友名单", "管理要续火花的好友 / 群聊，与每个对象的发送内容"),
        "log": ("运行日志", "最近一次运行结果与实时日志输出"),
        "help": ("使用说明", "第一次使用按这三步走"),
    }

    def _show_page(self, key: str) -> None:
        page = self.pages.get(key)
        if page is None:
            return
        page.tkraise()
        for k, item in self.nav_items.items():
            item.set_active(k == key)
        title, sub = self.PAGE_META[key]
        self.page_title.configure(text=title)
        self.page_sub.configure(text=sub)

    # ── 数据刷新 ──────────────────────────────────────────────────────
    def refresh(self) -> None:
        """刷新按钮：若存在未保存修改，先确认。"""
        if getattr(self, "_dirty", False) and not messagebox.askyesno(
                "提示", "当前有未保存的修改，刷新会丢弃它们。\n仍要继续吗？"):
            return
        self._reload()

    def _reload(self) -> None:
        """从磁盘重新读取配置，再整体重绘。"""
        self.data = ps.load_config(CONFIG_PATH)
        self._dirty = False
        self.interval_min.set(str(self.data.interval_min))
        self.interval_max.set(str(self.data.interval_max))
        self._render()

    def _render(self) -> None:
        """只按内存中的数据重绘（编辑后不会把未保存的修改冲掉）。"""
        results = ps.load_last_result(RESULT_PATH)
        summary = ps.load_result_summary(RESULT_PATH)
        today_sent = ps.load_today_sent(HISTORY_PATH, self.data.raw.get("task_id", "daily-streak"),
                                        self.data.raw.get("timezone", "Asia/Shanghai"))
        yesterday = ps.load_day_summary(HISTORY_PATH, self.data.raw.get("task_id", "daily-streak"),
                                        self.data.raw.get("timezone", "Asia/Shanghai"), day_offset=1)

        self.tree.delete(*self.tree.get_children())
        for i, entry in enumerate(self.data.entries):
            res = results[i] if i < len(results) else {}
            status = res.get("status", "unknown")
            sent = res.get("sent", 0)
            error = res.get("error") or ""
            tag = status if status in STATUS_COLORS else "gray"
            today = "✅" if entry.name in today_sent else ""
            self.tree.insert(
                "", tk.END,
                values=(entry.name, entry.sticker, TYPE_LABEL.get(entry.msg_type, entry.msg_type),
                        STATUS_LABEL.get(status, status), sent, today, error),
                tags=(tag,),
            )

        finished = summary["finished_at"] or "暂无记录"
        self.summary_label.configure(
            text=f"{finished}　·　共 {summary['total']} 个　·　成功 {summary['success']}　"
                 f"·　失败 {summary['failed']}"
        )

        if yesterday["total"] == 0:
            self.yesterday_label.configure(text="昨日：无运行记录", fg=Theme.MUTED)
        else:
            yd = yesterday["date"][5:]  # MM-DD
            y_fail = yesterday["failed"]
            color = Theme.OK if y_fail == 0 else Theme.ERR
            self.yesterday_label.configure(
                text=f"昨日（{yd}）：成功 {yesterday['success']}　·　未成功 {y_fail}",
                fg=color,
            )

        self.card_total.set_value(len(self.data.entries))
        self.card_success.set_value(summary["success"], Theme.OK)
        self.card_failed.set_value(summary["failed"], Theme.ERR)
        self.card_today.set_value(len(today_sent), Theme.CYAN)
        hint = f"共 {len(self.data.entries)} 个对象"
        dirty = getattr(self, "_dirty", False)
        if dirty:
            hint += "　·　有未保存修改"
        self.list_hint.configure(text=hint,
                                 fg=Theme.WARN if dirty else Theme.MUTED)

        if dirty:
            self.btn_save.set_text("💾  保存修改")
            self.btn_save.set_enabled(True)
        else:
            self.btn_save.set_text("💾  保存配置")
            self.btn_save.set_enabled(False)

        login_ok = (APP_DIR / "storage-state.json").exists()
        self.header_status.configure(
            text=f"✅ 已登录 · {len(self.data.entries)} 人" if login_ok
            else f"⚠️ 未登录 · {len(self.data.entries)} 人",
            fg=Theme.OK if login_ok else Theme.WARN,
        )
        self.side_dot.configure(fg=Theme.OK if login_ok else Theme.MUTED)
        self.side_status.configure(text="已登录" if login_ok else "未登录")

        self._show_log_tail()

    def _show_log_tail(self) -> None:
        self._set_log(ps.read_log_tail(LOG_PATH, 200))

    # ── 表格操作 ───────────────────────────────────────────────────────
    def _guard(self, fn, label: str = "操作"):
        """按钮回调统一兜底：出错弹框并写日志，不再静默无反应。"""
        def wrapped(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception as exc:
                self._append_log(f"❌ {label} 失败: {type(exc).__name__}: {exc}")
                messagebox.showerror(label, f"{type(exc).__name__}: {exc}")
        return wrapped

    def _selected_indexes(self) -> list[int]:
        ids = self.tree.selection()
        return [self.tree.index(i) for i in ids]

    def add_entry(self) -> None:
        name, sticker, ok = self._ask_entry("添加好友", "", ps.KNOWN_STICKERS)
        if not ok:
            return
        if not name.strip():
            messagebox.showwarning("提示", "昵称不能为空")
            return
        if any(e.name == name.strip() for e in self.data.entries):
            messagebox.showwarning("提示", "该昵称已存在")
            return
        self.data.entries.append(ps.Entry(name=name.strip(), sticker=sticker.strip(), msg_type="sticker"))
        self._dirty = True
        self._render()

    def edit_entry(self) -> None:
        indexes = self._selected_indexes()
        if len(indexes) != 1:
            messagebox.showinfo("提示", "请先选中要修改的一条")
            return
        idx = indexes[0]
        entry = self.data.entries[idx]
        name, sticker, ok = self._ask_entry("修改表情", entry.sticker, ps.KNOWN_STICKERS, entry.name)
        if not ok:
            return
        if not name.strip():
            messagebox.showwarning("提示", "昵称不能为空")
            return
        entry.name = name.strip()
        entry.sticker = sticker.strip()
        entry.msg_type = "sticker"
        self._dirty = True
        self._render()

    def remove_entries(self) -> None:
        indexes = sorted(self._selected_indexes(), reverse=True)
        if not indexes:
            messagebox.showinfo("提示", "请先选中要删除的条目")
            return
        if not messagebox.askyesno("确认", f"确定删除选中的 {len(indexes)} 条吗？"):
            return
        for idx in indexes:
            del self.data.entries[idx]
        self._dirty = True
        self._render()

    def save_entries(self) -> None:
        if not self.data.entries:
            messagebox.showwarning("提示", "至少需要保留一个发送对象")
            return
        try:
            self.data.interval_min = int(self.interval_min.get())
            self.data.interval_max = int(self.interval_max.get())
        except ValueError:
            messagebox.showwarning("提示", "间隔必须是数字")
            return
        if self.data.interval_min < 0 or self.data.interval_max < self.data.interval_min:
            messagebox.showwarning("提示", "间隔需满足 0 ≤ min ≤ max")
            return
        for e in self.data.entries:
            if not e.name.strip():
                messagebox.showwarning("提示", "存在空昵称，请先完善")
                return
            if e.msg_type == "sticker" and not e.sticker.strip():
                messagebox.showwarning("提示", f"「{e.name}」未填写表情")
                return
        ps.save_config(CONFIG_PATH, self.data)
        messagebox.showinfo("完成", "配置已保存")
        self._reload()

    # ── 弹窗（统一样式） ──────────────────────────────────────────────
    def _dialog(self, title: str, width: int, height: int) -> tk.Toplevel:
        dlg = tk.Toplevel(self.root, bg=Theme.CARD)
        dlg.title(title)
        dlg.transient(self.root)
        dlg.resizable(False, False)
        dlg.configure(bg=Theme.CARD)
        self.root.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - height) // 3
        dlg.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        return dlg

    def _ask_entry(self, title: str, sticker: str, values: list[str], name: str = "") -> tuple[str, str, bool]:
        dialog = self._dialog(title, 420, 250)
        result = {"name": name, "sticker": sticker, "ok": False}

        tk.Label(dialog, text=title, bg=Theme.CARD, fg=Theme.TEXT,
                 font=(Theme.font, 13, "bold")).pack(anchor="w", padx=22, pady=(18, 0))
        tk.Frame(dialog, bg=Theme.BORDER, height=1).pack(fill=tk.X, padx=22, pady=(12, 0))

        form = tk.Frame(dialog, bg=Theme.CARD)
        form.pack(fill=tk.X, padx=22, pady=16)
        form.grid_columnconfigure(1, weight=1)

        tk.Label(form, text="昵称 / 群聊", bg=Theme.CARD, fg=Theme.TEXT_SUB,
                 font=(Theme.font, 9)).grid(row=0, column=0, sticky="w", pady=6)
        name_var = tk.StringVar(value=name)
        styled_entry(form, name_var, width=24, justify="left").grid(
            row=0, column=1, sticky="ew", padx=(12, 0), pady=6, ipady=4)

        tk.Label(form, text="表情", bg=Theme.CARD, fg=Theme.TEXT_SUB,
                 font=(Theme.font, 9)).grid(row=1, column=0, sticky="w", pady=6)
        sticker_var = tk.StringVar(value=sticker)
        combo = ttk.Combobox(form, textvariable=sticker_var, values=values,
                             width=22, style="Modern.TCombobox")
        combo.grid(row=1, column=1, sticky="ew", padx=(12, 0), pady=6, ipady=2)

        actions = tk.Frame(dialog, bg=Theme.CARD)
        actions.pack(fill=tk.X, padx=22, pady=(0, 18))

        def confirm():
            result["name"] = name_var.get()
            result["sticker"] = sticker_var.get()
            result["ok"] = True
            dialog.destroy()

        RoundedButton(actions, "确定", kind="primary", height=36, width=110,
                      command=confirm).pack(side=tk.RIGHT)
        RoundedButton(actions, "取消", kind="secondary", height=36, width=110,
                      command=dialog.destroy).pack(side=tk.RIGHT, padx=(0, 8))

        dialog.bind("<Return>", lambda _: confirm())
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()
        name_var.set(name)
        self.root.wait_window(dialog)
        return result["name"], result["sticker"], result["ok"]

    # ── 进程内异步任务（不再派生 exe 子进程，避免打包后弹控制台） ──────
    def _set_log(self, text: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        for line in text.splitlines():
            self._insert_log_line(line + "\n")
        self.log_text.configure(state=tk.DISABLED)
        self.log_text.see(tk.END)

    def _insert_log_line(self, line: str) -> None:
        tag = ()
        if "❌" in line or "失败" in line or "Error" in line:
            tag = ("err",)
        elif "✅" in line or "成功" in line:
            tag = ("ok",)
        elif line.startswith("──"):
            tag = ("sep",)
        self.log_text.insert(tk.END, line, tag)

    def _append_log(self, text: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self._insert_log_line(text + "\n")
        self.log_text.configure(state=tk.DISABLED)
        self.log_text.see(tk.END)
        self.root.update_idletasks()

    def _ensure_loop(self) -> None:
        if self._loop is not None:
            return

        def runner() -> None:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_forever()

        self._worker = threading.Thread(target=runner, daemon=True)
        self._worker.start()
        while self._loop is None:
            threading.Event().wait(0.02)

    def _submit(self, coro, label: str) -> None:
        try:
            if self._task is not None and not self._task.done():
                messagebox.showwarning("提示", "已有任务正在运行，请先停止")
                coro.close()
                return
            self._ensure_loop()
            self._show_page("log")
            self._set_log(f"── 开始: {label} ──")
            self.progress.start(12)
            self._running_label = label
            self._task = asyncio.run_coroutine_threadsafe(coro, self._loop)
            self._task.add_done_callback(lambda f: self.root.after(0, self._on_task_done, f))
        except Exception as exc:
            self.progress.stop()
            self._running_label = None
            self._append_log(f"❌ 启动 {label} 失败: {type(exc).__name__}: {exc}")
            messagebox.showerror(f"启动{label}失败", f"{type(exc).__name__}: {exc}")

    def _on_task_done(self, fut: asyncio.Future) -> None:
        self.progress.stop()
        label = self._running_label or "任务"
        if fut.cancelled():
            status = "已停止"
        else:
            exc = fut.exception()
            if exc is None:
                status = "✅ 成功"
            else:
                status = f"❌ {type(exc).__name__}: {exc}"
                self._append_log(status)
        self._append_log(f"── 结束: {label} {status} ──")
        self._task = None
        self._running_label = None
        self._reload()

    def _on_close(self) -> None:
        if getattr(self, "_dirty", False) and not messagebox.askyesno(
                "提示", "有未保存的修改，确定退出吗？"):
            return
        self.root.destroy()

    def stop_process(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            self._append_log("── 已请求停止，等待任务退出 ──")
            self.progress.stop()
        else:
            messagebox.showinfo("提示", "当前没有运行中的任务")

    def do_login(self) -> None:
        from app.login import login
        self._submit(login(), "扫码登录")

    def do_dry_run(self) -> None:
        from app.main import run as backend_run
        self._submit(backend_run(dry_run=True), "Dry Run 测试")

    def do_run(self) -> None:
        if not messagebox.askyesno("确认", "确认要正式发送表情吗？\n建议先运行 Dry Run 测试。"):
            return
        from app.main import run as backend_run
        self._submit(backend_run(dry_run=False), "正式运行")

    # ── 拉取会话名单并勾选加入 ────────────────────────────────────────
    def fetch_friends(self) -> None:
        from app.chat_list import list_conversations

        self._ensure_loop()
        self._show_page("log")
        self._set_log("── 开始: 拉取会话名单 ──")
        self.progress.start(12)
        self._running_label = "拉取名单"

        async def wrap() -> list[str]:
            return await list_conversations()

        self._task = asyncio.run_coroutine_threadsafe(wrap(), self._loop)
        self._task.add_done_callback(lambda f: self.root.after(0, self._on_fetched, f))

    def _on_fetched(self, fut: asyncio.Future) -> None:
        self.progress.stop()
        self._task = None
        self._running_label = None
        if fut.cancelled():
            return
        exc = fut.exception()
        if exc is not None:
            messagebox.showerror("拉取失败", f"{type(exc).__name__}: {exc}")
            self.refresh()
            return
        names = fut.result() or []
        if not names:
            messagebox.showinfo("提示", "未读取到会话列表，可稍后重试")
            self.refresh()
            return
        self._pick_friends(names)

    def _pick_friends(self, names: list[str]) -> None:
        existing = {e.name for e in self.data.entries}
        dialog = self._dialog("选择要加入的好友 / 群聊", 460, 560)

        tk.Label(dialog, text="选择要加入的好友 / 群聊", bg=Theme.CARD, fg=Theme.TEXT,
                 font=(Theme.font, 13, "bold")).pack(anchor="w", padx=20, pady=(16, 2))
        tk.Label(dialog, text="已在名单中的对象不会重复添加", bg=Theme.CARD, fg=Theme.MUTED,
                 font=(Theme.font, 9)).pack(anchor="w", padx=20, pady=(0, 10))

        body = tk.Frame(dialog, bg=Theme.CARD)
        body.pack(fill=tk.BOTH, expand=True, padx=20)
        canvas = tk.Canvas(body, bg=Theme.CARD, highlightthickness=0)
        vsb = ttk.Scrollbar(body, orient=tk.VERTICAL, command=canvas.yview,
                            style="Modern.Vertical.TScrollbar")
        inner = tk.Frame(canvas, bg=Theme.CARD)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor=tk.NW)
        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        checks: list[tuple[tk.BooleanVar, str]] = []
        for name in names:
            var = tk.BooleanVar(value=False)
            already = name in existing
            text = name + ("（已在名单）" if already else "")
            ttk.Checkbutton(inner, text=text, variable=var, style="Modern.TCheckbutton",
                            state=tk.DISABLED if already else tk.NORMAL).pack(
                anchor="w", padx=8, pady=3
            )
            checks.append((var, name))

        actions = tk.Frame(dialog, bg=Theme.CARD)
        actions.pack(fill=tk.X, padx=20, pady=14)

        def confirm() -> None:
            added = 0
            for var, name in checks:
                if var.get() and name not in existing:
                    self.data.entries.append(ps.Entry(name=name, sticker="续火花", msg_type="sticker"))
                    added += 1
            dialog.destroy()
            self._dirty = True
            self._render()
            self._show_page("friends")
            messagebox.showinfo("完成", f"已加入 {added} 个对象，请在列表中按需修改表情并保存。")

        RoundedButton(actions, "加入选中", kind="primary", height=36, width=120,
                      command=confirm).pack(side=tk.RIGHT)
        RoundedButton(actions, "取消", kind="secondary", height=36, width=100,
                      command=dialog.destroy).pack(side=tk.RIGHT, padx=(0, 8))
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()

    def open_logs(self) -> None:
        log_dir = APP_DIR / "artifacts"
        log_dir.mkdir(exist_ok=True)
        if os.name == "nt":
            os.startfile(str(log_dir))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(log_dir)])


def _selfcheck() -> int:
    """打包后自检：在产物进程内验证模块导入、Playwright 驱动与浏览器可启动。

    结果写入 artifacts/selfcheck.log，供无控制台环境排查。
    """
    import asyncio
    import traceback

    log = APP_DIR / "artifacts" / "selfcheck.log"
    log.parent.mkdir(exist_ok=True)
    lines: list[str] = []

    def w(msg: str) -> None:
        lines.append(msg)

    try:
        w("[1/4] 导入业务模块...")
        from app.login import login  # noqa: F401
        from app.chat_list import list_conversations  # noqa: F401
        from app.main import run  # noqa: F401
        import panel_store  # noqa: F401
        w("  导入 OK: app.login / app.chat_list / app.main / panel_store")

        async def probe() -> None:
            w("[2/4] 启动 Playwright driver...")
            from playwright.async_api import async_playwright
            pw = await async_playwright().start()
            w("  driver OK")
            w("[3/4] 启动 Chromium...")
            browser = await pw.chromium.launch(headless=True)
            w("  浏览器 OK")
            w("[4/4] 关闭...")
            await browser.close()
            await pw.stop()

        asyncio.run(probe())
        w("SELFCHECK_OK")
        code = 0
    except Exception:
        w("SELFCHECK_FAIL\n" + traceback.format_exc())
        code = 1

    log.write_text("\n".join(lines), encoding="utf-8")
    return code


def _run_once() -> int:
    """无界面单次运行（供 Windows 任务计划 / 定时任务调用 exe 使用）。

    输出写入 artifacts/task.log，与 run-task.bat 保持一致；
    其他参数（如 --dry-run）原样透传给底层 CLI。
    """
    import datetime
    import traceback

    log = APP_DIR / "artifacts" / "task.log"
    log.parent.mkdir(exist_ok=True)

    forwarded = [a for a in sys.argv if a not in ("--run", "--once")]
    saved_argv = list(sys.argv)
    sys.argv = forwarded

    with log.open("a", encoding="utf-8") as fh:
        saved_out, saved_err = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = fh
        code = 1
        try:
            stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            print(f"\n===== {stamp} 定时运行开始 =====", flush=True)
            from app.cli import run_cli
            code = run_cli()
            stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            print(f"===== {stamp} 结束，退出码 {code} =====", flush=True)
        except Exception:
            traceback.print_exc()
        finally:
            sys.stdout, sys.stderr = saved_out, saved_err
            sys.argv = saved_argv
    return code


def main() -> None:
    if "--selfcheck" in sys.argv:
        raise SystemExit(_selfcheck())
    if "--run" in sys.argv or "--once" in sys.argv:
        raise SystemExit(_run_once())
    root = tk.Tk()
    DouyinPanel(root)
    root.mainloop()


if __name__ == "__main__":
    main()
