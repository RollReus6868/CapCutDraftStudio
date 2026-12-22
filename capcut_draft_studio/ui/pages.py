"""Nội dung từng trang của CapCut Draft Studio.

Từ 0.4.0, năm mục cũ (Cảnh quay, Nhạc nền, Hiệu ứng SFX, Phụ đề, Nâng cao)
được gộp vào MỘT trang "Cài đặt" với dải tab ngang, và có thêm trang
"Render video" để xuất file mp4 ngay trong tool.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import animations, gaps, render
from ..inserts import parse_scene_list
from ..media import harvest_sfx_from_capcut, list_bgm_files, list_sfx_items
from ..styles import harvest_sub_styles, list_sub_styles
from ..subtitles import excel_columns, guess_excel_columns
from .widgets import (Badge, Card, GapDialog, LogView, MappedCombobox, PathPicker,
                      ScrollFrame, SegmentedTabs, SliderField, StatTile, field_row,
                      labeled_combo)

MODE_LABEL = {"CUT": "● Cắt", "SLOW": "● Chậm", "SPEEDUP": "● Nhanh", "IMAGE": "● Ảnh"}

SETTING_TABS = [
    ("scenes", "Cảnh quay"),
    ("music", "Nhạc nền"),
    ("sfx", "Hiệu ứng SFX"),
    ("subtitle", "Phụ đề"),
    ("advanced", "Nâng cao"),
]

SUB_SOURCE_CHOICES = (
    ("auto", "Tự động (ưu tiên manifest → Excel → Texts)"),
    ("manifest", "Chỉ _manifest.json"),
    ("excel", "Chỉ file Excel"),
    ("texts", "Chỉ thư mục Texts/"),
    ("off", "Tắt phụ đề"),
)

ENGINE_CHOICES = (
    ("ffmpeg", "ffmpeg — tool tự render (khuyến nghị)"),
    ("capcut", "CapCut — nhờ CapCut tự export (chỉ Windows)"),
)

GAP_MODE_CHOICES = (
    ("smart", "Thông minh — đọc lời thoại để biết chỗ nối câu"),
    ("fixed", "Cố định — mọi cảnh nghỉ như nhau"),
)

BGM_ORDER_CHOICES = (
    ("number", "Theo số thứ tự file (1, 2, 3 … 10, 11)"),
    ("random", "Ngẫu nhiên — mỗi lần dựng một thứ tự khác"),
)

HW_CHOICES = (
    ("auto", "Tự động — dùng card đồ hoạ nếu có"),
    ("cpu", "Chỉ CPU — chậm hơn nhưng chắc chắn chạy"),
)


def _open_folder(path: Path):
    """Mở thư mục bằng trình quản lý file của hệ điều hành."""
    p = Path(path)
    if not p.exists():
        messagebox.showwarning("Không tìm thấy", f"Không tồn tại:\n{p}")
        return
    try:
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer", str(p)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])
    except OSError as e:
        messagebox.showerror("Lỗi", str(e))


def _fmt_dur(sec: float) -> str:
    sec = max(0.0, float(sec))
    m, s = divmod(int(round(sec)), 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


# =========================================================================== #
# 1. TỔNG QUAN
# =========================================================================== #
def build_dashboard(app):
    page = app.pages["dashboard"]
    page.columnconfigure(0, weight=1)
    page.rowconfigure(2, weight=1)
    th = app.theme

    stats = ttk.Frame(page)
    stats.grid(row=0, column=0, sticky="ew", pady=(0, 16))
    for i in range(5):
        stats.columnconfigure(i, weight=1, uniform="stat")
    app.tiles = {}
    specs = [("audio", "File giọng đọc", "♪"), ("visual", "Video / Ảnh", "▣"),
             ("bgm", "Nhạc nền", "♫"), ("scenes", "Cảnh hợp lệ", "✓"),
             ("duration", "Tổng thời lượng", "◐")]
    for i, (key, label, icon) in enumerate(specs):
        tile = StatTile(stats, th, label, "—", color_key=key, icon=icon)
        tile.grid_in(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 10, 0))
        app.tiles[key] = tile

    paths = Card(page, th, "Thư mục làm việc",
                 "Ba đường dẫn bắt buộc. Huy hiệu bên phải cho biết đường dẫn có tồn tại hay không.",
                 accent="dashboard", icon="▦")
    paths.grid_in(row=1, column=0, sticky="ew", pady=(0, 16))
    paths.columnconfigure(0, weight=1)
    paths.columnconfigure(1, weight=1)

    PathPicker(paths, th, "Folder VIDEO — chứa Audio/, Videos/, Images/, Texts/",
               app.vars["input_dir"], "dir",
               on_change=lambda *_: (refresh_overview(app), refresh_music(app))
               ).grid(row=0, column=0, sticky="ew", padx=(0, 16), pady=(0, 14))
    PathPicker(paths, th, "Folder KÊNH — chứa Logo/, BGM/, Text Claim/, SFX/",
               app.vars["channel_dir"], "dir",
               on_change=lambda *_: app.refresh_all_lists()
               ).grid(row=0, column=1, sticky="ew", pady=(0, 14))
    PathPicker(paths, th, "Folder CapCut Drafts",
               app.vars["capcut_drafts"], "dir",
               hint="…/CapCut/User Data/Projects/com.lveditor.draft"
               ).grid(row=1, column=0, sticky="ew", padx=(0, 16))

    right = ttk.Frame(paths, style="Surface.TFrame")
    right.grid(row=1, column=1, sticky="ew")
    right.columnconfigure(0, weight=1)
    ttk.Label(right, text="Tên project CapCut", style="Field.TLabel").grid(
        row=0, column=0, columnspan=2, sticky="w")
    ttk.Entry(right, textvariable=app.vars["draft_name"]).grid(
        row=1, column=0, columnspan=2, sticky="ew", pady=(5, 12))

    ttk.Label(right, text="Khung hình", style="Field.TLabel").grid(row=2, column=0, sticky="w")
    ratio = ttk.Frame(right, style="Surface.TFrame")
    ratio.grid(row=3, column=0, sticky="w", pady=(3, 0))
    ttk.Radiobutton(ratio, text="Ngang 16:9", variable=app.vars["aspect"],
                    value="landscape").pack(side="left", padx=(0, 18))
    ttk.Radiobutton(ratio, text="Dọc 9:16", variable=app.vars["aspect"],
                    value="portrait").pack(side="left")

    fps_box = ttk.Frame(right, style="Surface.TFrame")
    fps_box.grid(row=2, column=1, rowspan=2, sticky="e")
    field_row(fps_box, th, "FPS", app.vars["fps"], width=8).pack(side="left", padx=(0, 12))
    labeled_combo(fps_box, th, "Hiệu ứng ảnh", app.vars["image_anim"],
                  animations.MODE_CHOICES, fallback=animations.MODE_VARIETY,
                  width=26).pack(side="left")

    bottom = ttk.Frame(page)
    bottom.grid(row=2, column=0, sticky="nsew")
    bottom.columnconfigure(1, weight=1)
    bottom.rowconfigure(0, weight=1)

    feat = Card(bottom, th, "Chức năng", "Tắt bớt để dựng nhanh hơn.",
                accent="scenes", icon="⚙")
    feat.grid_in(row=0, column=0, sticky="nsew", padx=(0, 16))
    from .app import BOOL_LABELS
    feat.columnconfigure(0, weight=1, uniform="feat")
    feat.columnconfigure(1, weight=1, uniform="feat")
    items = [(k, v) for k, v in BOOL_LABELS.items() if k in app.boolvars]
    half = (len(items) + 1) // 2
    for i, (key, label) in enumerate(items):
        r, c = (i, 0) if i < half else (i - half, 1)
        ttk.Checkbutton(feat, text=label, variable=app.boolvars[key]).grid(
            row=r, column=c, sticky="w", pady=1, padx=(0, 12))
    feat.rowconfigure(half, weight=1)
    actions = ttk.Frame(feat, style="Surface.TFrame")
    actions.grid(row=half + 1, column=0, columnspan=2, sticky="ews", pady=(18, 0))
    for i in range(3):
        actions.columnconfigure(i, weight=1, uniform="act")
    ttk.Button(actions, text="Lưu cài đặt kênh", style="Secondary.TButton",
               command=app.save_channel).grid(row=0, column=0, sticky="ew", padx=(0, 8))
    ttk.Button(actions, text="Làm mới asset", style="Ghost.TButton",
               command=app.refresh_all_lists).grid(row=0, column=1, sticky="ew", padx=(0, 8))
    ttk.Button(actions, text="Mở folder VIDEO", style="Ghost.TButton",
               command=lambda: _open_folder(Path(app.vars["input_dir"].get()))
               ).grid(row=0, column=2, sticky="ew")

    logcard = Card(bottom, th, padding=16, accent="bgm")
    logcard.grid_in(row=0, column=1, sticky="nsew")
    app.logview = LogView(logcard, th, height=11)
    app.logview.pack(fill="both", expand=True)


def refresh_overview(app):
    """Đếm nhanh file trong folder VIDEO để hiện lên ô thống kê."""
    from ..models import AUDIO_EXTS, IMAGE_EXTS, VIDEO_EXTS
    if not hasattr(app, "tiles"):
        return
    raw = app.vars["input_dir"].get().strip()
    base = Path(raw) if raw else None

    def count(sub, exts):
        d = base / sub if base else None
        if not d or not d.is_dir():
            return 0
        return sum(1 for f in d.iterdir()
                   if f.is_file() and f.suffix.lower() in exts and f.stem.isdigit())

    audio = 0
    if base and base.is_dir():
        for name in ("Audio", "Voice", "Voices", "audio", "voice"):
            audio = count(name, AUDIO_EXTS)
            if audio:
                break
    visual = count("Videos", VIDEO_EXTS) + count("Images", IMAGE_EXTS)
    app.tiles["audio"].set(audio or "—")
    app.tiles["visual"].set(visual or "—")
    app.tiles["bgm"].set(len(list_bgm_files(app.bgm_folder())) or "—")


def update_asset_stats(app, assets):
    if not hasattr(app, "tiles"):
        return
    app.tiles["audio"].set(len(assets.audios))
    app.tiles["visual"].set(len(assets.videos) + len(assets.images))
    app.tiles["bgm"].set(len(assets.bgm_files))


def update_plan_stats(app, plan, errors):
    if not hasattr(app, "tiles"):
        return
    app.tiles["scenes"].set(f"{len(plan)}" + (f" / {len(plan)+len(errors)}" if errors else ""))
    total = plan[-1].end if plan else 0.0
    app.tiles["duration"].set(_fmt_dur(total))


# =========================================================================== #
# 2. CÀI ĐẶT — một trang, năm tab con
# =========================================================================== #
def build_settings(app):
    page = app.pages["settings"]
    page.columnconfigure(0, weight=1)
    page.rowconfigure(1, weight=1)
    th = app.theme

    app.settings_tabs = SegmentedTabs(page, th, SETTING_TABS,
                                      on_change=lambda k: show_setting_tab(app, k))
    app.settings_tabs.grid(row=0, column=0, sticky="ew", pady=(0, 14))

    holder = ttk.Frame(page)
    holder.grid(row=1, column=0, sticky="nsew")
    holder.columnconfigure(0, weight=1)
    holder.rowconfigure(0, weight=1)
    app.setting_pages = {}
    for key, _ in SETTING_TABS:
        frame = ttk.Frame(holder)
        frame.grid(row=0, column=0, sticky="nsew")
        app.setting_pages[key] = frame

    build_scenes(app, app.setting_pages["scenes"])
    build_music(app, app.setting_pages["music"])
    build_sfx(app, app.setting_pages["sfx"])
    build_subtitle(app, app.setting_pages["subtitle"])
    build_advanced(app, app.setting_pages["advanced"])
    show_setting_tab(app, "scenes")


def show_setting_tab(app, key: str):
    frame = app.setting_pages.get(key)
    if frame is not None:
        # Chỉ giữ tab đang xem trên màn hình: tab ẩn bị gỡ khỏi lưới để Tk
        # không phải xếp lại / vẽ lại nó mỗi lần cửa sổ đổi cỡ.
        for other in app.setting_pages.values():
            if other is not frame:
                other.grid_remove()
        frame.grid()
        frame.tkraise()
        app.settings_tabs.current = key
        app.settings_tabs._paint()


# --------------------------------------------------------------------------- #
# 2a. Cảnh quay
# --------------------------------------------------------------------------- #
SCENE_COLS = [
    ("num", "Cảnh", 62, "center"),
    ("mode", "Chế độ", 76, "center"),
    ("audio", "Giọng đọc", 140, "w"),
    ("dur", "Dài", 62, "center"),
    ("gap", "Nghỉ", 104, "center"),
    ("visual", "Hình ảnh / video", 150, "w"),
    ("speed", "Tốc độ", 68, "center"),
    ("start", "Bắt đầu", 70, "center"),
    ("note", "Ghi chú", 280, "w"),
]


def build_scenes(app, page):
    page.columnconfigure(0, weight=1)
    page.rowconfigure(1, weight=1)
    th = app.theme

    bar = Card(page, th, padding=14, accent="settings")
    bar.grid_in(row=0, column=0, sticky="ew", pady=(0, 12))
    app.scene_filter = tk.StringVar(value="all")
    ttk.Label(bar, text="Lọc:", style="Field.TLabel").pack(side="left", padx=(0, 10))
    for value, label in [("all", "Tất cả"), ("CUT", "Cắt"), ("SLOW", "Chậm"),
                         ("SPEEDUP", "Nhanh"), ("IMAGE", "Ảnh"), ("ERR", "Lỗi")]:
        ttk.Radiobutton(bar, text=label, variable=app.scene_filter, value=value,
                        command=lambda: _apply_scene_filter(app)).pack(side="left", padx=(0, 14))
    app.scene_summary = ttk.Label(bar, text="Chưa có dữ liệu — bấm KIỂM TRA.",
                                  style="SurfaceDim.TLabel")
    app.scene_summary.pack(side="right")

    table_card = Card(page, th, padding=1, accent="settings")
    table_card.grid_in(row=1, column=0, sticky="nsew")
    wrap = ttk.Frame(table_card, style="Surface.TFrame")
    wrap.pack(fill="both", expand=True)

    tree = ttk.Treeview(wrap, columns=[c[0] for c in SCENE_COLS], show="headings",
                        selectmode="browse")
    for key, label, width, anchor in SCENE_COLS:
        tree.heading(key, text=label, anchor=anchor)
        tree.column(key, width=width, minwidth=48, anchor=anchor,
                    stretch=(key in ("visual", "note")))
    vsb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=vsb.set)
    tree.pack(side="left", fill="both", expand=True)
    vsb.pack(side="right", fill="y")
    tree.bind("<Double-1>", lambda e: _edit_gap(app))
    app.scene_tree = tree
    _configure_scene_tags(app)
    th.on_change(lambda c: _configure_scene_tags(app))
    app.scene_rows = []


def _configure_scene_tags(app):
    """Mỗi chế độ dựng một màu nền riêng — liếc bảng là thấy ngay tỉ lệ."""
    th = app.theme
    c = th.c
    t = app.scene_tree
    t.tag_configure("odd", background=c["row_alt"])
    t.tag_configure("even", background=c["surface"])
    for mode, col in th.mode_color.items():
        t.tag_configure(f"m{mode}", background=th.soft(col, 0.14), foreground=c["text"])
    t.tag_configure("mERR", background=th.soft(th.mode_color["ERR"], 0.20),
                    foreground=th.mode_color["ERR"])


def _ad_scene_set(app) -> set[int]:
    """Số cảnh sẽ có quảng cáo chèn phía sau (theo cài đặt đang hiện)."""
    try:
        if not app.boolvars["enable_ad"].get():
            return set()
        return set(parse_scene_list(app.vars["ad_after"].get()))
    except Exception:
        return set()


def fill_scene_table(app, plan, errors):
    rows = []
    ads = _ad_scene_set(app)
    for p in plan:
        rows.append({
            "mode": p.mode,
            "values": (
                f"{p.number:04d}",
                MODE_LABEL.get(p.mode, p.mode),
                p.audio_path.name,
                _fmt_dur(p.audio_duration),
                _gap_cell(p),
                p.visual_path.name,
                f"{p.speed:.2f}×" if p.mode in ("SLOW", "SPEEDUP") else "1.00×",
                _fmt_dur(p.start),
                _scene_note(p) + (" · ▶ chèn quảng cáo sau cảnh này" if p.number in ads else "")
                + _overlay_note(plan, p.number) + _sound_note(plan, p.number),
            ),
        })
    for e in errors:
        num, _, rest = str(e).partition(":")
        rows.append({
            "mode": "ERR",
            "values": (num.strip(), "Lỗi", "—", "—", "—", "—", "—", "—",
                       rest.strip() or str(e)),
        })
    rows.sort(key=lambda r: r["values"][0])
    app.scene_rows = rows
    _apply_scene_filter(app)

    counts = {m: sum(1 for r in rows if r["mode"] == m)
              for m in ("CUT", "SLOW", "SPEEDUP", "IMAGE", "ERR")}
    total = plan[-1].end if plan else 0
    app.scene_summary.configure(
        text=(f"Cắt {counts['CUT']}  ·  Chậm {counts['SLOW']}  ·  Nhanh {counts['SPEEDUP']}"
              f"  ·  Ảnh {counts['IMAGE']}  ·  Lỗi {counts['ERR']}  ·  Tổng {_fmt_dur(total)}"),
        style="Err.TLabel" if counts["ERR"] else "SurfaceDim.TLabel")


def _overlay_note(plan, number: int) -> str:
    kinds = (getattr(plan, "overlays", None) or {}).get(number)
    return f" · ✎ chữ: {', '.join(kinds)}" if kinds else ""


def _sound_note(plan, number: int) -> str:
    kinds = (getattr(plan, "sounds", None) or {}).get(number)
    return f" · ♪ {', '.join(kinds)}" if kinds else ""


def _gap_cell(p) -> str:
    """Ô cột Nghỉ: vừa số giây vừa tên mức, có dấu ✎ nếu do người dùng đặt."""
    level = getattr(p, "gap_level", "full")
    mark = " ✎" if level == "manual" else ""
    if not p.gap:
        return ("nối liền" + mark) if level in ("join", "manual") else "—"
    label = gaps.LEVEL_LABELS.get(level, "")
    short = {"Nghỉ ngắn": "ngắn", "Nghỉ dài": "dài", "Nghỉ đủ": ""}.get(label, "")
    return f"{p.gap:.2f}s {short}".strip() + mark


def _scene_note(p) -> str:
    reason = getattr(p, "gap_reason", "")
    extra = f" · nghỉ {p.gap:.2f}s" if p.gap else ""
    if reason:
        extra += f" ({reason})"
    if p.mode == "SLOW":
        return f"Video {p.video_duration:.1f}s ngắn hơn giọng đọc → làm chậm{extra}"
    if p.mode == "SPEEDUP":
        return f"Video {p.video_duration:.1f}s dài hơn giọng đọc → tăng tốc{extra}"
    if p.mode == "IMAGE":
        return f"Ảnh tĩnh + hiệu ứng Ken Burns{extra}"
    return f"Cắt video theo độ dài giọng đọc{extra}"


def _edit_gap(app):
    """Nhấp đúp một dòng để đặt riêng khoảng nghỉ sau cảnh đó."""
    selection = app.scene_tree.selection()
    if not selection:
        return
    values = app.scene_tree.item(selection[0], "values")
    raw = str(values[0]).strip().lstrip("0") or "0"
    if not raw.isdigit():
        messagebox.showinfo("Cảnh lỗi", "Dòng này là cảnh lỗi, chưa có khoảng nghỉ để chỉnh.")
        return
    number = int(raw)
    scene = next((p for p in app.last_plan if p.number == number), None)
    if scene is not None and scene is app.last_plan[-1]:
        messagebox.showinfo("Cảnh cuối", "Cảnh cuối không có khoảng nghỉ phía sau.")
        return
    dialog = GapDialog(app.root, app.theme, number,
                       current=app.gap_overrides.get(str(number), ""),
                       reason=getattr(scene, "gap_reason", ""))
    app.root.wait_window(dialog)
    if dialog.result is None:
        return
    if dialog.result:
        app.gap_overrides[str(number)] = dialog.result
        app.log(f"[PLAN] Cảnh {number:04d}: đặt riêng khoảng nghỉ = {dialog.result}")
    else:
        app.gap_overrides.pop(str(number), None)
        app.log(f"[PLAN] Cảnh {number:04d}: trả khoảng nghỉ về tự động")
    app.persist()
    if not app.running:
        app.start(False)          # tính lại cả bảng vì mốc thời gian dịch theo


def _apply_scene_filter(app):
    tree = app.scene_tree
    tree.delete(*tree.get_children())
    want = app.scene_filter.get()
    for row in app.scene_rows:
        if want != "all" and row["mode"] != want:
            continue
        tree.insert("", "end", values=row["values"], tags=(f"m{row['mode']}",))


# --------------------------------------------------------------------------- #
# 2b. Nhạc nền
# --------------------------------------------------------------------------- #
def build_music(app, page):
    page.columnconfigure(0, weight=1)
    page.rowconfigure(1, weight=1)
    th = app.theme

    bar = Card(page, th, padding=14)
    bar.grid_in(row=0, column=0, sticky="ew", pady=(0, 12))
    top = ttk.Frame(bar, style="Surface.TFrame")
    top.pack(fill="x")
    ttk.Label(top, text="Intro = mở đầu (to hơn) · Nền = phát xoay vòng suốt video · "
                        "Hệ số nhân với âm lượng gốc.",
              style="SurfaceDim.TLabel").pack(side="left")
    ttk.Button(top, text="Làm mới", style="Ghost.TButton",
               command=lambda: refresh_music(app)).pack(side="right")
    ttk.Button(top, text="Mở folder", style="Ghost.TButton",
               command=lambda: _open_folder(app.bgm_folder())).pack(side="right", padx=(0, 6))
    ttk.Button(top, text="Thêm file nhạc…", style="Secondary.TButton",
               command=lambda: _add_music(app)).pack(side="right", padx=(0, 8))
    order = ttk.Frame(bar, style="Surface.TFrame")
    order.pack(fill="x", pady=(10, 0))
    ttk.Label(order, text="Thứ tự chèn nhạc nền:", style="Field.TLabel").pack(side="left")
    MappedCombobox(order, app.vars["bgm_order"], BGM_ORDER_CHOICES, fallback="number",
                   width=40).pack(side="left", padx=(10, 0))

    card = Card(page, th, padding=14)
    card.grid_in(row=1, column=0, sticky="nsew")
    app.music_scroll = ScrollFrame(card, th)
    app.music_scroll.pack(fill="both", expand=True)
    app.music_wrap = app.music_scroll.inner


def refresh_music(app):
    if not hasattr(app, "music_wrap"):
        return
    old = {r["name"]: {"intro": r["intro"].get(), "bg": r["bg"].get(),
                       "volume": r["volume"].get()} for r in app.music_rows}
    for w in app.music_wrap.winfo_children():
        w.destroy()
    app.music_rows = []
    files = list_bgm_files(app.bgm_folder())
    app.music_wrap.columnconfigure(0, weight=1)

    if not files:
        ttk.Label(app.music_wrap,
                  text="Chưa có file nhạc. Đặt file .mp3/.wav vào folder BGM của kênh, "
                       "hoặc bấm “Thêm file nhạc…”.",
                  style="Dim.TLabel", wraplength=720).grid(row=0, column=0, sticky="w", pady=22)
        return

    for col, w in ((0, 1), (1, 0), (2, 0), (3, 0)):
        app.music_wrap.columnconfigure(col, weight=w, minsize=(0 if w else 82))
    ttk.Label(app.music_wrap, text="Tên file", style="Dim.TLabel").grid(
        row=0, column=0, sticky="w", pady=(0, 10))
    for i, t in enumerate(("Intro", "Nền", "Hệ số"), start=1):
        ttk.Label(app.music_wrap, text=t, style="Dim.TLabel").grid(
            row=0, column=i, pady=(0, 10))

    for i, f in enumerate(files):
        state = old.get(f.name, {"intro": i == 0, "bg": True, "volume": "1.0"})
        intro = tk.BooleanVar(value=bool(state["intro"]))
        bg = tk.BooleanVar(value=bool(state["bg"]))
        vol = tk.StringVar(value=str(state["volume"]))
        r = i + 1
        ttk.Label(app.music_wrap, text=f.name).grid(row=r, column=0, sticky="w", pady=4)
        ttk.Checkbutton(app.music_wrap, text="", variable=intro,
                        style="Plain.TCheckbutton").grid(row=r, column=1, pady=4)
        ttk.Checkbutton(app.music_wrap, text="", variable=bg,
                        style="Plain.TCheckbutton").grid(row=r, column=2, pady=4)
        ttk.Entry(app.music_wrap, textvariable=vol, width=7, justify="center").grid(
            row=r, column=3, pady=4, padx=(6, 12))
        app.music_rows.append({"name": f.name, "path": f, "intro": intro,
                               "bg": bg, "volume": vol})
    refresh_overview(app)


def _add_music(app):
    src = filedialog.askopenfilename(title="Chọn file nhạc",
                                     filetypes=[("Âm thanh", "*.mp3 *.wav *.m4a *.aac *.flac"),
                                                ("Tất cả", "*.*")])
    if not src:
        return
    dest = app.bgm_folder()
    try:
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest / Path(src).name)
    except OSError as e:
        messagebox.showerror("Lỗi", str(e))
        return
    refresh_music(app)
    app.log(f"[OK] Đã thêm nhạc: {Path(src).name}")


# --------------------------------------------------------------------------- #
# 2c. SFX
# --------------------------------------------------------------------------- #
def build_sfx(app, page):
    page.columnconfigure(0, weight=1)
    page.rowconfigure(1, weight=1)
    th = app.theme

    bar = Card(page, th, padding=14)
    bar.grid_in(row=0, column=0, sticky="ew", pady=(0, 12))
    ttk.Label(bar, text="off = bỏ qua · placed = chèn vào timeline · "
                        "muted = nạp sẵn nhưng tắt tiếng để tự dùng trong CapCut.",
              style="SurfaceDim.TLabel").pack(side="left")
    for text, cmd, style in [("Nhập từ CapCut", lambda: _harvest_sfx(app), "Ghost.TButton"),
                             ("Thêm file…", lambda: _add_sfx(app), "Secondary.TButton"),
                             ("Tất cả placed", lambda: _bulk_sfx(app, "placed"), "Ghost.TButton"),
                             ("Tất cả muted", lambda: _bulk_sfx(app, "muted"), "Ghost.TButton"),
                             ("Tắt hết", lambda: _bulk_sfx(app, "off"), "Ghost.TButton")]:
        ttk.Button(bar, text=text, style=style, command=cmd).pack(side="right", padx=(0, 6))

    card = Card(page, th, padding=14)
    card.grid_in(row=1, column=0, sticky="nsew")
    app.sfx_scroll = ScrollFrame(card, th)
    app.sfx_scroll.pack(fill="both", expand=True)
    app.sfx_wrap = app.sfx_scroll.inner


def refresh_sfx(app):
    if not hasattr(app, "sfx_wrap"):
        return
    from .app import SFX_LIBRARY
    old = {r["name"]: r["role"].get() for r in app.sfx_rows}
    for w in app.sfx_wrap.winfo_children():
        w.destroy()
    app.sfx_rows = []
    ch = app.vars["channel_dir"].get().strip()
    items = list_sfx_items(SFX_LIBRARY, Path(ch) if ch else Path("."))
    app.sfx_wrap.columnconfigure(0, weight=1)

    if not items:
        ttk.Label(app.sfx_wrap,
                  text="Chưa có SFX. Thêm file vào folder SFX của kênh, bấm “Thêm file…”, "
                       "hoặc “Nhập từ CapCut” để lấy SFX từ các draft có sẵn.",
                  style="Dim.TLabel", wraplength=720).grid(row=0, column=0, sticky="w", pady=22)
        return

    app.sfx_wrap.columnconfigure(1, weight=1)
    ttk.Label(app.sfx_wrap, text="Nhóm", style="Dim.TLabel").grid(
        row=0, column=0, sticky="w", pady=(0, 10))
    ttk.Label(app.sfx_wrap, text="Tên file", style="Dim.TLabel").grid(
        row=0, column=1, sticky="w", pady=(0, 10))
    ttk.Label(app.sfx_wrap, text="Vai trò", style="Dim.TLabel").grid(
        row=0, column=2, pady=(0, 10), padx=(0, 12))
    for i, it in enumerate(items, start=1):
        role = tk.StringVar(value=old.get(it["name"], "off"))
        ttk.Label(app.sfx_wrap, text=it["category"], style="Dim.TLabel", width=16).grid(
            row=i, column=0, sticky="w", pady=4)
        ttk.Label(app.sfx_wrap, text=it["name"]).grid(row=i, column=1, sticky="w", pady=4)
        ttk.Combobox(app.sfx_wrap, textvariable=role, state="readonly", width=10,
                     values=["off", "placed", "muted"]).grid(
            row=i, column=2, pady=4, padx=(10, 12))
        app.sfx_rows.append({"name": it["name"], "path": it["path"], "role": role})


def _bulk_sfx(app, role: str):
    for r in app.sfx_rows:
        r["role"].set(role)


def _add_sfx(app):
    from .app import SFX_LIBRARY
    src = filedialog.askopenfilename(title="Chọn file SFX",
                                     filetypes=[("Âm thanh", "*.mp3 *.wav *.m4a *.aac"),
                                                ("Tất cả", "*.*")])
    if not src:
        return
    dest = SFX_LIBRARY / "added"
    try:
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest / Path(src).name)
    except OSError as e:
        messagebox.showerror("Lỗi", str(e))
        return
    refresh_sfx(app)
    app.log(f"[OK] Đã thêm SFX: {Path(src).name}")


def _harvest_sfx(app):
    from .app import SFX_LIBRARY
    cap = app.vars["capcut_drafts"].get().strip()
    if not cap:
        messagebox.showwarning("Thiếu đường dẫn", "Chọn folder CapCut Drafts ở trang Tổng quan.")
        return
    n = harvest_sfx_from_capcut(SFX_LIBRARY, Path(cap), app.log)
    refresh_sfx(app)
    messagebox.showinfo("SFX", f"Đã nhập {n} file SFX mới từ CapCut.")


# --------------------------------------------------------------------------- #
# 2d. Phụ đề
# --------------------------------------------------------------------------- #
def build_subtitle(app, page):
    page.columnconfigure(0, weight=1)
    page.rowconfigure(0, weight=1)
    th = app.theme
    scroll = ScrollFrame(page, th)
    scroll.grid(row=0, column=0, sticky="nsew")
    host = scroll.inner
    host.columnconfigure(0, weight=1)

    src = Card(host, th, "Nguồn lời thoại",
               "Tự động = ưu tiên _manifest.json, rồi Excel, rồi Texts/*.txt.",
               accent="settings", icon="✎")
    src.grid_in(row=0, column=0, sticky="ew", pady=(0, 16))
    src.columnconfigure(1, weight=1)
    labeled_combo(src, th, "Nguồn", app.vars["subtitle_source"], SUB_SOURCE_CHOICES,
                  fallback="auto", width=38).grid(row=0, column=0, sticky="w", pady=(0, 14))

    PathPicker(src, th, "File Excel (nếu dùng nguồn Excel)", app.vars["subtitle_file"], "file",
               filetypes=[("Excel", "*.xlsx *.xlsm"), ("Tất cả", "*.*")]).grid(
        row=1, column=0, columnspan=2, sticky="ew")
    ttk.Button(src, text="Đọc cột từ Excel", style="Secondary.TButton",
               command=lambda: _load_excel(app)).grid(row=2, column=0, sticky="w", pady=(12, 14))

    cols = ttk.Frame(src, style="Surface.TFrame")
    cols.grid(row=3, column=0, columnspan=2, sticky="ew")
    for i in range(3):
        cols.columnconfigure(i, weight=1, uniform="xlcols")
    field_row(cols, th, "Sheet", app.vars["excel_sheet"]).grid(
        row=0, column=0, sticky="ew", padx=(0, 14))
    field_row(cols, th, "Cột lời thoại", app.vars["excel_script_col"],
              hint="Để trống = cột B. Gõ được tên cột, chữ cái (B) hoặc số (2).").grid(
        row=0, column=1, sticky="new", padx=(0, 14))
    field_row(cols, th, "Cột số cảnh", app.vars["excel_scene_col"],
              hint="Để trống = cột A (STT).").grid(
        row=0, column=2, sticky="new")

    style_card = Card(host, th, "Kiểu chữ & chuyển cảnh",
                      "Nhập style từ các draft CapCut có sẵn rồi áp lại sau khi import SRT.")
    style_card.grid_in(row=1, column=0, sticky="ew", pady=(0, 16))
    style_card.columnconfigure(1, weight=1)
    ttk.Label(style_card, text="Style phụ đề", style="Field.TLabel").grid(
        row=0, column=0, sticky="w")
    app.style_cb = ttk.Combobox(style_card, textvariable=app.vars["subtitle_style"],
                                state="readonly")
    app.style_cb.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0))
    btns = ttk.Frame(style_card, style="Surface.TFrame")
    btns.grid(row=1, column=2, sticky="w", padx=(12, 0), pady=(5, 0))
    ttk.Button(btns, text="Làm mới", style="Ghost.TButton",
               command=lambda: refresh_styles(app)).pack(side="left", padx=(0, 6))
    ttk.Button(btns, text="Nhập từ CapCut", style="Ghost.TButton",
               command=lambda: _harvest_styles(app)).pack(side="left")

    low = ttk.Frame(style_card, style="Surface.TFrame")
    low.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(16, 0))
    for i in range(2):
        low.columnconfigure(i, weight=1)
    field_row(low, th, "Kiểu chuyển cảnh", app.vars["transition_type"],
              hint="Tên hiệu ứng theo pycapcut, mặc định 叠化 (hòa tan).").grid(
        row=0, column=0, sticky="ew", padx=(0, 14))
    field_row(low, th, "Số từ tối đa mỗi dòng", app.vars["sub_max_words"]).grid(
        row=0, column=1, sticky="ew")

    shadow = Card(host, th, "Bóng đổ chữ",
                  "Mặc định BẬT với độ mờ 90% để chữ luôn tách khỏi nền, "
                  "áp cho cả draft CapCut lẫn bản render mp4.", accent="settings")
    shadow.grid_in(row=2, column=0, sticky="ew")
    shadow.columnconfigure(0, weight=1)
    shadow.columnconfigure(1, weight=1)
    ttk.Checkbutton(shadow, text="Bật bóng đổ cho phụ đề",
                    variable=app.boolvars["sub_shadow"]).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))
    SliderField(shadow, th, "Độ mờ bóng", app.vars["sub_shadow_alpha"],
                from_=0.0, to=1.0, step=0.05, decimals=2,
                unit="0 = trong suốt · 1 = đen đặc",
                hint="Mặc định 0.90 (90%).").grid(row=1, column=0, sticky="ew", padx=(0, 16))
    SliderField(shadow, th, "Khoảng cách bóng", app.vars["sub_shadow_distance"],
                from_=0.0, to=20.0, step=0.5, decimals=1, unit="điểm",
                hint="Mặc định 5.0 — bóng đổ chéo xuống phải.").grid(
        row=1, column=1, sticky="ew")
    build_overlay_card(app, host, th, row=3)
    refresh_styles(app)


def build_overlay_card(app, host, th, row: int):
    """Đồ họa chữ (0.6.0): thẻ chương, trích dẫn, câu chốt, dấu mộc, danh sách…"""
    from .. import overlays as ovl
    card = Card(host, th, "Đồ họa chữ trên hình",
                "Tool tự tìm file có chữ 'overlay' (overlay.xlsx / .csv) trong folder VIDEO: "
                "mỗi dòng một đồ họa — cột scene, type, text, sub, label, until. "
                f"{len(ovl.KINDS)} kiểu (trích dẫn, mốc nơi chốn, so sánh, dòng thời gian, "
                "giấy cổ… — xem trang Hướng dẫn). Hiện/tắt bằng keyframe mượt; áp cho cả "
                "draft CapCut lẫn file mp4.",
                accent="settings", icon="✎")
    card.grid_in(row=row, column=0, sticky="ew", pady=(16, 0))
    card.columnconfigure(0, weight=1)
    card.columnconfigure(1, weight=1)
    top = ttk.Frame(card, style="Surface.TFrame")
    top.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
    ttk.Checkbutton(top, text="Bật đồ họa chữ", variable=app.boolvars["enable_overlays"]).pack(
        side="left", padx=(0, 18))
    ttk.Checkbutton(top, text="Trích dẫn đánh máy từng ký tự",
                    variable=app.boolvars["overlay_typewriter"]).pack(side="left", padx=(0, 18))
    ttk.Checkbutton(top, text="Hiện đúng lúc giọng đọc nói tới",
                    variable=app.boolvars["overlay_sync"]).pack(side="left", padx=(0, 18))
    ttk.Checkbutton(top, text="Không để đồ họa che nhau",
                    variable=app.boolvars["overlay_avoid_overlap"]).pack(side="left")
    PathPicker(card, th, "File đồ họa chữ (để trống = tự tìm trong folder VIDEO)",
               app.vars["overlay_file"], "file",
               filetypes=[("Excel / CSV", "*.xlsx *.xlsm *.csv *.tsv"), ("Tất cả", "*.*")]).grid(
        row=1, column=0, columnspan=2, sticky="ew", pady=(0, 14))
    colors = ttk.Frame(card, style="Surface.TFrame")
    colors.grid(row=2, column=0, columnspan=2, sticky="ew")
    for i in range(2):
        colors.columnconfigure(i, weight=1, uniform="ovc")
    field_row(colors, th, "Màu nhấn (vàng)", app.vars["overlay_accent"],
              hint="Mã hex, mặc định #C9A45C — đổi theo bảng màu video").grid(
        row=0, column=0, sticky="new", padx=(0, 16))
    field_row(colors, th, "Màu dấu mộc", app.vars["overlay_stamp"],
              hint="Mặc định #B3261E (đỏ)").grid(row=0, column=1, sticky="new")
    SliderField(card, th, "Độ đậm hộp nền", app.vars["overlay_box_alpha"],
                from_=0.3, to=1.0, step=0.05, decimals=2, unit="1 = đen đặc",
                hint="Mặc định 0.80").grid(row=3, column=0, sticky="ew", padx=(0, 16),
                                         pady=(14, 0))
    SliderField(card, th, "Cỡ chữ", app.vars["overlay_scale"],
                from_=0.6, to=1.6, step=0.05, decimals=2, unit="× cỡ chuẩn",
                hint="Mặc định 1.00").grid(row=3, column=1, sticky="ew", pady=(14, 0))
    SliderField(card, th, "Chữ trích dẫn hiện trước giọng đọc", app.vars["overlay_quote_lead"],
                from_=0.0, to=2.0, step=0.05, decimals=2, unit="giây",
                hint="Mặc định 0.75 (0.5–1 giây là vừa để kịp đọc)").grid(
        row=4, column=0, sticky="ew", padx=(0, 16), pady=(14, 0))
    from ..overlay_draw import PACKS
    labeled_combo(card, th, "Bộ giao diện", app.vars["overlay_pack"],
                  [("file", "Theo file đồ họa (sheet GIAO DIEN)")]
                  + [(k, f"{p.title} — {p.hint}") for k, p in PACKS.items()],
                  fallback="file", width=30,
                  hint="Font, hộp, màu, chuyển động — mỗi video một bộ").grid(
        row=4, column=1, sticky="nw", pady=(14, 0))
    btns = ttk.Frame(card, style="Surface.TFrame")
    btns.grid(row=5, column=0, columnspan=2, sticky="w", pady=(16, 0))
    ttk.Button(btns, text="Tạo file mẫu", style="Secondary.TButton",
               command=lambda: _overlay_template(app)).pack(side="left", padx=(0, 8))
    ttk.Button(btns, text="Xem thử đồ họa", style="Secondary.TButton",
               command=lambda: _overlay_preview(app)).pack(side="left")
    build_remotion_block(app, card, row=6)


def build_remotion_block(app, card, row: int):
    """0.7.0: TERM, TIMELINE vẽ bằng Remotion — clip chuyển động có nền trong suốt."""
    box = ttk.Frame(card, style="Surface.TFrame")
    box.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(18, 0))
    box.columnconfigure(0, weight=1)
    ttk.Checkbutton(box, text="Vẽ thẻ từ gốc (TERM) và dòng thời gian (TIMELINE) bằng Remotion",
                    variable=app.boolvars["enable_remotion"]).grid(row=0, column=0, sticky="w")
    ttk.Label(box, style="Hint.TLabel", wraplength=900, justify="left",
              text="Chuyển động mượt hơn, chữ Hebrew / Hy Lạp chuẩn. Mỗi đồ họa vẽ thành một clip "
                   "nền trong suốt (khoảng 25 giây / đồ họa, lần sau dùng lại nếu không đổi). Cần "
                   "Node.js 18+ và bấm 'Cài Remotion' một lần. Chưa cài hoặc vẽ hỏng thì tool tự "
                   "dùng bản vẽ thường. Remotion miễn phí cho cá nhân và nhóm tới 3 người."
              ).grid(row=1, column=0, sticky="w", pady=(4, 8))
    app.remotion_status = tk.StringVar(value="Đang kiểm tra Remotion…")
    line = ttk.Frame(box, style="Surface.TFrame")
    line.grid(row=2, column=0, sticky="w")
    app.remotion_install_btn = ttk.Button(line, text="Cài Remotion", style="Secondary.TButton",
                                          command=lambda: _remotion_install(app))
    app.remotion_install_btn.pack(side="left", padx=(0, 8))
    ttk.Button(line, text="Kiểm tra", style="Ghost.TButton",
               command=lambda: _remotion_check(app)).pack(side="left", padx=(0, 14))
    ttk.Label(line, textvariable=app.remotion_status, style="Surface.TLabel").pack(side="left")
    _remotion_check(app, quiet=True)


def _remotion_check(app, quiet: bool = False):
    """Kiểm tra trong luồng phụ (chạy node --version) rồi báo về giao diện."""
    import threading
    from .. import remotion

    def work():
        try:
            st = remotion.status()
            text = st.text()
        except Exception as e:          # không để lỗi kiểm tra làm hỏng giao diện
            text = f"Không kiểm tra được: {e}"
            st = None
        app.q.put(("remotion", text))
        if not quiet:
            app.q.put(("log", (f"[OK] Remotion: {text}" if st and st.ready
                               else f"[WARN] Remotion: {text}")))
    threading.Thread(target=work, daemon=True).start()


def _remotion_install(app):
    import threading
    from .. import remotion
    if getattr(app, "_remotion_busy", False):
        return
    if not remotion.find_node():
        if messagebox.askyesno(
                "Cần Node.js",
                "Remotion chạy bằng Node.js nhưng máy chưa có (hoặc bản cũ hơn 18).\n\n"
                "Mở trang nodejs.org để tải bản LTS? Cài xong hãy mở lại tool rồi bấm "
                "'Cài Remotion' lần nữa."):
            import webbrowser
            webbrowser.open("https://nodejs.org/en/download")
        app.remotion_status.set("Chưa có Node.js 18+")
        return
    app._remotion_busy = True
    app.remotion_install_btn.state(["disabled"])
    app.remotion_status.set("Đang cài… (xem nhật ký)")
    put = app.q.put

    def work():
        try:
            st = remotion.install(log=lambda m: put(("log", m)))
            put(("remotion", st.text()))
        except Exception as e:
            put(("log", f"[FAIL] Cài Remotion: {e}"))
            put(("remotion", "Cài chưa xong — xem nhật ký"))
        finally:
            put(("remotion_done", None))
    threading.Thread(target=work, daemon=True).start()


def _overlay_template(app):
    """Ghi overlay.xlsx mẫu vào folder VIDEO (không ghi đè file đã có)."""
    from .. import overlays as ovl
    raw = app.vars["input_dir"].get().strip()
    if not raw or not Path(raw).is_dir():
        messagebox.showwarning("Thiếu folder", "Chọn folder VIDEO ở trang Tổng quan trước.")
        return
    dest = Path(raw) / "overlay.xlsx"
    if dest.exists():
        messagebox.showinfo("Đồ họa chữ", f"Đã có {dest.name} trong folder VIDEO — mở file "
                                           "đó để sửa.")
        _open_folder(dest.parent)
        return
    try:
        ovl.write_template(dest)
    except Exception as e:
        messagebox.showerror("Đồ họa chữ", f"Không ghi được file mẫu: {e}")
        return
    app.log(f"[OK] Đã tạo file mẫu đồ họa chữ: {dest}")
    _open_folder(dest.parent)


def _overlay_preview(app):
    """Vẽ mọi đồ họa trong file lên ảnh cảnh tương ứng, ghép thành một ảnh xem thử."""
    from .. import overlays as ovl
    try:
        s = app.make_settings()
    except Exception as e:
        messagebox.showerror("Thiếu thông tin", str(e))
        return
    path = ovl.overlay_file(s)
    if not path:
        messagebox.showinfo("Đồ họa chữ", "Chưa có file overlay trong folder VIDEO. Bấm "
                                           "\"Tạo file mẫu\" để bắt đầu.")
        return
    items, errors = ovl.load_overlays(path)
    if errors:
        messagebox.showerror("Đồ họa chữ", "\n".join(errors[:12]))
        return
    if not items:
        messagebox.showinfo("Đồ họa chữ", f"{path.name} chưa có dòng nào.")
        return
    out = Path(s.input_dir) / "_capcut_draft_studio" / "overlay-preview.jpg"
    try:
        ovl.preview_file(items, s, out)
    except Exception as e:
        messagebox.showerror("Đồ họa chữ", f"Không vẽ được ảnh xem thử: {e}")
        return
    app.log(f"[OK] Ảnh xem thử đồ họa chữ ({min(len(items), 24)} mục): {out}")
    _open_folder(out)


def refresh_styles(app):
    if not hasattr(app, "style_cb"):
        return
    from .app import SUB_STYLES
    app.style_cb.configure(values=[""] + [p.stem for p in list_sub_styles(SUB_STYLES)])


def _harvest_styles(app):
    from .app import SUB_STYLES
    cap = app.vars["capcut_drafts"].get().strip()
    if not cap:
        messagebox.showwarning("Thiếu đường dẫn", "Chọn folder CapCut Drafts ở trang Tổng quan.")
        return
    n = harvest_sub_styles(SUB_STYLES, Path(cap), app.log)
    refresh_styles(app)
    messagebox.showinfo("Style phụ đề", f"Đã nhập {n} style.")


def _load_excel(app):
    raw = app.vars["subtitle_file"].get().strip()
    if not raw:
        messagebox.showwarning("Thiếu file", "Chọn file Excel trước.")
        return
    try:
        sheets, headers = excel_columns(Path(raw))
    except Exception as e:
        messagebox.showerror("Không đọc được Excel", str(e))
        return
    app.vars["excel_sheet"].set(sheets[0] if sheets else "")
    script, scene = guess_excel_columns(headers)
    app.vars["excel_script_col"].set(script)
    app.vars["excel_scene_col"].set(scene)
    app.log(f"[OK] Excel: {len(headers)} cột — {', '.join(headers[:10])}")
    messagebox.showinfo("Excel", f"Đã đọc {len(headers)} cột.\n\n"
                                 f"Cột lời thoại: {script or '(chưa đoán được)'}\n"
                                 f"Cột số cảnh: {scene or '(chưa đoán được)'}")


# --------------------------------------------------------------------------- #
# 2e. Nâng cao
# --------------------------------------------------------------------------- #
def build_sound_card(app, host, th, row: int):
    """0.10.0: nhạc từng chặng + hiệu ứng âm thanh + khoảng nghỉ theo file *_am_thanh.xlsx."""
    card = Card(host, th, "Nhạc & âm thanh theo file",
                "Dùng file *_am_thanh.xlsx trong folder VIDEO (skill chia kịch bản xuất ở chế "
                "độ chỉ ảnh): mỗi bài nhạc 001, 002… bắt đầu đúng cảnh đầu chặng, nối / lặng "
                "/ ngắt nhạc theo file, hiệu ứng và tiếng nền đặt đúng cảnh, cột nghỉ áp vào "
                "khoảng nghỉ. Nhạc theo chặng thay nhạc nền của kênh. Áp cho cả draft CapCut "
                "lẫn file mp4.",
                accent="bgm", icon="♫")
    card.grid_in(row=row, column=0, sticky="ew", pady=(0, 16))
    card.columnconfigure(0, weight=1)
    card.columnconfigure(1, weight=1)
    top = ttk.Frame(card, style="Surface.TFrame")
    top.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
    ttk.Checkbutton(top, text="Bật nhạc & âm thanh theo file",
                    variable=app.boolvars["enable_sound_plan"]).pack(side="left", padx=(0, 18))
    ttk.Checkbutton(top, text="Áp cột nghỉ của file vào khoảng nghỉ",
                    variable=app.boolvars["sound_apply_gaps"]).pack(side="left")
    PathPicker(card, th, "File âm thanh (để trống = tự tìm *_am_thanh.xlsx trong folder VIDEO)",
               app.vars["sound_file"], "file",
               filetypes=[("Excel", "*.xlsx *.xlsm"), ("Tất cả", "*.*")],
               on_change=lambda *_: app.boolvars["enable_sound_plan"].set(True)).grid(
        row=1, column=0, columnspan=2, sticky="ew", pady=(0, 14))
    PathPicker(card, th, "Folder nhạc từng chặng (trống = folder Music trong folder VIDEO)",
               app.vars["sound_music_dir"], "dir").grid(
        row=2, column=0, sticky="ew", padx=(0, 16))
    PathPicker(card, th, "Folder hiệu ứng (trống = SFX trong folder VIDEO / KÊNH)",
               app.vars["sound_sfx_dir"], "dir").grid(row=2, column=1, sticky="ew")
    SliderField(card, th, "Âm lượng nhạc từng chặng", app.vars["sound_music_vol"],
                from_=0.0, to=1.0, step=0.01, decimals=2, unit="hệ số",
                hint="Mặc định 0.18 (như nhạc nền thân bài)").grid(
        row=3, column=0, sticky="ew", padx=(0, 16), pady=(14, 0))
    SliderField(card, th, "Âm lượng hiệu ứng", app.vars["sound_sfx_vol"],
                from_=0.0, to=2.0, step=0.05, decimals=2, unit="hệ số",
                hint="Nhân với mức trong file: nhẹ 0.35 · vừa 0.6 · rõ 0.9").grid(
        row=3, column=1, sticky="ew", pady=(14, 0))
    SliderField(card, th, "Nối nhạc chồng mờ", app.vars["sound_crossfade"],
                from_=0.0, to=6.0, step=0.5, decimals=1, unit="giây",
                hint="Dòng NOI_NHAC: hai bài chồng mờ vào nhau. Mặc định 2").grid(
        row=4, column=0, sticky="ew", padx=(0, 16), pady=(14, 0))
    ttk.Label(card, text="Tên file nhạc có số bài (001.mp3, 002.mp3…) — đúng thứ tự dòng trong "
                         "file nhạc flowmusic. Hiệu ứng tìm theo cột tu_khoa: đặt tên file chứa "
                         "các chữ đó (vd \"deep cinematic boom.mp3\"). Thiếu file nào thì KIỂM "
                         "TRA báo, chỗ đó để trống.",
              style="SurfaceDim.TLabel", wraplength=440, justify="left").grid(
        row=4, column=1, sticky="nw", pady=(14, 0))


def build_advanced(app, page):
    page.columnconfigure(0, weight=1)
    page.rowconfigure(0, weight=1)
    th = app.theme
    scroll = ScrollFrame(page, th)
    scroll.grid(row=0, column=0, sticky="nsew")
    host = scroll.inner
    host.columnconfigure(0, weight=1)

    pace = Card(host, th, "Nhịp hội thoại",
                "Khoảng nghỉ chèn sau mỗi cảnh để các câu thoại không dính liền nhau. "
                "Hình của cảnh đó được kéo dài để lấp chỗ trống nên không bao giờ đen màn.",
                accent="settings", icon="⚙")
    pace.grid_in(row=0, column=0, sticky="ew", pady=(0, 16))
    pace.columnconfigure(0, weight=1)
    pace.columnconfigure(1, weight=1)
    labeled_combo(pace, th, "Cách chia khoảng nghỉ", app.vars["gap_mode"],
                  GAP_MODE_CHOICES, fallback="smart", width=42,
                  hint="Chế độ thông minh cần có lời thoại trong Texts/, "
                       "_manifest.json hoặc Excel.").grid(
        row=0, column=0, sticky="ew", padx=(0, 16), pady=(0, 14))
    SliderField(pace, th, "Âm lượng tiếng gốc của video", app.vars["video_vol"],
                from_=0.0, to=2.0, step=0.05, decimals=2, unit="hệ số",
                hint="0.00 = tắt tiếng video · 1.00 = giữ nguyên như bản gốc.").grid(
        row=0, column=1, sticky="ew", pady=(0, 14))
    SliderField(pace, th, "Nghỉ đủ", app.vars["scene_gap"],
                from_=0.0, to=2.0, step=0.05, decimals=2, unit="giây",
                hint="0.00 = nối liền hết như các bản trước · 0.40 là mặc định.").grid(
        row=1, column=0, sticky="ew", padx=(0, 16))
    muls = ttk.Frame(pace, style="Surface.TFrame")
    muls.grid(row=1, column=1, sticky="ew")
    muls.columnconfigure(0, weight=1)
    muls.columnconfigure(1, weight=1)
    SliderField(muls, th, "Nghỉ ngắn", app.vars["gap_short_mul"],
                from_=0.0, to=1.0, step=0.05, decimals=2, unit="× nghỉ đủ").grid(
        row=0, column=0, sticky="ew", padx=(0, 12))
    SliderField(muls, th, "Nghỉ dài", app.vars["gap_long_mul"],
                from_=1.0, to=3.0, step=0.1, decimals=2, unit="× nghỉ đủ").grid(
        row=0, column=1, sticky="ew")
    ttk.Label(pace, text="Bốn mức: Nối liền 0s (câu chưa hết) · Nghỉ ngắn (câu sau mở đầu "
                         "bằng từ nối: và, rồi, nhưng, sau đó…) · Nghỉ đủ (hết câu, sang ý "
                         "khác) · Nghỉ dài (bỏ lửng hoặc sang phần mới). Muốn sửa riêng một "
                         "cảnh thì nhấp đúp vào dòng đó ở tab Cảnh quay.",
              style="SurfaceDim.TLabel", wraplength=880, justify="left").grid(
        row=2, column=0, columnspan=2, sticky="w", pady=(16, 0))

    build_sound_card(app, host, th, row=1)

    over = Card(host, th, "Asset thay thế", "Để trống sẽ dùng asset trong folder kênh.")
    over.grid_in(row=2, column=0, sticky="ew", pady=(0, 16))
    over.columnconfigure(0, weight=1)
    over.columnconfigure(1, weight=1)
    img_types = [("Ảnh", "*.png *.jpg *.jpeg *.webp"), ("Tất cả", "*.*")]
    PathPicker(over, th, "Logo tùy chỉnh", app.vars["logo_path"], "file",
               filetypes=img_types).grid(row=0, column=0, sticky="ew", padx=(0, 16))
    PathPicker(over, th, "Claim tùy chỉnh", app.vars["claim_path"], "file",
               filetypes=img_types).grid(row=0, column=1, sticky="ew")
    PathPicker(over, th, "Folder nhạc BGM riêng", app.vars["bgm_dir"], "dir",
               on_change=lambda *_: refresh_music(app)).grid(
        row=1, column=0, sticky="ew", padx=(0, 16), pady=(14, 0))

    vid_types = [("Video", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v"), ("Tất cả", "*.*")]
    intro_types = [("Video hoặc ảnh", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v "
                                      "*.png *.jpg *.jpeg *.webp *.bmp"),
                   ("Video", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v"),
                   ("Ảnh", "*.png *.jpg *.jpeg *.webp *.bmp"), ("Tất cả", "*.*")]
    io = Card(host, th, "Intro & Outro",
              "Chèn vào trước cảnh đầu tiên và sau cảnh cuối cùng, giữ nguyên tiếng gốc "
              "của file. Intro có thể là video hoặc ảnh (ảnh đứng yên số giây bên dưới). "
              "Áp cho cả draft CapCut lẫn file mp4 render ra.",
              accent="render", icon="▶")
    io.grid_in(row=3, column=0, sticky="ew", pady=(0, 16))
    io.columnconfigure(0, weight=1)
    io.columnconfigure(1, weight=1)
    for col, (part, label) in enumerate((("intro", "intro"), ("outro", "outro"))):
        cell = ttk.Frame(io, style="Surface.TFrame")
        cell.grid(row=0, column=col, sticky="new", padx=(0, 16) if col == 0 else 0)
        cell.columnconfigure(0, weight=1)
        ttk.Checkbutton(cell, text=f"Chèn {label}",
                        variable=app.boolvars[f"enable_{part}"]).grid(
            row=0, column=0, sticky="w", pady=(0, 8))
        PathPicker(cell, th, "File video hoặc ảnh intro" if part == "intro"
                   else f"File video {label}", app.vars[f"{part}_path"], "file",
                   filetypes=intro_types if part == "intro" else vid_types,
                   on_change=lambda *_, p=part: app.boolvars[f"enable_{p}"].set(True)).grid(
            row=1, column=0, sticky="ew")
        if part == "intro":
            field_row(cell, th, "Giây hiện ảnh intro", app.vars["intro_img_dur"],
                      hint="Chỉ dùng khi intro là ảnh — mặc định 5").grid(
                row=2, column=0, sticky="w", pady=(12, 0))

    ad = Card(host, th, "Video quảng cáo giữa video",
              "Chèn video quảng cáo ngay SAU cảnh bạn chọn. Các cảnh phía sau lùi lại cả "
              "hình lẫn giọng đọc nên giọng vẫn khớp đúng cảnh; phụ đề lùi theo. Nhạc nền "
              "và logo tạm dừng trong lúc quảng cáo phát rồi chạy tiếp. Áp cho cả draft "
              "CapCut lẫn file mp4.", accent="presets", icon="film")
    ad.grid_in(row=4, column=0, sticky="ew", pady=(0, 16))
    ad.columnconfigure(0, weight=1)
    ttk.Checkbutton(ad, text="Chèn video quảng cáo", variable=app.boolvars["enable_ad"]).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
    PathPicker(ad, th, "File video quảng cáo", app.vars["ad_path"], "file",
               filetypes=vid_types,
               on_change=lambda *_: app.boolvars["enable_ad"].set(True)).grid(
        row=1, column=0, sticky="ew", padx=(0, 16))
    field_row(ad, th, "Sau cảnh số", app.vars["ad_after"], width=16,
              hint="Vd 5 — nhiều chỗ: 5, 12").grid(row=1, column=1, sticky="nw")

    qr = Card(host, th, "Mã QR đầu video",
              "Ảnh mã QR đặt ở góc dưới bên phải, hiện từ đầu video và dài bằng video "
              "intro (không có intro thì dùng số giây bên dưới).", accent="dashboard",
              icon="▣")
    qr.grid_in(row=5, column=0, sticky="ew", pady=(0, 16))
    qr.columnconfigure(0, weight=1)
    ttk.Checkbutton(qr, text="Chèn mã QR", variable=app.boolvars["enable_qr"]).grid(
        row=0, column=0, sticky="w", pady=(0, 8))
    PathPicker(qr, th, "Ảnh mã QR", app.vars["qr_path"], "file", filetypes=img_types,
               on_change=lambda *_: app.boolvars["enable_qr"].set(True)).grid(
        row=1, column=0, sticky="ew", pady=(0, 12))
    qr_fields = ttk.Frame(qr, style="Surface.TFrame")      # _grid_fields dùng pack
    qr_fields.grid(row=2, column=0, sticky="ew")
    _grid_fields(app, qr_fields, th, [
        ("QR X", "qr_x", "Mặc định 0.84 — dương = sang phải"),
        ("QR Y", "qr_y", "Mặc định -0.74 — âm = xuống dưới"),
        ("Cỡ QR", "qr_scale", "0.135 ≈ cao 13.5% khung hình"),
        ("Giây (khi không có intro)", "qr_dur", "Mặc định 5"),
    ])

    cid = Card(host, th, "Nhạc CID cuối video",
               "Mỗi lần dựng, tool chọn NGẪU NHIÊN 1 bài trong folder này và đặt SAU điểm "
               "kết thúc video (sau cảnh cuối / outro). Nhạc nền trong video giữ nguyên.",
               accent="bgm", icon="♫")
    cid.grid_in(row=6, column=0, sticky="ew", pady=(0, 16))
    cid.columnconfigure(0, weight=1)
    ttk.Checkbutton(cid, text="Chèn nhạc CID", variable=app.boolvars["enable_cid"]).grid(
        row=0, column=0, sticky="w", pady=(0, 8))
    PathPicker(cid, th, "Folder nhạc CID", app.vars["cid_dir"], "dir",
               on_change=lambda *_: app.boolvars["enable_cid"].set(True)).grid(
        row=1, column=0, sticky="ew", padx=(0, 16))
    SliderField(cid, th, "Âm lượng nhạc CID", app.vars["cid_vol"],
                from_=0.0, to=2.0, step=0.05, decimals=2, unit="hệ số",
                hint="1.00 = giữ nguyên âm lượng gốc của bài.").grid(
        row=1, column=1, sticky="ew")
    cid.columnconfigure(1, weight=1)

    audio = Card(host, th, "Âm lượng", "Hệ số nhân so với âm lượng gốc của file. "
                 "\"Nhạc nền\" áp cho các bài NỀN; bài được tick Intro dùng \"Intro to\" "
                 "rồi hạ về \"Intro nhỏ\".")
    audio.grid_in(row=7, column=0, sticky="ew", pady=(0, 16))
    _grid_fields(app, audio, th, [
        ("Giọng đọc", "voice_vol", "Mặc định 3.16"),
        ("Nhạc nền (thân bài)", "bgm_body_vol", "Mặc định 0.18"),
        ("Intro to", "bgm_intro_vol_high", ""),
        ("Intro nhỏ", "bgm_intro_vol_low", ""),
        ("Intro giữ to (giây)", "bgm_intro_high_dur", ""),
        ("Intro tối đa (giây)", "bgm_intro_max_dur", ""),
        ("Crossfade (giây)", "crossfade_sec", "Chồng mờ giữa 2 bài"),
    ])

    video = Card(host, th, "Hình ảnh & chuyển cảnh")
    video.grid_in(row=8, column=0, sticky="ew", pady=(0, 16))
    _grid_fields(app, video, th, [
        ("Phóng to hình/video (%)", "visual_zoom", "Mặc định 102 — lấp viền đen khi "
                                                   "ảnh/video không đúng khung"),
        ("Tốc độ chậm tối thiểu", "min_speed", "Dưới mức này sẽ đổi sang ảnh"),
        ("Thời lượng chuyển cảnh", "trans_dur", "giây"),
        ("Thời lượng claim", "claim_dur", "giây"),
    ])

    logo = Card(host, th, "Vị trí logo", "Toạ độ theo hệ của CapCut: -1 đến 1.")
    logo.grid_in(row=9, column=0, sticky="ew", pady=(0, 16))
    _grid_fields(app, logo, th, [
        ("Logo X", "logo_x", "Dương = sang phải"),
        ("Logo Y", "logo_y", "Âm = xuống dưới"),
        ("Logo scale", "logo_scale", "0.09 ≈ 9% khung hình"),
    ])

    note = Card(host, th, "Cập nhật & bảo mật")
    note.grid_in(row=10, column=0, sticky="ew")
    note.columnconfigure(0, weight=1)
    ttk.Label(note, text="Tool kiểm tra bản mới trên GitHub Releases. File cài đặt tải về "
                         "chỉ được chạy khi mã SHA-256 khớp đúng bảng băm công bố kèm bản "
                         "phát hành — không khớp thì tool tự xoá file.",
              style="SurfaceDim.TLabel", wraplength=860, justify="left").grid(
        row=0, column=0, sticky="w")
    row = ttk.Frame(note, style="Surface.TFrame")
    row.grid(row=1, column=0, sticky="w", pady=(12, 0))
    ttk.Checkbutton(row, text="Tự kiểm tra bản mới khi mở tool",
                    variable=app.boolvars["auto_update_check"]).pack(side="left", padx=(0, 16))
    ttk.Button(row, text="Kiểm tra cập nhật ngay", style="Secondary.TButton",
               command=lambda: app.check_updates(manual=True)).pack(side="left")


def _grid_fields(app, card, th, specs, per_row: int = 4):
    grid = ttk.Frame(card, style="Surface.TFrame")
    grid.pack(fill="x")
    for i in range(per_row):
        grid.columnconfigure(i, weight=1, uniform="adv")
    for i, (label, key, hint) in enumerate(specs):
        r, c = divmod(i, per_row)
        field_row(grid, th, label, app.vars[key], hint=hint).grid(
            row=r, column=c, sticky="new", padx=(0, 16), pady=(0, 16))


# =========================================================================== #
# 2b. CLAIM CID (0.9.0) — gắn clip CID + khai báo tab Da_Dang_Claim
# =========================================================================== #
CID_COUNT_CHOICES = (("2", "2 clip mỗi video"), ("3", "3 clip mỗi video"))
CID_SOURCE_CHOICES = (("auto", "Tool tự chọn theo lời thoại"),
                      ("excel", "Theo file Excel phương án"))
CID_FIT_CHOICES = (("fill", "Phóng to lấp đầy khung"),
                   ("blur", "Giữ trọn hình, nền mờ"),
                   ("black", "Giữ trọn hình, nền đen"))
CID_FIT_HINT = {
    "fill": "Phủ kín khung, cắt bớt trên–dưới.",
    "blur": "Clip ở giữa, hai bên là chính clip phóng to + làm mờ.",
    "black": "Clip ở giữa, hai bên đen — TRÁI quy chuẩn v2.8 (\"không để viền đen 2 bên\").",
}

#: Luật + quy trình kênh CID — hiện ngay trên trang Claim CID (0.10.1).
#: Dòng VIẾT HOA HẾT = tiêu đề mục.
CID_RULES = """QUY CHUẨN CID V2.8 CỦA UZU (cập nhật 19/12/2026)

