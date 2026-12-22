"""Clip CID (Claim ID) chèn giữa video — quy trình kênh CID của UZU (0.9.0).

Khi bật, mỗi video được gắn 2–3 clip khác nhau lấy từ thư mục ngách của kho
`_CID-Pool/` (giữ nguyên tên file) theo đúng 6 luật vàng:

1. 2–3 clip KHÁC NHAU, không lặp một clip trong cùng video;
2. mỗi đoạn dài một số giây NGUYÊN trong khoảng người dùng chọn (mặc định 8–15 s,
   giới hạn 6–18 s: luật là > 5 s, khuyến nghị 6–18 s);
3. không nằm trong 15 % đầu / 15 % cuối video (tool giữ lề 16 % cho chắc) và hai
   clip cách nhau ít nhất `MIN_GAP` giây — rải đều trong khoảng giữa;
4. tràn màn hình 16:9, không lật, không đổi màu, không đổi tốc độ, không zoom,
   không chuyển cảnh; phụ đề, đồ họa chữ, logo, claim, mã QR TẮT trong lúc clip
   hiện (tool đục lỗ các lớp đó). Clip KHÔNG phải 16:9 (kho UZU phần lớn là clip
   dọc 9:16) được làm vừa khung 16:9 theo `cid_fit` (0.10.1): "fill" = phóng to lấp
   đầy, cắt bớt trên–dưới (mặc định); "blur" = giữ trọn hình ở giữa, hai bên là chính
   clip đó phóng to làm mờ (độ mờ `cid_blur` 0–100, 0.10.2); "black" = giữ trọn hình,
   hai bên nền đen (0.10.2 — người dùng yêu cầu, dù luật UZU ghi "không viền đen");
5. tắt tiếng hoàn toàn (giọng đọc và nhạc nền của video vẫn chạy);
6. khai báo bằng đúng tên file (= tên trong Dropdown cột B của tab Da_Dang_Claim).

Clip bắt đầu đúng TRÒN GIÂY và dài số giây nguyên, nên mốc Start/End khai báo
khớp tuyệt đối với file xuất ra. Quy chuẩn v2.8 (19/12/2026): định dạng theo TỪNG MỐC
— mốc dưới 60:00 ghi "MM:SS" (kể cả khi video dài hơn 1 tiếng), mốc từ 1:00:00 trở
lên mới ghi "HH:MM:SS". Mỗi clip 5–20 s, > 5 s, khuyến nghị 5,5–10 s (tool: 6–10 s).
Quy tắc 4 (hợp ngữ cảnh, tránh ±30 s lời nhạy cảm): xem cid_context.py.

Ba trục thời gian (xem inserts.py): video CHÍNH (job.plan của render, chưa có
intro), NỘI DUNG (= chính + intro, cplan của build) và TIMELINE (= nội dung + quảng
cáo). Mốc khai báo luôn là trục timeline = thời gian trong file mp4 cuối.
"""
from __future__ import annotations

import csv
import json
import math
import random
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from .models import VIDEO_EXTS, LogFn

#: lề đầu/cuối theo luật (15 %) và lề tool thật sự dùng (cộng 1 % phòng sai số độ dài)
EDGE_RULE = 0.15
EDGE_SAFE = 0.16
#: khoảng cách tối thiểu giữa hai clip CID (giây) — luật "không đặt liền kề"
MIN_GAP = 30
#: giới hạn độ dài một đoạn clip (giây, số nguyên) — v2.8: 5–20 s và > 5 s, khuyến nghị
#: 5,5–10 s → tool dùng số giây nguyên 6–20, mặc định 6–10
LEN_MIN, LEN_MAX = 6, 20
DEFAULT_MIN, DEFAULT_MAX = 6, 10
#: relative_index của track clip CID: trên mọi track hình / đồ họa chữ (≤ ~260),
#: dưới hiệu ứng (10000). Phụ đề CapCut (15000+) nằm trên nên phải đục lỗ phụ đề.
CID_LAYER = 9000
TRACK = "cid_clip"
REPORT_STEM = "cid-khai-bao"
HEADERS = ["Video_url", "Title Clip CID", "Start", "End", "Note", "Ma_Tap"]


class CidError(ValueError):
    """Lỗi cấu hình / dữ liệu clip CID — câu tiếng Việt cho người dùng."""


# --------------------------------------------------------------------------- #
# tiện ích thuần
# --------------------------------------------------------------------------- #
def fmt_time(sec: float, long: bool | None = None) -> str:
    """Giây (nguyên) → mốc khai báo theo quy chuẩn UZU v2.8: định dạng theo CHÍNH MỐC ĐÓ.

    Mốc dưới 60:00 → "MM:SS" (vd 17:45, kể cả khi video dài hơn 1 tiếng); mốc từ
    1:00:00 → "HH:MM:SS" (vd 01:02:15). `long` không còn dùng (giữ cho lời gọi cũ)."""
    sec = int(round(max(0.0, float(sec))))
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def is_long(total: float) -> bool:
    """Video từ 60 phút trở lên ghi mốc dạng HH:MM:SS."""
    return float(total) >= 3600.0 - 1e-6


