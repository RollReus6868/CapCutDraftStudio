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
#: khung gần như phẳng (đen, một màu, cảnh mờ dần) không đủ chi tiết để nhận ra clip:
#: không dùng để bỏ phiếu, và không tự nó chứng minh clip có mặt (0.10.1: cảnh ảnh màu
#: trơn của video từng "khớp" nhầm một khung tối của clip CS03571)
FLAT_STD = 10.0


def _flat(frame: bytes) -> bool:
    from PIL import Image, ImageStat
    return ImageStat.Stat(Image.frombytes("L", (W, H), frame)).stddev[0] < FLAT_STD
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
           fps: float | None = None, keyframes: bool = False, cancel=None,
           pre: str = "") -> list[tuple[float, bytes]]:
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
    vf = (f"fps={fps}," if fps else "") + (f"{pre}," if pre else "") + \
        f"scale={W}:{H}:flags=area,format=gray,showinfo"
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


#: cắt clip gốc về đúng phần giữa 16:9 (giống CapCut / ffmpeg "lấp đầy khung")
FILL_CROP = "crop='min(iw,ih*16/9)':'min(ih,iw*9/16)'"


def geometry(clip: Path, fit: str) -> tuple[str, str]:
    """(bộ lọc cho clip gốc, bộ lọc cho mp4) để hai bên so được với nhau.

    * fill (mặc định): mp4 hiện phần GIỮA 16:9 của clip → cắt clip gốc như vậy;
    * blur / black: mp4 hiện TRỌN clip ở giữa khung, hai bên nền mờ / đen → chỉ so dải
      giữa của mp4 (rộng = cao·w/h), clip gốc giữ nguyên."""
    try:
        info = cid_clips.probe(clip)
        w, h = info.width, info.height
    except Exception:
        w = h = 0
    if not (w and h) or cid_clips.is_16x9(w, h):
        return "", ""
    if fit in ("blur", "black"):
        return "", f"crop=ih*{w}/{h}:ih"
    return FILL_CROP, ""


def _source_bank(ffmpeg: str, clips: list[Path], fps: float, cancel=None,
                 max_len: float = 25.0, pres: list[str] | None = None) -> Bank:
    items = []
    for ci, p in enumerate(clips):
        pre = pres[ci] if pres else ""
        for t, f in thumbs(ffmpeg, p, 0.0, max_len, fps=fps, cancel=cancel, pre=pre):
            items.append((ci, t, f))
    return Bank(items)