QUY TẮC 1 · MỐC THỜI GIAN — ĐỊNH DẠNG THEO TỪNG MỐC CLIP
• Mốc dưới 60:00 → BẮT BUỘC ghi MM:SS, bỏ "00:" ở đầu — kể cả khi video dài hơn
  1 tiếng (vd video 1:00:25, clip ở phút 17 → 17:45; phút 47 → 47:47).
• Chỉ mốc từ 1:00:00 trở lên mới ghi HH:MM:SS (vd 01:02:15). Tool tự ghi đúng.
• Lấy mốc trên file video thành phẩm cuối cùng ("Dò mốc trên file MP4…" khi có sửa).
• Ô Start / End trên bảng luôn để định dạng Văn bản thuần (Plain Text @), nếu không
  Google Sheets tự đổi 17:45 thành giờ / ngày.
• Tên clip (Title Clip CID) chép y nguyên 100% bản gốc — tool chép đúng tên file.

QUY TẮC 2 · TRẠNG THÁI YOUTUBE — KHÔNG CÔNG KHAI, KẾT QUẢ DUYỆT, HẸN LỊCH, CÔNG KHAI
• Upload LUÔN để Không công khai (Unlisted). TUYỆT ĐỐI KHÔNG Riêng tư (Private) và
  KHÔNG Hẹn lịch (Schedule) sớm: bấm Schedule là YouTube tự chuyển sang Riêng tư,
  đối tác không kiểm tra / claim được các clip còn lại.