def clip_code(name: str) -> str:
    """Mã đầu tên clip: "CS00960 (394) - Exploring…" → "CS00960" ("" nếu không có)."""
    m = re.match(r"\s*([A-Za-z]{1,4}\d{3,}[A-Za-z]?(?![a-z]))", str(name))
    return m.group(1).upper() if m else ""


def clip_title(path: Path) -> str:
    """Tên khai báo ở cột B = tên file gốc bỏ đuôi (kho giữ nguyên 100 % tên)."""
    return Path(path).stem


def natural_key(name: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(name))]


def list_pool(folder) -> list[Path]:
    """File video trong thư mục ngách (không đi vào thư mục con), sắp theo tên."""
    p = Path(folder) if folder else None
    if not p or not p.is_dir():
        return []
    return sorted((f for f in p.iterdir()
                   if f.is_file() and f.suffix.lower() in VIDEO_EXTS
                   and not f.name.startswith(".")),
                  key=lambda f: natural_key(f.name))


def is_16x9(w: int, h: int) -> bool:
    return w > 0 and h > 0 and abs(w / float(h) - 16.0 / 9.0) <= 0.02


FIT_MODES = ("fill", "blur", "black")
#: track nền dưới clip CID (kiểu "blur" / "black"). CapCut chỉ vẽ "Nền → Mờ" cho clip ở
#: track CHÍNH, nên với track phủ tool tự dựng nền: chính clip phóng to + hiệu ứng 模糊
#: (Blur), hoặc một ảnh đen phủ kín khung.
BG_TRACK = "cid_nen"
BG_LAYER = CID_LAYER - 1
DEFAULT_BLUR = 60


def blur_strength(s) -> int:
    try:
        v = int(round(float(getattr(s, "cid_blur", DEFAULT_BLUR))))
    except (TypeError, ValueError):
        v = DEFAULT_BLUR
    return min(100, max(0, v))


def black_png(folder: Path, w: int = 1920, h: int = 1080) -> Path:
    """Ảnh đen phủ kín khung (nền của kiểu "black" trong draft)."""
    from PIL import Image
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"cid-nen-den-{w}x{h}.png"
    if not p.is_file():
        Image.new("RGB", (w, h), (0, 0, 0)).save(p)
    return p


def fit_mode(s) -> str:
    m = str(getattr(s, "cid_fit", "fill") or "fill")
    return m if m in FIT_MODES else "fill"


def cover_scale(w: int, h: int, cw: int = 1920, ch: int = 1080) -> float:
    """Hệ số phóng của CapCut để clip w×h PHỦ KÍN khung cw×ch.

    CapCut đặt tư liệu ở scale 1 = vừa khít bên trong khung (contain); muốn lấp đầy
    (cover) phải nhân thêm max(cw/w, ch/h) / min(cw/w, ch/h). Clip 16:9 → 1.0."""
    if not (w > 0 and h > 0):
        return 1.0
    kx, ky = cw / float(w), ch / float(h)
    return max(kx, ky) / min(kx, ky)


# --------------------------------------------------------------------------- #
# đọc thông tin clip
# --------------------------------------------------------------------------- #
@dataclass
class ClipInfo:
    path: Path
    duration: float
    width: int
    height: int


_INFO_CACHE: dict[tuple, ClipInfo] = {}


def probe(path: Path) -> ClipInfo:
    """Độ dài luồng hình + khung của một clip (pymediainfo, dự phòng ffprobe)."""
    path = Path(path)
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key in _INFO_CACHE:
        return _INFO_CACHE[key]
    dur, w, h = 0.0, 0, 0
    try:
        from pymediainfo import MediaInfo
        for t in MediaInfo.parse(str(path)).tracks:
            if t.track_type == "Video":
                w, h = int(t.width or 0), int(t.height or 0)
                if t.duration:
                    dur = float(t.duration) / 1000.0
                rot = str(getattr(t, "rotation", "") or "0").split(".")[0]
                if rot in ("90", "270", "-90"):
                    w, h = h, w
                break
        if not dur:
            for t in MediaInfo.parse(str(path)).tracks:
                if t.track_type == "General" and t.duration:
                    dur = float(t.duration) / 1000.0
    except Exception:
        pass
    if not (dur and w and h):
        from .render import find_tool
        fp = find_tool("ffprobe")
        if fp:
            try:
                cp = subprocess.run([fp, "-v", "error", "-select_streams", "v:0",
                                     "-show_entries", "stream=width,height,duration:format=duration",
                                     "-of", "json", str(path)], capture_output=True, text=True,
                                    timeout=30, **_no_window())
                data = json.loads(cp.stdout or "{}")
                s0 = (data.get("streams") or [{}])[0]
                w, h = int(s0.get("width") or w or 0), int(s0.get("height") or h or 0)
                dur = float(s0.get("duration") or data.get("format", {}).get("duration") or dur or 0)
            except Exception:
                pass
    info = ClipInfo(path, max(0.0, dur), w, h)
    _INFO_CACHE[key] = info
    return info