def _votes(samples, bank: Bank) -> dict[int, list[float]]:
    """{clip: [độ lệch mp4 − clip]} từ các khung mp4 khớp một khung gốc không phẳng."""
    out: dict[int, list[float]] = {}
    for t, f in samples:
        if _flat(f):
            continue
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
           cancel=None, fit: str = "fill") -> tuple[float, float] | None:
    """Giải mã đủ khung quanh [offset, offset+length] → (đầu, cuối) chính xác, hoặc None."""
    src_pre, mp4_pre = geometry(clip, fit)
    a = max(0.0, offset - 3.0)
    span = length + 6.0
    frames = thumbs(ffmpeg, mp4, a, span, cancel=cancel, pre=mp4_pre)
    src = thumbs(ffmpeg, clip, 0.0, length + 2.0, cancel=cancel, pre=src_pre)
    if not frames or not src:
        return None
    bank = Bank([(0, t, f) for t, f in src])
    step = (frames[-1][0] - frames[0][0]) / max(1, len(frames) - 1) if len(frames) > 1 else 1 / 30
    hits = []
    for t, f in frames:
        ds = bank.diffs(f)
        flat = _flat(f)
        # chỉ so với khung gốc ở gần đúng chỗ (±1 s) để không khớp nhầm cảnh khác; khung
        # mp4 có chi tiết chỉ được khớp với khung gốc có chi tiết
        near = [d for (_, u, _), d, fl in zip(bank.items, ds, bank.flat)
                if abs((t - offset) - u) <= 1.0 and (flat or not fl)]
        ok = bool(near) and min(near) < MATCH
        hits.append((t, ok, ok and not flat))
    # đoạn khớp liền dài nhất — phải có đủ khung CÓ CHI TIẾT khớp, không chỉ khung trơn
    best, cur = None, None
    for t, ok, solid in hits:
        if ok:
            cur = [t, t, 0] if cur is None else [cur[0], t, cur[2]]
            cur[2] += int(solid)
            if best is None or cur[1] - cur[0] > best[1] - best[0]:
                best = list(cur)
        else:
            cur = None
    if best is None or best[1] - best[0] < min(MIN_RUN, length * 0.5):
        return None
    n_run = sum(1 for t, _, _ in hits if best[0] <= t <= best[1])
    if best[2] < max(3, n_run // 3):
        return None
    return best[0], best[1] + step


def scan(mp4: Path, clips: list[Path], expected: dict[str, tuple[float, float]] | None = None,
         log: LogFn = print, cancel=None, full_ok: bool = True,
         want: int | None = None, fit: str = "fill") -> tuple[list[Found], float]:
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
        r = refine(ffmpeg, mp4, c, exp[0], exp[1], cancel, fit)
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
        else:
            log(f"[CID] Đang đọc keyframe của {mp4.name} ({total / 60:.1f} phút)…")
        # nhóm clip theo cách cắt khung mp4 (clip dọc ở chế độ nền mờ cần dải giữa)
        groups: dict[str, list[int]] = {}
        for i in missing:
            groups.setdefault(geometry(clips[i], fit)[1], []).append(i)
        for mp4_pre, idxs in groups.items():
            if mode == "full":
                samples = thumbs(ffmpeg, mp4, fps=2, cancel=cancel, pre=mp4_pre)
            else:
                samples = thumbs(ffmpeg, mp4, keyframes=True, cancel=cancel, pre=mp4_pre)
            sub = [clips[i] for i in idxs]
            bank = _source_bank(ffmpeg, sub, fps=5, cancel=cancel,
                                pres=[geometry(c, fit)[0] for c in sub])
            votes = _votes(samples, bank)
            for k, offs in votes.items():
                i = idxs[k]
                exp = expected.get(str(clips[i]))
                length = exp[1] if exp else min(lens.get(i, 20.0), 25.0)
                for off in _clusters(offs)[:4]:
                    r = refine(ffmpeg, mp4, clips[i], off, length, cancel, fit)
                    if r:
                        found[i] = Found(clips[i], cid_clips.clip_title(clips[i]), *r)
                        break
    return sorted(found.values(), key=lambda f: f.t0), total


def scan_report(mp4: Path, hint: cid_clips.Report | None, pool_dir=None, ma_tap: str = "",
                log: LogFn = print, cancel=None, fit: str | None = None) -> cid_clips.Report:
    """Dò mp4 → khai báo mới (nguồn "mp4"). `hint` = khai báo của draft (biết clip nào,
    mốc dự kiến); không có thì tìm mọi clip của thư mục ngách."""
    clips: list[Path] = []
    expected: dict[str, tuple[float, float]] = {}
    fit = fit or (hint.fit if hint else "fill")
    fit = fit if fit in cid_clips.FIT_MODES else "fill"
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
            if info.width and info.height:
                clips.append(p)
    if not clips:
        raise ScanError("Không biết cần tìm clip CID nào: chưa có khai báo của draft và chưa "
                        "chọn thư mục ngách trong _CID-Pool.")
    # có khai báo: chỉ tìm đúng các clip đó trước, không thấy mới mở rộng ra cả kho
    first = [c for c in clips if str(c) in expected] or clips
    found, total = scan(mp4, first, expected, log, cancel,
                        want=None if expected else 3, fit=fit)
    # clip dọc: không biết video làm vừa khung kiểu nào → thử luôn kiểu còn lại
    # (nền mờ và nền đen cùng cách so: dải giữa của mp4)
    alt = "fill" if fit in ("blur", "black") else "blur"
    got = {f.path for f in found}
    miss = [c for c in first if c not in got and geometry(c, fit) != geometry(c, alt)]
    if miss and (expected or len(found) < 3):
        more, _ = scan(mp4, miss, {k: v for k, v in expected.items()
                                   if k in {str(c) for c in miss}}, log, cancel,
                       want=None if expected else 3 - len(found), fit=alt)
        if more:
            fit = alt if not found else fit
            found = sorted(found + more, key=lambda f: f.t0)
    if len(found) < len(first) and len(clips) > len(first):
        rest = [c for c in clips if c not in first]
        log(f"[CID] Tìm thêm trong {len(rest)} clip khác của thư mục ngách…")
        more, _ = scan(mp4, rest, None, log, cancel, want=max(0, 3 - len(found)), fit=fit)
        found = sorted(found + more, key=lambda f: f.t0)
    ents = [cid_clips.Entry(f.title, f.start, f.end, str(f.path), round(f.t0, 3), round(f.t1, 3))
            for f in found]
    rep = cid_clips.Report(ents, total, "mp4", ma_tap, mp4=str(mp4), fit=fit,
                           created=__import__("time").strftime("%Y-%m-%d %H:%M"))
    if hint and hint.entries:          # giữ nhận xét ngữ cảnh (quy tắc 4) của lúc dựng
        by_title = {e.title: e for e in hint.entries}
        for e in rep.entries:
            h = by_title.get(e.title)
            if h is not None:
                e.matched, e.sensitive, e.context = h.matched, list(h.sensitive), h.context
                e.plan_note = h.plan_note
    if hint and hint.entries:
        names = {f.title for f in found}
        for e in hint.entries:
            if e.title not in names:
                rep.warnings.append(f"Không thấy clip {e.title} trong file mp4.")
    rep.warnings += cid_clips.check_rules(rep)
    for f in found:
        log(f"[CID] ✓ {f.title}: {cid_clips.fmt_time(f.start)} → "
            f"{cid_clips.fmt_time(f.end)} (đo được {f.t0:.2f}s → {f.t1:.2f}s)")
    for w in rep.warnings:
        log(f"[WARN] {w}")
    return rep