• Tab 1 có 2 cột khác nhau: Trang_Thai_CID (xanh dương nhạt) = mới GỬI đi, CHƯA
  được hẹn lịch; Trang_Thai_Net_CID (XANH LÁ) = KẾT QUẢ DUYỆT của đối tác.
• CHỈ khi cột kết quả duyệt bật XANH LÁ "ĐƯỢC PHÉP HẸN LỊCH / CÔNG KHAI" (100% clip
  đã có kết quả, 0 clip chờ, ≥ 1 clip đạt) mới Hẹn lịch đúng khung giờ hoặc Công khai,
  rồi đổi cột Trang_Thai sang "Đã hẹn lịch đăng" hoặc "Đã công khai".
• Còn BẤT KỲ clip nào chưa có kết quả (kể cả đã 1/3 hay 2/3 đạt) → màu Vàng → GIỮ
  Không công khai, KHÔNG hẹn lịch.
• Ghim bình luận mở đầu ngay khi video còn Không công khai (không có đường dẫn ngoài).
• Cấm sửa / cắt video trong YouTube Studio sau khi đã gửi CID; cấm khiếu nại / gỡ
  claim sau khi đăng.

QUY TẮC 3 · CHÈN CLIP CID (CẢ CLIP DỌC 9:16) — tool tự làm
• 2–3 clip KHÁC NHAU mỗi video, không lặp một clip.
• Mỗi clip 5–20 giây, cắt ngắn vẫn phải > 5 giây, khuyến nghị 5,5–10 giây (tool:
  số giây chẵn, mặc định 6–10). Tắt tiếng 100%. Không đặt trong 15% đầu / 15% cuối,
  không đặt các clip sát nhau (tool: cách ít nhất 30 giây).