def _no_window() -> dict:
    import os
    if os.name == "nt":
        return {"creationflags": 0x08000000}
    return {}


# --------------------------------------------------------------------------- #
# xếp lịch
# --------------------------------------------------------------------------- #
@dataclass
class CidClip:
    path: Path
    title: str
    length: int            # giây nguyên — độ dài đoạn dùng (đọc clip từ giây 0)
    start: int = 0         # trục TIMELINE (= thời gian trong file mp4 cuối), giây nguyên
    main_start: float = 0.0   # trục video CHÍNH (render ffmpeg, chưa có intro)
    content_start: float = 0.0  # trục NỘI DUNG (draft: đã cộng intro, chưa có quảng cáo)
    width: int = 0         # khung gốc của clip (0 = chưa biết → coi như 16:9)
    height: int = 0
    #: 0.10.3 — quy tắc 4: từ khoá tên clip khớp lời thoại quanh chỗ chèn, từ nhạy cảm
    #: trong ±30 s, đoạn lời thoại quanh đó (None = video không có lời thoại để xét)
    matched: list[str] | None = None
    sensitive: list[str] = field(default_factory=list)
    context: str = ""
    #: 0.10.4 — clip lấy theo file Excel phương án: "theo file Excel: cảnh 0157 (…)"
    plan_note: str = ""

    @property
    def end(self) -> int:
        return self.start + self.length

    @property
    def code(self) -> str:
        return clip_code(self.title)


@dataclass
class CidPlan:
    clips: list[CidClip]
    total: float               # độ dài video ước tính (giây)
    total_min: float = 0.0
    total_max: float = 0.0
    warnings: list[str] = field(default_factory=list)

    @property
    def long(self) -> bool:
        return is_long(self.total)

    def holes(self) -> list[tuple[float, float]]:
        """Khoảng (trục timeline) mà phụ đề / đồ họa / logo phải tắt."""
        return [(float(c.start), float(c.end)) for c in self.clips]


def bounds(total_min: float, total_max: float) -> tuple[int, int]:
    """[đầu, cuối] (giây nguyên, trục timeline) mà clip CID được phép nằm trong.

    Độ dài thật của file chưa chắc chắn (nhạc CID đuôi ngẫu nhiên…) nên lấy lề đầu
    theo bản DÀI nhất và lề cuối theo bản NGẮN nhất."""
    lo = math.ceil(EDGE_SAFE * float(total_max) - 1e-9)
    hi = math.floor((1.0 - EDGE_SAFE) * float(total_min) + 1e-9)
    return lo, hi


def layout(lengths: list[int], allowed: list[tuple[float, float]], total_min: float,
           total_max: float, min_gap: int = MIN_GAP) -> list[int]:
    """Giờ bắt đầu (giây nguyên, trục timeline) cho từng đoạn dài `lengths[i]`.

    * rải đều: tâm đoạn thứ i nhắm vào lo + (hi-lo)·(i+½)/n;
    * mỗi đoạn nằm trọn trong một khoảng `allowed` (phần nội dung: không đè intro,
      quảng cáo, outro, đuôi nhạc CID) và trong [lo, hi];
    * hai đoạn cách nhau ít nhất `min_gap` giây.
    Không xếp được → CidError."""
    lo, hi = bounds(total_min, total_max)
    n = len(lengths)
    if n == 0:
        return []
    need = sum(lengths) + (n - 1) * min_gap
    if hi - lo < need:
        raise CidError(
            f"Video quá ngắn để gắn {n} clip CID: phần giữa video (bỏ 15% đầu và 15% "
            f"cuối) chỉ còn {max(0, hi - lo)} giây, cần ít nhất {need} giây.")

    def fits(t: int, ln: int) -> bool:
        if t < lo or t + ln > hi:
            return False
        return any(a - 1e-6 <= t and t + ln <= b + 1e-6 for a, b in allowed)

    out: list[int] = []
    prev_end = -10 ** 9
    for i, ln in enumerate(lengths):
        # chừa chỗ cho các đoạn phía sau
        rest = sum(lengths[i + 1:]) + (n - 1 - i) * min_gap
        latest = hi - rest - ln
        earliest = max(lo, prev_end + min_gap)
        target = int(round(lo + (hi - lo) * (i + 0.5) / n - ln / 2.0))
        target = min(max(target, earliest), max(earliest, latest))
        found = None
        span = max(1, latest - earliest + 1)
        for k in range(0, span + 1):
            for t in (target - k, target + k) if k else (target,):
                if earliest <= t <= latest and fits(t, ln):
                    found = t
                    break
            if found is not None:
                break
        if found is None:
            raise CidError(
                f"Không tìm được chỗ đặt clip CID thứ {i + 1} (dài {ln}s) trong phần giữa "
                "video mà không đè lên intro, quảng cáo hay outro. Giảm số clip hoặc độ "
                "dài clip, hoặc dời video quảng cáo.")
        out.append(found)
        prev_end = found + ln
    return out


