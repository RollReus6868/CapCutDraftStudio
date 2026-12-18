"""Dò mốc clip CID trên file mp4 THÀNH PHẨM (0.9.0).

Bảng UZU yêu cầu lấy mốc Start/End trên chính file mp4 đã xuất. Khi xuất bằng CapCut
(mở draft rồi Export) mà người dùng có sửa tay timeline, mốc trong draft có thể lệch;
module này mở file mp4 và tìm lại từng clip CID bằng cách so khung hình thu nhỏ với
clip gốc — không cần numpy (bản đóng gói không có), mọi phép so chạy bằng Pillow:

* mỗi khung thu nhỏ 32×18 xám; một khung mp4 so với MỌI khung clip gốc cùng lúc bằng
  một ảnh cao (các khung xếp chồng) → `ImageChops.difference` → thu nhỏ BOX về 1×N
  = sai khác trung bình của từng khung, vài phép gọi C cho mỗi khung mp4;
* bước 1 (nhanh): đoán theo khai báo của draft — chỉ giải mã ±3 s quanh mốc dự kiến;
* bước 2: chỉ giải mã KEYFRAME của cả video (nhanh hơn ~10 lần), clip CID nào khớp
  thì có độ lệch (giờ mp4 − giờ trong clip);
* bước 3 (dự phòng, chậm): giải mã cả video 2 khung/giây;
* cuối cùng giải mã đủ khung quanh chỗ tìm thấy để lấy mốc đầu / cuối chính xác tới
  từng khung hình. Mốc khai báo = giây nguyên NẰM TRONG clip (đầu làm tròn lên,
  cuối làm tròn xuống) nên luôn đúng luật.
"""
from __future__ import annotations

import math
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import cid_clips
from .models import LogFn

W, H = 32, 18
FRAME = W * H
#: sai khác trung bình (0–255) dưới mức này = cùng một khung hình
MATCH = 10.0
#: khung gốc gần như phẳng (đen, một màu) không dùng để bỏ phiếu
FLAT_STD = 6.0
#: một lần tìm thấy phải khớp liền ít nhất chừng này giây mới tính
MIN_RUN = 3.0


class ScanError(RuntimeError):
    pass


@dataclass
class Found:
    path: Path
    title: str
    t0: float        # giây đầu tiên clip hiện trong mp4
    t1: float        # giây clip hết (khung cuối + 1 khung)

    @property
    def start(self) -> int:
        return int(math.ceil(self.t0 - 0.04))

    @property
    def end(self) -> int:
        return int(math.floor(self.t1 + 0.04))


def _tools() -> tuple[str, str]:
    from .render import require_tools
    return require_tools()


def duration(ffprobe: str, path: Path) -> float:
    cp = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                         "-of", "default=nw=1:nk=1", str(path)], capture_output=True,
                        text=True, timeout=60, **cid_clips._no_window())
    try:
        return float(cp.stdout.strip())
    except ValueError:
        raise ScanError(f"Không đọc được độ dài file {Path(path).name}") from None


def thumbs(ffmpeg: str, path: Path, start: float | None = None, dur: float | None = None,
           fps: float | None = None, keyframes: bool = False, cancel=None) -> list[tuple[float, bytes]]:
    """[(giây trong file, 576 byte xám)] — stderr ghi ra file (đọc pipe stderr dễ treo)."""
    args = [ffmpeg, "-v", "info", "-nostdin"]
    if keyframes:
        args += ["-skip_frame", "nokey"]
    base = 0.0
    if start is not None and start > 0:
        args += ["-ss", f"{start:.3f}"]
        base = float(start)
    args += ["-i", str(path)]
    if dur is not None:
        args += ["-t", f"{dur:.3f}"]
    vf = (f"fps={fps}," if fps else "") + f"scale={W}:{H}:flags=area,format=gray,showinfo"
    args += ["-an", "-sn", "-vf", vf]
    if keyframes or not fps:
        args += ["-fps_mode", "passthrough"]
    args += ["-f", "rawvideo", "-pix_fmt", "gray", "-"]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=err,
                                **cid_clips._no_window())
        chunks = []
        while True:
            if cancel and cancel():
                proc.kill()
                from .media import Cancelled
                raise Cancelled("Đã dừng dò mốc CID")
            buf = proc.stdout.read(FRAME * 256)
            if not buf:
                break
            chunks.append(buf)
        proc.wait()
        err.seek(0)
        text = err.read().decode("utf-8", "replace")
    raw = b"".join(chunks)
    times = [float(m.group(1)) for m in re.finditer(r"pts_time:\s*(-?[\d.]+)", text)]
    n = len(raw) // FRAME
    if proc.returncode not in (0, None) and n == 0:
        tail = "\n".join(text.strip().splitlines()[-3:])
        raise ScanError(f"ffmpeg không đọc được {Path(path).name}: {tail}")
    if len(times) < n:          # phòng khi showinfo thiếu dòng: suy theo fps
        step = 1.0 / fps if fps else 0.5
        times += [times[-1] + step * (i + 1) if times else step * i
                  for i in range(n - len(times))]
    return [(base + times[i], raw[i * FRAME:(i + 1) * FRAME]) for i in range(n)]