• Clip dọc 9:16: ĐƯỢC PHÉP phóng to + cắt khung tràn màn hình 16:9, không để viền đen
  hai bên (kiểu "Phóng to lấp đầy khung" — đối tác vẫn nhận diện claim bình thường).
• CẤM: lật hình (flip / mirror), đổi màu hoặc bộ lọc màu nặng, che clip bằng đồ họa /
  chữ lớn (tool tắt phụ đề, chữ trên hình, logo trong lúc clip hiện).

QUY TẮC 4 · CLIP PHẢI HỢP NGỮ CẢNH & TỰ NHIÊN
• Không chèn clip "cho có" hay lạc quẻ với mạch truyện (dễ bị từ chối).
• Chọn clip khớp bối cảnh đoạn video, HOẶC viết thêm 1–2 câu dẫn trong kịch bản nhắc
  thẳng tới hình ảnh của clip.
• Tránh ±30 giây quanh lời thoại nhạy cảm chính sách; ưu tiên đoạn dẫn chuyện, miêu
  tả bối cảnh hoặc chuyển cảnh.
• Tool hỗ trợ: đọc lời thoại (Texts / manifest / Excel), ưu tiên chỗ lời thoại có từ
  khoá trong tên clip (church, Bible, desert…, cả tiếng Tây Ban Nha / Việt), né lời
  nhạy cảm, và ghi cột "Ngữ cảnh" ở bảng trên. Dòng "CHƯA khớp" → thêm câu dẫn vào
  kịch bản hoặc đổi clip trước khi đăng. Tool không hiểu nghĩa câu: luôn tự xem lại.