def choose(infos: list[ClipInfo], n: int, lo_len: int, hi_len: int,
           rng: random.Random) -> list[tuple[ClipInfo, int]]:
    """n clip KHÁC NHAU + độ dài nguyên của từng đoạn (không dài hơn clip gốc)."""
    pool = [c for c in infos if math.floor(c.duration - 0.05) >= LEN_MIN]
    if len(pool) < n:
        raise CidError(f"Thư mục clip CID chỉ có {len(pool)} clip dùng được (dài từ "
                       f"{LEN_MIN} giây), cần {n} clip khác nhau.")
    picked = rng.sample(pool, n)
    out = []
    for c in picked:
        cap = int(math.floor(c.duration - 0.05))
        a, b = min(lo_len, cap), min(hi_len, cap)
        out.append((c, rng.randint(max(LEN_MIN, a), max(LEN_MIN, b))))
    return out


def settings_lengths(s) -> tuple[int, int, int]:
    """(số clip, độ dài nhỏ nhất, lớn nhất) đã kẹp theo luật."""
    n = int(getattr(s, "cid_clip_count", 3) or 3)
    n = 2 if n < 3 else 3
    a = int(getattr(s, "cid_clip_min", DEFAULT_MIN) or DEFAULT_MIN)
    b = int(getattr(s, "cid_clip_max", DEFAULT_MAX) or DEFAULT_MAX)
    a = min(max(a, LEN_MIN), LEN_MAX)
    b = min(max(b, LEN_MIN), LEN_MAX)
    if b < a:
        a, b = b, a
    return n, a, b


def enabled(s) -> bool:
    return bool(getattr(s, "enable_cid_clips", False))


def make_plan(s, plan_main, log: LogFn = print, *, tail_len: float | None = None,
              tail_extra_max: float = 0.0, seed: str | None = None) -> CidPlan | None:
    """Lịch clip CID cho một video. `plan_main` ở trục video CHÍNH (chưa cộng intro).

    `tail_len` = độ dài nhạc CID đuôi đã chọn (None = chưa chọn: lấy khoảng min–max
    của các bài trong folder). `tail_extra_max` = phần đuôi có thể có thêm (kho SFX
    tắt tiếng của draft). Trả None khi tắt."""
    if not enabled(s):
        return None
    if not plan_main:
        raise CidError("Chưa có cảnh nào để gắn clip CID.")
    if int(getattr(s, "width", 1920)) * 9 != int(getattr(s, "height", 1080)) * 16:
        raise CidError("Clip CID chỉ dùng cho video ngang 16:9 (khung hình hiện tại không phải 16:9).")
    folder = getattr(s, "cid_pool_dir", None)
    files = list_pool(folder)
    if not files:
        raise CidError("Đã bật gắn clip CID nhưng thư mục ngách trong _CID-Pool chưa chọn "
                       "hoặc không có file video (trang Claim CID).")
    from .capcut_engine import ad_timemap, audio_len, clip_len, intro_len, list_audio_files
    infos, bad = [], []
    for f in files:
        try:
            info = probe(f)
        except Exception:
            bad.append(f"{f.name} (không đọc được)")
            continue
        if not (info.width > 0 and info.height > 0):
            bad.append(f"{f.name} (không đọc được khung hình)")
            continue
        if info.duration < LEN_MIN + 0.05:
            bad.append(f"{f.name} (chỉ dài {info.duration:.1f}s)")
            continue
        infos.append(info)
    warnings = [f"Bỏ qua clip CID {b}" for b in bad]
    n_odd = sum(1 for i in infos if not is_16x9(i.width, i.height))
    if n_odd:
        how = {"fill": "phóng to lấp đầy khung (cắt bớt trên–dưới)",
               "blur": f"giữ trọn hình, hai bên nền mờ của chính clip (độ mờ "
                       f"{blur_strength(s)}%)",
               "black": "giữ trọn hình, hai bên nền đen"}[fit_mode(s)]
        log(f"[BUILD] {n_odd}/{len(infos)} clip CID không phải 16:9 sẽ được làm vừa khung "
            f"16:9: {how}")
    n, a, b = settings_lengths(s)

    off = intro_len(s)
    outro = s.outro_file() if hasattr(s, "outro_file") else None
    outro_len = clip_len(outro, "outro") if outro else 0.0
    tmap, _ad, _ad_len = ad_timemap(s, list(plan_main))
    main_end = float(plan_main[-1].end)
    end_all = off + main_end + tmap.extra
    if tail_len is not None:
        tails = [float(tail_len)]
    elif getattr(s, "enable_cid", False):
        tails = []
        for f in list_audio_files(getattr(s, "cid_dir", None)):
            try:
                tails.append(audio_len(f))
            except Exception:
                pass
        tails = tails or [0.0]
    else:
        tails = [0.0]
    total_min = end_all + outro_len + min(tails)
    total_max = end_all + outro_len + max(tails) + max(0.0, float(tail_extra_max))
    # các khoảng nội dung trên timeline (giữa intro / quảng cáo / outro)
    allowed: list[tuple[float, float]] = []
    cursor, shift = 0.0, 0.0
    shifts: list[tuple[float, float, float]] = []   # (bắt đầu tl, kết thúc tl, độ lệch tl−chính)
    for br in tmap.breaks:
        a_tl, b_tl = off + cursor + shift, off + br.at + shift
        allowed.append((a_tl, b_tl))
        shifts.append((a_tl, b_tl, off + shift))
        cursor = br.at
        shift += br.length
    a_tl, b_tl = off + cursor + shift, off + main_end + shift
    allowed.append((a_tl, b_tl))
    shifts.append((a_tl, b_tl, off + shift))

    rng = random.Random(seed if seed is not None else
                        f"{getattr(s, 'draft_name', '')}|{len(plan_main)}|{main_end:.3f}")
    narr = _narration(s, plan_main, shifts, infos)
    if str(getattr(s, "cid_source", "auto")) == "excel":
        return _plan_from_excel(s, plan_main, shifts, infos, n, a, b, rng, narr, allowed,
                                total_min, total_max, warnings, log)
    counts = [n] + ([2] if n == 3 else [])
    last_err = None
    for cnt in counts:
        metas: list = []
        try:
            if narr is not None:
                picked, starts, metas = _place_in_context(infos, cnt, a, b, rng, narr,
                                                          allowed, total_min, total_max)
            else:
                picked = choose(infos, cnt, a, b, rng)
                starts = layout([ln for _, ln in picked], allowed, total_min, total_max)
        except CidError as e:
            last_err = e
            continue
        clips = []
        for k, ((info, ln), st) in enumerate(zip(picked, starts)):
            d = next(sh for x, y, sh in shifts if x - 1e-6 <= st and st + ln <= y + 1e-6)
            c = CidClip(info.path, clip_title(info.path), ln, st,
                        main_start=st - d, content_start=st - (d - off),
                        width=info.width, height=info.height)
            if metas:
                c.matched, c.sensitive, c.context = metas[k]
            clips.append(c)
        if cnt < n:
            warnings.append(f"Video không đủ dài cho {n} clip CID — chỉ gắn {cnt} clip.")
        total = (total_min + total_max) / 2.0
        plan = CidPlan(clips, total, total_min, total_max, warnings)
        for w in warnings:
            log(f"[WARN] {w}")
        return plan
    raise last_err or CidError("Không xếp được clip CID.")


