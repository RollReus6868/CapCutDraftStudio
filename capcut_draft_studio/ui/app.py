"""CapCut Draft Studio — giao diện chính (sidebar + trang nội dung)."""
from __future__ import annotations

import os
import queue
import re
import sys
import threading
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .. import capcut_export, cid_clips, render, updater
from ..capcut_engine import build
from ..config import (detect_capcut_drafts, load_channel_settings, load_json,
                      save_channel_settings, save_json)
from ..inserts import parse_scene_list
from ..media import BuildError, Cancelled, capcut_running, scan_assets, validate
from ..models import Settings
from ..presets import PresetStore, RecentStore
from ..subtitles import build_srt
from . import pages
from .theme import DEFAULT_THEME, THEMES, Theme
from .widgets import (GradientButton, GradientDivider, IconTile, LogView, NavItem, RoundBox,
                      gradient_text)

APP_NAME = "CapCut Draft Studio"
APP_VERSION = "0.10.4"

NAV = [
    ("dashboard", "Tổng quan"),
    ("settings", "Cài đặt"),
    ("render", "Render video"),
    ("cid", "Claim CID"),
    ("presets", "Preset kênh"),
    ("guide", "Hướng dẫn"),
]


def app_dir() -> Path:
    """Thư mục chứa tool — hoạt động cả khi đã đóng gói PyInstaller."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        # macOS: .app/Contents/MacOS/<exe> -> ghi dữ liệu cạnh file .app
        if sys.platform == "darwin" and exe.parent.name == "MacOS":
            return exe.parents[3] if len(exe.parents) >= 4 else exe.parent
        return exe.parent
    return Path(__file__).resolve().parent.parent.parent


def bundled_dir() -> Path:
    """Thư mục chứa dữ liệu đi kèm (assets) khi chạy từ bản đóng gói."""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) if base else app_dir()


APP_SLUG = "CapCutDraftStudio"


def user_data_dir() -> Path:
    """Thư mục dữ liệu riêng của người dùng, luôn ghi được."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return Path(base) / APP_SLUG
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_SLUG
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_SLUG


def _is_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def data_dir() -> Path:
    """Nơi ghi cấu hình, preset, assets người dùng thêm vào.

    Bản cài đặt nằm trong `C:\\Program Files` (hoặc `/Applications`) là thư mục
    CHỈ ĐỌC với tài khoản thường — ghi vào đó là app chết ngay lúc khởi động.
    Nên: thư mục cài ghi được (bản portable, chạy từ mã nguồn) thì dùng luôn cho
    tiện; không ghi được thì chuyển sang thư mục dữ liệu riêng của người dùng.
    """
    base = app_dir()
    if _is_writable(base):
        return base
    target = user_data_dir()
    if _is_writable(target):
        return target
    # Máy bị khoá chặt tới mức cả thư mục người dùng cũng không ghi được:
    # thà dùng thư mục tạm còn hơn để app chết lúc khởi động.
    import tempfile
    fallback = Path(tempfile.gettempdir()) / APP_SLUG
    try:
        fallback.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return fallback


def _ensure_assets(dst_root: Path) -> None:
    """Bung assets đi kèm ra thư mục dữ liệu trong lần chạy đầu tiên.

    Nhờ vậy người dùng có thể copy thêm SFX / style vào thư mục assets mà
    vẫn giữ được sau khi tắt app (thư mục tạm _MEIPASS bị xóa khi thoát).
    """
    src = bundled_dir() / "assets"
    dst = dst_root / "assets"
    if src == dst or not src.is_dir():
        return
    import shutil
    for sub in ("sfx-library", "sub-styles"):
        target = dst / sub
        if target.exists():
            continue
        source = src / sub
        try:
            if source.is_dir():
                shutil.copytree(source, target)
            else:
                target.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    for name in ("icon.ico", "icon.png"):
        icon = src / name
        if icon.is_file() and not (dst / name).is_file():
            try:
                dst.mkdir(parents=True, exist_ok=True)
                shutil.copy2(icon, dst / name)
            except OSError:
                pass


APP_DIR = app_dir()          # nơi đặt file chạy (có thể chỉ đọc)
DATA_DIR = data_dir()        # nơi ghi dữ liệu (luôn ghi được)
_ensure_assets(DATA_DIR)

CONFIG = DATA_DIR / "tool-config.json"
RECENT = DATA_DIR / "recent-projects.json"
PRESET_DIR = DATA_DIR / "presets"
SFX_LIBRARY = DATA_DIR / "assets" / "sfx-library"
SUB_STYLES = DATA_DIR / "assets" / "sub-styles"
DOWNLOADS = DATA_DIR / "updates"

STR_DEFAULTS = {
    "input_dir": "", "channel_dir": "", "draft_name": "my-video", "capcut_drafts": "",
    "fps": 30, "aspect": "landscape", "image_anim": "variety", "subtitle_source": "auto",
    "subtitle_file": "", "excel_sheet": "", "excel_script_col": "", "excel_scene_col": "",
    "subtitle_style": "", "transition_type": "叠化", "logo_path": "", "claim_path": "",
    "bgm_dir": "", "voice_vol": 3.16, "bgm_body_vol": 0.18, "crossfade_sec": 1.5,
    "logo_x": 0.949, "logo_y": -0.91, "logo_scale": 0.09, "min_speed": 0.75,
    "trans_dur": 0.47, "claim_dur": 1.1, "sub_max_words": 12,
    "bgm_intro_vol_high": 1.0, "bgm_intro_vol_low": 0.56, "bgm_intro_high_dur": 12.0,
    "bgm_intro_max_dur": 59.0,
    # --- 0.4.0 ---
    "scene_gap": 0.4, "gap_mode": "smart", "gap_short_mul": 0.5,
    "gap_long_mul": 1.6, "video_vol": 1.0,
    "sub_shadow_alpha": 0.9, "sub_shadow_distance": 5.0,
    "render_engine": "ffmpeg", "render_res": "source", "render_fps": 0,
    "render_crf": 20, "render_preset": "medium", "render_codec": "h264",
    "render_hw": "auto", "render_audio_kbps": 192, "render_out_dir": "",
    # --- 0.5.2 ---
    "intro_path": "", "outro_path": "",
    # --- 0.5.6 ---
    "visual_zoom": 102, "bgm_order": "number",
    # --- 0.5.7 ---
    "cid_dir": "", "cid_vol": 1.0,
    # --- 0.5.8 ---
    "qr_path": "", "qr_x": 0.84, "qr_y": -0.74, "qr_scale": 0.135, "qr_dur": 5.0,
    # --- 0.5.9 ---
    "intro_img_dur": 5.0, "ad_path": "", "ad_after": "",
    # --- 0.6.0: đồ họa chữ ---
    "overlay_file": "", "overlay_accent": "#C9A45C", "overlay_stamp": "#B3261E",
    "overlay_box_alpha": 0.8, "overlay_scale": 1.0,
    # --- 0.7.4 ---
    "overlay_quote_lead": 0.75,
    # --- 0.8.0 ---
    "overlay_pack": "file",
    # --- 0.9.0: clip CID ---
    "cid_pool_dir": "", "cid_clip_count": 3, "cid_clip_min": 6, "cid_clip_max": 10,
    "cid_ma_tap": "",
    # --- 0.10.1 ---
    "cid_fit": "fill",
    "cid_blur": 60,          # 0.10.2: độ mờ nền (kiểu "blur"), 0–100
    "cid_source": "auto",    # 0.10.4: auto | excel (file Excel phương án)
    "cid_excel_path": "",
    #: link bảng Google Sheet sản xuất của đơn vị (chỉ lưu trên máy, không ghi vào draft)
    "cid_sheet_url": "",
    # --- 0.10.0: nhạc & âm thanh theo file ---
    "sound_file": "", "sound_music_dir": "", "sound_sfx_dir": "",
    "sound_music_vol": 0.18, "sound_sfx_vol": 1.0, "sound_crossfade": 2.0,
}