QUY TẮC 5 · BẢO MẬT KHO CLIP CID
• Không chia sẻ file clip hay đường dẫn kho _CID-Pool/ ra ngoài UZU.
• Chỉ dùng đúng kho được cấp, giữ nguyên 100% tên file khi lưu và khai báo.

QUY TRÌNH MỖI VIDEO KÊNH CID
Bước 1. Trang này: tích "Gắn clip CID", chọn thư mục ngách (một lần, rồi "Lưu cài
        đặt kênh"). Gõ Ma_Tap của video (vd EP001). Có file Excel phương án chèn CID
        đã chọn sẵn clip + cảnh → ô "Chọn clip CID" = "Theo file Excel phương án",
        chọn file (hoặc để file .xlsx có chữ CID trong folder VIDEO): tool lấy 2–3 dòng
        đầu, đặt clip ở đầu cảnh / file giọng đọc ghi trong file.
Bước 2. KIỂM TRA (nhật ký báo clip nào ở mốc nào, khớp ngữ cảnh chưa) → TẠO PROJECT.
Bước 3. Mở draft trong CapCut → Export. Không chỉnh gì trên track cid_clip / cid_nen.
        Có sửa timeline → bấm "Dò mốc trên file MP4…" chọn file vừa xuất.
Bước 4. Upload YouTube ở chế độ Không công khai (Unlisted) — không Riêng tư, không
        Hẹn lịch. Ghim bình luận mở đầu.
Bước 5. Tab 1 San_Xuat_Va_Dang: cột Trang_Thai chọn "Đã đăng Không công khai (chờ
        CID)"; dán link YouTube (thấy Thumbnail hiện ra).
Bước 6. Trang này: dán link vào ô "Link YouTube" → "Chép dòng cho Google Sheet" →
        tab 2 Da_Dang_Claim, bấm ô cột A hàng trống đầu tiên (từ hàng 4) → Ctrl+V.
        Đủ 6 cột A–F (Start / End là Văn bản thuần); ĐỂ TRỐNG cột trạng thái đồng bộ.
Bước 7. Chờ đối tác duyệt (hệ thống đồng bộ mỗi 10 phút). Chỉ khi Trang_Thai_Net_CID
        XANH LÁ "ĐƯỢC PHÉP HẸN LỊCH / CÔNG KHAI" mới Hẹn lịch / Công khai và đổi
        Trang_Thai sang "Đã hẹn lịch đăng" / "Đã công khai".
Kênh Chuẩn: KHÔNG tích "Gắn clip CID"; chỉ điền tab 1.
Tab 3 Update_ID_Claim: chỉ dùng khi cần bổ sung ID claim cho video đã đăng trước đó.

BẢNG MÀU CỘT TRANG_THAI_NET_CID (KẾT QUẢ DUYỆT)
• ĐƯỢC PHÉP HẸN LỊCH / CÔNG KHAI (3/3 clip đạt) → Hẹn lịch / Công khai ngay.
• ĐƯỢC PHÉP… (2/3 đạt · 1 từ chối — Đã chốt đủ) → Hẹn lịch / Công khai + đọc Note
  rút kinh nghiệm.
• ĐƯỢC PHÉP… (1/3 đạt · 2 từ chối — Đã chốt đủ) → Hẹn lịch / Công khai + đọc Note
  cải thiện.
• Đang kiểm tra (k/n clip có kết quả, x đạt) — vẫn còn clip chờ → GIỮ KHÔNG CÔNG
  KHAI, CẤM HẸN LỊCH.
• Chờ đối tác kiểm tra (0/n clip) → giữ Không công khai, hệ thống tự đồng bộ 10 phút.
• CẦN XỬ LÝ LẠI — Đối tác trả về (0/n đạt) → CẤM CÔNG KHAI, đọc cột Note. Nếu báo
  Riêng tư: đổi về Không công khai rồi báo duyệt lại.
• Không thấy trên File Đối Tác → báo kiểm tra lại danh sách gửi.

NHÃN DROPDOWN CỘT TRANG_THAI (tiếng Việt có dấu)
Chờ đăng Không công khai · Chờ duyệt · Bản thử nội bộ · Đã đăng Không công khai (chờ
CID) · Đã hẹn lịch đăng · Đã công khai · Tạm dừng · Hủy.
Hàng 3 VI_DU_MAU luôn giữ nguyên để tham khảo — nhập dữ liệu thật từ hàng 4.

CHECKLIST 30 GIÂY TRƯỚC KHI XONG
☐ Video upload Không công khai, đã ghim bình luận, KHÔNG Riêng tư / Hẹn lịch.
☐ 2–3 clip khác nhau, mỗi clip > 5 giây, tránh 15% đầu / cuối, tràn khung, mute 100%.
☐ Cột "Ngữ cảnh": không còn dòng "CHƯA khớp" (hoặc đã thêm câu dẫn), không gần lời
  nhạy cảm.