def _narration(s, plan_main, shifts, infos):
    """Lời thoại từng cảnh trên trục timeline (None = không có lời thoại nào)."""
    from dataclasses import replace
    from . import cid_context
    from .subtitles import load_scene_texts
    try:
        src = s if str(getattr(s, "subtitle_source", "auto")) != "off" else \
            replace(s, subtitle_source="auto")
        texts = load_scene_texts(src, list(plan_main), log=lambda m: None)
    except Exception:
        texts = {}
    if not any(str(v).strip() for v in texts.values()):
        return None
    scenes = []
    for p in plan_main:
        txt = str(texts.get(p.number, "") or "")
        if not txt.strip():
            continue
        m0 = float(p.start)
        d = next((sh for x, y, sh in shifts if x - 1e-6 <= m0 + sh <= y + 1e-6), shifts[-1][2])
        scenes.append(cid_context.Scene(m0 + d, m0 + d + float(p.audio_duration), txt))
    vocab: dict[str, set[str]] = {}
    for i in infos:
        for k, forms in cid_context.title_keywords(clip_title(i.path)).items():
            vocab.setdefault(k, set()).update(forms)
    return cid_context.Narration(scenes, vocab) if scenes else None


def excel_file(s) -> Path | None:
    """File Excel phương án: ô đã chọn, không thì tự tìm *CID*.xlsx trong folder VIDEO."""
    from . import cid_excel
    p = getattr(s, "cid_excel_path", None)
    if p and Path(p).is_file():
        return Path(p)
    return cid_excel.find_file(getattr(s, "input_dir", None))