class Bank:
    """Mọi khung gốc xếp chồng thành MỘT ảnh cao để so một lượt."""

    def __init__(self, items: list[tuple[int, float, bytes]]):
        from PIL import Image, ImageStat
        self.items = items                     # [(chỉ số clip, giây trong clip, khung)]
        self.n = len(items)
        self.img = Image.frombytes("L", (W, H * self.n), b"".join(f for _, _, f in items)) \
            if items else None
        self.flat = []
        for _, _, f in items:
            st = ImageStat.Stat(Image.frombytes("L", (W, H), f)).stddev[0]
            self.flat.append(st < FLAT_STD)

    def diffs(self, frame: bytes) -> list[float]:
        from PIL import Image, ImageChops
        if not self.n:
            return []
        probe = Image.frombytes("L", (W, H * self.n), frame * self.n)
        d = ImageChops.difference(self.img, probe).resize((1, self.n), Image.BOX)
        return list(d.tobytes())


def _source_bank(ffmpeg: str, clips: list[Path], fps: float, cancel=None,
                 max_len: float = 25.0) -> Bank:
    items = []
    for ci, p in enumerate(clips):
        for t, f in thumbs(ffmpeg, p, 0.0, max_len, fps=fps, cancel=cancel):
            items.append((ci, t, f))
    return Bank(items)


def _votes(samples, bank: Bank) -> dict[int, list[float]]:
    """{clip: [độ lệch mp4 − clip]} từ các khung mp4 khớp một khung gốc không phẳng."""
    out: dict[int, list[float]] = {}
    for t, f in samples:
        ds = bank.diffs(f)
        best = None
        for k, d in enumerate(ds):
            if d < MATCH and not bank.flat[k] and (best is None or d < ds[best]):
                best = k
        if best is not None:
            ci, u, _ = bank.items[best]
            out.setdefault(ci, []).append(t - u)
    return out