☐ Mốc theo từng clip: dưới 60:00 ghi MM:SS, từ 1:00:00 ghi HH:MM:SS; ô Văn bản thuần.
☐ Tab 2 đủ từng clip từ hàng 4, Ma_Tap khớp tab 1 → chỉ Hẹn lịch / Công khai khi cột
  kết quả duyệt XANH LÁ."""

CID_COLS = [
    ("title", "Title Clip CID (cột B)", 460, "w"),
    ("start", "Start (cột C)", 110, "center"),
    ("end", "End (cột D)", 110, "center"),
    ("len", "Dài", 60, "center"),
    ("ma", "Ma_Tap (cột F)", 110, "center"),
    ("ctx", "Ngữ cảnh (quy tắc 4)", 380, "w"),
]
CID_SOURCE = {
    "draft": "Theo draft vừa dựng — đúng với file xuất từ CapCut nếu bạn không sửa "
             "timeline. Có sửa thì bấm \"Dò mốc trên file MP4\".",
    "render": "Theo file mp4 tool vừa render (ffmpeg) — mốc khớp đúng từng khung hình.",
    "mp4": "Đã đo trực tiếp trên file mp4 thành phẩm.",
}


def build_cid(app):
    from .. import cid_clips
    page = app.pages["cid"]
    page.columnconfigure(0, weight=1)
    page.rowconfigure(0, weight=1)
    th = app.theme
    app.cid_url = tk.StringVar(value="")
    app.cid_report = None
    # cuộn được: hai thẻ cao hơn khung cửa sổ nhỏ, bảng không được bị ép mất
    scroll = ScrollFrame(page, th)
    scroll.grid(row=0, column=0, sticky="nsew")
    host = scroll.inner
    host.columnconfigure(0, weight=1)

    opts = Card(host, th, "Gắn clip CID khi dựng",
                "Chỉ bật cho kênh CID (Loai_Kenh = CID). Mỗi lần TẠO PROJECT, tool chọn "
                "clip trong thư mục ngách của kênh và đặt vào video theo đúng 6 luật vàng.",
                accent="cid", icon="shield-check")
    opts.grid_in(row=0, column=0, sticky="ew", pady=(0, 14))
    for i in range(4):
        opts.columnconfigure(i, weight=1, uniform="cidopt")
    ttk.Checkbutton(opts, text="Gắn clip CID vào video (kênh CID)",
                    variable=app.boolvars["enable_cid_clips"]).grid(
        row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))
    PathPicker(opts, th, "Thư mục ngách trong _CID-Pool", app.vars["cid_pool_dir"], "dir",
               hint="Vd …/_CID-Pool/1. Kinh thánh — mỗi kênh một ngách, giữ nguyên tên file",
               on_change=lambda *_: (app.boolvars["enable_cid_clips"].set(True),
                                     _cid_pool_info(app))).grid(
        row=1, column=0, columnspan=2, sticky="new", padx=(0, 16))
    labeled_combo(opts, th, "Số clip", app.vars["cid_clip_count"], CID_COUNT_CHOICES,
                  fallback="3", width=18).grid(row=1, column=2, sticky="new", padx=(0, 16))
    field_row(opts, th, "Ma_Tap", app.vars["cid_ma_tap"], width=18,
              hint="Mã tập ở cột A tab 1 — trống = tên project").grid(
        row=1, column=3, sticky="new")
    labeled_combo(opts, th, "Clip không phải 16:9 (clip dọc…)", app.vars["cid_fit"],
                  CID_FIT_CHOICES, fallback="fill", width=24).grid(
        row=2, column=0, sticky="new", padx=(0, 16), pady=(12, 0))
    app.cid_blur_slider = SliderField(opts, th, "Độ mờ nền", app.vars["cid_blur"],
                                      from_=0, to=100, step=1, decimals=0, unit="%")
    app.cid_blur_slider.grid(row=2, column=1, sticky="new", padx=(0, 16), pady=(12, 0))
    app.cid_fit_lbl = ttk.Label(opts, text="", style="SurfaceDim.TLabel", wraplength=480,
                                justify="left")
    app.cid_fit_lbl.grid(row=3, column=0, columnspan=2, sticky="nw", pady=(6, 0))

    def on_fit(*_):
        fit = str(app.vars["cid_fit"].get() or "fill")
        app.cid_fit_lbl.configure(text=CID_FIT_HINT.get(fit, CID_FIT_HINT["fill"]))
        try:
            st = ["!disabled"] if fit == "blur" else ["disabled"]
            app.cid_blur_slider.scale.state(st)
            app.cid_blur_slider.entry.state(st)
        except (tk.TclError, AttributeError):
            pass

    app.vars["cid_fit"].trace_add("write", on_fit)
    on_fit()
    field_row(opts, th, "Mỗi clip dài ít nhất (giây)", app.vars["cid_clip_min"],
              hint="6–20, mặc định 6").grid(row=2, column=2, sticky="new", padx=(0, 16),
                                             pady=(12, 0))
    field_row(opts, th, "Dài nhất (giây)", app.vars["cid_clip_max"],
              hint="v2.8 khuyến nghị ≤ 10").grid(row=2, column=3, sticky="new", pady=(12, 0))
    app.cid_pool_lbl = ttk.Label(opts, text="", style="SurfaceDim.TLabel", wraplength=480,
                                 justify="left")
    app.cid_pool_lbl.grid(row=4, column=0, columnspan=2, sticky="nw", pady=(10, 0))
    ttk.Label(opts, text="Tool làm theo quy chuẩn UZU v2.8 (thẻ \"Luật & quy trình kênh CID\" "
                         "bên dưới): 2–3 clip khác nhau · số giây chẵn > 5 giây (6–10 s) · "
                         "tránh 15% đầu / cuối, cách nhau ≥ 30 giây · ưu tiên chỗ lời thoại "
                         "nhắc tới hình của clip, tránh ±30 s quanh lời nhạy cảm · tràn khung "
                         "16:9 · tắt tiếng clip · tắt phụ đề, chữ, logo trong lúc clip hiện.",
              style="SurfaceDim.TLabel", wraplength=1040, justify="left").grid(
        row=9, column=0, columnspan=4, sticky="w", pady=(14, 0))
    # 0.10.4: chọn clip theo file Excel phương án đã phân loại sẵn
    labeled_combo(opts, th, "Chọn clip CID", app.vars["cid_source"], CID_SOURCE_CHOICES,
                  fallback="auto", width=24).grid(row=6, column=0, sticky="new",
                                                  padx=(0, 16), pady=(14, 0))
    app.cid_excel_picker = PathPicker(
        opts, th, "File Excel phương án (.xlsx)", app.vars["cid_excel_path"], "file",
        hint="Trống = tự tìm file .xlsx có chữ CID trong folder VIDEO.",
        filetypes=[("Excel", "*.xlsx *.xlsm")],
        on_change=lambda *_: (app.vars["cid_source"].set("excel"), _cid_excel_info(app)))
    app.cid_excel_picker.grid(row=6, column=1, columnspan=3, sticky="new", pady=(14, 0))
    app.cid_excel_lbl = ttk.Label(opts, text="", style="SurfaceDim.TLabel", wraplength=1040,
                                  justify="left")
    app.cid_excel_lbl.grid(row=7, column=0, columnspan=4, sticky="nw", pady=(8, 0))
    for key in ("cid_source", "cid_excel_path", "input_dir", "cid_pool_dir", "cid_clip_count"):
        app.vars[key].trace_add("write", lambda *_: app.root.after_idle(
            lambda: _cid_excel_info(app)))
    _cid_excel_info(app)

    rep = Card(host, th, "Khai báo cho tab Da_Dang_Claim",
               "Mỗi clip một dòng. Mốc dưới 60:00 ghi MM:SS (vd 17:45, kể cả video dài hơn "
               "1 tiếng); mốc từ 1:00:00 ghi HH:MM:SS (vd 01:02:15).",
               accent="cid", icon="list-checks")
    rep.grid_in(row=1, column=0, sticky="ew")
    rep.columnconfigure(0, weight=1)
    app.cid_src_lbl = ttk.Label(rep, text="", style="SurfaceDim.TLabel", wraplength=1040,
                                justify="left")
    app.cid_src_lbl.grid(row=0, column=0, sticky="w", pady=(0, 10))
    wrap = ttk.Frame(rep, style="Surface.TFrame")
    wrap.grid(row=1, column=0, sticky="nsew")
    tree = ttk.Treeview(wrap, columns=[c[0] for c in CID_COLS], show="headings",
                        selectmode="browse", height=4)
    for key, label, width, anchor in CID_COLS:
        tree.heading(key, text=label, anchor=anchor)
        tree.column(key, width=width, minwidth=60, anchor=anchor,
                    stretch=(key in ("title", "ctx")))
    tree.pack(fill="both", expand=True)
    app.cid_tree = tree
    tree.bind("<<TreeviewSelect>>", lambda e: _cid_show_context(app))
    app.cid_ctx_lbl = ttk.Label(rep, text="Chọn một dòng để xem lời thoại quanh chỗ chèn clip.",
                                style="SurfaceDim.TLabel", wraplength=1040, justify="left")
    app.cid_ctx_lbl.grid(row=2, column=0, sticky="w", pady=(8, 0))
    app.cid_warn_lbl = ttk.Label(rep, text="", style="Surface.TLabel", wraplength=1040,
                                 justify="left")
    app.cid_warn_lbl.grid(row=3, column=0, sticky="w", pady=(8, 0))

    url_row = ttk.Frame(rep, style="Surface.TFrame")
    url_row.grid(row=4, column=0, sticky="ew", pady=(12, 0))
    url_row.columnconfigure(0, weight=1)
    ttk.Label(url_row, text="Link YouTube (dán sau khi đăng — điền cột A)",
              style="Field.TLabel").grid(row=0, column=0, sticky="w")
    ttk.Entry(url_row, textvariable=app.cid_url).grid(row=1, column=0, sticky="ew",
                                                       pady=(5, 0))

    btns = ttk.Frame(rep, style="Surface.TFrame")
    btns.grid(row=5, column=0, sticky="ew", pady=(14, 0))
    btns.columnconfigure(0, weight=1)
    left = ttk.Frame(btns, style="Surface.TFrame")
    left.grid(row=0, column=0, sticky="w")
    app.cid_scan_btn = ttk.Button(left, text="Dò mốc trên file MP4…",
                                  style="Secondary.TButton", command=lambda: _cid_scan(app))
    app.cid_scan_btn.pack(side="left", padx=(0, 8))
    ttk.Button(left, text="Mở file CSV", style="Ghost.TButton",
               command=lambda: _cid_open(app, csv=True)).pack(side="left", padx=(0, 8))
    ttk.Button(left, text="Mở thư mục", style="Ghost.TButton",
               command=lambda: _cid_open(app, csv=False)).pack(side="left", padx=(0, 8))
    ttk.Button(left, text="Tải lại", style="Ghost.TButton",
               command=lambda: refresh_cid(app)).pack(side="left")
    ttk.Button(btns, text="Chép dòng cho Google Sheet", style="cid.Do.TButton",
               command=lambda: _cid_copy(app)).grid(row=0, column=1, sticky="e")
    ttk.Label(rep, text="Dán vào tab Da_Dang_Claim tại ô cột A của hàng trống đầu tiên (từ "
                        "hàng 4): đủ 6 cột A–F, cột G (Trạng thái đồng bộ) để trống. Tab "
                        "San_Xuat_Va_Dang: Trang_Thai \"Đã đăng Không công khai (chờ CID)\" + dán "
                        "link. Ô Start / End để Văn bản thuần. Chỉ Hẹn lịch / Công khai khi cột "
                        "kết quả duyệt CID bật XANH LÁ.",
              style="SurfaceDim.TLabel", wraplength=1040, justify="left").grid(
        row=6, column=0, sticky="w", pady=(12, 0))
    _cid_rules_card(app, host)
    th.on_change(lambda c: _cid_paint(app))
    for key in ("input_dir", "cid_pool_dir"):
        app.vars[key].trace_add("write", lambda *_: app.root.after_idle(
            lambda: (refresh_cid(app), _cid_pool_info(app))))
    refresh_cid(app)
    _cid_pool_info(app)


def _cid_rules_card(app, host):
    th = app.theme
    card = Card(host, th, "Luật & quy trình kênh CID",
                "Tóm tắt tài liệu vận hành của đơn vị — đọc lại khi cần.",
                accent="cid", icon="book-open")
    card.grid_in(row=2, column=0, sticky="ew", pady=(14, 0))
    card.columnconfigure(0, weight=1)
    link = ttk.Frame(card, style="Surface.TFrame")
    link.grid(row=0, column=0, sticky="ew", pady=(0, 12))
    link.columnconfigure(0, weight=1)
    ttk.Label(link, text="Link bảng Google Sheet sản xuất (lưu trên máy này)",
              style="Field.TLabel").grid(row=0, column=0, sticky="w")
    ttk.Entry(link, textvariable=app.vars["cid_sheet_url"]).grid(row=1, column=0,
                                                                 sticky="ew", pady=(5, 0))
    ttk.Button(link, text="Mở bảng", style="Secondary.TButton",
               command=lambda: _cid_open_sheet(app)).grid(row=1, column=1, padx=(10, 0),
                                                          pady=(5, 0))
    c = th.c
    lines = CID_RULES.splitlines()
    txt = tk.Text(card, wrap="word", bd=0, highlightthickness=0, bg=c["surface"],
                  fg=c["text_dim"], font=th.f_base, padx=4, pady=4, height=len(lines) + 2,
                  selectbackground=c["select_bg"], cursor="arrow")
    txt.grid(row=1, column=0, sticky="ew")
    txt.insert("1.0", CID_RULES)
    txt.tag_configure("head", foreground=c["text"], font=th.f_bold, spacing1=10)
    for i, line in enumerate(lines, start=1):
        if line and line.split(" (")[0] == line.split(" (")[0].upper() and not \
                line.startswith((" ", "•", "☐")) and not line[0].isdigit():
            txt.tag_add("head", f"{i}.0", f"{i}.end")
    txt.configure(state="disabled")
    n_head = len(txt.tag_ranges("head")) // 2

    def fit_height(_e=None):
        # cao đúng bằng số dòng đang hiện (kể cả dòng tự xuống) để không bị cắt chữ
        try:
            if txt.winfo_width() < 400:     # chưa xếp xong: đếm lúc này ra hàng nghìn dòng
                return
            n = txt.count("1.0", "end", "displaylines")
            n = n[0] if isinstance(n, tuple) else n
            # + chỗ cho khoảng cách trên mỗi tiêu đề (spacing1) và lề dưới
            n = min(int(n or 0), 3 * len(lines)) + n_head + 1
            if n != int(txt.cget("height")):
                txt.configure(height=n)
        except tk.TclError:
            pass

    txt.bind("<Configure>", fit_height)
    app.cid_rules_txt = txt
    th.on_change(lambda cc: (txt.configure(bg=cc["surface"], fg=cc["text_dim"],
                                           selectbackground=cc["select_bg"]),
                             txt.tag_configure("head", foreground=cc["text"])))


def _cid_open_sheet(app):
    url = str(app.vars["cid_sheet_url"].get() or "").strip()
    if not url.startswith(("https://", "http://")):
        messagebox.showinfo("Chưa có link", "Dán link bảng Google Sheet sản xuất (bắt đầu "
                                            "bằng https://) vào ô bên cạnh trước.")
        return
    import webbrowser
    webbrowser.open(url)


def _cid_show_context(app):
    rep = getattr(app, "cid_report", None)
    sel = app.cid_tree.selection()
    if rep is None or not sel:
        return
    i = app.cid_tree.index(sel[0])
    if i >= len(rep.entries):
        return
    e = rep.entries[i]
    from .. import cid_clips
    txt = e.context or "(không có lời thoại quanh chỗ này)"
    app.cid_ctx_lbl.configure(
        text=f"Lời thoại quanh {cid_clips.fmt_time(e.start)}–{cid_clips.fmt_time(e.end)}: "
             f"“{txt}”")


def _cid_paint(app):
    th = app.theme
    try:
        app.cid_warn_lbl.configure(foreground=th.state["error"])
    except (tk.TclError, AttributeError):
        pass


def _cid_folder(app) -> Path | None:
    raw = str(app.vars["input_dir"].get() or "").strip()
    if raw and Path(raw).is_dir():
        return Path(raw) / "_capcut_draft_studio"
    return None


def _cid_excel_info(app):
    """Dòng tóm tắt file Excel phương án: file nào, N dòng đầu là clip nào, cảnh nào."""
    from .. import cid_clips, cid_excel
    lbl = getattr(app, "cid_excel_lbl", None)
    if lbl is None:
        return
    if str(app.vars["cid_source"].get() or "auto") != "excel":
        lbl.configure(text="Đang để tool tự chọn clip theo lời thoại (từ khoá trong tên clip).")
        return
    raw = str(app.vars["cid_excel_path"].get() or "").strip()
    inp = str(app.vars["input_dir"].get() or "").strip()
    path = Path(raw) if raw and Path(raw).is_file() else (
        None if raw else cid_excel.find_file(inp))
    if path is None:
        lbl.configure(text="⚠ Chưa có file phương án: chọn file, hoặc để file .xlsx có chữ CID "
                           "trong folder VIDEO." if not raw else "⚠ File đã chọn không tồn tại.")
        return
    try:
        rows = cid_excel.load(path)
    except Exception as e:
        lbl.configure(text=f"⚠ Không đọc được {path.name}: {e}")
        return
    n = 2 if str(app.vars["cid_clip_count"].get()) == "2" else 3
    main = [r for r in rows if not r.backup]
    pool = str(app.vars["cid_pool_dir"].get() or "").strip()
    files = cid_clips.list_pool(pool) if pool else []
    parts = []
    for r in main[:n]:
        ok = "" if not files or cid_excel.match_clip(r.clip, files) else " ⚠ không có trong ngách"
        parts.append(f"{cid_clips.clip_code(r.clip) or r.clip[:20]} → cảnh {r.scene:04d}{ok}")
    extra = f" (+{len(rows) - len(main)} dòng dự phòng)" if len(rows) > len(main) else ""
    lbl.configure(text=f"{path.name}: {len(main)} dòng phương án{extra}. Sẽ dùng: "
                       + ("; ".join(parts) if parts else "—"))


def _cid_pool_info(app):
    from .. import cid_clips
    lbl = getattr(app, "cid_pool_lbl", None)
    if lbl is None:
        return
    raw = str(app.vars["cid_pool_dir"].get() or "").strip()
    files = cid_clips.list_pool(raw) if raw else []
    if not raw:
        lbl.configure(text="Chưa chọn thư mục ngách.")
    elif not files:
        lbl.configure(text="Thư mục này không có file video nào.")
    else:
        codes = ", ".join(cid_clips.clip_code(f.name) or f.stem[:12] for f in files[:6])
        more = f" … (+{len(files) - 6})" if len(files) > 6 else ""
        lbl.configure(text=f"{len(files)} clip trong ngách: {codes}{more}")


def refresh_cid(app, report=None):
    """Nạp khai báo mới nhất của project đang mở (hoặc `report` vừa có)."""
    from .. import cid_clips
    if not hasattr(app, "cid_tree"):
        return
    folder = _cid_folder(app)
    rep = report if report is not None else (
        cid_clips.load_report(folder / f"{cid_clips.REPORT_STEM}.json") if folder else None)
    app.cid_report = rep
    t = app.cid_tree
    t.delete(*t.get_children())
    if rep is None:
        app.cid_src_lbl.configure(text="Chưa có khai báo — bật \"Gắn clip CID\", bấm TẠO "
                                       "PROJECT (hoặc render), hoặc bấm \"Dò mốc trên file "
                                       "MP4\" với video đã xuất.")
        app.cid_warn_lbl.configure(text="")
        return
    for e in rep.entries:
        t.insert("", "end", values=(e.title, cid_clips.fmt_time(e.start),
                                    cid_clips.fmt_time(e.end),
                                    f"{e.end - e.start}s", rep.ma_tap,
                                    cid_clips.context_note(e.matched, e.sensitive,
                                                           e.plan_note)))
    src = CID_SOURCE.get(rep.source, "")
    where = f" · {Path(rep.mp4).name}" if rep.mp4 else ""
    app.cid_src_lbl.configure(
        text=f"{src}{where} · video {rep.total / 60:.1f} phút · {rep.created}")
    app.cid_warn_lbl.configure(text="\n".join("⚠ " + w for w in rep.warnings))
    app.cid_ctx_lbl.configure(text="Chọn một dòng để xem lời thoại quanh chỗ chèn clip — "
                                   "quy tắc 4: clip phải hợp ngữ cảnh.")
    _cid_paint(app)
    if rep.video_url and not app.cid_url.get().strip():
        app.cid_url.set(rep.video_url)


def _cid_copy(app):
    from .. import cid_clips
    rep = getattr(app, "cid_report", None)
    if rep is None or not rep.entries:
        messagebox.showinfo("Chưa có khai báo", "Chưa có dòng khai báo CID nào để chép.")
        return
    url = app.cid_url.get().strip()
    if url and not re.search(r"(watch\?v=|youtu\.be/|shorts/)[\w-]{11}", url):
        if not messagebox.askyesno("Link YouTube lạ",
                                   "Link không có mã video 11 ký tự (dạng watch?v=…, "
                                   "youtu.be/… hoặc shorts/…).\n\nVẫn chép?"):
            return
    app.root.clipboard_clear()
    app.root.clipboard_append(rep.tsv(url))
    if url != rep.video_url:
        rep.video_url = url
        folder = _cid_folder(app)
        if folder:
            try:
                also = Path(rep.mp4) if rep.mp4 and Path(rep.mp4).is_file() else None
                cid_clips.write_report(rep, folder, also=also, log=app.log)
            except OSError as e:
                app.log(f"[WARN] Không lưu được link vào file khai báo: {e}")
    app.set_status(f"Đã chép {len(rep.entries)} dòng khai báo CID")
    hint = "" if url else ("\n\nChưa có link YouTube: cột A để trống — dán link vào sau, "
                           "hoặc để hệ thống tự khớp từ tab 1.")
    messagebox.showinfo("Đã chép", f"Đã chép {len(rep.entries)} dòng vào clipboard.\n\n"
                                   "Mở tab Da_Dang_Claim, bấm vào ô cột A của hàng trống đầu "
                                   f"tiên rồi Ctrl+V.{hint}")


def _cid_open(app, csv: bool):
    from .. import cid_clips
    folder = _cid_folder(app)
    if not folder:
        messagebox.showinfo("Chưa chọn project", "Chọn Folder VIDEO ở trang Tổng quan trước.")
        return
    target = folder / f"{cid_clips.REPORT_STEM}.csv"
    if csv and target.is_file():
        _open_folder(target)
    else:
        _open_folder(folder if folder.is_dir() else folder.parent)


def _cid_scan(app):
    from .. import cid_clips, cid_scan
    if getattr(app, "_cid_busy", False):
        return
    if not render.ffmpeg_ready():
        messagebox.showerror("Thiếu ffmpeg", render.FFMPEG_HINT)
        return
    folder = _cid_folder(app)
    start_dir = str(app.vars["render_out_dir"].get() or "").strip() or (
        str(folder.parent / "_render") if folder else "")
    path = filedialog.askopenfilename(
        title="Chọn file mp4 đã xuất", initialdir=start_dir if Path(start_dir).is_dir() else None,
        filetypes=[("Video", "*.mp4 *.mov *.mkv *.m4v"), ("Tất cả", "*.*")])
    if not path:
        return
    mp4 = Path(path)
    pool = str(app.vars["cid_pool_dir"].get() or "").strip() or None
    ma = str(app.vars["cid_ma_tap"].get() or "").strip() or \
        str(app.vars["draft_name"].get() or "").strip()
    out_dir = folder or mp4.parent
    hint = cid_clips.load_report(cid_clips.sidecar(mp4)) or (
        cid_clips.load_report(folder / f"{cid_clips.REPORT_STEM}.json") if folder else None)
    app._cid_busy = True
    app.cid_scan_btn.state(["disabled"])
    app.set_status(f"Đang dò mốc clip CID trên {mp4.name}…")
    app.log("")
    app.log(f"[CID] ───── DÒ MỐC CLIP CID: {mp4.name} ─────")
    put = app.q.put

    def work():
        log = lambda m: put(("log", m))
        try:
            rep = cid_scan.scan_report(mp4, hint, pool, ma, log=log)
            if hint and hint.video_url:
                rep.video_url = hint.video_url
            cid_clips.write_report(rep, out_dir, also=mp4, log=log)
            put(("cidrep", rep))
            put(("cid_done", (True, rep)))
        except Exception as e:
            put(("cid_done", (False, str(e))))

    threading.Thread(target=work, daemon=True).start()


def cid_scan_done(app, payload):
    ok, data = payload
    app._cid_busy = False
    app.cid_scan_btn.state(["!disabled"])
    if not ok:
        app.set_status("Dò mốc CID thất bại")
        app.log(f"[ERROR] Dò mốc CID: {data}")
        messagebox.showerror("Không dò được mốc CID", str(data)[:1500])
        return
    rep = data
    app.set_status(f"Dò mốc CID xong: {len(rep.entries)} clip")
    if not rep.entries:
        messagebox.showwarning("Không thấy clip CID",
                               "Không tìm thấy clip CID nào trong file mp4 này.")
    elif rep.warnings:
        messagebox.showwarning("Dò xong — có cảnh báo", "\n".join(rep.warnings)[:1500])
    else:
        messagebox.showinfo("Dò xong", f"Đã đo {len(rep.entries)} clip CID trên file mp4. "
                                       "Bấm \"Chép dòng cho Google Sheet\" để dán vào tab "
                                       "Da_Dang_Claim.")


# =========================================================================== #
# 3. RENDER VIDEO
# =========================================================================== #
QUEUE_COLS = [
    ("name", "Project", 170, "w"),
    ("state", "Trạng thái", 136, "center"),
    ("pct", "Tiến độ", 80, "center"),
    ("dur", "Thời lượng", 90, "center"),
    ("eta", "Còn lại", 110, "center"),
    ("out", "File xuất ra", 320, "w"),
]


def build_render(app):
    page = app.pages["render"]
    page.columnconfigure(0, weight=1)
    page.rowconfigure(2, weight=1)
    th = app.theme

    # --- cài đặt xuất ---
    opts = Card(page, th, "Cài đặt xuất video",
                "Engine ffmpeg render thẳng trong tool. Engine CapCut nhờ CapCut tự bấm "
                "Export — cho ra bản đúng y CapCut nhưng chỉ chạy trên Windows.",
                accent="render", icon="⚙")
    opts.grid_in(row=0, column=0, sticky="ew", pady=(0, 14))
    for i in range(4):
        opts.columnconfigure(i, weight=1, uniform="ropt")

    engine_cell = ttk.Frame(opts, style="Surface.TFrame")
    engine_cell.grid(row=0, column=0, columnspan=2, sticky="ew", padx=(0, 16), pady=(0, 14))
    labeled_combo(engine_cell, th, "Engine", app.vars["render_engine"], ENGINE_CHOICES,
                  fallback="ffmpeg", width=34).pack(fill="x")
    ttk.Button(engine_cell, text="⚙   Chẩn đoán CapCut", style="Secondary.TButton",
               command=app.diagnose_capcut).pack(anchor="w", pady=(9, 0))
    labeled_combo(opts, th, "Độ phân giải", app.vars["render_res"], render.RES_CHOICES,
                  fallback="source").grid(row=0, column=2, sticky="ew", padx=(0, 16),
                                          pady=(0, 14))
    field_row(opts, th, "FPS khi render", app.vars["render_fps"],
              hint="0 = giữ FPS của project").grid(row=0, column=3, sticky="ew", pady=(0, 14))

    labeled_combo(opts, th, "Định dạng nén", app.vars["render_codec"], render.CODEC_CHOICES,
                  fallback="h264").grid(row=1, column=0, sticky="ew", padx=(0, 16), pady=(0, 14))
    labeled_combo(opts, th, "Chất lượng", app.vars["render_crf"], render.QUALITY_CHOICES,
                  fallback="20").grid(row=1, column=1, sticky="ew", padx=(0, 16), pady=(0, 14))
    labeled_combo(opts, th, "Tốc độ nén", app.vars["render_preset"], render.PRESET_CHOICES,
                  fallback="medium").grid(row=1, column=2, sticky="ew", padx=(0, 16),
                                          pady=(0, 14))
    labeled_combo(opts, th, "Tăng tốc phần cứng", app.vars["render_hw"], HW_CHOICES,
                  fallback="auto").grid(row=1, column=3, sticky="ew", pady=(0, 14))

    PathPicker(opts, th, "Thư mục lưu video", app.vars["render_out_dir"], "dir",
               hint="Để trống sẽ lưu vào thư mục _render bên trong folder VIDEO").grid(
        row=2, column=0, columnspan=3, sticky="ew", padx=(0, 16))
    flags = ttk.Frame(opts, style="Surface.TFrame")
    flags.grid(row=2, column=3, sticky="w")
    ttk.Checkbutton(flags, text="Ghi phụ đề lên hình",
                    variable=app.boolvars["render_burn_subs"]).pack(anchor="w")
    ttk.Checkbutton(flags, text="Tạo lại draft trước khi xuất",
                    variable=app.boolvars["render_rebuild_draft"]).pack(anchor="w")
    ttk.Checkbutton(flags, text="Mở thư mục khi xong",
                    variable=app.boolvars["render_open_when_done"]).pack(anchor="w")

    # --- tiến độ ---
    prog = Card(page, th, padding=16, accent="render")
    prog.grid_in(row=1, column=0, sticky="ew", pady=(0, 14))
    prog.columnconfigure(0, weight=1)
    head = ttk.Frame(prog, style="Surface.TFrame")
    head.grid(row=0, column=0, sticky="ew")
    app.render_job_lbl = ttk.Label(head, text="Chưa có việc nào trong hàng đợi",
                                   style="H2.TLabel")
    app.render_job_lbl.pack(side="left")
    app.render_pct_lbl = ttk.Label(head, text="0%", style="H2.TLabel")
    app.render_pct_lbl.pack(side="right")
    app.render_progress = ttk.Progressbar(prog, style="Render.Horizontal.TProgressbar",
                                          variable=app.render_pct, maximum=100)
    app.render_progress.grid(row=1, column=0, sticky="ew", pady=(10, 8))
    foot = ttk.Frame(prog, style="Surface.TFrame")
    foot.grid(row=2, column=0, sticky="ew")
    app.render_eta_lbl = ttk.Label(foot, text="Thời gian còn lại: —", style="SurfaceDim.TLabel")
    app.render_eta_lbl.pack(side="left")
    app.render_total_lbl = ttk.Label(foot, text="", style="SurfaceDim.TLabel")
    app.render_total_lbl.pack(side="right")

    btns = ttk.Frame(prog, style="Surface.TFrame")
    btns.grid(row=3, column=0, sticky="ew", pady=(16, 0))
    btns.columnconfigure(0, weight=1)
    left = ttk.Frame(btns, style="Surface.TFrame")
    left.grid(row=0, column=0, sticky="w")
    ttk.Button(left, text="＋ Thêm project", style="Secondary.TButton",
               command=lambda: add_current_to_queue(app)).pack(side="left", padx=(0, 8))
    ttk.Button(left, text="＋ Thêm folder…", style="Secondary.TButton",
               command=lambda: _add_folder_batch(app)).pack(side="left", padx=(0, 8))
    ttk.Button(left, text="Bỏ dòng", style="Ghost.TButton",
               command=lambda: _remove_selected(app)).pack(side="left", padx=(0, 8))
    ttk.Button(left, text="Xoá hết", style="Ghost.TButton",
               command=lambda: _clear_queue(app)).pack(side="left")
    right = ttk.Frame(btns, style="Surface.TFrame")
    right.grid(row=0, column=1, sticky="e")
    app.render_stop_btn = ttk.Button(right, text="Dừng render", style="Danger.TButton",
                                     command=app.request_cancel, state="disabled")
    app.render_stop_btn.pack(side="left", padx=(0, 10))
    app.render_btn = ttk.Button(right, text="  BẮT ĐẦU RENDER", style="render.Do.TButton",
                                image=th.icon("play", 18, th.c["accent_text"]),
                                compound="left", command=app.start_render)
    th.on_change(lambda c: app.render_btn.configure(
        image=th.icon("play", 18, c["accent_text"])))
    app.render_btn.pack(side="left")

    # --- hàng đợi ---
    qcard = Card(page, th, padding=1, accent="render")
    qcard.grid_in(row=2, column=0, sticky="nsew")
    wrap = ttk.Frame(qcard, style="Surface.TFrame")
    wrap.pack(fill="both", expand=True)
    tree = ttk.Treeview(wrap, columns=[c[0] for c in QUEUE_COLS], show="headings",
                        selectmode="browse")
    for key, label, width, anchor in QUEUE_COLS:
        tree.heading(key, text=label, anchor=anchor)
        tree.column(key, width=width, minwidth=60, anchor=anchor,
                    stretch=(key in ("name", "out")))
    sb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")
    app.queue_tree = tree
    _configure_queue_tags(app)
    th.on_change(lambda c: _configure_queue_tags(app))
    refresh_queue(app)


def _configure_queue_tags(app):
    th = app.theme
    c = th.c
    t = app.queue_tree
    for state, col in th.state.items():
        t.tag_configure(state, background=th.soft(col, 0.12), foreground=c["text"])
    t.tag_configure("error", background=th.soft(th.state["error"], 0.20),
                    foreground=th.state["error"])
    t.tag_configure("done", background=th.soft(th.state["done"], 0.12),
                    foreground=th.state["done"])


QUEUE_STATE = {"pending": "○ Chờ", "running": "◐ Đang render", "done": "● Xong",
               "error": "✕ Lỗi", "cancelled": "■ Đã dừng"}


def refresh_queue(app):
    if not hasattr(app, "queue_tree"):
        return
    t = app.queue_tree
    t.delete(*t.get_children())
    for i, item in enumerate(app.render_queue):
        t.insert("", "end", iid=str(i), tags=(item["status"],), values=(
            item["name"],
            QUEUE_STATE.get(item["status"], item["status"]),
            f"{item['percent']:.0f}%",
            _fmt_dur(item["duration"]) if item["duration"] else "—",
            render.fmt_eta(item["eta"]) if item["status"] == "running" else "—",
            item["out"] or "—",
        ))
    pend = sum(1 for i in app.render_queue if i["status"] == "pending")
    done = sum(1 for i in app.render_queue if i["status"] == "done")
    app.render_total_lbl.configure(
        text=f"{len(app.render_queue)} việc · {done} xong · {pend} đang chờ")
    if not app.render_queue:
        app.render_job_lbl.configure(text="Chưa có việc nào trong hàng đợi")


def add_current_to_queue(app):
    try:
        s = app.make_settings()
    except Exception as e:
        messagebox.showerror("Thiếu thông tin", str(e))
        app.show("dashboard")
        return
    app.enqueue(s.draft_name, app.snapshot())
    app.log(f"[QUEUE] Đã thêm vào hàng đợi: {s.draft_name}")


def _add_folder_batch(app):
    """Chọn một thư mục cha, thêm mọi thư mục con có Audio/ vào hàng đợi."""
    parent = filedialog.askdirectory(title="Chọn thư mục CHỨA nhiều folder VIDEO")
    if not parent:
        return
    root = Path(parent)
    found = []
    for child in sorted(p for p in root.iterdir() if p.is_dir()):
        if any((child / n).is_dir() for n in ("Audio", "audio", "Voice", "Voices")):
            found.append(child)
    if not found:
        messagebox.showinfo(
            "Không thấy project",
            "Không có thư mục con nào chứa folder Audio/.\n\n"
            "Mỗi project phải là một thư mục riêng có Audio/, Videos/, Images/.")
        return
    if not messagebox.askyesno("Thêm hàng loạt",
                               f"Tìm thấy {len(found)} project:\n\n"
                               + "\n".join(f"• {p.name}" for p in found[:12])
                               + ("\n…" if len(found) > 12 else "")
                               + "\n\nThêm tất cả vào hàng đợi với cài đặt hiện tại?"):
        return
    base = app.snapshot()
    for p in found:
        values = dict(base)
        values["input_dir"] = str(p)
        values["draft_name"] = p.name
        app.enqueue(p.name, values)
    app.log(f"[QUEUE] Đã thêm {len(found)} project từ {root}")


def _remove_selected(app):
    if app.running:
        messagebox.showinfo("Đang chạy", "Dừng render trước khi sửa hàng đợi.")
        return
    sel = app.queue_tree.selection()
    if not sel:
        return
    idx = int(sel[0])
    if 0 <= idx < len(app.render_queue):
        app.render_queue.pop(idx)
        refresh_queue(app)


def _clear_queue(app):
    if app.running:
        messagebox.showinfo("Đang chạy", "Dừng render trước khi xoá hàng đợi.")
        return
    app.render_queue.clear()
    refresh_queue(app)


def update_render_progress(app, name: str, percent: float, eta: float, note: str = ""):
    app.render_pct.set(percent)
    app.render_pct_lbl.configure(text=f"{percent:.0f}%")
    app.render_job_lbl.configure(text=note or f"Đang render: {name}")
    app.render_eta_lbl.configure(
        text=f"Thời gian còn lại: {render.fmt_eta(eta)}" if eta else "Thời gian còn lại: —")


# =========================================================================== #
# 4. PRESET KÊNH
# =========================================================================== #
def build_presets(app):
    page = app.pages["presets"]
    page.columnconfigure(0, weight=1)
    page.rowconfigure(1, weight=1)
    th = app.theme

    card = Card(page, th, "Preset kênh",
                "Mỗi preset lưu toàn bộ đường dẫn, âm lượng, vai trò nhạc/SFX, style phụ đề "
                "và cài đặt render.", accent="presets", icon="★")
    card.grid_in(row=0, column=0, sticky="ew", pady=(0, 16))
    card.columnconfigure(0, weight=1)

    top = ttk.Frame(card, style="Surface.TFrame")
    top.grid(row=0, column=0, sticky="ew")
    top.columnconfigure(0, weight=1)
    app.preset_cb = ttk.Combobox(top, textvariable=app.preset_var, state="readonly")
    app.preset_cb.grid(row=0, column=0, sticky="ew", padx=(0, 12))
    ttk.Button(top, text="Nạp", style="Accent.TButton",
               command=lambda: _load_preset(app)).grid(row=0, column=1, padx=(0, 8))
    ttk.Button(top, text="Ghi đè", style="Secondary.TButton",
               command=lambda: _save_preset(app, overwrite=True)).grid(row=0, column=2, padx=(0, 8))
    ttk.Button(top, text="Lưu thành mới…", style="Secondary.TButton",
               command=lambda: _save_preset(app, overwrite=False)).grid(
        row=0, column=3, padx=(0, 8))
    ttk.Button(top, text="Xóa", style="Danger.TButton",
               command=lambda: _delete_preset(app)).grid(row=0, column=4)

    app.preset_info = ttk.Label(card, text="", style="SurfaceDim.TLabel",
                                wraplength=880, justify="left")
    app.preset_info.grid(row=1, column=0, sticky="w", pady=(12, 0))

    rec = Card(page, th, "Project gần đây", "Nhấp đúp để nạp lại đường dẫn.",
                accent="presets")
    rec.grid_in(row=1, column=0, sticky="nsew")
    rec.columnconfigure(0, weight=1)
    rec.rowconfigure(1, weight=1)

    bar = ttk.Frame(rec, style="Surface.TFrame")
    bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
    ttk.Button(bar, text="Xóa lịch sử", style="Ghost.TButton",
               command=lambda: (app.recent.clear(), refresh_recent(app))).pack(side="right")

    wrap = ttk.Frame(rec, style="Surface.TFrame")
    wrap.grid(row=1, column=0, sticky="nsew")
    tree = ttk.Treeview(wrap, columns=("name", "input", "channel", "at"),
                        show="headings", selectmode="browse", height=8)
    for key, label, width, stretch in [("name", "Tên project", 180, False),
                                       ("input", "Folder VIDEO", 380, True),
                                       ("channel", "Folder kênh", 300, True),
                                       ("at", "Lần cuối", 130, False)]:
        tree.heading(key, text=label)
        tree.column(key, width=width, stretch=stretch, anchor="w")
    sb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")
    tree.bind("<Double-1>", lambda e: _load_recent(app))
    app.recent_tree = tree

    refresh_presets(app)
    refresh_recent(app)


def refresh_presets(app):
    if not hasattr(app, "preset_cb"):
        return
    names = app.presets.names()
    app.preset_cb.configure(values=names)
    if app.preset_var.get() not in names:
        app.preset_var.set(names[0] if names else "")
    _update_preset_info(app)


def _update_preset_info(app):
    name = app.preset_var.get()
    if not name:
        app.preset_info.configure(text="Chưa có preset nào. Cấu hình xong thì bấm "
                                       "“Lưu thành mới…” để tạo preset đầu tiên.")
        return
    meta = app.presets.meta(name)
    app.preset_info.configure(
        text=f"Lưu lúc {meta.get('_saved_at', '—')}  ·  "
             f"VIDEO: {meta.get('input_dir') or '—'}  ·  "
             f"Kênh: {meta.get('channel_dir') or '—'}")


def _save_preset(app, overwrite: bool):
    from tkinter import simpledialog
    if overwrite:
        name = app.preset_var.get().strip()
        if not name:
            messagebox.showwarning("Chưa chọn", "Chưa có preset nào để ghi đè.")
            return
    else:
        default = Path(app.vars["channel_dir"].get().strip() or "Kênh mới").name
        name = simpledialog.askstring("Preset mới", "Tên preset:", initialvalue=default,
                                      parent=app.root)
        if not name:
            return
    try:
        p = app.presets.save(name, app.current_values())
    except Exception as e:
        messagebox.showerror("Lỗi", str(e))
        return
    app.preset_var.set(name)
    refresh_presets(app)
    app.log(f"[OK] Đã lưu preset '{name}' → {p}")


def _load_preset(app):
    name = app.preset_var.get().strip()
    if not name:
        return
    data = app.presets.load(name)
    if not data:
        messagebox.showwarning("Trống", f"Preset '{name}' không có dữ liệu.")
        return
    app.apply_values(data)
    _update_preset_info(app)
    app.log(f"[OK] Đã nạp preset '{name}' ({len(data)} thiết lập).")
    app.set_status(f"Đang dùng preset: {name}")


def _delete_preset(app):
    name = app.preset_var.get().strip()
    if not name or not messagebox.askyesno("Xóa preset", f"Xóa preset '{name}'?"):
        return
    app.presets.delete(name)
    app.preset_var.set("")
    refresh_presets(app)
    app.log(f"[OK] Đã xóa preset '{name}'.")


def refresh_recent(app):
    if not hasattr(app, "recent_tree"):
        return
    t = app.recent_tree
    t.delete(*t.get_children())
    for item in app.recent.items():
        t.insert("", "end", values=(item.get("draft_name", ""), item.get("input_dir", ""),
                                    item.get("channel_dir", ""), item.get("at", "")))


def _load_recent(app):
    sel = app.recent_tree.selection()
    if not sel:
        return
    name, input_dir, channel_dir, _ = app.recent_tree.item(sel[0], "values")
    app.vars["input_dir"].set(input_dir)
    if channel_dir:
        app.vars["channel_dir"].set(channel_dir)
    if name:
        app.vars["draft_name"].set(name)
    app.refresh_all_lists()
    app.show("dashboard")
    app.log(f"[OK] Đã nạp project gần đây: {input_dir}")


# =========================================================================== #
# 5. HƯỚNG DẪN
# =========================================================================== #
GUIDE = """CẤU TRÚC THƯ MỤC