def _plan_from_excel(s, plan_main, shifts, infos, n, a, b, rng, narr, allowed,
                     total_min, total_max, warnings, log) -> CidPlan:
    """0.10.4: lấy N dòng ĐẦU TIÊN của file Excel phương án (cid_excel.py)."""
    from . import cid_excel
    path = excel_file(s)
    if path is None:
        raise CidError("Đã chọn chèn clip CID \"Theo file Excel phương án\" nhưng chưa chọn file "
                       "và folder VIDEO không có file .xlsx nào có chữ CID trong tên.")
    try:
        rows = cid_excel.load(path)
    except Exception as e:
        raise CidError(f"Không đọc được file phương án CID {path.name}: {e}") from e
    if not rows:
        raise CidError(f"File {path.name} không có dòng nào có tên clip + số cảnh / file giọng "
                       "đọc (cần cột \"Clip CID\" và cột \"File voice … (filename)\").")
    log(f"[BUILD] Clip CID theo file phương án: {path.name} ({len(rows)} dòng, lấy {n} dòng đầu "
        "đặt được)")
    lens = {}
    for i in infos:
        cap = int(math.floor(i.duration - 0.05))
        lens[i.path] = rng.randint(max(LEN_MIN, min(a, cap)), max(LEN_MIN, min(b, cap)))
    scene_tl = {}
    for p in plan_main:
        m0 = float(p.start)
        d = next((sh for x, y, sh in shifts if x - 1e-6 <= m0 + sh <= y + 1e-6), shifts[-1][2])
        scene_tl[p.number] = m0 + d
    lo, hi = bounds(total_min, total_max)
    placed = cid_excel.place(rows, n, {i.path: i for i in infos}, lens, scene_tl, allowed,
                             lo, hi, MIN_GAP, log)
    if len(placed) < 2:
        raise CidError(f"File phương án {path.name} chỉ đặt được {len(placed)} clip CID (cần ít "
                       "nhất 2) — xem các dòng [WARN] trong nhật ký.")
    if len(placed) < n:
        warnings.append(f"File phương án chỉ đặt được {len(placed)}/{n} clip CID.")
    info_of = {i.path: i for i in infos}
    off = shifts[0][2]                 # độ lệch đoạn đầu = độ dài intro
    clips = []
    for r, f, st, ln in placed:
        d = next(sh for x, y, sh in shifts if x - 1e-6 <= st and st + ln <= y + 1e-6)
        info = info_of[f]
        c = CidClip(f, clip_title(f), ln, st, main_start=st - d, content_start=st - (d - off),
                    width=info.width, height=info.height)
        score = f", mức khớp {r.score}" if r.score else ""
        c.plan_note = (f"theo file Excel: cảnh {r.scene:04d} (sheet {r.sheet} dòng {r.row}"
                       f"{score})" + (" — dự phòng" if r.backup else ""))
        if narr is not None:
            from . import cid_context
            c.context = narr.text_in(st - 8, st + ln + 8)
            c.sensitive = sorted(set(narr.sens_in(st - cid_context.SENSITIVE_PAD,
                                                  st + ln + cid_context.SENSITIVE_PAD)))
        elif r.note:
            c.context = r.note
        clips.append(c)
    for w in warnings:
        log(f"[WARN] {w}")
    return CidPlan(clips, (total_min + total_max) / 2.0, total_min, total_max, warnings)


def _place_in_context(infos, cnt, a, b, rng, narr, allowed, total_min, total_max):
    """Như choose()+layout() nhưng chọn cặp (clip, chỗ) khớp lời thoại nhất (quy tắc 4)."""
    from . import cid_context
    pool = [c for c in infos if math.floor(c.duration - 0.05) >= LEN_MIN]
    if len(pool) < cnt:
        raise CidError(f"Thư mục clip CID chỉ có {len(pool)} clip dùng được (dài từ "
                       f"{LEN_MIN} giây), cần {cnt} clip khác nhau.")
    lens = []
    for c in pool:
        cap = int(math.floor(c.duration - 0.05))
        lens.append(rng.randint(max(LEN_MIN, min(a, cap)), max(LEN_MIN, min(b, cap))))
    lo, hi = bounds(total_min, total_max)
    need = cnt * min(lens) + (cnt - 1) * MIN_GAP
    if hi - lo < need:
        raise CidError(
            f"Video quá ngắn để gắn {cnt} clip CID: phần giữa video (bỏ 15% đầu và 15% "
            f"cuối) chỉ còn {max(0, hi - lo)} giây, cần ít nhất {need} giây.")
    order = rng.sample(range(len(pool)), len(pool))
    picks = cid_context.place([clip_title(c.path) for c in pool], lens, cnt, narr, allowed,
                              lo, hi, MIN_GAP, order)
    if len(picks) < cnt:
        raise CidError("Không tìm được chỗ đặt đủ clip CID trong phần giữa video mà không đè "
                       "lên intro, quảng cáo hay outro.")
    picked = [(pool[p.index], lens[p.index]) for p in picks]
    return picked, [p.start for p in picks], [(p.matched, p.sensitive, p.context)
                                              for p in picks]


def context_note(matched, sensitive, plan_note: str = "") -> str:
    """Một dòng cho người dùng: clip có hợp ngữ cảnh không (quy tắc 4)."""
    if plan_note:
        note = plan_note
        if sensitive:
            note += f" · ⚠ gần lời nhạy cảm ({', '.join(sensitive[:3])}) trong ±30 s"
        return note
    if matched is None:
        return "chưa xét ngữ cảnh (không có lời thoại)"
    note = (f"khớp lời thoại: {', '.join(matched)}" if matched else
            "CHƯA khớp lời thoại — thêm 1–2 câu dẫn nhắc tới hình của clip, hoặc đổi chỗ")
    if sensitive:
        note += f" · ⚠ gần lời nhạy cảm ({', '.join(sensitive[:3])}) trong ±30 s"
    return note