#: Ô tích ở thẻ "Chức năng" của trang Tổng quan
BOOL_LABELS = {
    "enable_subtitles": "Phụ đề", "enable_logo": "Logo", "enable_claim": "Claim",
    "enable_bgm": "Nhạc nền", "enable_voice": "Giọng đọc", "enable_transition": "Chuyển cảnh",
    "enable_slow": "Làm chậm video", "enable_cut": "Cắt video",
    "enable_impact": "Impact SFX", "register_root_meta": "Đăng ký draft vào CapCut",
}

#: Ô tích nằm ở các trang khác nhưng vẫn cần lưu lại
OTHER_BOOLS = {
    "sub_shadow": True,
    "render_burn_subs": True,
    "render_rebuild_draft": True,
    "render_open_when_done": True,
    "auto_update_check": True,
    "enable_intro": False,
    "enable_outro": False,
    "enable_cid": False,
    "enable_qr": False,
    "enable_ad": False,
    "enable_overlays": True,
    "overlay_typewriter": True,
    "overlay_sync": True,
    "enable_remotion": False,
    "overlay_avoid_overlap": True,
    "enable_cid_clips": False,
    "enable_sound_plan": False,
    "sound_apply_gaps": True,
}

PERSIST_KEYS = list(STR_DEFAULTS.keys())


def _color(raw, default: str) -> str:
    """'#c9a45c' / 'C9A45C' → '#C9A45C'; sai định dạng thì báo lỗi dễ hiểu."""
    v = str(raw or "").strip().lstrip("#")
    if not v:
        return default
    if not re.fullmatch(r"[0-9a-fA-F]{6}", v):
        raise BuildError(f"Mã màu '{raw}' không hợp lệ — gõ dạng #C9A45C (6 chữ số hex).")
    return "#" + v.upper()


def _pack_value(v) -> str:
    """'file' (theo file đồ họa) hoặc tên chuẩn của một bộ giao diện."""
    from ..overlay_draw import pack_name
    return pack_name(v) or "file"