VIDEO_FOLDER/                 ← chọn ở ô "Folder VIDEO"
  Audio/     1.mp3, 2.mp3, …  ← bắt buộc, quyết định số cảnh
  Videos/    1.mp4, 2.mp4, …  ← tùy chọn
  Images/    1.jpg, 2.jpg, …  ← ảnh dự phòng khi video lỗi/quá ngắn
  Texts/     1.txt, 2.txt, …  ← lời thoại từng cảnh
  _manifest.json              ← tùy chọn, ưu tiên cao nhất cho phụ đề

CHANNEL_FOLDER/               ← chọn ở ô "Folder KÊNH"
  Logo/                       ← file tên logo.png
  Text Claim/                 ← file tên claim.png hoặc "text claim.png"
  BGM/                        ← nhạc nền, file tên impact.* dùng làm impact
  SFX/                        ← hiệu ứng riêng của kênh
  channel-settings.json       ← tạo tự động khi bấm "Lưu cài đặt kênh"

Tên file phải là SỐ thuần (1.mp3, 02.mp4…). Số của audio quyết định
cảnh nào lấy video/ảnh nào.


QUY TRÌNH

1. Tổng quan → chọn Folder VIDEO, Folder KÊNH, Folder CapCut Drafts,
   đặt tên project và chọn khung hình 16:9 hay 9:16.
2. Cài đặt → Nhạc nền: đánh dấu bài nào là Intro, bài nào phát nền.
3. Cài đặt → Hiệu ứng SFX: chọn off / placed / muted cho từng file.
4. Cài đặt → Phụ đề: chọn nguồn lời thoại, kiểu chữ và bóng đổ.
5. Cài đặt → Nâng cao: chỉnh khoảng nghỉ, âm lượng, vị trí logo.
6. Bấm KIỂM TRA → mở Cài đặt → Cảnh quay để soát từng cảnh.
7. Khi không còn cảnh lỗi, bấm TẠO PROJECT để ghi draft cho CapCut.
8. Muốn có luôn file mp4 thì sang trang Render video.


KHOẢNG NGHỈ GIỮA CÁC CẢNH  (Cài đặt → Nâng cao)

Sau mỗi cảnh tool chèn một quãng lặng để các câu thoại không dính liền
nhau nghe như máy đọc. Trong quãng lặng đó HÌNH VẪN CHẠY TIẾP: hình của
cảnh vừa rồi được kéo dài ra cho đủ, nên không bao giờ bị đen màn.

Chế độ THÔNG MINH (mặc định) đọc lời thoại của từng cảnh rồi tự chọn một
trong bốn mức, nên hai câu nối nhau sẽ không bị tách ra:

  Nối liền  0s      câu chưa kết thúc — hết bằng dấu phẩy, hai chấm,
                    gạch nối, không có dấu chấm câu, hoặc cảnh sau mở
                    đầu bằng chữ thường.
  Nghỉ ngắn 0.5×    hết câu nhưng cảnh sau nối ý bằng từ nối: và, rồi,
                    nhưng, nên, sau đó, tiếp theo, tuy nhiên, vì vậy…
  Nghỉ đủ   1×      hết câu, sang ý khác. Đây là con số bạn chỉnh.
  Nghỉ dài  1.6×    lời thoại bỏ lửng (dấu ba chấm) hoặc cảnh sau mở
                    sang phần mới (Chương, Phần, Tóm lại, Kết luận…).

Muốn đổi riêng một cảnh: sang tab Cảnh quay, NHẤP ĐÚP vào dòng đó rồi
chọn mức, hoặc tự nhập số giây. Lựa chọn được ghi nhớ theo kênh, và cột
Nghỉ có dấu ✎ ở những cảnh bạn đã đặt tay.

Chế độ thông minh cần có lời thoại trong Texts/, _manifest.json hoặc
Excel. Không có lời thoại thì tool tự quay về nghỉ đều nhau và báo ở
nhật ký. Đặt "Nghỉ đủ" về 0.00 là nối liền hết như các bản trước 0.4.0.

Lưu ý: khoảng nghỉ làm mỗi cảnh dài thêm, nên một video vốn vừa khít có
thể phải làm chậm hơn một chút, hoặc chuyển sang dùng ảnh.


NHẠC & ÂM THANH THEO FILE  (Cài đặt → Nâng cao, từ 0.10.0)