def log_plan(plan: CidPlan, log: LogFn, prefix: str = "[BUILD]") -> None:
    if not plan:
        return
    log(f"{prefix} Clip CID: {len(plan.clips)} clip (video ~{plan.total / 60:.1f} phút) — "
        "tắt tiếng, tràn màn hình, tắt phụ đề/chữ/logo trong lúc hiện")
    for c in plan.clips:
        log(f"{prefix}   • {c.title}: {fmt_time(c.start)} → {fmt_time(c.end)} ({c.length}s) — "
            f"{context_note(c.matched, c.sensitive, c.plan_note)}")
        if not c.plan_note and c.matched is not None and (not c.matched or c.sensitive):
            log(f"[WARN] Clip CID {c.code or c.title} ở {fmt_time(c.start)}: "
                f"{context_note(c.matched, c.sensitive)}")


# --------------------------------------------------------------------------- #
# đục lỗ các lớp phủ
# --------------------------------------------------------------------------- #
def cut_pieces(pieces, holes: Iterable[tuple[float, float]], min_len: float = 0.05):
    """Bỏ phần nằm trong `holes` khỏi từng Piece(start, src, length) (trục timeline).
    Mẩu phía sau một lỗ đọc tư liệu tiếp từ đúng chỗ tương ứng (src tăng theo)."""
    from .inserts import Piece
    holes = sorted((float(a), float(b)) for a, b in holes if b > a)
    if not holes:
        return list(pieces)
    out = []
    for pc in pieces:
        segs = [(pc.start, pc.start + pc.length)]
        for a, b in holes:
            nxt = []
            for x, y in segs:
                if b <= x or a >= y:
                    nxt.append((x, y))
                    continue
                if a > x:
                    nxt.append((x, a))
                if b < y:
                    nxt.append((b, y))
            segs = nxt
        for x, y in segs:
            if y - x >= min_len or (len(segs) == 1 and (x, y) == (pc.start, pc.start + pc.length)):
                out.append(Piece(x, pc.src + (x - pc.start), y - x))
    return out


_SRT_TS = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{3})")


def _srt_sec(m) -> float:
    h, mi, s, ms = (int(x) for x in m.groups())
    return h * 3600 + mi * 60 + s + ms / 1000.0


def trim_srt(path: Path, holes: Iterable[tuple[float, float]], min_len: float = 0.3) -> int:
    """Cắt phụ đề khỏi các khoảng clip CID (phụ đề CapCut luôn nằm trên mọi hình).
    Trả về số câu bị cắt / bỏ."""
    from .subtitles import srt_ts
    holes = sorted((float(a), float(b)) for a, b in holes if b > a)
    path = Path(path)
    if not holes or not path.is_file():
        return 0
    blocks = re.split(r"\r?\n\s*\r?\n", path.read_text(encoding="utf-8").strip())
    out, touched = [], 0
    for blk in blocks:
        lines = blk.splitlines()
        if len(lines) < 2:
            continue
        ts = [m for m in _SRT_TS.finditer(lines[1])]
        if len(ts) != 2:
            continue
        a, b = _srt_sec(ts[0]), _srt_sec(ts[1])
        text = "\n".join(lines[2:])
        segs = [(a, b)]
        for x0, y0 in holes:
            nxt = []
            for x, y in segs:
                if y0 <= x or x0 >= y:
                    nxt.append((x, y))
                    continue
                if x0 > x:
                    nxt.append((x, x0))
                if y0 < y:
                    nxt.append((y0, y))
            segs = nxt
        if segs != [(a, b)]:
            touched += 1
        for x, y in segs:
            if y - x >= min_len or segs == [(a, b)]:
                out.append((x, y, text))
    with path.open("w", encoding="utf-8") as f:
        for i, (x, y, text) in enumerate(out, 1):
            f.write(f"{i}\n{srt_ts(x)} --> {srt_ts(y)}\n{text}\n\n")
    return touched


# --------------------------------------------------------------------------- #
# khai báo cho tab Da_Dang_Claim
# --------------------------------------------------------------------------- #
@dataclass
class Entry:
    title: str
    start: int
    end: int
    path: str = ""
    exact_start: float | None = None   # mốc đo được trên mp4 (giây, lẻ)
    exact_end: float | None = None
    width: int = 0            # khung gốc của clip (để dò mốc clip dọc)
    height: int = 0
    matched: list[str] | None = None   # quy tắc 4 (xem CidClip)
    sensitive: list[str] = field(default_factory=list)
    context: str = ""
    #: 0.10.4 — clip lấy theo file Excel phương án: "theo file Excel: cảnh 0157 (…)"
    plan_note: str = ""