class App:
    # ------------------------------------------------------------------ #
    # khởi tạo
    # ------------------------------------------------------------------ #
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title(f"{APP_NAME} {APP_VERSION}")
        root.geometry("1400x900")
        root.minsize(1180, 740)
        self._set_icon()

        self.q: queue.Queue = queue.Queue()
        self.running = False
        self.mode = ""                     # "" | "check" | "build" | "render"
        self.cancel_flag = threading.Event()
        self.music_rows: list[dict] = []
        self.sfx_rows: list[dict] = []
        self.last_plan: list = []
        self.last_errors: list[str] = []
        self.render_queue: list[dict] = []
        self.gap_overrides: dict[str, str] = {}
        self.pages: dict[str, ttk.Frame] = {}
        self.nav_buttons: dict[str, ttk.Button] = {}
        self.current = "dashboard"
        self._update_info = None

        cfg = load_json(CONFIG, {})
        if not isinstance(cfg, dict):
            cfg = {}
        self._cfg = cfg
        self.theme = Theme(root, cfg.get("theme", "dark"),
                           str(cfg.get("accent_theme", DEFAULT_THEME)))

        self.presets = PresetStore(PRESET_DIR)
        self.recent = RecentStore(RECENT)

        if not cfg.get("capcut_drafts"):
            cfg["capcut_drafts"] = str(detect_capcut_drafts() or "")

        self.vars = {k: tk.StringVar(value=str(cfg.get(k, v)))
                     for k, v in STR_DEFAULTS.items()}
        raw_overrides = cfg.get("gap_overrides")
        if isinstance(raw_overrides, dict):
            self.gap_overrides = {str(k): str(v) for k, v in raw_overrides.items()}
        self.boolvars = {k: tk.BooleanVar(value=bool(cfg.get(k, True)))
                         for k in BOOL_LABELS}
        self.boolvars.update({k: tk.BooleanVar(value=bool(cfg.get(k, d)))
                              for k, d in OTHER_BOOLS.items()})
        self.status_var = tk.StringVar(value="Sẵn sàng")
        self.progress_var = tk.DoubleVar(value=0.0)
        self.render_pct = tk.DoubleVar(value=0.0)
        self.preset_var = tk.StringVar(value="")

        self._build_shell()
        self.show("dashboard")
        self.refresh_all_lists()
        self.root.after(100, self.poll)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.log(f"[OK] {APP_NAME} {APP_VERSION} đã sẵn sàng.")
        if DATA_DIR != APP_DIR:
            self.log(f"[OK] Cấu hình và preset được lưu tại: {DATA_DIR}")
        if not self.vars["capcut_drafts"].get().strip():
            self.log("[WARN] Chưa tìm thấy folder CapCut Drafts — hãy chọn thủ công ở Tổng quan.")
        if not render.ffmpeg_ready():
            self.log("[WARN] Chưa thấy ffmpeg — trang Render video sẽ báo cách cài.")
        if self.boolvars["auto_update_check"].get():
            self.root.after(1500, lambda: self.check_updates(manual=False))

    def _set_icon(self):
        """Windows dùng .ico, macOS/Linux phải dùng ảnh PNG qua iconphoto."""
        for folder in (bundled_dir() / "assets", DATA_DIR / "assets", APP_DIR / "assets"):
            ico = folder / "icon.ico"
            if os.name == "nt" and ico.is_file():
                try:
                    self.root.iconbitmap(str(ico))
                    return
                except tk.TclError:
                    pass
            png = folder / "icon.png"
            if png.is_file():
                try:
                    self._icon_image = tk.PhotoImage(file=str(png))
                    self.root.iconphoto(True, self._icon_image)
                    return
                except tk.TclError:
                    pass

    # ------------------------------------------------------------------ #
    # khung giao diện
    # ------------------------------------------------------------------ #
    SIDEBAR_WIDE = 208
    SIDEBAR_NARROW = 64

    def _build_shell(self):
        """Hai khung nổi bo góc trên nền cửa sổ: sidebar (thu gọn được) + nội dung."""
        root = self.root
        th = self.theme
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)
        self.sidebar_collapsed = bool(self._cfg.get("sidebar_collapsed", False))

        # ---- khung sidebar ----
        side_box = RoundBox(root, th, fill="bg", border="panel_border", on="window",
                            radius=16, body_style="Sidebar.TFrame")
        side_box.outer.grid(row=0, column=0, sticky="nsw", padx=(12, 0), pady=12)
        side = side_box.body
        self.side = side
        side.configure(width=self.SIDEBAR_WIDE - 2)
        side.grid_propagate(False)
        side.columnconfigure(0, weight=1)
        side.rowconfigure(2, weight=1)

        brand = ttk.Frame(side, style="Sidebar.TFrame")
        brand.grid(row=0, column=0, sticky="ew", pady=(4, 14))
        self.logo_tile = IconTile(brand, th, "clapperboard", size=36, on="bg", solid=True)
        self.logo_tile.pack(side="left")
        self.brand_text = ttk.Frame(brand, style="Sidebar.TFrame")
        self.brand_text.pack(side="left", padx=(10, 0))
        self.brand_name = tk.Label(self.brand_text, bd=0, padx=0, pady=0, text="CapCut",
                                   font=th.f_h2)
        self.brand_name.pack(anchor="w")
        ttk.Label(self.brand_text, text=f"Draft Studio · {APP_VERSION}",
                  style="BrandDim.TLabel").pack(anchor="w")
        th.on_change(lambda c: self._paint_brand())
        self._paint_brand()

        navbox = ttk.Frame(side, style="Sidebar.TFrame")
        navbox.grid(row=1, column=0, sticky="new")
        navbox.columnconfigure(0, weight=1)
        for i, (key, label) in enumerate(NAV):
            item = NavItem(navbox, th, th.icon_name[key], label,
                           command=lambda k=key: self.show(k))
            item.grid(row=i, column=0, sticky="ew", pady=2)
            self.nav_buttons[key] = item

        foot = ttk.Frame(side, style="Sidebar.TFrame")
        foot.grid(row=3, column=0, sticky="ew", pady=(0, 2))
        foot.columnconfigure(0, weight=1)
        GradientDivider(foot, th).grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.update_btn = NavItem(foot, th, "refresh-cw", "Kiểm tra cập nhật",
                                  command=lambda: self.check_updates(manual=True))
        self.update_btn.grid(row=1, column=0, sticky="ew", pady=1)
        self.palette_btn = NavItem(foot, th, "palette", "", command=self._theme_menu)
        self.palette_btn.grid(row=2, column=0, sticky="ew", pady=1)
        self.theme_btn = NavItem(foot, th, "sun", "Giao diện sáng", command=self.toggle_theme,
                                 icon_color=lambda: "#fbbf24" if th.is_dark else "#818cf8")
        self.theme_btn.grid(row=3, column=0, sticky="ew", pady=1)
        self.collapse_btn = NavItem(foot, th, "chevrons-left", "Thu gọn",
                                    command=self.toggle_sidebar)
        self.collapse_btn.grid(row=4, column=0, sticky="ew", pady=1)
        self._sync_theme_btn()

        # ---- khung nội dung ----
        main_box = RoundBox(root, th, fill="bg", border="panel_border", on="window",
                            radius=16, body_style="TFrame")
        main_box.outer.grid(row=0, column=1, sticky="nsew", padx=12, pady=12)
        body = main_box.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)

        head = ttk.Frame(body, padding=(14, 2, 14, 12))
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        self.head_tile = IconTile(head, th, th.icon_name["dashboard"], size=42, on="bg")
        self.head_tile.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 14))
        self.title_lbl = ttk.Label(head, text="Tổng quan", style="dashboard.Title.TLabel")
        self.title_lbl.grid(row=0, column=1, sticky="sw")
        self.subtitle_lbl = ttk.Label(head, text="", style="Dim.TLabel")
        self.subtitle_lbl.grid(row=1, column=1, sticky="nw", pady=(1, 0))
        GradientDivider(body, th).grid(row=1, column=0, sticky="ew")

        self.container = ttk.Frame(body, padding=(14, 14, 14, 2))
        self.container.grid(row=2, column=0, sticky="nsew")
        self.container.columnconfigure(0, weight=1)
        self.container.rowconfigure(0, weight=1)

        for key, _ in NAV:
            frame = ttk.Frame(self.container)
            frame.grid(row=0, column=0, sticky="nsew")
            self.pages[key] = frame

        # ---- thanh hành động dưới cùng (ActionBar) ----
        GradientDivider(body, th).grid(row=3, column=0, sticky="ew", pady=(8, 0))
        bar = ttk.Frame(body, padding=(14, 14, 14, 4))
        bar.grid(row=4, column=0, sticky="ew")
        bar.columnconfigure(0, weight=1)

        prog_wrap = ttk.Frame(bar)
        prog_wrap.grid(row=0, column=0, sticky="ew", padx=(0, 22))
        prog_wrap.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(prog_wrap, style="Thin.Horizontal.TProgressbar",
                                        variable=self.progress_var, maximum=100)
        self.progress.grid(row=0, column=0, sticky="ew")
        ttk.Label(prog_wrap, textvariable=self.status_var, style="Status.TLabel").grid(
            row=1, column=0, sticky="w", pady=(7, 0))

        self.stop_btn = ttk.Button(bar, text="  Dừng", style="SubtleDanger.TButton",
                                   image=th.icon("square", 16, th.c["error"]),
                                   compound="left", command=self.request_cancel,
                                   state="disabled")
        self.stop_btn.grid(row=0, column=1, padx=(0, 10))
        self.check_btn = ttk.Button(bar, text="  KIỂM TRA", style="Outline.TButton",
                                    image=th.icon("circle-check", 16, th.c["text"]),
                                    compound="left", command=lambda: self.start(False))
        self.check_btn.grid(row=0, column=2, padx=(0, 10))
        self.build_btn = GradientButton(bar, th, "TẠO PROJECT", icon="sparkles",
                                        command=lambda: self.start(True))
        self.build_btn.grid(row=0, column=3)
        th.on_change(lambda c: self._paint_action_icons())
        self._apply_sidebar()

        # ---- dựng từng trang ----
        pages.build_dashboard(self)
        pages.build_settings(self)
        pages.build_render(self)
        pages.build_cid(self)
        pages.build_presets(self)
        pages.build_guide(self)

    # ------------------------------------------------------------------ #
    # điều hướng & theme
    # ------------------------------------------------------------------ #
    PAGE_SUBTITLES = {
        "dashboard": "Chọn thư mục nguồn, bật/tắt chức năng và theo dõi nhật ký.",
        "settings": "Cảnh quay, nhạc nền, SFX, phụ đề và tinh chỉnh nâng cao — gộp một chỗ.",
        "render": "Xuất file mp4 ngay trong tool, có hàng đợi và thời gian dự kiến.",
        "cid": "Gắn clip CID theo quy chuẩn UZU v2.8 và lấy dòng khai báo cho tab Da_Dang_Claim.",
        "presets": "Lưu nhiều bộ cài đặt kênh và mở lại project gần đây.",
        "guide": "Cấu trúc thư mục chuẩn và quy trình sử dụng.",
    }

    def show(self, key: str):
        self.current = key
        # Gỡ trang ẩn khỏi lưới thay vì chỉ đè lên nhau: trang ẩn không còn bị
        # xếp lại / vẽ lại khi đổi cỡ cửa sổ hay thu gọn sidebar.
        for k, frame in self.pages.items():
            if k != key:
                frame.grid_remove()
        self.pages[key].grid()
        self.pages[key].tkraise()
        label = dict(NAV)[key]
        self.title_lbl.configure(text=label, style=f"{key}.Title.TLabel")
        self.subtitle_lbl.configure(text=self.PAGE_SUBTITLES.get(key, ""))
        self.head_tile.set_icon(self.theme.icon_name[key])
        for k, item in self.nav_buttons.items():
            item._set(active=(k == key))

    def show_settings_tab(self, key: str):
        self.show("settings")
        pages.show_setting_tab(self, key)

    def toggle_theme(self):
        self.theme.toggle()
        self._sync_theme_btn()
        self.show(self.current)
        self.persist()

    def set_accent_theme(self, key: str):
        self.theme.set_theme(key)
        self._sync_theme_btn()
        self.show(self.current)
        self.persist()

    def _theme_menu(self):
        """Menu chọn chủ đề màu, bật ra cạnh nút bảng màu."""
        c = self.theme.c
        menu = tk.Menu(self.root, tearoff=0, bg=c["surface"], fg=c["text"],
                       activebackground=c["accent_soft"], activeforeground=c["accent"],
                       selectcolor=c["accent"], bd=0, font=self.theme.f_base)
        self._theme_choice = tk.StringVar(value=self.theme.theme_key)
        for key, (label, _) in THEMES.items():
            text = f"{label}  (mặc định)" if key == DEFAULT_THEME else label
            menu.add_radiobutton(label=text, value=key, variable=self._theme_choice,
                                 command=lambda k=key: self.set_accent_theme(k))
        btn = self.palette_btn
        try:
            menu.tk_popup(btn.winfo_rootx() + btn.winfo_width() + 6, btn.winfo_rooty())
        finally:
            menu.grab_release()

    def _sync_theme_btn(self):
        dark = self.theme.c["name"] == "dark"
        self.theme_btn.set(icon="sun" if dark else "moon",
                           label="Giao diện sáng" if dark else "Giao diện tối")
        self.palette_btn.set(label=f"Chủ đề: {THEMES[self.theme.theme_key][0]}")

    def toggle_sidebar(self):
        self.sidebar_collapsed = not self.sidebar_collapsed
        self._apply_sidebar()
        self.persist()

    def _apply_sidebar(self):
        narrow = self.sidebar_collapsed
        self.side.configure(width=(self.SIDEBAR_NARROW if narrow else self.SIDEBAR_WIDE) - 2)
        if narrow:
            self.brand_text.pack_forget()
        else:
            self.brand_text.pack(side="left", padx=(10, 0))
        items = list(self.nav_buttons.values()) + [self.update_btn, self.palette_btn,
                                                   self.theme_btn, self.collapse_btn]
        for item in items:
            item.collapsed = narrow
            item._draw()
        self.collapse_btn.set(icon="chevrons-right" if narrow else "chevrons-left",
                              label="Mở rộng" if narrow else "Thu gọn")

    def _paint_brand(self):
        c = self.theme.c
        img = gradient_text(self.theme, "CapCut", 22, c["bg"])
        if img is not None:
            self._brand_img = img
            self.brand_name.configure(image=img, text="", bg=c["bg"])
        else:
            self.brand_name.configure(text="CapCut", fg=c["accent"], bg=c["bg"])

    def _paint_action_icons(self):
        th = self.theme
        self.stop_btn.configure(image=th.icon("square", 16, th.c["error"]))
        self.check_btn.configure(image=th.icon("circle-check", 16, th.c["text"]))

    # ------------------------------------------------------------------ #
    # làm mới danh sách asset
    # ------------------------------------------------------------------ #
    def bgm_folder(self) -> Path:
        raw = self.vars["bgm_dir"].get().strip()
        if raw:
            return Path(raw)
        ch = self.vars["channel_dir"].get().strip()
        return Path(ch) / "BGM" if ch else Path("BGM")

    def refresh_all_lists(self):
        pages.refresh_music(self)
        pages.refresh_sfx(self)
        pages.refresh_styles(self)
        pages.refresh_overview(self)

    # ------------------------------------------------------------------ #
    # settings
    # ------------------------------------------------------------------ #
    def current_values(self) -> dict:
        out = {k: v.get() for k, v in self.vars.items()}
        out.update({k: v.get() for k, v in self.boolvars.items()})
        return out

    def snapshot(self) -> dict:
        """current_values() + vai trò nhạc/SFX — đủ để dựng lại Settings ở luồng nền."""
        data = self.current_values()
        data["_music_roles"] = {
            r["name"]: {"intro": r["intro"].get(), "bg": r["bg"].get(),
                        "volume": _safe_float(r["volume"].get(), 1.0)}
            for r in self.music_rows
        }
        data["_sfx_roles"] = {r["name"]: r["role"].get() for r in self.sfx_rows}
        data["gap_overrides"] = dict(self.gap_overrides)
        return data

    def apply_values(self, data: dict):
        if isinstance(data.get("gap_overrides"), dict):
            self.gap_overrides = {str(k): str(v) for k, v in data["gap_overrides"].items()}
        for k, v in data.items():
            if k in self.vars:
                self.vars[k].set("" if v is None else str(v))
            elif k in self.boolvars:
                self.boolvars[k].set(bool(v))
        self.refresh_all_lists()

    @staticmethod
    def _num(data: dict, key: str, cast=float, default=None):
        raw = str(data.get(key, "") or "").strip().replace(",", ".")
        if not raw and default is not None:
            return default
        try:
            return cast(float(raw)) if cast is int else cast(raw)
        except ValueError:
            if default is not None:
                return default
            raise BuildError(f"Giá trị '{key}' không phải số hợp lệ: {raw!r}")

    def make_settings(self, data: dict | None = None, log=None) -> Settings:
        """Dựng Settings từ một bản chụp cấu hình (mặc định: cấu hình đang hiện).

        `log` phải được truyền vào khi gọi từ luồng nền — `self.log` đụng thẳng
        vào widget Tk nên chỉ được gọi trên luồng giao diện.
        """
        d = data if data is not None else self.snapshot()
        log = log or self.log
        ip = Path(str(d.get("input_dir", "")).strip())
        ch = Path(str(d.get("channel_dir", "")).strip())
        cap = Path(str(d.get("capcut_drafts", "")).strip())
        name = str(d.get("draft_name", "")).strip()
        if not str(d.get("input_dir", "")).strip() or not ip.is_dir():
            raise BuildError("Chọn folder VIDEO hợp lệ (chứa Audio/, Videos/, Images/).")
        if not str(d.get("channel_dir", "")).strip() or not ch.is_dir():
            raise BuildError("Chọn folder KÊNH hợp lệ (chứa Logo/, BGM/, Text Claim/).")
        if not str(d.get("capcut_drafts", "")).strip() or not cap.is_dir():
            raise BuildError("Chọn folder CapCut Drafts hợp lệ "
                             "(…/CapCut/User Data/Projects/com.lveditor.draft).")
        if not name:
            raise BuildError("Nhập tên project CapCut.")

        width, height = (1080, 1920) if d.get("aspect") == "portrait" else (1920, 1080)
        kw = dict(load_channel_settings(ch, log))
        kw.update(
            width=width, height=height, fps=self._num(d, "fps", int, 30),
            image_anim=d.get("image_anim", "variety"),
            subtitle_source=d.get("subtitle_source", "auto"),
            subtitle_style=d.get("subtitle_style", ""),
            excel_sheet=d.get("excel_sheet", ""),
            excel_script_col=d.get("excel_script_col", ""),
            excel_scene_col=d.get("excel_scene_col", ""),
            transition_type=d.get("transition_type", "叠化"),
            voice_vol=self._num(d, "voice_vol"), bgm_body_vol=self._num(d, "bgm_body_vol"),
            crossfade_sec=self._num(d, "crossfade_sec"), min_speed=self._num(d, "min_speed"),
            trans_dur=self._num(d, "trans_dur"), claim_dur=self._num(d, "claim_dur"),
            sub_max_words=self._num(d, "sub_max_words", int, 12),
            bgm_intro_vol_high=self._num(d, "bgm_intro_vol_high"),
            bgm_intro_vol_low=self._num(d, "bgm_intro_vol_low"),
            bgm_intro_high_dur=self._num(d, "bgm_intro_high_dur"),
            bgm_intro_max_dur=self._num(d, "bgm_intro_max_dur"),
            logo_x=self._num(d, "logo_x"), logo_y=self._num(d, "logo_y"),
            logo_scale=self._num(d, "logo_scale"),
            # --- 0.4.0 ---
            scene_gap=max(0.0, self._num(d, "scene_gap", float, 0.0)),
            gap_mode=str(d.get("gap_mode", "smart")),
            gap_short_mul=self._num(d, "gap_short_mul", float, 0.5),
            gap_long_mul=self._num(d, "gap_long_mul", float, 1.6),
            video_vol=max(0.0, self._num(d, "video_vol", float, 1.0)),
            sub_shadow=bool(d.get("sub_shadow", True)),
            sub_shadow_alpha=self._num(d, "sub_shadow_alpha", float, 0.9),
            sub_shadow_distance=self._num(d, "sub_shadow_distance", float, 5.0),
            render_engine=d.get("render_engine", "ffmpeg"),
            render_res=str(d.get("render_res", "source")),
            render_fps=self._num(d, "render_fps", int, 0),
            render_crf=self._num(d, "render_crf", int, 20),
            render_preset=str(d.get("render_preset", "medium")),
            render_codec=str(d.get("render_codec", "h264")),
            render_hw=str(d.get("render_hw", "auto")),
            render_audio_kbps=self._num(d, "render_audio_kbps", int, 192),
            render_burn_subs=bool(d.get("render_burn_subs", True)),
            # --- 0.5.6 ---
            visual_zoom=min(200.0, max(50.0, self._num(d, "visual_zoom", float, 102.0))),
            bgm_order=str(d.get("bgm_order", "number") or "number"),
        )
        for k in BOOL_LABELS:
            kw[k] = bool(d.get(k, True))
        kw["music_roles"] = dict(d.get("_music_roles") or {})
        kw["sfx_roles"] = dict(d.get("_sfx_roles") or {})
        kw["gap_overrides"] = {str(k): str(v)
                               for k, v in (d.get("gap_overrides") or {}).items()}
        out_dir = str(d.get("render_out_dir", "") or "").strip()
        kw["render_out_dir"] = Path(out_dir) if out_dir else None

        def opt(key):
            raw = str(d.get(key, "") or "").strip()
            return Path(raw) if raw else None

        # --- intro / outro ---
        for part, label in (("intro", "intro"), ("outro", "outro")):
            on = bool(d.get(f"enable_{part}", False))
            path = opt(f"{part}_path")
            if on and (path is None or not path.is_file()):
                raise BuildError(f"Đã bật chèn {label} nhưng chưa chọn file {label} hợp lệ "
                                 "(Cài đặt → Nâng cao → Intro & Outro).")
            kw[f"enable_{part}"] = on
            kw[f"{part}_path"] = path
        kw["intro_img_dur"] = max(0.1, self._num(d, "intro_img_dur", float, 5.0))

        # --- video quảng cáo giữa video ---
        ad_on = bool(d.get("enable_ad", False))
        ad_path = opt("ad_path")
        ad_after = str(d.get("ad_after", "") or "").strip()
        if ad_on:
            if ad_path is None or not ad_path.is_file():
                raise BuildError("Đã bật chèn video quảng cáo nhưng chưa chọn file video "
                                 "hợp lệ (Cài đặt → Nâng cao → Video quảng cáo giữa video).")
            try:
                nums = parse_scene_list(ad_after)
            except ValueError as e:
                raise BuildError(f"Ô \"Sau cảnh số\" của quảng cáo: {e}") from e
            if not nums:
                raise BuildError("Đã bật chèn video quảng cáo nhưng chưa nhập số cảnh "
                                 "(ô \"Sau cảnh số\", vd 5).")
        kw.update(enable_ad=ad_on, ad_path=ad_path, ad_after=ad_after)

        # --- nhạc CID ---
        cid_on = bool(d.get("enable_cid", False))
        cid_dir = opt("cid_dir")
        if cid_on and (cid_dir is None or not cid_dir.is_dir()):
            raise BuildError("Đã bật nhạc CID nhưng chưa chọn folder nhạc CID hợp lệ "
                             "(Cài đặt → Nâng cao → Nhạc CID cuối video).")
        kw["enable_cid"] = cid_on
        kw["cid_dir"] = cid_dir
        kw["cid_vol"] = max(0.0, self._num(d, "cid_vol", float, 1.0))

        # --- mã QR ---
        qr_on = bool(d.get("enable_qr", False))
        qr_path = opt("qr_path")
        if qr_on and (qr_path is None or not qr_path.is_file()):
            raise BuildError("Đã bật chèn mã QR nhưng chưa chọn file ảnh mã QR hợp lệ "
                             "(Cài đặt → Nâng cao → Mã QR đầu video).")
        kw.update(enable_qr=qr_on, qr_path=qr_path,
                  qr_x=self._num(d, "qr_x", float, 0.84),
                  qr_y=self._num(d, "qr_y", float, -0.74),
                  qr_scale=max(0.01, self._num(d, "qr_scale", float, 0.135)),
                  qr_dur=max(0.5, self._num(d, "qr_dur", float, 5.0)))

        # --- đồ họa chữ (0.6.0) ---
        ov_path = opt("overlay_file")
        if ov_path is not None and not ov_path.is_file():
            raise BuildError("File đồ họa chữ đã chọn không tồn tại "
                             "(Cài đặt → Phụ đề → Đồ họa chữ). Xoá ô đó để tool tự tìm "
                             "file overlay trong folder VIDEO.")
        kw.update(enable_overlays=bool(d.get("enable_overlays", True)),
                  overlay_file=ov_path,
                  overlay_accent=_color(d.get("overlay_accent"), "#C9A45C"),
                  overlay_stamp=_color(d.get("overlay_stamp"), "#B3261E"),
                  overlay_box_alpha=min(1.0, max(0.0, self._num(d, "overlay_box_alpha",
                                                                float, 0.8))),
                  overlay_scale=min(2.0, max(0.5, self._num(d, "overlay_scale", float, 1.0))),
                  overlay_typewriter=bool(d.get("overlay_typewriter", True)),
                  overlay_sync=bool(d.get("overlay_sync", True)),
                  enable_remotion=bool(d.get("enable_remotion", False)),
                  overlay_avoid_overlap=bool(d.get("overlay_avoid_overlap", True)),
                  overlay_quote_lead=min(2.0, max(0.0, self._num(d, "overlay_quote_lead",
                                                                 float, 0.75))),
                  overlay_pack=_pack_value(d.get("overlay_pack")))

        # --- clip CID (0.9.0) ---
        cc_on = bool(d.get("enable_cid_clips", False))
        pool = opt("cid_pool_dir")
        if cc_on and (pool is None or not pool.is_dir()):
            raise BuildError("Đã bật gắn clip CID nhưng chưa chọn thư mục ngách trong "
                             "_CID-Pool hợp lệ (trang Claim CID).")
        lo = int(self._num(d, "cid_clip_min", float, 6))
        hi = int(self._num(d, "cid_clip_max", float, 10))
        kw.update(enable_cid_clips=cc_on, cid_pool_dir=pool,
                  cid_clip_count=2 if int(self._num(d, "cid_clip_count", float, 3)) < 3 else 3,
                  cid_clip_min=min(20, max(6, min(lo, hi))),
                  cid_clip_max=min(20, max(6, max(lo, hi))),
                  cid_ma_tap=str(d.get("cid_ma_tap", "") or "").strip(),
                  cid_fit=str(d.get("cid_fit", "fill")) if str(d.get("cid_fit", "fill"))
                  in cid_clips.FIT_MODES else "fill",
                  cid_blur=int(min(100, max(0, self._num(d, "cid_blur", float, 60)))),
                  cid_source="excel" if str(d.get("cid_source", "auto")) == "excel" else "auto",
                  cid_excel_path=opt("cid_excel_path"))
        if (cc_on and kw["cid_source"] == "excel" and str(d.get("cid_excel_path") or "").strip()
                and (kw["cid_excel_path"] is None or not kw["cid_excel_path"].is_file())):
            raise BuildError("File Excel phương án CID đã chọn không tồn tại (trang Claim CID). "
                             "Để trống ô đó thì tool tự tìm file có chữ CID trong folder VIDEO.")
        # --- nhạc & âm thanh theo file (0.10.0) ---
        snd_file = opt("sound_file")
        if snd_file is not None and not snd_file.is_file():
            raise BuildError("File âm thanh đã chọn không tồn tại (Cài đặt → Nâng cao → "
                             "Nhạc & âm thanh theo file). Xoá ô đó để tool tự tìm file "
                             "*_am_thanh.xlsx trong folder VIDEO.")
        for key, label in (("sound_music_dir", "nhạc theo chặng"),
                           ("sound_sfx_dir", "hiệu ứng âm thanh")):
            folder = opt(key)
            if folder is not None and not folder.is_dir():
                raise BuildError(f"Folder {label} đã chọn không tồn tại (Cài đặt → Nâng cao → "
                                 "Nhạc & âm thanh theo file). Xoá ô đó để tool tự tìm.")
        kw.update(enable_sound_plan=bool(d.get("enable_sound_plan", False)),
                  sound_file=snd_file, sound_music_dir=opt("sound_music_dir"),
                  sound_sfx_dir=opt("sound_sfx_dir"),
                  sound_music_vol=min(2.0, max(0.0, self._num(d, "sound_music_vol",
                                                              float, 0.18))),
                  sound_sfx_vol=min(3.0, max(0.0, self._num(d, "sound_sfx_vol", float, 1.0))),
                  sound_crossfade=min(6.0, max(0.0, self._num(d, "sound_crossfade",
                                                              float, 2.0))),
                  sound_apply_gaps=bool(d.get("sound_apply_gaps", True)))

        return Settings(ip, ch, name, cap, SFX_LIBRARY, SUB_STYLES,
                        opt("logo_path"), opt("claim_path"), opt("bgm_dir"),
                        opt("subtitle_file"), **kw)

    def persist(self):
        data = {k: self.vars[k].get() for k in PERSIST_KEYS}
        data.update({k: v.get() for k, v in self.boolvars.items()})
        data["gap_overrides"] = dict(self.gap_overrides)
        data["theme"] = self.theme.c["name"]
        data["accent_theme"] = self.theme.theme_key
        data["sidebar_collapsed"] = bool(getattr(self, "sidebar_collapsed", False))
        save_json(CONFIG, data)

    def save_channel(self):
        try:
            s = self.make_settings()
            save_channel_settings(s.channel_dir, s.jsonable(), self.log)
            self.persist()
            self.set_status("Đã lưu cài đặt kênh")
        except Exception as e:
            messagebox.showerror("Lỗi", str(e))

    # ------------------------------------------------------------------ #
    # tạo draft
    # ------------------------------------------------------------------ #
    def start(self, do_build: bool):
        if self.running:
            return
        try:
            s = self.make_settings()
        except Exception as e:
            messagebox.showerror("Thiếu thông tin", str(e))
            self.show("dashboard")
            return
        if do_build and capcut_running() and not messagebox.askyesno(
                "CapCut đang chạy",
                "CapCut đang mở. Ghi metadata khi CapCut đang chạy có thể gây xung đột.\n\n"
                "Vẫn tiếp tục?"):
            return

        self._begin("build" if do_build else "check")
        self.set_status("Đang quét thư mục…")
        self.log("")
        self.log("[BUILD] ───── " + ("TẠO PROJECT" if do_build else "KIỂM TRA") + " ─────")
        threading.Thread(target=self.worker, args=(s, do_build), daemon=True).start()

    def _begin(self, mode: str):
        self.running = True
        self.mode = mode
        self.cancel_flag.clear()
        self.persist()
        self.set_busy(True)
        self.progress.configure(style="Thin.Horizontal.TProgressbar")
        self.progress_var.set(0)

    def request_cancel(self):
        if self.running:
            self.cancel_flag.set()
            self.set_status("Đang dừng…")
            self.log("[WARN] Đã yêu cầu dừng, đang kết thúc bước hiện tại…")

    def worker(self, s: Settings, do_build: bool):
        put = self.q.put
        log = lambda m: put(("log", m))
        prog = lambda phase, done, total: put(("progress", (phase, done, total)))
        cancel = self.cancel_flag.is_set
        try:
            assets = scan_assets(s, log)
            put(("assets", assets))
            plan = validate(s, assets, log, progress=prog, cancel=cancel,
                            collect_errors=not do_build)
            put(("scenes", (list(plan), list(getattr(plan, "errors", [])))))
            if not do_build and cid_clips.enabled(s) and plan:
                # KIỂM TRA: báo trước clip CID sẽ đặt ở đâu (draft thật có thể khác vài
                # giây nếu nhạc CID đuôi được chọn bài khác)
                try:
                    cid_clips.log_plan(cid_clips.make_plan(s, list(plan), log), log, "[PLAN]")
                except cid_clips.CidError as e:
                    log(f"[ERROR] Clip CID: {e}")
            if do_build:
                path = build(s, assets, plan, log, progress=prog, cancel=cancel)
                if cid_clips.enabled(s):
                    put(("cidrep", None))
                self.recent.add(str(s.input_dir), s.draft_name, str(s.channel_dir))
                put(("done", (f"Đã tạo draft CapCut:\n\n{path}\n\n"
                              "Mở CapCut Desktop để chỉnh sửa tiếp, hoặc sang trang "
                              "Render video để xuất luôn file mp4."), True))
            else:
                errs = list(getattr(plan, "errors", []))
                if errs:
                    put(("done", (f"Kiểm tra xong: {len(plan)} cảnh hợp lệ, "
                                  f"{len(errs)} cảnh có vấn đề.\n\n"
                                  "Xem chi tiết ở Cài đặt → Cảnh quay."), False))
                else:
                    put(("done", (f"KIỂM TRA ĐẠT — {len(plan)} cảnh sẵn sàng.\n\n"
                                  "Bấm TẠO PROJECT để dựng draft."), True))
        except Cancelled as e:
            put(("cancelled", str(e)))
        except BuildError as e:
            put(("error", str(e)))
        except Exception:
            put(("error", traceback.format_exc()))

    # ------------------------------------------------------------------ #
    # render
    # ------------------------------------------------------------------ #
    def enqueue(self, name: str, values: dict):
        self.render_queue.append({
            "name": name, "values": dict(values), "status": "pending",
            "percent": 0.0, "eta": 0.0, "duration": 0.0, "out": "",
        })
        pages.refresh_queue(self)

    def start_render(self):
        if self.running:
            return
        if not self.render_queue:
            pages.add_current_to_queue(self)
            if not self.render_queue:
                return
        engine = self.vars["render_engine"].get()
        if engine == "capcut":
            ok, why = capcut_export.available()
            if not ok:
                messagebox.showerror("Không dùng được engine CapCut", why)
                return
        elif not render.ffmpeg_ready():
            messagebox.showerror("Thiếu ffmpeg", render.FFMPEG_HINT)
            return
        # Việc chưa render của CHÍNH project đang mở lấy lại cài đặt hiện tại: trước
        # đây hàng đợi giữ bản chụp lúc bấm "Thêm project", nên chỉnh âm lượng /
        # logo sau đó không có tác dụng với file mp4.
        cur = self.snapshot()
        cur_input = str(cur.get("input_dir", "")).strip()
        for item in self.render_queue:
            if (item["status"] in ("pending", "error", "cancelled") and cur_input
                    and str(item["values"].get("input_dir", "")).strip() == cur_input):
                item["values"] = dict(cur)
        todo = [i for i in self.render_queue if i["status"] in ("pending", "error", "cancelled")]
        if not todo:
            if not messagebox.askyesno("Hàng đợi đã xong",
                                       "Mọi việc trong hàng đợi đều đã render xong.\n\n"
                                       "Render lại tất cả?"):
                return
            for item in self.render_queue:
                item.update(status="pending", percent=0.0, eta=0.0)
        self._begin("render")
        self.render_pct.set(0)
        self.set_status("Đang render…")
        self.log("")
        self.log(f"[RENDER] ───── BẮT ĐẦU RENDER ({engine}) ─────")
        threading.Thread(target=self.render_worker, args=(engine,), daemon=True).start()

    def render_worker(self, engine: str):
        put = self.q.put
        log = lambda m: put(("log", m))
        cancel = self.cancel_flag.is_set
        total = len(self.render_queue)
        ok_count = 0
        try:
            for idx, item in enumerate(self.render_queue):
                if cancel():
                    raise Cancelled("Đã dừng theo yêu cầu")
                if item["status"] == "done":
                    continue
                name = item["name"]
                put(("qstate", (idx, "running", 0.0, 0.0, "")))
                put(("rnote", f"Việc {idx + 1}/{total}: {name}"))
                try:
                    out = self._render_one(item, engine, log, cancel,
                                           lambda pct, eta, i=idx, n=name:
                                           put(("rprog", (i, n, pct, eta))))
                    item["out"] = str(out)
                    put(("qstate", (idx, "done", 100.0, 0.0, str(out))))
                    ok_count += 1
                except Cancelled:
                    put(("qstate", (idx, "cancelled", item["percent"], 0.0, "")))
                    raise
                except Exception as e:
                    log(f"[FAIL] {name}: {e}")
                    put(("qstate", (idx, "error", 0.0, 0.0, str(e)[:120])))
            put(("rdone", (f"Đã render xong {ok_count}/{total} video.", ok_count == total)))
        except Cancelled as e:
            put(("cancelled", str(e)))
        except Exception:
            put(("error", traceback.format_exc()))

    def _render_one(self, item: dict, engine: str, log, cancel, on_prog) -> Path:
        s = self.make_settings(item["values"], log=log)
        assets = scan_assets(s, log)
        plan = validate(s, assets, log, cancel=cancel)
        item["duration"] = plan[-1].end if plan else 0.0
        out = render.default_out_path(s, item["name"])

        if engine == "capcut":
            if bool(item["values"].get("render_rebuild_draft", True)):
                log(f"[RENDER] Dựng lại draft '{s.draft_name}' trước khi nhờ CapCut xuất…")
                build(s, assets, plan, log, cancel=cancel)
            on_prog(5.0, 0.0)
            result = capcut_export.export(
                s.draft_name, out,
                res="" if s.render_res == "source" else str(s.render_res),
                fps=s.render_fps or s.fps, log=log, cancel=cancel,
                restart_capcut=True)
            if cid_clips.enabled(s):
                # mốc CID phải lấy trên CHÍNH file mp4 đã xuất → dò lại ngay
                try:
                    from .. import cid_scan
                    hint = cid_clips.load_report(cid_clips.report_dir(s) /
                                                 f"{cid_clips.REPORT_STEM}.json")
                    rep = cid_scan.scan_report(Path(result), hint, s.cid_pool_dir,
                                               cid_clips.ma_tap_of(s), log=log, cancel=cancel,
                                               fit=cid_clips.fit_mode(s))
                    cid_clips.write_report(rep, cid_clips.report_dir(s), also=Path(result),
                                           log=log)
                    self.q.put(("cidrep", None))
                except Cancelled:
                    raise
                except Exception as e:
                    log(f"[WARN] Không dò được mốc clip CID trên file mp4: {e}")
            return result

        srt = None
        if s.enable_subtitles and s.subtitle_source != "off" and s.render_burn_subs:
            srt = out.parent / f"{out.stem}.srt"
            if not build_srt(s, plan, srt, log):
                srt = None
        job = render.RenderJob(name=item["name"], settings=s, assets=assets,
                               plan=list(plan), out_path=out, srt_path=srt)
        render.Renderer(job, log=log,
                        progress=lambda phase, pct, eta: on_prog(pct, eta),
                        cancel=cancel).run()
        if cid_clips.enabled(s):
            self.q.put(("cidrep", None))
        return out

    def diagnose_capcut(self):
        """Liệt kê cửa sổ đang mở để tìm ra vì sao CapCut không tự render."""
        try:
            report = capcut_export.diagnose()
        except Exception as e:
            report = f"Không chẩn đoán được: {e}"
        self.log("")
        self.log("[EXPORT] ───── CHẨN ĐOÁN CAPCUT ─────")
        for line in report.splitlines():
            self.log("[EXPORT] " + line)
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(report)
            extra = "\n\nKết quả đã được chép vào clipboard — dán vào chat để được hỗ trợ."
        except tk.TclError:
            extra = ""
        messagebox.showinfo("Chẩn đoán CapCut", report[:1500] + extra)

    # ------------------------------------------------------------------ #
    # cập nhật
    # ------------------------------------------------------------------ #
    def check_updates(self, manual: bool = False):
        if getattr(self, "_checking_update", False):
            return
        self._checking_update = True
        if manual:
            self.set_status("Đang kiểm tra bản mới…")

        def work():
            info = None
            try:
                info = updater.check(APP_VERSION)
            except Exception:
                info = None
            self.q.put(("update", (info, manual)))

        threading.Thread(target=work, daemon=True).start()

    def _on_update(self, info, manual: bool):
        self._checking_update = False
        if info is None:
            if manual:
                self.set_status("Đang dùng bản mới nhất")
                messagebox.showinfo(
                    "Cập nhật",
                    f"Bạn đang dùng bản mới nhất ({APP_VERSION}).\n\n"
                    "Nếu vừa phát hành bản mới mà chưa thấy, hãy kiểm tra lại sau vài phút "
                    "— hoặc mở trang phát hành:\n" + updater.releases_url())
            return
        self._update_info = info
        self.log(f"[UPDATE] Có bản mới {info.version} ({info.size_mb:.1f} MB)")
        # Đã tải sẵn từ lần trước mà vẫn chạy bản cũ = lần trước bộ cài không mở
        # được. Đừng tải lại lần nữa; mở thẳng bộ cài (đã kiểm SHA-256 lại).
        cached = DOWNLOADS / info.name
        try:
            ready = cached.is_file() and updater.verify_package(cached, info.sha256)
        except OSError:
            ready = False
        if ready:
            if messagebox.askyesno(
                    "Cài bản cập nhật",
                    f"Bản {info.version} đã được tải về trước đó nhưng chưa cài xong "
                    f"(bạn vẫn đang dùng {APP_VERSION}).\n\n"
                    "Mở bộ cài ngay bây giờ? Tool sẽ tự đóng lại.\n\n"
                    f"File cài đặt: {cached}"):
                self.log(f"[UPDATE] Mở bộ cài đã tải sẵn: {cached}")
                updater.launch_installer(cached)
                self.root.after(200, self._quit_for_update)
            return
        notes = (info.notes or "").strip()
        if len(notes) > 600:
            notes = notes[:600] + "…"
        if not messagebox.askyesno(
                "Có bản mới",
                f"Bản mới {info.version} đã sẵn sàng (bạn đang dùng {APP_VERSION}).\n\n"
                f"{notes}\n\nTải về và cài ngay? "
                f"({info.size_mb:.1f} MB)"):
            return
        self.set_status("Đang tải bản cập nhật…")

        def work():
            try:
                path = updater.download(info, DOWNLOADS,
                                        progress=lambda p: self.q.put(("dlprog", p)),
                                        cancel=self.cancel_flag.is_set)
                self.q.put(("updone", path))
            except Exception as e:
                self.q.put(("uperr", str(e)))

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ #
    # hàng đợi & trạng thái
    # ------------------------------------------------------------------ #
    PHASE_LABEL = {"validate": "Kiểm tra cảnh", "build": "Dựng timeline",
                   "subtitles": "Tạo phụ đề", "save": "Ghi draft"}

    def poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                payload = item[1] if len(item) > 1 else None
                if kind == "log":
                    self.log(payload)
                elif kind == "progress":
                    self.on_progress(*payload)
                elif kind == "assets":
                    pages.update_asset_stats(self, payload)
                elif kind == "scenes":
                    plan, errors = payload
                    self.last_plan, self.last_errors = plan, errors
                    pages.fill_scene_table(self, plan, errors)
                    pages.update_plan_stats(self, plan, errors)
                elif kind == "qstate":
                    idx, status, pct, eta, out = payload
                    if 0 <= idx < len(self.render_queue):
                        row = self.render_queue[idx]
                        row.update(status=status, percent=pct, eta=eta)
                        if out:
                            row["out"] = out
                    pages.refresh_queue(self)
                elif kind == "rprog":
                    idx, name, pct, eta = payload
                    if 0 <= idx < len(self.render_queue):
                        self.render_queue[idx].update(percent=pct, eta=eta)
                    pages.update_render_progress(self, name, pct, eta)
                    self.progress_var.set(pct)
                    self.set_status(f"Render {name} — {pct:.0f}%")
                elif kind == "rnote":
                    self.render_note = payload
                    pages.update_render_progress(self, "", self.render_pct.get(), 0, payload)
                elif kind == "rdone":
                    message, ok = payload
                    pages.refresh_queue(self)
                    self.finish(message, ok, render_done=True)
                elif kind == "done":
                    ok = item[2] if len(item) > 2 else True
                    self.finish(payload, ok)
                elif kind == "cidrep":
                    pages.refresh_cid(self, payload)
                elif kind == "cid_done":
                    pages.cid_scan_done(self, payload)
                elif kind == "remotion":
                    if hasattr(self, "remotion_status"):
                        self.remotion_status.set(payload)
                elif kind == "remotion_done":
                    self._remotion_busy = False
                    btn = getattr(self, "remotion_install_btn", None)
                    if btn is not None:
                        btn.state(["!disabled"])
                elif kind == "update":
                    self._on_update(*payload)
                elif kind == "dlprog":
                    self.progress_var.set(payload)
                    self.set_status(f"Đang tải bản cập nhật… {payload:.0f}%")
                elif kind == "updone":
                    self.set_status("Đã tải xong bản cập nhật")
                    if messagebox.askyesno(
                            "Cài đặt bản mới",
                            "Đã tải xong và kiểm tra mã SHA-256 hợp lệ.\n\n"
                            "Đóng tool và chạy bộ cài ngay bây giờ?"):
                        updater.launch_installer(Path(payload))
                        self.root.after(200, self._quit_for_update)
                elif kind == "uperr":
                    self._checking_update = False
                    self.set_status("Cập nhật thất bại")
                    messagebox.showerror("Cập nhật thất bại", str(payload))
                elif kind == "cancelled":
                    self.set_busy(False)
                    self.running = False
                    self.mode = ""
                    self.progress_var.set(0)
                    self.set_status("Đã dừng")
                    self.log("[WARN] Tiến trình đã dừng.")
                    pages.refresh_queue(self)
                elif kind == "error":
                    self.set_busy(False)
                    self.running = False
                    self.mode = ""
                    self.progress.configure(style="Err.Horizontal.TProgressbar")
                    self.progress_var.set(100)
                    self.set_status("Có lỗi — xem nhật ký")
                    self.log("[ERROR] " + str(payload))
                    messagebox.showerror("Lỗi", str(payload)[:1800])
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def on_progress(self, phase: str, done: int, total: int):
        pct = 100.0 * done / total if total else 0.0
        self.progress_var.set(pct)
        label = self.PHASE_LABEL.get(phase, phase)
        self.set_status(f"{label} — {done}/{total}" if total > 1 else label)

    def finish(self, message: str, ok: bool, render_done: bool = False):
        was_render = self.mode == "render"
        self.running = False
        self.mode = ""
        self.set_busy(False)
        self.progress_var.set(100)
        self.progress.configure(style="Ok.Horizontal.TProgressbar" if ok
                                else "Err.Horizontal.TProgressbar")
        self.set_status("Hoàn thành" if ok else "Hoàn thành — có việc lỗi")
        pages.refresh_recent(self)
        if render_done:
            self.render_pct.set(100)
            self.render_job_lbl.configure(text=message)
            self.render_eta_lbl.configure(text="Thời gian còn lại: —")
            done_items = [i for i in self.render_queue if i["status"] == "done" and i["out"]]
            if ok and done_items and self.boolvars["render_open_when_done"].get():
                pages._open_folder(Path(done_items[-1]["out"]).parent)
        if ok:
            messagebox.showinfo("Hoàn thành", message)
        else:
            messagebox.showwarning("Hoàn thành với cảnh báo", message)
            if not was_render:
                self.show_settings_tab("scenes")

    def set_busy(self, busy: bool):
        state = "disabled" if busy else "normal"
        self.check_btn.configure(state=state)
        self.build_btn.configure(state=state)
        self.stop_btn.configure(state="normal" if busy else "disabled")
        if hasattr(self, "render_btn"):
            self.render_btn.configure(state=state)
            self.render_stop_btn.configure(state="normal" if busy else "disabled")

    def set_status(self, text: str):
        self.status_var.set(text)

    def log(self, message: str):
        if hasattr(self, "logview") and isinstance(self.logview, LogView):
            self.logview.append(message)

    def _quit_for_update(self):
        """Lưu cấu hình rồi thoát hẳn để bộ cài ghi đè được file .exe."""
        self.cancel_flag.set()
        try:
            self.persist()
        except Exception:
            pass
        self.root.destroy()

    def on_close(self):
        if self.running and not messagebox.askyesno(
                "Đang chạy", "Tiến trình chưa xong. Thoát ngay bây giờ?"):
            return
        try:
            self.persist()
        except Exception:
            pass
        self.root.destroy()


def _safe_float(raw, default=1.0) -> float:
    try:
        return float(str(raw).strip().replace(",", "."))
    except (TypeError, ValueError):
        return default


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
