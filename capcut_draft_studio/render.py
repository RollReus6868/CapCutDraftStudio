"""Render video trực tiếp bằng ffmpeg từ chính kế hoạch cảnh của tool.

Tool KHÔNG gọi được lệnh render của CapCut (CapCut không mở API), nên bản render
này dựng lại video từ đầu bằng ffmpeg theo đúng `ScenePlan` đã lập:

    1. từng cảnh  → segments/seg_NNNN.mp4   (chỉ hình, đã scale/speed/Ken Burns)
    2. ghép cảnh  → video.mp4               (xfade nếu bật chuyển cảnh)
    3. các đường tiếng → voice / srcaudio / bgm / sfx
    4. trộn lại   → file .mp4 cuối, chèn claim + logo, ghi phụ đề lên hình

Hình không bao giờ giống CapCut 100% (CapCut có hiệu ứng riêng), nhưng thời
lượng, thứ tự cảnh, khoảng nghỉ, âm lượng và phụ đề thì khớp với draft.

Mọi hàm dựng câu lệnh đều thuần (không chạy ffmpeg) để test được độc lập.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import animations
from .media import Cancelled
from .models import IMAGE_EXTS, Assets, ScenePlan, Settings, LogFn

# --------------------------------------------------------------------------- #
# lỗi & tiện ích
# --------------------------------------------------------------------------- #


class RenderError(RuntimeError):
    """Lỗi người dùng cần biết — hiện nguyên văn lên giao diện."""


FFMPEG_HINT = (
    "Không tìm thấy ffmpeg — đây là công cụ ghép video mà tool dùng để render.\n\n"
    "Cách sửa:\n"
    "• Windows: tải bản 'ffmpeg-release-essentials' ở https://www.gyan.dev/ffmpeg/builds/ "
    "rồi copy ffmpeg.exe và ffprobe.exe vào thư mục 'bin' cạnh file tool.\n"
    "• macOS: mở Terminal và chạy: brew install ffmpeg\n\n"
    "Bản cài đặt chính thức của tool đã kèm sẵn ffmpeg, nên lỗi này chỉ gặp khi "
    "bạn chạy từ mã nguồn."
)

RES_CHOICES: tuple[tuple[str, str], ...] = (
    ("source", "Giữ như project"),
    ("2160", "4K — 2160p"),
    ("1440", "2K — 1440p"),
    ("1080", "Full HD — 1080p"),
    ("720", "HD — 720p"),
    ("480", "SD — 480p"),
)

PRESET_CHOICES: tuple[tuple[str, str], ...] = (
    ("veryfast", "Rất nhanh (file to hơn)"),
    ("faster", "Nhanh"),
    ("medium", "Cân bằng (khuyến nghị)"),
    ("slow", "Chậm (file nhỏ, nét hơn)"),
)

CODEC_CHOICES: tuple[tuple[str, str], ...] = (
    ("h264", "H.264 — tương thích mọi nơi"),
    ("h265", "H.265 — file nhẹ hơn ~30%"),
)

QUALITY_CHOICES: tuple[tuple[str, str], ...] = (
    ("16", "Rất cao (file to)"),
    ("20", "Cao (khuyến nghị)"),
    ("23", "Trung bình"),
    ("26", "Nhẹ (file nhỏ)"),
)

HW_ENCODERS = {
    "h264": ("h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox"),
    "h265": ("hevc_nvenc", "hevc_qsv", "hevc_amf", "hevc_videotoolbox"),
}
SW_ENCODERS = {"h264": "libx264", "h265": "libx265"}


def _exe(name: str) -> str:
    return f"{name}.exe" if os.name == "nt" else name


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def find_tool(name: str) -> str | None:
    """Tìm ffmpeg/ffprobe: bản đi kèm tool trước, rồi tới PATH của hệ thống."""
    candidates = [
        _app_dir() / "bin" / _exe(name),
        _app_dir() / _exe(name),
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass) / "bin" / _exe(name))
    if sys.platform == "darwin":
        candidates += [Path("/opt/homebrew/bin") / name, Path("/usr/local/bin") / name]
    for c in candidates:
        try:
            if c.is_file():
                return str(c)
        except OSError:
            continue
    return shutil.which(name)


def require_tools() -> tuple[str, str]:
    ff = find_tool("ffmpeg")
    fp = find_tool("ffprobe") or ff
    if not ff:
        raise RenderError(FFMPEG_HINT)
    return ff, fp


def ffmpeg_ready() -> bool:
    return find_tool("ffmpeg") is not None


def _run_text(args: list[str], timeout: int = 20) -> str:
    try:
        cp = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                            **_no_window())
        return (cp.stdout or "") + (cp.stderr or "")
    except Exception:
        return ""


def _no_window() -> dict:
    """Không bật cửa sổ console đen khi .exe chạy ở chế độ windowed."""
    if os.name == "nt":
        return {"creationflags": 0x08000000}   # CREATE_NO_WINDOW
    return {}


def available_encoders(ffmpeg: str) -> set[str]:
    out = _run_text([ffmpeg, "-hide_banner", "-encoders"])
    return set(re.findall(r"^\s*[A-Z.]{6}\s+(\S+)", out, re.M))


_ENCODER_CACHE: dict[tuple[str, str], bool] = {}


def encoder_works(ffmpeg: str, encoder: str) -> bool:
    """Thử encode 1 khung hình thật.

    Danh sách `-encoders` của ffmpeg liệt kê cả encoder đã biên dịch nhưng máy
    không chạy được (không có driver NVIDIA/Intel). Phải thử thật, nếu không
    toàn bộ render sẽ đổ ngay ở cảnh đầu.
    """
    key = (ffmpeg, encoder)
    if key in _ENCODER_CACHE:
        return _ENCODER_CACHE[key]
    probe = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
             "-f", "lavfi", "-i", "color=c=black:s=256x256:r=25:d=0.2",
             "-frames:v", "2", "-c:v", encoder, "-f", "null", "-"]
    try:
        ok = subprocess.run(probe, capture_output=True, text=True, timeout=25,
                            **_no_window()).returncode == 0
    except Exception:
        ok = False
    _ENCODER_CACHE[key] = ok
    return ok


def pick_encoder(ffmpeg: str, codec: str, hw: str = "auto") -> str:
    """Chọn encoder: ưu tiên card đồ hoạ CHẠY ĐƯỢC, không thì dùng CPU."""
    codec = "h265" if str(codec).lower() in ("h265", "hevc") else "h264"
    if str(hw).lower() == "cpu":
        return SW_ENCODERS[codec]
    have = available_encoders(ffmpeg)
    for enc in HW_ENCODERS[codec]:
        if enc in have and encoder_works(ffmpeg, enc):
            return enc
    return SW_ENCODERS[codec]


def quality_args(encoder: str, crf: int, preset: str) -> list[str]:
    """Tham số chất lượng — encoder phần cứng không hiểu crf/preset của x264."""
    crf = int(crf)
    if encoder.endswith("nvenc"):
        return ["-rc", "vbr", "-cq", str(crf), "-preset", "p5", "-b:v", "0"]
    if encoder.endswith("qsv"):
        return ["-global_quality", str(crf), "-preset", "medium"]
    if encoder.endswith("amf"):
        return ["-rc", "cqp", "-qp_i", str(crf), "-qp_p", str(crf), "-quality", "balanced"]
    if encoder.endswith("videotoolbox"):
        # videotoolbox không có crf, quy đổi sang thang chất lượng 0..100
        q = max(20, min(95, int(round(100 - crf * 2.6))))
        return ["-q:v", str(q)]
    return ["-crf", str(crf), "-preset", str(preset or "medium")]


def probe_has_audio(ffprobe: str, path: Path) -> bool:
    out = _run_text([ffprobe, "-v", "error", "-select_streams", "a:0",
                     "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)])
    return "audio" in out


def probe_size(ffprobe: str, path: Path) -> tuple[int, int] | None:
    out = _run_text([ffprobe, "-v", "error", "-select_streams", "v:0",
                     "-show_entries", "stream=width,height", "-of", "json", str(path)])
    try:
        st = json.loads(out)["streams"][0]
        return int(st["width"]), int(st["height"])
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# kích thước & bộ lọc
# --------------------------------------------------------------------------- #


def _even(v: float) -> int:
    return max(2, int(round(v / 2.0)) * 2)


def target_size(s: Settings) -> tuple[int, int]:
    """Khung hình đầu ra: 'Giữ như project' hoặc quy về chiều ngắn đã chọn."""
    w, h = int(s.width), int(s.height)
    raw = str(getattr(s, "render_res", "source") or "source").lower()
    if raw in ("", "source", "goc", "gốc"):
        return _even(w), _even(h)
    try:
        short = int(raw)
    except ValueError:
        return _even(w), _even(h)
    if w >= h:
        return _even(short * w / h), _even(short)
    return _even(short), _even(short * h / w)


def target_fps(s: Settings) -> int:
    fps = int(getattr(s, "render_fps", 0) or 0)
    return fps if fps > 0 else max(1, int(s.fps))


def atempo_chain(speed: float) -> str | None:
    """atempo chỉ nhận 0.5–100; tốc độ ngoài khoảng đó phải xếp tầng nhiều lớp."""
    speed = float(speed)
    if abs(speed - 1.0) < 1e-6:
        return None
    if speed <= 0:
        return None
    parts: list[str] = []
    remain = speed
    guard = 0
    while remain < 0.5 and guard < 8:
        parts.append("atempo=0.5")
        remain /= 0.5
        guard += 1
    while remain > 100.0 and guard < 16:
        parts.append("atempo=100")
        remain /= 100.0
        guard += 1
    if abs(remain - 1.0) > 1e-6:
        parts.append(f"atempo={remain:.6f}")
    return ",".join(parts) if parts else None


def _zoom_fill(w: int, h: int, zoom: float) -> str:
    """Phủ kín khung w×h, phóng thêm `zoom` (1.02 = 102%) rồi cắt giữa."""
    if abs(zoom - 1.0) < 1e-6:
        return f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"
    zw, zh = _even(w * zoom), _even(h * zoom)
    return (f"scale={zw}:{zh}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},setsar=1")


def kenburns_filter(anim_key: str, duration: float, fps: int, w: int, h: int,
                    supersample: int = 4, zoom: float = 1.0) -> str:
    """Chuỗi filter ffmpeg mô phỏng hiệu ứng Ken Burns của tool.

    Hệ toạ độ của tool: `position_x/y` tính theo NỬA khung hình, y dương là
    LÊN. zoompan làm việc trên ảnh đã phóng `supersample` lần, nên 1 pixel đầu
    ra tương ứng `supersample/zoom` pixel đầu vào. `zoom` = mức phóng chung
    (Settings.visual_zoom / 100), nhân vào mức phóng của hiệu ứng.
    """
    fill = (f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},setsar=1")
    specs = {name: (a, b) for name, a, b in animations.keyframes_for(anim_key)}
    if not specs:
        return _zoom_fill(w, h, zoom)
    z0, z1 = specs.get("uniform_scale", (1.0, 1.0))
    z0, z1 = z0 * zoom, z1 * zoom
    x0, x1 = specs.get("position_x", (0.0, 0.0))
    y0, y1 = specs.get("position_y", (0.0, 0.0))
    frames = max(2, int(round(max(0.04, duration) * fps)))
    p = f"(on/{frames - 1})"
    z = f"({z0:.6f}+({z1 - z0:.6f})*{p})"
    px = f"({x0:.6f}+({x1 - x0:.6f})*{p})"
    py = f"({y0:.6f}+({y1 - y0:.6f})*{p})"
    k = supersample / 2.0
    big = f"scale={w * supersample}:{h * supersample}"
    zp = (f"zoompan=z='{z}'"
          f":x='(iw-iw/zoom)/2-{k:.1f}*{w}*{px}/zoom'"
          f":y='(ih-ih/zoom)/2+{k:.1f}*{h}*{py}/zoom'"
          f":d=1:s={w}x{h}:fps={fps}")
    return f"{fill},{big},{zp},setsar=1"


def video_scene_filter(speed: float, fps: int, w: int, h: int, zoom: float = 1.0) -> str:
    parts: list[str] = []
    if abs(float(speed) - 1.0) > 1e-6:
        parts.append(f"setpts=PTS/{float(speed):.6f}")
    if abs(zoom - 1.0) < 1e-6:
        parts += [f"scale={w}:{h}:force_original_aspect_ratio=increase",
                  f"crop={w}:{h}", "setsar=1", f"fps={fps}"]
    else:
        parts += [_zoom_fill(w, h, zoom), f"fps={fps}"]
    return ",".join(parts)


def ass_escape(path: Path) -> str:
    """Đường dẫn cho filter subtitles: dấu \\ và : phải được escape."""
    raw = str(path).replace("\\", "/")
    raw = raw.replace(":", "\\:").replace("'", "\\'").replace("[", "\\[").replace("]", "\\]")
    return raw


#: Khung chuẩn mà libass gán cho phụ đề .srt (PlayResX×PlayResY = 384×288).
#: Mọi cỡ chữ / lề trong force_style tính theo khung NÀY rồi mới phóng ra khung
#: video thật — trước 0.6.0 ghi thẳng số pixel nên chữ to gấp h/288 (≈3,75 lần ở
#: 1080p) và lề dưới đẩy phụ đề lên giữa khung.
ASS_PLAY_RES_Y = 288


def subtitle_force_style(s: Settings, h: int) -> str:
    """force_style của libass, mang theo bóng đổ đúng độ mờ người dùng chọn.

    Phụ đề cao ~4,5% khung, cách đáy 10% khung — đổi sang đơn vị của khung
    chuẩn 288 dòng để kết quả không phụ thuộc độ phân giải xuất."""
    unit = ASS_PLAY_RES_Y / max(1, int(h))          # đơn vị ASS cho 1 pixel
    margin = max(1, int(round(max(8, 0.10 * h) * unit)))
    font_size = round(max(14, h * 0.045) * unit, 2)
    items = [f"FontSize={font_size:g}", "Alignment=2", f"MarginV={margin}",
             "PrimaryColour=&H00FFFFFF", "Outline=1", "BorderStyle=1"]
    if getattr(s, "sub_shadow", False):
        alpha = max(0.0, min(1.0, float(getattr(s, "sub_shadow_alpha", 0.9))))
        # ASS dùng &HAABBGGRR, AA là độ TRONG SUỐT (0 = đặc)
        aa = max(0, min(255, int(round((1.0 - alpha) * 255))))
        depth = max(1, int(round(float(getattr(s, "sub_shadow_distance", 5.0)) / 2.5)))
        items += [f"Shadow={depth}", f"BackColour=&H{aa:02X}000000"]
    else:
        items.append("Shadow=0")
    return ",".join(items)


def overlay_position(x: float, y: float, w: int, h: int) -> tuple[str, str]:
    """Đổi toạ độ CapCut (-1..1, y dương = lên) sang toạ độ overlay của ffmpeg."""
    cx = w * (1.0 + float(x)) / 2.0
    cy = h * (1.0 - float(y)) / 2.0
    return f"{cx:.2f}-overlay_w/2", f"{cy:.2f}-overlay_h/2"


# --------------------------------------------------------------------------- #
# mô tả một lần render
# --------------------------------------------------------------------------- #


@dataclass
class RenderJob:
    """Một video cần render."""

    name: str
    settings: Settings
    assets: Assets
    plan: list[ScenePlan]
    out_path: Path
    srt_path: Path | None = None
    status: str = "pending"        # pending | running | done | error | cancelled
    message: str = ""
    percent: float = 0.0
    eta_sec: float = 0.0
    elapsed_sec: float = 0.0

    @property
    def duration(self) -> float:
        return self.plan[-1].end if self.plan else 0.0


def default_out_path(s: Settings, name: str) -> Path:
    base = Path(s.render_out_dir) if getattr(s, "render_out_dir", None) else \
        Path(s.input_dir) / "_render"
    safe = re.sub(r'[<>:"/\\|?*]+', "_", name).strip(" .") or "video"
    return base / f"{safe}.mp4"


# --------------------------------------------------------------------------- #
# bộ render
# --------------------------------------------------------------------------- #

WRAP_NAMES = {"intro": "intro", "outro": "outro", "cid": "nhạc CID"}

PHASE_WEIGHT = {"scenes": 0.55, "audio": 0.10, "concat": 0.15, "final": 0.20}


def _fade(kind: str, st: float, d: float) -> str:
    """Bộ lọc mờ dần kênh alpha; ffmpeg không nhận giờ bắt đầu âm (đồ họa bắt đầu tắt
    từ cảnh trước) → cắt phần đã qua."""
    if st < 0:
        d, st = max(0.001, d + st), 0.0
    return f",fade=t={kind}:st={st:.4f}:d={max(0.001, d):.4f}:alpha=1"


class Renderer:
    """Chạy ffmpeg theo từng bước, báo % và thời gian còn lại."""

    def __init__(self, job: RenderJob, log: LogFn = print, progress=None, cancel=None):
        self.job = job
        self.s = job.settings
        self.log = log
        self._progress = progress
        self._cancel = cancel
        self.ffmpeg, self.ffprobe = require_tools()
        self.w, self.h = target_size(self.s)
        self.fps = target_fps(self.s)
        self._cid = None
        self.zoom = max(0.5, min(2.0, float(getattr(self.s, "visual_zoom", 100.0) or 100.0) / 100.0))
        self.encoder = pick_encoder(self.ffmpeg, getattr(self.s, "render_codec", "h264"),
                                    getattr(self.s, "render_hw", "auto"))
        self.trans = (float(self.s.trans_dur)
                      if self.s.enable_transition and len(job.plan) > 1 else 0.0)
        # chỉ số các cảnh có quảng cáo chèn ngay sau: cắt thẳng, không xfade
        try:
            ad_nums = set(self.s.ad_scenes()) if hasattr(self.s, "ad_scenes") else set()
        except ValueError:
            ad_nums = set()
        self._hard = {i for i, p in enumerate(job.plan) if p.number in ad_nums}
        #: [(thời điểm trong video chính, file quảng cáo, độ dài)] — điền ở _wrap_parts
        self._ads: list[tuple[float, Path, float]] = []
        self.work = job.out_path.parent / f".{job.out_path.stem}-tmp"
        #: đồ họa chữ (0.6.0) — điền ở run() trước khi dựng cảnh
        self._ovl: list = []
        #: lịch clip CID (0.9.0) — điền ở run() sau _wrap_parts (cần độ dài nhạc CID đuôi)
        self._cidp = None
        self._t0 = 0.0
        self._done_weight = 0.0
        self._proc: subprocess.Popen | None = None

    # -- tiến trình ------------------------------------------------------- #
    def _check(self) -> None:
        if self._cancel and self._cancel():
            raise Cancelled()

    def _emit(self, phase_fraction: float, phase: str) -> None:
        total = self._done_weight + PHASE_WEIGHT.get(phase, 0.0) * max(0.0, min(1.0, phase_fraction))
        total = max(0.0, min(1.0, total))
        elapsed = time.time() - self._t0
        eta = (elapsed / total - elapsed) if total > 0.02 else 0.0
        self.job.percent = total * 100.0
        self.job.eta_sec = max(0.0, eta)
        self.job.elapsed_sec = elapsed
        if self._progress:
            self._progress(phase, total * 100.0, max(0.0, eta))

    def _finish_phase(self, phase: str) -> None:
        self._done_weight = min(1.0, self._done_weight + PHASE_WEIGHT.get(phase, 0.0))
        self._emit(0.0, phase)

    # -- chạy ffmpeg ------------------------------------------------------ #
    def _ffmpeg(self, args: list[str], expect_sec: float, phase: str,
                base_fraction: float = 0.0, span: float = 1.0) -> None:
        """Chạy một lệnh ffmpeg, đọc -progress để cập nhật %."""
        self._check()
        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
               "-progress", "pipe:1", "-nostats"] + args
        # stderr ra FILE chứ không ra pipe: nếu ffmpeg in nhiều cảnh báo mà mình
        # chỉ đọc stdout thì pipe stderr đầy và cả hai bên treo nhau.
        self.work.mkdir(parents=True, exist_ok=True)
        err_path = self.work / "ffmpeg-last.log"
        tail: list[str] = []
        with err_path.open("w", encoding="utf-8", errors="replace") as errf:
            self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf,
                                          text=True, bufsize=1, **_no_window())
            try:
                for line in self._proc.stdout or []:
                    if self._cancel and self._cancel():
                        self._kill()
                        raise Cancelled()
                    if line.startswith("out_time_ms=") and expect_sec > 0:
                        try:
                            done = int(line.split("=", 1)[1].strip()) / 1_000_000.0
                        except ValueError:
                            continue
                        self._emit(base_fraction + span * min(1.0, done / expect_sec), phase)
                self._proc.wait(timeout=60)
            finally:
                proc, self._proc = self._proc, None
        try:
            tail = [l for l in err_path.read_text(encoding="utf-8", errors="replace").splitlines()
                    if l.strip()][-6:]
        except OSError:
            tail = []
        if proc.returncode != 0:
            raise RenderError("ffmpeg lỗi:\n" + ("\n".join(tail) or f"mã lỗi {proc.returncode}"))
        self._emit(base_fraction + span, phase)

    def _kill(self) -> None:
        proc = self._proc
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    # -- bước 1: từng cảnh ------------------------------------------------ #
    def _scene_len(self, i: int, p: ScenePlan) -> float:
        """Độ dài clip trung gian: thêm phần đuôi để chuyển cảnh có chỗ hoà."""
        extra = self.trans if self._xfade_after(i) else 0.0
        return p.slot_duration + extra

    def _xfade_after(self, i: int) -> bool:
        """Cảnh i có hoà (xfade) sang cảnh sau không — cảnh trước quảng cáo thì không."""
        return (bool(self.trans) and i < len(self.job.plan) - 1
                and i not in getattr(self, "_hard", ()))

    def scene_overlays(self, i: int, p: ScenePlan, length: float) -> list[dict]:
        """Đồ họa chữ rơi vào cảnh i, giờ tính theo CLIP CẢNH (0 = đầu cảnh).

        Mỗi mục: {"pl": Placement, "a"/"b": giờ thật của đồ họa (a có thể âm nếu
        bắt đầu ở cảnh trước), "a2"/"b2": phần nằm trong clip}; chuỗi ảnh nối nhau
        (đánh máy, vạch chạy) gộp thành {"chain": [(png, a2, b2)], ...}."""
        out: list[dict] = []
        chains: dict[str, dict] = {}
        for pl in self._ovl:
            a = pl.start - p.start
            b = pl.end - p.start
            a2, b2 = max(0.0, a), min(length, b)
            if b2 - a2 < 0.004 or (pl.png is None and pl.clip is None):
                continue
            ent = {"pl": pl, "a": a, "b": b, "a2": a2, "b2": b2}
            if pl.group:
                c = chains.get(pl.group)
                if c is None:
                    c = chains[pl.group] = {"chain": [], "pls": [], "a2": a2, "b2": b2}
                    out.append(c)
                c["chain"].append((pl.png, a2, b2))
                c["pls"].append(ent)
                c["a2"], c["b2"] = min(c["a2"], a2), max(c["b2"], b2)
            else:
                out.append(ent)
        for c in chains.values():
            c["chain"].sort(key=lambda x: x[1])
            last = max(c["pls"], key=lambda e: e["b"])
            c["fo"] = last["pl"].fade_out if last["b"] <= length + 1e-6 else 0.0
            c["fo_at"] = last["b"]
            boxes = [e["pl"].bbox for e in c["pls"] if e["pl"].bbox]
            c["bbox"] = (min(x[0] for x in boxes), min(x[1] for x in boxes),
                         max(x[2] for x in boxes), max(x[3] for x in boxes)) if boxes else None
        return out

    def _crop(self, bbox) -> tuple[int, int, int, int]:
        """(x, y, rộng, cao) vùng cần phủ — chừa 2 px, không vượt khung."""
        if not bbox:
            return 0, 0, self.w, self.h
        x0, y0, x1, y1 = bbox
        x0, y0 = max(0, x0 - 2), max(0, y0 - 2)
        x1, y1 = min(self.w, x1 + 2), min(self.h, y1 + 2)
        return x0, y0, max(2, x1 - x0), max(2, y1 - y0)

    def _overlay_filters(self, ovs: list[dict], length: float, first_input: int,
                         seg_dir: Path) -> tuple[list[str], list[str]]:
        """(đối số input, filter) phủ đồ họa lên [b0] → [bN]."""
        from . import motion as mo
        from . import overlays
        args: list[str] = []
        chain: list[str] = []
        fps = self.fps
        for j, ent in enumerate(ovs, start=1):
            n = first_input + j - 1
            if "chain" in ent:
                lst = seg_dir / f"chain_{id(ent):x}_{j}.ffconcat"
                def q(png):
                    return "file '" + Path(png).resolve().as_posix().replace("'", "'\\''") + "'"
                lines = ["ffconcat version 1.0"]
                for png, a2, b2 in ent["chain"]:
                    lines += [q(png), f"duration {max(0.001, b2 - a2):.4f}"]
                lines.append(q(ent["chain"][-1][0]))
                lst.write_text("\n".join(lines) + "\n", encoding="utf-8")
                args += ["-f", "concat", "-safe", "0", "-i", str(lst)]
                x, y, cw, ch = self._crop(ent["bbox"])
                a2 = ent["chain"][0][1]
                f = (f"[{n}:v]format=rgba,crop={cw}:{ch}:{x}:{y},setpts=PTS+{a2:.4f}/TB,"
                     f"fps={fps},tpad=stop_mode=clone:stop_duration={length:.4f}")
                if ent["fo"] > 0:
                    f += _fade("out", ent["fo_at"] - ent["fo"], ent["fo"])
                chain.append(f"{f}[o{j}]")
                chain.append(f"[b{j - 1}][o{j}]overlay={x}:{y}:eof_action=pass"
                             f":enable='between(t,{ent['a2']:.4f},{ent['b2']:.4f})'[b{j}]")
                continue
            pl, a, b = ent["pl"], ent["a"], ent["b"]
            if pl.clip is not None:
                # 0.7.0: clip Remotion (ProRes 4444 có alpha, chuyển động có sẵn). Bắt đầu ở
                # cảnh trước (a < 0) thì nhảy vào giữa clip; đặt mốc 0 của clip tại a2.
                skip = max(0.0, -a)
                args += (["-ss", f"{skip:.4f}"] if skip > 0 else []) + ["-i", str(pl.clip)]
                box = pl.clip_box
                if box:                     # 0.7.3: clip đã cắt gọn — phủ đúng chỗ của nó
                    k = self.w / float(box["W"])
                    cw, ch = max(2, round(box["w"] * k)), max(2, round(box["h"] * k))
                    ox, oy = round(box["x"] * k), round(box["y"] * k)
                else:
                    cw, ch, ox, oy = self.w, self.h, 0, 0
                f = (f"[{n}:v]format=rgba,setpts=PTS-STARTPTS+{ent['a2']:.4f}/TB,fps={fps},"
                     f"scale={cw}:{ch}")
                chain.append(f"{f}[o{j}]")
                chain.append(f"[b{j - 1}][o{j}]overlay={ox}:{oy}:eof_action=pass"
                             f":enable='between(t,{ent['a2']:.4f},{ent['b2']:.4f})'[b{j}]")
                continue
            args += ["-framerate", str(fps), "-i", str(pl.png)]
            m, fi, fo = overlays.placement_motion(pl, self.w, self.h)
            fi = fi and a >= -1e-6
            fo = fo and b <= length + 1e-6
            x, y, cw, ch = self._crop(pl.bbox)
            ex = mo.ffmpeg_exprs(m, a, pl.length, fade_in=fi, fade_out=fo)
            S = ex["s"]
            f = (f"[{n}:v]format=rgba,crop={cw}:{ch}:{x}:{y},"
                 f"tpad=stop_mode=clone:stop_duration={length:.4f}")
            if S != "1":
                f += (f",scale=w='max(2,trunc({cw}*{S}/2)*2)':h='max(2,trunc({ch}*{S}/2)*2)'"
                      f":eval=frame")
            din, ain, dout = mo.durations(m, pl.length)
            if fi and ain > 0:
                f += _fade("in", a, ain)
            if fo and dout > 0 and m.fade_out:
                f += _fade("out", b - dout, dout)
            chain.append(f"{f}[o{j}]")
            ax, ay = pl.anchor or (self.w / 2, self.h / 2)
            if S == "1":
                X = f"{x}+({ex['dx']})*{self.w}" if ex["dx"] != "0" else f"{x}"
                Y = f"{y}+({ex['dy']})*{self.h}" if ex["dy"] != "0" else f"{y}"
            else:
                X = f"{ax:.2f}+{S}*({x}-{ax:.2f})+({ex['dx']})*{self.w}"
                Y = f"{ay:.2f}+{S}*({y}-{ay:.2f})+({ex['dy']})*{self.h}"
            chain.append(f"[b{j - 1}][o{j}]overlay=x='{X}':y='{Y}':eval=frame:eof_action=repeat"
                         f":enable='between(t,{ent['a2']:.4f},{ent['b2']:.4f})'[b{j}]")
        return args, chain

    def scene_args(self, i: int, p: ScenePlan, out: Path) -> list[str]:
        length = self._scene_len(i, p)
        vf: list[str] = []
        args: list[str] = []
        if p.mode == "IMAGE":
            args += ["-loop", "1", "-framerate", str(self.fps), "-t", f"{length:.4f}",
                     "-i", str(p.visual_path)]
            picker = animations.AnimPicker(self.s.image_anim)
            key = picker.pick(i) if self.s.image_anim else animations.MODE_OFF
            vf.append(kenburns_filter(key, length, self.fps, self.w, self.h, zoom=self.zoom))
        else:
            args += ["-i", str(p.visual_path)]
            vf.append(video_scene_filter(p.speed, self.fps, self.w, self.h, zoom=self.zoom))
            if self._xfade_after(i):
                vf.append(f"tpad=stop_mode=clone:stop_duration={self.trans:.4f}")
        ovs = self.scene_overlays(i, p, length) if self._ovl else []
        if ovs:
            # Mỗi ảnh chữ là MỘT khung (giải mã một lần) cắt đúng vùng có hình, tpad
            # nhân ra đủ dài, rồi chuyển động (motion.py: tỉ lệ + vị trí theo t, mờ
            # dần alpha); chuỗi đánh máy là một luồng ảnh nối nhau (concat).
            chain = [f"[0:v]{','.join(vf)}[b0]"]
            oargs, ochain = self._overlay_filters(ovs, length, 1, out.parent)
            args += oargs
            chain += ochain
            return args + ["-an", "-filter_complex", ";".join(chain),
                           "-map", f"[b{len(ovs)}]", "-t", f"{length:.4f}",
                           "-c:v", self.encoder,
                           *quality_args(self.encoder, self.s.render_crf, self.s.render_preset),
                           "-pix_fmt", "yuv420p", str(out)]
        return args + ["-an", "-vf", ",".join(vf), "-t", f"{length:.4f}",
                       "-c:v", self.encoder,
                       *quality_args(self.encoder, self.s.render_crf, self.s.render_preset),
                       "-pix_fmt", "yuv420p", str(out)]

    def _render_scenes(self) -> list[Path]:
        seg_dir = self.work / "segments"
        seg_dir.mkdir(parents=True, exist_ok=True)
        plan = self.job.plan
        total = sum(self._scene_len(i, p) for i, p in enumerate(plan)) or 1.0
        outs: list[Path] = []
        acc = 0.0
        for i, p in enumerate(plan):
            self._check()
            out = seg_dir / f"seg_{i:04d}.mp4"
            length = self._scene_len(i, p)
            self._ffmpeg(self.scene_args(i, p, out), length, "scenes",
                         base_fraction=acc / total, span=length / total)
            acc += length
            outs.append(out)
            if (i + 1) % 20 == 0:
                self.log(f"[RENDER] Đã dựng {i + 1}/{len(plan)} cảnh")
        self._finish_phase("scenes")
        return outs

    # -- bước 2: ghép cảnh ------------------------------------------------ #
    def concat_args(self, segs: list[Path], out: Path) -> list[str]:
        args: list[str] = []
        for seg in segs:
            args += ["-i", str(seg)]
        n = len(segs)
        if n == 1:
            chain = "[0:v]copy[vout]"
        elif self.trans <= 0:
            chain = "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[vout]"
        else:
            # xfade tiêu thụ đúng phần đuôi đã thêm ở bước 1 nên tổng thời lượng
            # vẫn bằng tổng slot -> tiếng và hình không bị lệch.
            # Cảnh ngay trước quảng cáo không có đuôi chờ hoà nên nối bằng concat:
            # lúc cắt video chính để chèn quảng cáo, hai bên là hình sạch.
            # concat đổi timebase đầu ra sang 1/1000000 và xfade phía sau từ chối
            # ("timebase do not match") → khi có điểm cắt thẳng, đưa MỌI cảnh về
            # cùng timebase AVTB trước. Không có quảng cáo thì chuỗi giữ như cũ.
            hard = [i for i in getattr(self, "_hard", ()) if i < n - 1]
            links = []
            src = [f"[{i}:v]" for i in range(n)]
            if hard:
                links += [f"[{i}:v]settb=AVTB[n{i}]" for i in range(n)]
                src = [f"[n{i}]" for i in range(n)]
            offset = 0.0
            prev = src[0]
            for i in range(1, n):
                offset += self.job.plan[i - 1].slot_duration
                label = "[vout]" if i == n - 1 else f"[x{i}]"
                if i - 1 in hard:
                    links.append(f"{prev}{src[i]}concat=n=2:v=1:a=0{label}")
                else:
                    links.append(f"{prev}{src[i]}xfade=transition=fade"
                                 f":duration={self.trans:.4f}:offset={offset:.4f}{label}")
                prev = label
            chain = ";".join(links)
        return args + ["-filter_complex", chain, "-map", "[vout]",
                       "-c:v", self.encoder,
                       *quality_args(self.encoder, self.s.render_crf, self.s.render_preset),
                       "-pix_fmt", "yuv420p", "-an", str(out)]

    def _concat(self, segs: list[Path]) -> Path:
        out = self.work / "video.mp4"
        self._ffmpeg(self.concat_args(segs, out), self.job.duration, "concat")
        self._finish_phase("concat")
        return out

    # -- bước 3: các đường tiếng ------------------------------------------ #
    def _wav(self, args: list[str], out: Path) -> None:
        self._ffmpeg(args + ["-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(out)],
                     0.0, "audio")

    def _concat_wavs(self, pieces: list[Path], out: Path, kbps: int) -> Path | None:
        if not pieces:
            return None
        listing = out.with_suffix(".txt")
        listing.write_text(
            "\n".join("file '" + str(p).replace("\\", "/").replace("'", "'\\''") + "'"
                      for p in pieces), encoding="utf-8")
        self._ffmpeg(["-f", "concat", "-safe", "0", "-i", str(listing),
                      "-c:a", "aac", "-b:a", f"{kbps}k", str(out)], 0.0, "audio")
        return out

    def _silence(self, seconds: float, out: Path) -> Path:
        self._wav(["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo",
                   "-t", f"{max(0.02, seconds):.4f}"], out)
        return out

    def _build_voice(self) -> Path | None:
        if not self.s.enable_voice:
            return None
        pdir = self.work / "voice"
        pdir.mkdir(parents=True, exist_ok=True)
        pieces: list[Path] = []
        for i, p in enumerate(self.job.plan):
            self._check()
            piece = pdir / f"v_{i:04d}.wav"
            # apad cho đủ trọn ô thời gian của cảnh (giọng đọc + khoảng nghỉ)
            self._wav(["-i", str(p.audio_path), "-vn",
                       "-af", f"volume={float(self.s.voice_vol):.4f},apad",
                       "-t", f"{p.slot_duration:.4f}"], piece)
            pieces.append(piece)
        return self._concat_wavs(pieces, self.work / "voice.m4a", self.s.render_audio_kbps)

    def _build_source_audio(self) -> Path | None:
        vol = float(getattr(self.s, "video_vol", 1.0))
        if vol <= 0:
            return None
        plan = self.job.plan
        if not any(p.mode != "IMAGE" for p in plan):
            return None
        pdir = self.work / "srcaudio"
        pdir.mkdir(parents=True, exist_ok=True)
        pieces: list[Path] = []
        used = False
        for i, p in enumerate(plan):
            self._check()
            piece = pdir / f"s_{i:04d}.wav"
            has = p.mode != "IMAGE" and probe_has_audio(self.ffprobe, p.visual_path)
            tempo = atempo_chain(p.speed) if has else None
            if has and (abs(p.speed - 1.0) < 1e-6 or tempo):
                chain = [f"volume={vol:.4f}"]
                if tempo:
                    chain.insert(0, tempo)
                chain.append("apad")
                self._wav(["-i", str(p.visual_path), "-vn", "-af", ",".join(chain),
                           "-t", f"{p.slot_duration:.4f}"], piece)
                used = True
            else:
                self._silence(p.slot_duration, piece)
            pieces.append(piece)
        if not used:
            return None
        return self._concat_wavs(pieces, self.work / "srcaudio.m4a", self.s.render_audio_kbps)

    def _build_bgm(self) -> Path | None:
        from .capcut_engine import resolve_music_roles
        from .media import media_duration_sec
        if not (self.s.enable_bgm and self.job.assets.bgm_files):
            return None
        snd = getattr(self, "_snd", None)
        if snd is not None and snd.has_music:
            return None           # 0.10.0: nhạc theo chặng của file âm thanh thay nhạc nền
        total = self.job.duration
        roles = resolve_music_roles(self.s, self.job.assets.bgm_files)
        intros = [r for r in roles if r[1]]
        bgs = [r for r in roles if r[2]]
        pdir = self.work / "bgm"
        pdir.mkdir(parents=True, exist_ok=True)
        pieces: list[Path] = []
        cursor = 0.0
        if intros:
            f, _, _, mul = intros[0]
            dur = min(media_duration_sec(f), self.s.bgm_intro_max_dur, total)
            piece = pdir / "b_intro.wav"
            # to trong "Intro giữ to" giây đầu rồi hạ về "Intro nhỏ" (như draft CapCut)
            hi = float(self.s.bgm_intro_vol_high) * mul
            lo = float(self.s.bgm_intro_vol_low) * mul
            hold = float(self.s.bgm_intro_high_dur)
            vol = (f"volume='{hi:.4f}+({lo - hi:.4f})*clip((t-{hold:.3f})/1.0,0,1)':eval=frame"
                   if dur > hold + 0.5 else f"volume={hi:.4f}")
            self._wav(["-i", str(f), "-vn", "-t", f"{dur:.4f}",
                       "-af", f"{vol},"
                              f"afade=t=out:st={max(0.0, dur - min(1.0, dur / 3)):.4f}"
                              f":d={min(1.0, dur / 3):.4f},apad", ], piece)
            pieces.append(piece)
            cursor = dur
        idx = 0
        while bgs and cursor < total - 0.05 and idx < 400:
            self._check()
            f, _, _, mul = bgs[idx % len(bgs)]
            want = min(media_duration_sec(f), total - cursor)
            piece = pdir / f"b_{idx:03d}.wav"
            fade = min(float(self.s.crossfade_sec), max(0.1, want / 3))
            self._wav(["-i", str(f), "-vn", "-t", f"{want:.4f}",
                       "-af", f"volume={self.s.bgm_body_vol * mul:.4f},"
                              f"afade=t=in:st=0:d={fade:.4f},"
                              f"afade=t=out:st={max(0.0, want - fade):.4f}:d={fade:.4f},apad"],
                      piece)
            pieces.append(piece)
            cursor += want
            idx += 1
        return self._concat_wavs(pieces, self.work / "bgm.m4a", self.s.render_audio_kbps)

    def _build_sfx(self) -> Path | None:
        from .media import media_duration_sec
        items = [it for it in self.job.assets.sfx_items
                 if self.s.sfx_roles.get(it["name"]) == "placed"]
        if not items:
            return None
        plan = self.job.plan
        args: list[str] = []
        chains: list[str] = []
        labels: list[str] = []
        for i, it in enumerate(items[:24]):
            start = plan[i % len(plan)].start
            try:
                dur = min(2.0, media_duration_sec(Path(it["path"])))
            except Exception:
                continue
            args += ["-i", str(it["path"])]
            lab = f"[s{i}]"
            chains.append(f"[{len(labels)}:a]atrim=0:{dur:.3f},"
                          f"adelay={int(start * 1000)}|{int(start * 1000)}{lab}")
            labels.append(lab)
        if not labels:
            return None
        chain = ";".join(chains) + ";" + "".join(labels) + \
            f"amix=inputs={len(labels)}:duration=longest:normalize=0[aout]"
        out = self.work / "sfx.m4a"
        self._ffmpeg(args + ["-filter_complex", chain, "-map", "[aout]",
                             "-c:a", "aac", "-b:a", f"{self.s.render_audio_kbps}k",
                             str(out)], 0.0, "audio")
        return out

    def _build_sound(self) -> Path | None:
        """0.10.0: nhạc theo chặng + hiệu ứng + tiếng nền từ file *_am_thanh.xlsx.

        Mỗi đoạn thành một WAV đúng độ dài (âm lượng, mờ vào / mờ ra), rồi trộn tất cả
        theo thời điểm bắt đầu (adelay) — từng nhóm 24 đoạn để lệnh ffmpeg không quá dài."""
        snd = getattr(self, "_snd", None)
        if not snd or not snd.events:
            return None
        pdir = self.work / "sound"
        pdir.mkdir(parents=True, exist_ok=True)
        pieces: list[tuple[Path, float]] = []
        for i, e in enumerate(snd.events):
            self._check()
            out = pdir / f"e_{i:04d}.wav"
            af = [f"volume={e.volume:.4f}"]
            if e.fade_in > 0:
                af.append(f"afade=t=in:st=0:d={e.fade_in:.4f}")
            if e.fade_out > 0:
                af.append(f"afade=t=out:st={max(0.0, e.length - e.fade_out):.4f}"
                          f":d={e.fade_out:.4f}")
            try:
                self._wav(["-i", str(e.path), "-vn", "-t", f"{e.length:.4f}",
                           "-af", ",".join(af)], out)
            except Exception as ex:          # một file hỏng không làm hỏng cả video
                self.log(f"[WARN] Âm thanh cảnh {e.scene:04d} ({e.label}): {ex}")
                continue
            pieces.append((out, e.start))
        return self._mix_at(pieces, self.work / "sound.m4a")

    def _mix_at(self, pieces: list[tuple[Path, float]], out: Path, chunk: int = 24) -> Path | None:
        """Trộn các file (đặt ở giây bắt đầu của từng file) thành một đường tiếng."""
        if not pieces:
            return None
        mids: list[Path] = []
        for c in range(0, len(pieces), chunk):
            self._check()
            part = pieces[c:c + chunk]
            args: list[str] = []
            links: list[str] = []
            labs: list[str] = []
            for j, (p, t) in enumerate(part):
                args += ["-i", str(p)]
                ms = max(0, int(round(t * 1000)))
                links.append(f"[{j}:a]adelay={ms}|{ms}[d{j}]")
                labs.append(f"[d{j}]")
            mix = (f"amix=inputs={len(labs)}:duration=longest:normalize=0[aout]"
                   if len(labs) > 1 else "anull[aout]")
            mid = out.parent / f"{out.stem}_mix{c // chunk:03d}.wav"
            self._ffmpeg(args + ["-filter_complex", ";".join(links) + ";" + "".join(labs) + mix,
                                 "-map", "[aout]", "-ar", "48000", "-ac", "2",
                                 "-c:a", "pcm_s16le", str(mid)], 0.0, "audio")
            mids.append(mid)
        args = []
        for m in mids:
            args += ["-i", str(m)]
        chain = ("".join(f"[{i}:a]" for i in range(len(mids)))
                 + (f"amix=inputs={len(mids)}:duration=longest:normalize=0[aout]"
                    if len(mids) > 1 else "anull[aout]"))
        self._ffmpeg(args + ["-filter_complex", chain, "-map", "[aout]",
                             "-c:a", "aac", "-b:a", f"{self.s.render_audio_kbps}k", str(out)],
                     0.0, "audio")
        return out

    # -- bước 4: trộn cuối ------------------------------------------------ #
    def final_args(self, video: Path, tracks: list[Path], out: Path) -> list[str]:
        s, w, h = self.s, self.w, self.h
        args = ["-i", str(video)]
        for t in tracks:
            args += ["-i", str(t)]
        extra_index = 1 + len(tracks)
        vchain = ["[0:v]null[v0]"]
        cur = "[v0]"
        claim = self.job.assets.claim if s.enable_claim else None
        logo = self.job.assets.logo if s.enable_logo else None
        if claim and Path(claim).is_file():
            args += ["-loop", "1", "-t", f"{min(s.claim_dur, self.job.duration):.4f}",
                     "-i", str(claim)]
            vchain.append(f"[{extra_index}:v]scale={w}:{h}:force_original_aspect_ratio="
                          f"decrease,setsar=1[claim]")
            vchain.append(f"{cur}[claim]overlay=x=(W-w)/2:y=(H-h)/2"
                          f":enable='lt(t,{min(s.claim_dur, self.job.duration):.4f})'[v1]")
            cur = "[v1]"
            extra_index += 1
        if logo and Path(logo).is_file():
            # PHẢI giới hạn -t: input "-loop 1" không bao giờ báo hết dữ liệu,
            # thiếu -t là ffmpeg treo vĩnh viễn ở bước trộn cuối.
            args += ["-loop", "1", "-t", f"{self.job.duration:.4f}", "-i", str(logo)]
            size = probe_size(self.ffprobe, Path(logo)) or (w, h)
            fit = min(w / max(1, size[0]), h / max(1, size[1]))
            lw = _even(max(8.0, size[0] * fit * float(s.logo_scale)))
            x, y = overlay_position(s.logo_x, s.logo_y, w, h)
            vchain.append(f"[{extra_index}:v]scale={lw}:-2,setsar=1[logo]")
            vchain.append(f"{cur}[logo]overlay=x={x}:y={y}:shortest=1[v2]")
            cur = "[v2]"
            extra_index += 1
        qr = s.qr_file() if hasattr(s, "qr_file") else None
        if qr and not s.intro_file():
            # không có video intro: mã QR hiện qr_dur giây đầu của video chính
            qdur = min(float(s.qr_dur), self.job.duration)
            args += ["-loop", "1", "-t", f"{qdur:.4f}", "-i", str(qr)]
            qw, x, y = self._qr_size_pos(qr)
            vchain.append(f"[{extra_index}:v]scale={qw}:-2,setsar=1[qr]")
            vchain.append(f"{cur}[qr]overlay=x={x}:y={y}:eof_action=pass"
                          f":enable='lt(t,{qdur:.4f})'[vq]")
            cur = "[vq]"
            extra_index += 1
        if (self.job.srt_path and s.render_burn_subs and s.enable_subtitles
                and Path(self.job.srt_path).is_file()):
            vchain.append(f"{cur}subtitles=filename='{ass_escape(Path(self.job.srt_path))}'"
                          f":force_style='{subtitle_force_style(s, h)}'[vsub]")
            cur = "[vsub]"
        # clip CID (0.9.0): phủ TRÊN CÙNG (trên cả phụ đề, logo, đồ họa chữ) và tràn
        # khung, nên trong lúc clip hiện mọi lớp phủ khác đều bị che hết. Tiếng của
        # clip không bao giờ được map → tắt tiếng hoàn toàn. Thời điểm theo trục video
        # chính (main_start), clip không bao giờ nằm vắt qua quảng cáo.
        cidp = getattr(self, "_cidp", None)
        from . import cid_clips as _cc
        fit = _cc.fit_mode(s)
        for k, c in enumerate(cidp.clips if cidp else ()):
            args += ["-t", f"{c.length:.3f}", "-i", str(c.path)]
            m = float(c.main_start)
            head = (f"[{extra_index}:v]trim=duration={c.length:.3f},"
                    f"setpts=PTS-STARTPTS+{m:.4f}/TB,")
            odd = bool(c.width and c.height) and not _cc.is_16x9(c.width, c.height)
            if odd and fit == "blur":
                # giữ trọn hình ở giữa, nền = chính clip phủ kín khung rồi làm mờ; độ mờ
                # 0–100 → bán kính boxblur theo chiều cao khung (100 % ≈ h/27, ~40 px ở 1080p)
                strength = _cc.blur_strength(s)
                rad = max(1, min(int(round(strength / 100.0 * h / 27.0)), h // 4 - 1))
                blur = f",boxblur={rad}:2" if strength > 0 else ""
                vchain.append(f"{head}split[cidb{k}][cidf{k}]")
                vchain.append(f"[cidb{k}]scale={w}:{h}:force_original_aspect_ratio=increase,"
                              f"crop={w}:{h}{blur},setsar=1[cidbg{k}]")
                vchain.append(f"[cidf{k}]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                              f"setsar=1[cidfg{k}]")
                vchain.append(f"[cidbg{k}][cidfg{k}]overlay=x=(W-w)/2:y=(H-h)/2,"
                              f"fps={self.fps}[cid{k}]")
            elif odd and fit == "black":
                # giữ trọn hình, hai bên nền đen
                vchain.append(f"{head}scale={w}:{h}:force_original_aspect_ratio=decrease,"
                              f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,"
                              f"fps={self.fps}[cid{k}]")
            else:
                # 16:9: vừa khít; clip dọc / 4:3 (fill): phóng cho phủ kín rồi cắt giữa
                vchain.append(f"{head}scale={w}:{h}:force_original_aspect_ratio=increase,"
                              f"crop={w}:{h},setsar=1,fps={self.fps}[cid{k}]")
            vchain.append(f"{cur}[cid{k}]overlay=x=0:y=0:eof_action=pass"
                          f":enable='between(t,{m:.4f},{m + c.length:.4f})'[vcid{k}]")
            cur = f"[vcid{k}]"
            extra_index += 1
        vchain.append(f"{cur}format=yuv420p[vout]")
        chain = ";".join(vchain)
        amap = "0:a?"
        if tracks:
            ins = "".join(f"[{i + 1}:a]" for i in range(len(tracks)))
            chain += ";" + ins + (f"amix=inputs={len(tracks)}:duration=longest:normalize=0"
                                  f",alimiter=limit=0.97[aout]"
                                  if len(tracks) > 1 else "anull[aout]")
            amap = "[aout]"
        return args + ["-filter_complex", chain, "-map", "[vout]", "-map", amap,
                       "-c:v", self.encoder,
                       *quality_args(self.encoder, s.render_crf, s.render_preset),
                       "-c:a", "aac", "-b:a", f"{s.render_audio_kbps}k",
                       "-movflags", "+faststart",
                       "-t", f"{self.job.duration:.4f}", str(out)]

    # -- bước 5: intro / outro ------------------------------------------- #
    def _wrap_parts(self) -> list[tuple[str, Path, float]]:
        """[(nhãn, file, độ dài)] của intro / outro / nhạc CID đang bật."""
        from .capcut_engine import ad_timemap, audio_len, clip_len, intro_len, pick_cid
        out = []
        intro = self.s.intro_file()
        if intro:
            out.append(("intro", intro, intro_len(self.s)))
        outro = self.s.outro_file()
        if outro:
            out.append(("outro", outro, clip_len(outro, "outro")))
        # quảng cáo: tính trên video chính (chưa có intro) — đúng trục của job.plan
        tmap, ad, ad_len = ad_timemap(self.s, self.job.plan)
        self._ads = [(b.at, ad, b.length) for b in tmap.breaks]
        cid = pick_cid(self.s)
        if cid:
            # nhạc CID nằm SAU điểm kết thúc video, như trên timeline CapCut:
            # CapCut xuất ra đoạn đuôi màn hình đen có nhạc, ở đây làm y hệt
            out.append(("cid", cid, audio_len(cid)))
        return out

    def _qr_size_pos(self, qr: Path) -> tuple[int, str, str]:
        size = probe_size(self.ffprobe, qr) or (self.w, self.h)
        fit = min(self.w / max(1, size[0]), self.h / max(1, size[1]))
        qw = _even(max(8.0, size[0] * fit * float(self.s.qr_scale)))
        x, y = overlay_position(self.s.qr_x, self.s.qr_y, self.w, self.h)
        return qw, x, y

    def wrap_args(self, main: Path, wrap: list[tuple[str, Path, float]],
                  out: Path) -> tuple[list[str], float]:
        """Ghép intro (video hoặc ảnh) + video chính + outro (+ đuôi nhạc CID).
        Video chính được cắt tại các điểm quảng cáo (self._ads) và quảng cáo chèn
        vào giữa. Mọi đoạn được đưa về cùng khung hình, fps và định dạng tiếng;
        đoạn không có tiếng được lấp bằng khoảng lặng. Mã QR phủ lên đoạn intro."""
        w, h, fps = self.w, self.h, self.fps
        parts: list[tuple[str, Path, float]] = []
        parts += [p for p in wrap if p[0] == "intro"]
        # Video chính bị cắt tại từng điểm quảng cáo: giọng, nhạc nền, phụ đề đã
        # trộn sẵn trong đó nên cả cụm "tạm dừng" rồi chạy tiếp sau quảng cáo.
        main_from: dict[int, float] = {}
        cursor = 0.0
        for at, ad, ln in sorted(getattr(self, "_ads", ())):
            if at - cursor > 1e-3:
                main_from[len(parts)] = cursor
                parts.append(("main", main, at - cursor))
            parts.append(("ad", ad, ln))
            cursor = at
        if self.job.duration - cursor > 1e-3:
            main_from[len(parts)] = cursor
            parts.append(("main", main, self.job.duration - cursor))
        parts += [p for p in wrap if p[0] == "outro"]
        parts += [p for p in wrap if p[0] == "cid"]
        args: list[str] = []
        n_in = 0

        def add_input(*opts) -> int:
            nonlocal n_in
            args.extend(opts)
            n_in += 1
            return n_in - 1

        chains: list[str] = []
        joined = ""
        qr = self.s.qr_file() if hasattr(self.s, "qr_file") else None
        for i, (label, path, dur) in enumerate(parts):
            if label == "cid":
                vi = add_input("-f", "lavfi", "-t", f"{dur:.4f}", "-i",
                               f"color=c=black:s={w}x{h}:r={fps}")
                ai = add_input("-i", str(path))
                chains.append(f"[{vi}:v]setsar=1,format=yuv420p[v{i}]")
                vol = max(0.0, float(getattr(self.s, "cid_vol", 1.0)))
                chains.append(f"[{ai}:a]atrim=duration={dur:.4f},asetpts=PTS-STARTPTS,"
                              f"volume={vol:.4f},aresample=48000,"
                              f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                              f"apad=whole_dur={dur:.4f}[a{i}]")
                joined += f"[v{i}][a{i}]"
                continue
            is_image = Path(path).suffix.lower() in IMAGE_EXTS
            if is_image:
                # ảnh intro: đứng yên đúng `dur` giây (-t bắt buộc, xem bẫy -loop 1)
                vi = add_input("-loop", "1", "-framerate", str(fps), "-t", f"{dur:.4f}",
                               "-i", str(path))
            elif main_from.get(i, 0.0) > 0:
                # phần video chính sau quảng cáo: tua ở đầu vào (nhanh, vẫn chính xác
                # từng khung vì có encode lại) thay vì giải mã lại từ đầu file
                vi = add_input("-ss", f"{main_from[i]:.4f}", "-i", str(path))
            else:
                vi = add_input("-i", str(path))
            lab = f"[vb{i}]" if (label == "intro" and qr) else f"[v{i}]"
            trim = f"trim=duration={dur:.4f}"
            atrim = f"atrim=duration={dur:.4f}"
            chains.append(f"[{vi}:v]{trim},setpts=PTS-STARTPTS,"
                          f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,"
                          f"fps={fps},format=yuv420p{lab}")
            if label == "intro" and qr:
                qi = add_input("-loop", "1", "-t", f"{dur:.4f}", "-i", str(qr))
                qw, x, y = self._qr_size_pos(qr)
                chains.append(f"[{qi}:v]scale={qw}:-2,setsar=1[qr{i}]")
                chains.append(f"[vb{i}][qr{i}]overlay=x={x}:y={y}:shortest=1,"
                              f"format=yuv420p[v{i}]")
            if not is_image and probe_has_audio(self.ffprobe, path):
                src = f"[{vi}:a]"
            else:
                ai = add_input("-f", "lavfi", "-t", f"{dur:.4f}", "-i",
                               "anullsrc=r=48000:cl=stereo")
                src = f"[{ai}:a]"
            chains.append(f"{src}{atrim},asetpts=PTS-STARTPTS,"
                          f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                          f"apad=whole_dur={dur:.4f}[a{i}]")
            joined += f"[v{i}][a{i}]"
        chains.append(f"{joined}concat=n={len(parts)}:v=1:a=1[vout][aout]")
        total = sum(d for _, _, d in parts)
        return args + ["-filter_complex", ";".join(chains), "-map", "[vout]", "-map", "[aout]",
                       "-c:v", self.encoder,
                       *quality_args(self.encoder, self.s.render_crf, self.s.render_preset),
                       "-c:a", "aac", "-b:a", f"{self.s.render_audio_kbps}k",
                       "-movflags", "+faststart", str(out)], total

    # -- điều phối -------------------------------------------------------- #
    def run(self) -> Path:
        job = self.job
        self._t0 = time.time()
        job.status = "running"
        job.out_path.parent.mkdir(parents=True, exist_ok=True)
        self.work.mkdir(parents=True, exist_ok=True)
        self.log(f"[RENDER] {job.name}: {self.w}x{self.h} @{self.fps}fps, "
                 f"{len(job.plan)} cảnh, {job.duration / 60:.1f} phút, encoder {self.encoder}")
        try:
            # đọc intro/outro/quảng cáo TRƯỚC khi render cảnh: file hỏng hay số cảnh
            # quảng cáo sai thì báo ngay, không phải đợi render xong cả video
            wrap = self._wrap_parts()
            from . import cid_clips
            if cid_clips.enabled(self.s):
                tail = sum(d for lbl, _, d in wrap if lbl == "cid")
                try:
                    self._cidp = cid_clips.make_plan(self.s, job.plan, self.log, tail_len=tail)
                except cid_clips.CidError as e:
                    raise RenderError(str(e)) from e
                cid_clips.log_plan(self._cidp, self.log, "[RENDER]")
            # đồ họa chữ: vẽ PNG đúng cỡ khung xuất (không phải cỡ project)
            from . import overlays
            self._ovl = overlays.prepare(self.s, job.plan, self.work / "overlays", self.log,
                                         self._cancel, size=(self.w, self.h),
                                         report_dir=Path(self.s.input_dir) / "_capcut_draft_studio",
                                         fps=self.fps)
            # nhạc & âm thanh theo file (0.10.0): đọc trước để báo thiếu file sớm
            from . import soundplan
            from .media import media_duration_sec
            self._snd = soundplan.prepare(self.s, job.plan, media_duration_sec, self.log)
            segs = self._render_scenes()
            video = self._concat(segs)
            tracks = [t for t in (self._build_voice(), self._build_source_audio(),
                                  self._build_bgm(), self._build_sfx(),
                                  self._build_sound()) if t]
            self._finish_phase("audio")
            self.log(f"[RENDER] Đang trộn {len(tracks)} đường tiếng và ghi file cuối…")
            if wrap or self._ads:
                main = self.work / "main.mp4"
                self._ffmpeg(self.final_args(video, tracks, main), job.duration, "final",
                             0.0, 0.75)
                names = " + ".join([WRAP_NAMES.get(lbl, lbl) for lbl, _, _ in wrap]
                                   + (["quảng cáo"] * len(self._ads)))
                self.log(f"[RENDER] Đang ghép {names} vào video…")
                args, total = self.wrap_args(main, wrap, job.out_path)
                self._ffmpeg(args, total, "final", 0.75, 0.25)
            else:
                self._ffmpeg(self.final_args(video, tracks, job.out_path),
                             job.duration, "final")
            self._finish_phase("final")
        except Cancelled:
            job.status = "cancelled"
            self._kill()
            raise
        finally:
            shutil.rmtree(self.work, ignore_errors=True)
        job.status = "done"
        job.percent = 100.0
        job.eta_sec = 0.0
        if self._cidp:
            from . import cid_clips
            rep = cid_clips.report_from_plan(self._cidp, "render", cid_clips.ma_tap_of(self.s),
                                            mp4=str(job.out_path), fit=cid_clips.fit_mode(self.s))
            try:
                cid_clips.write_report(rep, cid_clips.report_dir(self.s), also=job.out_path,
                                       log=self.log)
            except OSError as e:
                self.log(f"[WARN] Không ghi được file khai báo CID: {e}")
        self.log(f"[SUCCESS] Render xong sau {self._fmt(time.time() - self._t0)}: {job.out_path}")
        return job.out_path

    @staticmethod
    def _fmt(sec: float) -> str:
        sec = int(max(0, sec))
        h, rest = divmod(sec, 3600)
        m, s = divmod(rest, 60)
        return f"{h}h{m:02d}m" if h else f"{m}:{s:02d}"


def fmt_eta(sec: float) -> str:
    """Thời gian còn lại dạng người đọc được."""
    sec = int(max(0, round(sec)))
    if sec <= 0:
        return "—"
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h} giờ {m:02d} phút"
    if m:
        return f"{m} phút {s:02d} giây"
    return f"{s} giây"