def _clusters(offsets: list[float], width: float = 1.0) -> list[float]:
    """Gom độ lệch gần nhau, nhóm đông nhất trước."""
    groups: list[list[float]] = []
    for o in sorted(offsets):
        if groups and o - groups[-1][-1] <= width:
            groups[-1].append(o)
        else:
            groups.append([o])
    groups.sort(key=len, reverse=True)
    return [sorted(g)[len(g) // 2] for g in groups]


def refine(ffmpeg: str, mp4: Path, clip: Path, offset: float, length: float,
           cancel=None) -> tuple[float, float] | None:
    """Giải mã đủ khung quanh [offset, offset+length] → (đầu, cuối) chính xác, hoặc None."""
    a = max(0.0, offset - 3.0)
    span = length + 6.0
    frames = thumbs(ffmpeg, mp4, a, span, cancel=cancel)
    src = thumbs(ffmpeg, clip, 0.0, length + 2.0, cancel=cancel)
    if not frames or not src:
        return None
    bank = Bank([(0, t, f) for t, f in src])
    step = (frames[-1][0] - frames[0][0]) / max(1, len(frames) - 1) if len(frames) > 1 else 1 / 30
    hits = []
    for t, f in frames:
        ds = bank.diffs(f)
        # chỉ so với khung gốc ở gần đúng chỗ (±1 s) để không khớp nhầm cảnh khác
        near = [d for (_, u, _), d in zip(bank.items, ds) if abs((t - offset) - u) <= 1.0]
        hits.append((t, bool(near) and min(near) < MATCH))
    # đoạn khớp liền dài nhất
    best, cur = None, None
    for t, ok in hits:
        if ok:
            cur = [t, t] if cur is None else [cur[0], t]
            if best is None or cur[1] - cur[0] > best[1] - best[0]:
                best = list(cur)
        else:
            cur = None
    if best is None or best[1] - best[0] < min(MIN_RUN, length * 0.5):
        return None
    return best[0], best[1] + step


def scan(mp4: Path, clips: list[Path], expected: dict[str, tuple[float, float]] | None = None,
         log: LogFn = print, cancel=None, full_ok: bool = True,
         want: int | None = None) -> tuple[list[Found], float]:
    """Tìm các clip CID trong `mp4`. `clips` = file gốc cần tìm (từ khai báo của draft,
    hoặc cả thư mục ngách). `expected` = {đường dẫn: (giây bắt đầu, độ dài)} dự kiến.
    `want` = đủ chừng này clip thì thôi tìm (dò theo cả thư mục ngách).
    Trả ([Found] theo thứ tự thời gian, độ dài mp4)."""
    ffmpeg, ffprobe = _tools()
    mp4 = Path(mp4)
    total = duration(ffprobe, mp4)
    expected = expected or {}
    found: dict[int, Found] = {}
    clips = [Path(c) for c in clips]
    lens = {}
    for i, c in enumerate(clips):
        try:
            lens[i] = cid_clips.probe(c).duration
        except Exception:
            lens[i] = 20.0

    # bước 1: đúng chỗ draft đã đặt
    for i, c in enumerate(clips):
        exp = expected.get(str(c))
        if not exp:
            continue
        r = refine(ffmpeg, mp4, c, exp[0], exp[1], cancel)
        if r:
            found[i] = Found(c, cid_clips.clip_title(c), *r)
    missing = [i for i in range(len(clips)) if i not in found]
    if missing and expected:
        log(f"[CID] {len(missing)} clip không nằm đúng mốc của draft — đang dò lại trên cả video…")

    for mode in ("keyframes", "full"):
        missing = [i for i in range(len(clips)) if i not in found]
        if not missing or (mode == "full" and not full_ok):
            break
        if want is not None and len(found) >= want:
            break
        if mode == "full":
            log("[CID] Đang quét toàn bộ video 2 khung/giây (có thể mất vài phút)…")
            samples = thumbs(ffmpeg, mp4, fps=2, cancel=cancel)
        else:
            log(f"[CID] Đang đọc keyframe của {mp4.name} ({total / 60:.1f} phút)…")
            samples = thumbs(ffmpeg, mp4, keyframes=True, cancel=cancel)
        sub = [clips[i] for i in missing]
        bank = _source_bank(ffmpeg, sub, fps=5, cancel=cancel)
        votes = _votes(samples, bank)
        for k, offs in votes.items():
            i = missing[k]
            exp = expected.get(str(clips[i]))
            length = exp[1] if exp else min(lens.get(i, 20.0), 25.0)
            for off in _clusters(offs)[:4]:
                r = refine(ffmpeg, mp4, clips[i], off, length, cancel)
                if r:
                    found[i] = Found(clips[i], cid_clips.clip_title(clips[i]), *r)
                    break
    return sorted(found.values(), key=lambda f: f.t0), total


def scan_report(mp4: Path, hint: cid_clips.Report | None, pool_dir=None, ma_tap: str = "",
                log: LogFn = print, cancel=None) -> cid_clips.Report:
    """Dò mp4 → khai báo mới (nguồn "mp4"). `hint` = khai báo của draft (biết clip nào,
    mốc dự kiến); không có thì tìm mọi clip của thư mục ngách."""
    clips: list[Path] = []
    expected: dict[str, tuple[float, float]] = {}
    if hint and hint.entries:
        for e in hint.entries:
            p = Path(e.path) if e.path else None
            if p and p.is_file():
                clips.append(p)
                expected[str(p)] = (float(e.start), float(e.end - e.start))
        ma_tap = ma_tap or hint.ma_tap
    if pool_dir:
        for p in cid_clips.list_pool(pool_dir):
            if str(p) in {str(c) for c in clips}:
                continue
            try:
                info = cid_clips.probe(p)
            except Exception:
                continue
            if cid_clips.is_16x9(info.width, info.height):
                clips.append(p)
    if not clips:
        raise ScanError("Không biết cần tìm clip CID nào: chưa có khai báo của draft và chưa "
                        "chọn thư mục ngách trong _CID-Pool.")
    # có khai báo: chỉ tìm đúng các clip đó trước, không thấy mới mở rộng ra cả kho
    first = [c for c in clips if str(c) in expected] or clips
    found, total = scan(mp4, first, expected, log, cancel,
                        want=None if expected else 3)
    if len(found) < len(first) and len(clips) > len(first):
        rest = [c for c in clips if c not in first]
        log(f"[CID] Tìm thêm trong {len(rest)} clip khác của thư mục ngách…")
        more, _ = scan(mp4, rest, None, log, cancel, want=max(0, 3 - len(found)))
        found = sorted(found + more, key=lambda f: f.t0)
    ents = [cid_clips.Entry(f.title, f.start, f.end, str(f.path), round(f.t0, 3), round(f.t1, 3))
            for f in found]
    rep = cid_clips.Report(ents, total, "mp4", ma_tap, mp4=str(mp4),
                           created=__import__("time").strftime("%Y-%m-%d %H:%M"))
    if hint and hint.entries:
        names = {f.title for f in found}
        for e in hint.entries:
            if e.title not in names:
                rep.warnings.append(f"Không thấy clip {e.title} trong file mp4.")
    rep.warnings += cid_clips.check_rules(rep)
    for f in found:
        log(f"[CID] ✓ {f.title}: {cid_clips.fmt_time(f.start, rep.long)} → "
            f"{cid_clips.fmt_time(f.end, rep.long)} (đo được {f.t0:.2f}s → {f.t1:.2f}s)")
    for w in rep.warnings:
        log(f"[WARN] {w}")
    return rep