Dùng cho video chỉ làm ảnh: skill chia kịch bản xuất thêm file
<tên>_am_thanh.xlsx. Đặt file đó vào folder VIDEO, các bài nhạc tạo từ
flowmusic vào folder Music nằm trong folder VIDEO (tên có số bài:
001.mp3, 002.mp3…), các file hiệu ứng vào folder SFX trong folder VIDEO
hoặc folder SFX của kênh, rồi
tích "Bật nhạc & âm thanh theo file". Tool sẽ:

  - đặt mỗi bài nhạc bắt đầu đúng cảnh đầu chặng của nó (thay nhạc nền
    của kênh). Chặng lấy từ sheet NHAC, không có thì mỗi dòng NOI_NHAC /
    LANG_NHAC / NGAT_NHAC mở một chặng mới;
  - NOI_NHAC: hai bài chồng mờ vào nhau (ô "Nối nhạc chồng mờ");
    LANG_NHAC: bài trước mờ hết đúng ranh giới; NGAT_NHAC: bài trước dừng
    gọn ngay sau giọng đọc, lặng một nhịp, bài sau vào ở cảnh mới;
  - bài ngắn hơn chặng thì tự lặp, dài hơn thì cắt và mờ dần;
  - đặt hiệu ứng (CHUYEN, NHAN, DAN, SFX) ở đầu cảnh (vi_tri dau) hoặc
    trong khoảng nghỉ sau lời đọc (cuoi); DAN kết thúc đúng lúc cảnh sau
    bắt đầu; NEN lặp tiếng nền từ cảnh scene tới cảnh until;
  - âm lượng theo cột muc: nhẹ 0.35 · vừa 0.6 · rõ 0.9 (nhân với ô "Âm
    lượng hiệu ứng");
  - cột nghi thành khoảng nghỉ sau cảnh đó; riêng dòng nối / ngắt nhạc
    áp cho cảnh NGAY TRƯỚC (khoảng lặng nằm đúng chỗ đổi nhạc). Mức bạn
    nhấp đúp đặt tay ở tab Cảnh quay vẫn thắng.

Hiệu ứng được tìm theo cột tu_khoa: tên file (hoặc tên folder chứa nó)
có đủ các chữ của một cụm từ khoá thì khớp, ví dụ "deep cinematic
boom" khớp file "Deep Cinematic Boom 01.mp3". Có cột file thì dùng
đúng file đó. KIỂM TRA báo bài nhạc và dòng hiệu ứng chưa có file; chỗ
thiếu để trống, không làm hỏng video. Cột Ghi chú ở tab Cảnh quay có dấu
♪ ở cảnh có âm thanh theo file.


ĐỒ HỌA CHỮ TRÊN HÌNH  (Cài đặt → Phụ đề → Đồ họa chữ)

Ảnh/video của cảnh để FULL khung, chữ do tool vẽ đè lên. Đặt một file có
chữ "overlay" trong tên (overlay.xlsx hoặc Ten-video_overlay.csv) vào
folder VIDEO, mỗi dòng một đồ họa:

  scene   số cảnh (khớp số file Audio)
  type    CHAPTER  thẻ mở chương: nguồn nhỏ + câu chủ đề in hoa
          LOWER    nhãn dưới: label nhỏ + một dòng chữ trong hộp tối
          NAME     nhãn tên: như LOWER, chữ serif nghiêng (người, năm)
          QUOTE    hộp trích dẫn, chữ ĐÁNH MÁY TỪNG KÝ TỰ theo giọng đọc
          TITLE    câu chốt in hoa giữa màn hình, nền tối dần
          STAMP    dấu mộc đỏ đóng xuống — dùng rất ít
          LIST     danh sách 01, 02… từng dòng trượt vào (cùng label)
          STAT     số lớn trong hộp viền vàng, nhãn nhỏ bên dưới
          PLACE    mốc nơi chốn + năm, chữ máy đánh góc trên trái
          TERM     thẻ từ gốc: Nephilim | נְפִילִים, nghĩa (sub),
                   ngôn ngữ (label) — bên phải
          VS       so sánh hai cột: text đối sub, label = tiêu đề
          TIMELINE dòng thời gian: 1446 BC | *586 BC* | 70 AD
          KEYWORD  một từ rất lớn giữa khung, gạch chân chạy ra
          SOURCE   chú thích nguồn nhỏ góc dưới phải
          NOTE     tờ giấy cổ, chữ mực hiện như đang viết
          CINEMA   khung điện ảnh: hai thanh đen trượt vào trên dưới
          SUBSCRIBE nút đăng ký đỏ + chuông góc dưới phải
          *chữ giữa hai dấu sao* được tô màu nhấn.
  text    chữ chính         sub    dòng phụ / tham chiếu / nguồn
  label   nhãn nhỏ in hoa   until  giữ tới hết cảnh số này
  start   hiện sau mấy giây (trống = khớp giọng đọc)   dur   hiện mấy giây

Mặc định chữ hiện ĐÚNG LÚC giọng đọc nói tới nó (đã hiện rõ trước tiếng
0,1 giây): tool tìm chữ của đồ họa trong lời đọc của cảnh; hộp trích dẫn
hiện từng chữ theo giọng. Lúc từng từ được đọc lấy từ MỐC THẬT mà TTS
Clone Studio 3.3+ ghi trong file MP3 (bật "⏱ Ghi mốc thời gian từng từ");
file giọng không có mốc thì tool ước lượng từ lời thoại (Texts/, Excel,
manifest) và các quãng lặng — có thể lệch 0,3–1 giây. Chữ không có trong
lời đọc thì hiện ở đầu cảnh. Ô start (số giây) luôn thắng. Bỏ tích "Hiện
đúng lúc giọng đọc nói tới" để quay về kiểu cũ (luôn hiện ở đầu cảnh).
Mỗi lần dựng có báo cáo _capcut_draft_studio/khop-giong-doc.csv (mở bằng
Excel): từng đồ họa hiện lúc nào, giọng nói tới lúc nào, khớp ra sao.

MỖI VIDEO MỘT GIAO DIỆN (0.8.0): sheet GIAO DIEN trong file overlay.xlsx
chọn bộ giao diện cho cả video — font, màu chữ, hộp (đặc / bo góc / viền),
kiểu chuyển động — kèm màu nhấn riêng của video:
  bo        co-dien (Cổ điển), dien-anh (Điện ảnh), bao-chi (Báo chí),
            hien-dai (Hiện đại), ho-so (Hồ sơ), su-thi (Sử thi)
  mau_nhan  màu nhấn, mã hex (vd #C8372D)
  mau_dau   màu dấu mộc        do_dam  độ đậm hộp 0–1
Cột "motion" (tùy chọn) đổi kiểu hiện của riêng một dòng: fade, rise,
slide_left, slide_right, drop, pop, settle, slam. Ô "Bộ giao diện" trong
app để "Theo file đồ họa" thì dùng sheet này; chọn một bộ trong ô đó thì bộ
đó thắng (màu nhấn vẫn lấy theo file nếu có). File không có sheet GIAO DIEN
vẽ y như bản cũ (Cổ điển).

Bấm "Tạo file mẫu" để có sẵn file Excel kèm hướng dẫn, "Xem thử đồ họa"
để xem mọi đồ họa vẽ trên ảnh cảnh của nó. KIỂM TRA báo luôn dòng sai
(số cảnh không có, loại không hiểu…). Áp cho cả draft CapCut (các track
chu_frame / chu_list / chu_main / chu_text / chu_stamp) lẫn file mp4.
Mỗi đồ họa hiện/tắt bằng keyframe có gia tốc (trượt, phóng nhẹ, nảy…) —
mở draft trong CapCut là thấy các điểm keyframe, chỉnh tay được.

Không để đồ họa che nhau (0.7.3, mặc định bật): hai đồ họa chung chỗ trên
hình (vd. thẻ từ gốc bên phải và hộp trích dẫn giữa khung) thì đồ họa trước
tắt mờ khi đồ họa sau hiện; hiện quá sát nhau thì chia đôi thời gian của
cảnh. Danh sách (LIST) hiện khoảng 10 giây quanh mỗi lần một dòng được nhắc,
ẩn đi khi lời đọc chuyển ý, nhắc dòng sau thì hiện lại đủ các dòng. Hai danh
sách trùng tên ở hai chỗ khác nhau trong video là hai danh sách riêng. Bỏ
tích để quay về kiểu cũ (đồ họa ở lại tới hết cảnh / tới cảnh until).

Remotion (0.7.0, tuỳ chọn): tích "Vẽ thẻ từ gốc (TERM) và dòng thời gian
(TIMELINE) bằng Remotion" thì hai loại này thành clip chuyển động nền
trong suốt (.mov ProRes 4444) — chuyển động mượt hơn, chữ Hebrew / Hy Lạp
chuẩn. Lần đầu: cài Node.js bản LTS (nodejs.org), mở lại tool, bấm "Cài
Remotion" (tải khoảng 300 MB, vài phút). Mỗi đồ họa mất khoảng 25 giây
để vẽ; clip được giữ trong _capcut_draft_studio/remotion/ nên dựng lại
không phải vẽ lại cái không đổi. Chưa cài, hoặc clip nào vẽ hỏng, thì tool
tự dùng bản vẽ thường — nhật ký ghi [WARN]. Trong CapCut clip nằm trên
track chu_main như các đồ họa khác. Remotion miễn phí cho cá nhân và
nhóm tới 3 người (kể cả kiếm tiền); 4 người trở lên cần mua giấy phép.


CLIP CID CHO KÊNH CID  (trang Claim CID)

Bật "Gắn clip CID vào video" và chọn THƯ MỤC NGÁCH của kênh trong
_CID-Pool/ (vd _CID-Pool/1. Kinh thánh). Mỗi lần TẠO PROJECT tool chọn
2–3 clip KHÁC NHAU trong ngách và đặt theo quy chuẩn UZU v2.8:
  • mỗi đoạn dài số giây chẵn (mặc định 6–10 giây), bắt đầu tròn giây;
  • ưu tiên chỗ lời thoại nhắc tới hình của clip (từ khoá trong tên clip)
    và né ±30 giây quanh lời nhạy cảm chính sách (quy tắc 4);
  • không nằm trong 15% đầu / 15% cuối video, rải đều ở giữa, hai clip
    cách nhau ít nhất 30 giây, không đè intro, quảng cáo hay outro;
  • tràn màn hình, tốc độ gốc, không lật / đổi màu / hiệu ứng / chuyển
    cảnh; tiếng của clip TẮT HẲN, giọng đọc và nhạc nền vẫn chạy;
  • phụ đề, đồ họa chữ, logo, claim tắt trong lúc clip hiện;
  • tên khai báo = đúng tên file (giữ nguyên tên gốc trong kho).
Clip dọc 9:16 (hay 4:3…) được làm vừa khung 16:9 theo ô "Clip không
phải 16:9": phóng to lấp đầy (cắt trên–dưới, mặc định), giữ trọn hình
với nền mờ hai bên (chỉnh "Độ mờ nền"), hoặc giữ trọn hình với nền đen
(nền đen TRÁI quy chuẩn v2.8 — chỉ dùng khi đơn vị cho phép).
Nền mờ / nền đen nằm trên track cid_nen ngay dưới. Trong CapCut clip nằm trên track
cid_clip — ĐỪNG chỉnh màu, tốc độ hay lật clip trên track này.

Khai báo: sau khi dựng, trang Claim CID hiện sẵn các dòng cho tab
Da_Dang_Claim (Title Clip CID, Start, End, Ma_Tap). Quy chuẩn v2.8: mốc
dưới 60:00 ghi MM:SS (vd 17:45, kể cả video dài hơn 1 tiếng), mốc từ
1:00:00 ghi HH:MM:SS (vd 01:02:15). Cột "Ngữ cảnh" cho biết clip có khớp
lời thoại quanh đó không (quy tắc 4) — "CHƯA khớp" thì thêm câu dẫn.

Theo file Excel phương án: ô "Chọn clip CID" = "Theo file Excel phương
án". File cần cột tên clip (vd "Clip CID") và cột số cảnh / file giọng
đọc (vd "File voice gắn clip (filename)" = 0157). Tool lấy N dòng đầu
(N = Số clip), đặt mỗi clip ở giây chẵn đầu tiên của cảnh đó; dòng nào
rơi vào 15% đầu/cuối hay đụng quảng cáo thì báo và lấy dòng kế (cả sheet
"Chấm điểm" nếu có, trừ dòng "Không dùng").
File cũng nằm ở _capcut_draft_studio/cid-khai-bao.csv.

Xuất bằng CapCut: mở draft, Export như thường. Nếu có sửa timeline (xoá,
kéo cảnh) thì bấm "Dò mốc trên file MP4…" và chọn file vừa xuất — tool
tìm lại từng clip trên chính file đó và ghi mốc đúng tới từng khung hình.
Render bằng engine CapCut trong trang Render thì tool tự dò sau khi xuất.

Sau khi đăng YouTube: dán link vào ô "Link YouTube", bấm "Chép dòng cho
Google Sheet", mở tab Da_Dang_Claim, bấm ô cột A của hàng trống đầu tiên
(từ hàng 4) rồi Ctrl+V. Cột G để trống.
Đủ luật, quy trình đăng, 3 điều cấm và lỗi thường gặp: xem thẻ "Luật &
quy trình kênh CID" cuối trang Claim CID.


RENDER VIDEO  (trang Render video)

Engine ffmpeg  — tool tự ghép video, không cần mở CapCut, chạy được hàng
                 loạt, có phần trăm và thời gian còn lại thật. Hình gần
                 giống CapCut nhưng hiệu ứng chuyển cảnh và kiểu chữ là
                 bản mô phỏng, không giống 100%.
Engine CapCut  — nhờ chính CapCut bấm Export nên giống 100%, nhưng CHỈ
                 chạy trên Windows và không được đụng chuột trong lúc chạy.

                 Tool tự tìm CapCut.exe, TỰ ĐÓNG CapCut nếu đang mở rồi mở
                 lại — bắt buộc phải vậy thì CapCut mới thấy draft vừa tạo.
                 Nếu bạn đang sửa dở project khác trong CapCut thì nhớ lưu
                 trước khi bấm render.

                 Không chạy được thì bấm "Chẩn đoán CapCut" ở trang Render:
                 tool liệt kê mọi cửa sổ đang mở và chép vào clipboard để
                 bạn gửi đi nhờ sửa.

Render hàng loạt: bấm "Thêm nhiều folder…" rồi chọn thư mục CHA chứa
nhiều folder VIDEO. Mỗi thư mục con có Audio/ sẽ thành một việc trong
hàng đợi, dùng chung cài đặt hiện tại.


CÁCH TOOL CHỌN CHẾ ĐỘ CHO MỖI CẢNH

Cắt    — video dài hơn hoặc bằng giọng đọc + nghỉ → cắt bớt phần thừa.
Chậm   — video ngắn hơn nhưng vẫn ≥ "Tốc độ chậm tối thiểu" → làm chậm.
Ảnh    — video quá ngắn hoặc lỗi → dùng ảnh cùng số + hiệu ứng Ken Burns.
Nhanh  — khi tắt "Cắt video", video dài sẽ bị tăng tốc cho vừa giọng đọc.


HIỆU ỨNG ẢNH (ô "Hiệu ứng ảnh" ở trang Tổng quan)

Chỉ áp dụng cho cảnh dùng ẢNH TĨNH, không ảnh hưởng cảnh dùng video.

Ngẫu nhiên   — mỗi cảnh bốc một hiệu ứng bất kỳ, nhưng không bao giờ
               trùng với cảnh ngay trước đó.
Luân phiên   — chạy vòng lần lượt qua đủ 8 hiệu ứng theo thứ tự.
Một hiệu ứng — chọn đích danh thì mọi cảnh ảnh đều dùng hiệu ứng đó.
Tắt hiệu ứng — ảnh đứng yên hoàn toàn.

Các hiệu ứng có trượt đều được phóng nhẹ 1.12 lần trong suốt cảnh, để ảnh
luôn dư viền mà trượt — không bị lộ mép đen ở rìa khung hình.


PHỤ ĐỀ

Bóng đổ mặc định BẬT với độ mờ 90%, đổ chéo xuống phải. Tool ghi bóng
theo cả hai cách lưu của CapCut nên bản CapCut nào cũng hiện được.


LƯU Ý

• Nên đóng CapCut trong lúc tool ghi draft để tránh hai tiến trình
  cùng sửa metadata. Tool sẽ cảnh báo nếu phát hiện CapCut đang chạy.
• root_meta_info.json luôn được sao lưu trước khi tool ghi đè.
• Bản render bằng ffmpeg là bản dựng lại, không phải bản CapCut xuất ra.
• Tool kiểm tra bản mới trên GitHub và chỉ cài khi mã SHA-256 khớp.
"""


def build_guide(app):
    page = app.pages["guide"]
    page.columnconfigure(0, weight=1)
    page.rowconfigure(0, weight=1)
    th = app.theme
    card = Card(page, th, padding=16, accent="guide")
    card.grid_in(row=0, column=0, sticky="nsew")
    wrap = ttk.Frame(card, style="Surface.TFrame")
    wrap.pack(fill="both", expand=True)
    c = th.c
    txt = tk.Text(wrap, wrap="word", bd=0, highlightthickness=0, bg=c["surface"],
                  fg=c["text_dim"], font=th.f_mono, padx=18, pady=16,
                  selectbackground=c["select_bg"])
    sb = ttk.Scrollbar(wrap, orient="vertical", command=txt.yview)
    txt.configure(yscrollcommand=sb.set)
    txt.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")
    txt.insert("1.0", GUIDE)
    txt.tag_configure("head", foreground=c["text"], font=th.f_bold)
    for i, line in enumerate(GUIDE.splitlines(), start=1):
        if line and line == line.upper() and not line.startswith((" ", "•")) and len(line) < 60:
            txt.tag_add("head", f"{i}.0", f"{i}.end")
    txt.configure(state="disabled")
    th.on_change(lambda cc: (txt.configure(bg=cc["surface"], fg=cc["text_dim"],
                                           selectbackground=cc["select_bg"]),
                             txt.tag_configure("head", foreground=cc["text"])))