@dataclass
class Report:
    entries: list[Entry]
    total: float
    source: str                 # draft | render | mp4
    ma_tap: str = ""
    fit: str = "fill"           # clip không phải 16:9 đã được làm vừa khung thế nào
    video_url: str = ""
    mp4: str = ""
    created: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def long(self) -> bool:
        return is_long(self.total)

    def rows(self, video_url: str | None = None) -> list[list[str]]:
        url = self.video_url if video_url is None else video_url
        return [[url, e.title, fmt_time(e.start), fmt_time(e.end), "", self.ma_tap]
                for e in self.entries]

    def tsv(self, video_url: str | None = None) -> str:
        """Dán thẳng vào tab Da_Dang_Claim từ ô cột A (6 cột A–F, cột G để trống)."""
        return "\n".join("\t".join(r) for r in self.rows(video_url))

    def to_json(self) -> dict:
        d = asdict(self)
        d["long"] = self.long
        return d

    @classmethod
    def from_json(cls, d: dict) -> "Report":
        ents = [Entry(**{k: v for k, v in e.items() if k in Entry.__dataclass_fields__})
                for e in d.get("entries", [])]
        kw = {k: d[k] for k in ("total", "source", "ma_tap", "video_url", "mp4", "created",
                                "warnings", "fit") if k in d}
        return cls(ents, **kw)


def report_from_plan(plan: CidPlan, source: str, ma_tap: str, mp4: str = "",
                     fit: str = "fill") -> Report:
    ents = [Entry(c.title, c.start, c.end, str(c.path), width=c.width, height=c.height,
                  matched=c.matched, sensitive=list(c.sensitive), context=c.context,
                  plan_note=c.plan_note)
            for c in plan.clips]
    return Report(ents, plan.total, source, ma_tap, mp4=mp4, fit=fit,
                  created=time.strftime("%Y-%m-%d %H:%M"), warnings=list(plan.warnings))


def ma_tap_of(s) -> str:
    return str(getattr(s, "cid_ma_tap", "") or "").strip() or str(getattr(s, "draft_name", ""))


def report_dir(s) -> Path:
    return Path(s.input_dir) / "_capcut_draft_studio"


def write_report(rep: Report, folder: Path, also: Path | None = None, log: LogFn = print) -> Path:
    """Ghi cid-khai-bao.json + .csv vào `folder` (bản mới nhất của project); `also` =
    đường dẫn mp4 → ghi thêm bản kèm file video (<tên>.cid-khai-bao.csv)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    targets = [folder / REPORT_STEM]
    if also:
        also = Path(also)
        targets.append(also.parent / f"{also.stem}.{REPORT_STEM}")
    for t in targets:
        Path(f"{t}.json").write_text(json.dumps(rep.to_json(), ensure_ascii=False,
                                                indent=2), encoding="utf-8")
        with Path(f"{t}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADERS)
            w.writerows(rep.rows())
    log(f"[OK] File khai báo CID (tab Da_Dang_Claim): {targets[0]}.csv")
    return Path(f"{targets[0]}.json")


def sidecar(mp4: Path) -> Path:
    """File khai báo đi kèm một file mp4 (<tên>.cid-khai-bao.json)."""
    mp4 = Path(mp4)
    return mp4.parent / f"{mp4.stem}.{REPORT_STEM}.json"


def load_report(path: Path) -> Report | None:
    try:
        return Report.from_json(json.loads(Path(path).read_text(encoding="utf-8")))
    except Exception:
        return None


def check_rules(rep: Report) -> list[str]:
    """Đối chiếu khai báo với 6 luật vàng (dùng khi đã đo trên file mp4)."""
    msgs = []
    n = len(rep.entries)
    if not 2 <= n <= 3:
        msgs.append(f"Video có {n} clip CID — luật yêu cầu 2–3 clip.")
    titles = [e.title for e in rep.entries]
    if len(set(titles)) != len(titles):
        msgs.append("Có clip CID bị dùng lặp trong cùng video.")
    lo, hi = EDGE_RULE * rep.total, (1 - EDGE_RULE) * rep.total
    ents = sorted(rep.entries, key=lambda e: e.start)
    for e in ents:
        ln = e.end - e.start
        if ln <= 5:
            msgs.append(f"{e.title}: End − Start = {ln}s (phải lớn hơn 5 giây).")
        if ln > 20:
            msgs.append(f"{e.title}: dài {ln}s (tối đa 20 giây).")
        if e.start < lo:
            msgs.append(f"{e.title}: bắt đầu {fmt_time(e.start)} nằm trong 15% đầu video.")
        if e.end > hi:
            msgs.append(f"{e.title}: kết thúc {fmt_time(e.end)} nằm trong 15% cuối video.")
    for x, y in zip(ents, ents[1:]):
        if y.start - x.end < MIN_GAP:
            msgs.append(f"{x.title} và {y.title} đặt quá sát nhau ({y.start - x.end}s).")
    return msgs
