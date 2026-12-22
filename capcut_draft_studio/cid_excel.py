"""Chèn clip CID theo FILE EXCEL PHƯƠNG ÁN đã phân loại sẵn (0.10.4).

Người dùng (hoặc Claude, ở bước viết kịch bản) lập sẵn một file Excel chọn clip CID hợp
ngữ cảnh cho từng video, vd `Phuong_an_chen_CID_<tên video>.xlsx`:

* sheet "Phương án": mỗi dòng một clip, theo thứ tự xuất hiện trong video — cột
  "Clip CID" (tên clip, vd "CS03147 (4) – Butler Wash 1,000 year old ruins") và cột
  "File voice gắn clip (filename)" (vd "0157" = cảnh / file giọng đọc số 157);
* (tuỳ có) sheet "Chấm điểm CID": xếp hạng mọi clip, cột "Mã clip" + "Tiêu đề clip",
  "File voice khớp nhất", "Kết luận" (CHỌN / Dự phòng / Không dùng) — dùng làm dự
  phòng khi một dòng phương án không đặt được.

Tool lấy N dòng ĐẦU TIÊN (N = "Số clip"), đặt mỗi clip bắt đầu ở giây nguyên đầu tiên
của cảnh đó trên timeline (nhích tối đa ±10 s nếu đụng quảng cáo / lề 15 % / clip khác),
độ dài theo cài đặt. Dòng không đặt được → báo [WARN] và lấy dòng kế tiếp. Mọi luật cứng
(tắt tiếng, tràn khung, tắt phụ đề / chữ / logo…) giữ nguyên như khi tool tự chọn.

Đọc file: tìm hàng tiêu đề trong 12 hàng đầu mỗi sheet, khớp tên cột không phân biệt
hoa thường / dấu (xem `_HEAD`). Thuần ngoài `load()` (openpyxl).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

EXTS = (".xlsx", ".xlsm")
NUDGE = 10          # giây được nhích quanh đầu cảnh


@dataclass
class Row:
    clip: str           # tên clip như ghi trong file
    scene: int          # số cảnh / file giọng đọc
    sheet: str
    row: int
    note: str = ""      # "vì sao khớp" / nhận xét (rút gọn)
    score: str = ""     # mức khớp / điểm (nếu có)
    backup: bool = False  # dòng lấy từ bảng xếp hạng (dự phòng)


def _fold(s) -> str:
    s = unicodedata.normalize("NFD", str(s or "")).lower()
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d")
    return re.sub(r"\s+", " ", s).strip()


def find_file(folder) -> Path | None:
    """File phương án trong folder VIDEO: .xlsx có chữ "cid" trong tên."""
    p = Path(folder) if folder else None
    if not p or not p.is_dir():
        return None
    found = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in EXTS
             and "cid" in f.name.lower() and not f.name.startswith(("~$", "."))]
    found.sort(key=lambda f: ("phuong" not in _fold(f.name), f.name.lower()))
    return found[0] if found else None


def _scene(v) -> int | None:
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(v) if float(v) == int(v) and v > 0 else None
    m = re.fullmatch(r"\s*(?:file\s*)?0*(\d+)(?:\.\w+)?\s*", str(v), re.I)
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def _short(s, n=160) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def _header(rows) -> tuple[int, dict[str, int]] | None:
    """(chỉ số hàng tiêu đề, {vai trò: cột}) — cần cột clip và cột cảnh."""
    for i, r in enumerate(rows[:12]):
        cols: dict[str, int] = {}
        for j, v in enumerate(r):
            h = _fold(v)
            if not h or "gan vao" in h:        # cột tra ngược ở sheet giọng đọc
                continue
            if "clip" in h and ("ma" == h.split()[0] or h.startswith("ma clip")):
                cols.setdefault("code", j)
            elif h.startswith("tieu de clip") or h == "title clip cid" or h == "tieu de":
                cols.setdefault("title", j)
            elif "clip" in h and "cid" in h and "trang thai" not in h:
                cols.setdefault("clip", j)
            elif h in ("clip", "ten clip", "video cid"):
                cols.setdefault("clip", j)
            elif ("file voice" in h or "filename" in h or h in ("file", "canh", "scene", "so canh")
                  or h.startswith("canh ") or h.startswith("so canh")):
                cols.setdefault("scene", j)
            elif h.startswith("vi sao") or h.startswith("ly do") or h.startswith("nhan xet"):
                cols.setdefault("note", j)
            elif h.startswith("muc khop") or h.startswith("diem"):
                cols.setdefault("score", j)
            elif h.startswith("ket luan"):
                cols.setdefault("verdict", j)
        if "scene" in cols and ("clip" in cols or "code" in cols or "title" in cols):
            return i, cols
    return None


def parse_rows(sheets: list[tuple[str, list[tuple]]]) -> list[Row]:
    """[(tên sheet, các hàng)] → các dòng phương án, sheet "phương án" trước, rồi các
    sheet khác (bảng xếp hạng) làm dự phòng; bỏ dòng "Không dùng"."""
    plan: list[Row] = []
    backup: list[Row] = []
    heads = [(name, rows, _header(rows)) for name, rows in sheets]
    heads = [(n, r, h) for n, r, h in heads if h]
    # sheet phương án: tên có "phương án", không thì sheet đầu tiên có bảng (không phải
    # bảng xếp hạng); bảng xếp hạng (có cột Kết luận) = dự phòng; sheet khác bỏ qua
    plan_sheets = [x for x in heads if "phuong an" in _fold(x[0])] or \
        [x for x in heads if "verdict" not in x[2][1]][:1]
    rank_sheets = [x for x in heads if x not in plan_sheets and "verdict" in x[2][1]
                   and ({"code", "title"} & set(x[2][1]) or "cham diem" in _fold(x[0])
                        or "xep hang" in _fold(x[0]))]
    for name, rows, hd in plan_sheets + rank_sheets:
        hi, cols = hd
        is_rank = any(name == n for n, _, _ in rank_sheets)
        for ri, r in enumerate(rows[hi + 1:], start=hi + 2):
            get = lambda key: r[cols[key]] if key in cols and cols[key] < len(r) else None
            sc = _scene(get("scene"))
            if "clip" in cols and get("clip"):
                clip = str(get("clip")).strip()
            else:
                clip = " - ".join(str(x).strip() for x in (get("code"), get("title")) if x)
            if not sc or not clip or clip.startswith("="):
                continue
            verdict = _fold(get("verdict"))
            if verdict.startswith("khong dung"):
                continue
            row = Row(clip, sc, name, ri, _short(get("note")),
                      str(get("score") or "").strip(), backup=is_rank)
            (backup if is_rank else plan).append(row)
    if not plan:            # chỉ có bảng xếp hạng → dùng nó làm phương án
        plan, backup = backup, []
        for r in plan:
            r.backup = False
    return plan + backup


def load(path: Path) -> list[Row]:
    from openpyxl import load_workbook
    wb = load_workbook(str(path), read_only=True, data_only=True)
    try:
        sheets = [(ws.title, [tuple(r) for r in ws.iter_rows(values_only=True)])
                  for ws in wb.worksheets]
    finally:
        wb.close()
    return parse_rows(sheets)


def _key(s: str) -> str:
    s = _fold(Path(str(s)).stem if str(s).lower().endswith((".mp4", ".mov")) else s)
    s = re.sub(r"[–—_\-]+", " ", s)
    return re.sub(r"[^0-9a-z() ]+", "", s).replace("  ", " ").strip()


def match_clip(text: str, files: list[Path]) -> Path | None:
    """Tìm file clip trong thư mục ngách ứng với tên ghi trong Excel: khớp nguyên tên
    (bỏ qua gạch nối / hoa thường / dấu), rồi mã + số trong ngoặc ("CS01162 (577)"),
    rồi mã đầu tên nếu chỉ có một clip mang mã đó."""
    k = _key(text)
    for f in files:
        if _key(f.stem) == k:
            return f
    m = re.match(r"\s*([A-Za-z]{1,4}[\w-]*?\d{3,}[A-Za-z]?)\s*(\(\s*\d+\s*\))?", str(text))
    if not m:
        return None
    code, num = m.group(1).lower(), (m.group(2) or "").replace(" ", "")
    if num:
        hits = [f for f in files if f.stem.lower().replace(" ", "").startswith(code + num)]
        if len(hits) == 1:
            return hits[0]
    hits = [f for f in files if re.match(re.escape(code) + r"(?![0-9a-z])", f.stem.lower())]
    return hits[0] if len(hits) == 1 else None


def place(rows: list[Row], count: int, files_info: dict[Path, object], lengths: dict[Path, int],
          scene_tl: dict[int, float], allowed: list[tuple[float, float]], lo: int, hi: int,
          min_gap: int, log=print) -> list[tuple[Row, Path, int, int]]:
    """N dòng đầu đặt được → [(dòng, file clip, giây bắt đầu trên timeline, độ dài)]."""
    files = list(files_info)
    out: list[tuple[Row, Path, int, int]] = []
    used: set[Path] = set()

    def ok(t: int, ln: int) -> bool:
        if t < lo or t + ln > hi:
            return False
        if not any(a - 1e-6 <= t and t + ln <= b + 1e-6 for a, b in allowed):
            return False
        return all(t >= s + l + min_gap or t + ln + min_gap <= s for _, _, s, l in out)

    for r in rows:
        if len(out) >= count:
            break
        tag = f"dòng {r.row} sheet {r.sheet}"
        f = match_clip(r.clip, files)
        if f is None:
            log(f"[WARN] File phương án CID ({tag}): không thấy clip \"{r.clip}\" trong thư mục "
                "ngách — bỏ qua dòng này.")
            continue
        if f in used:
            continue
        if r.scene not in scene_tl:
            log(f"[WARN] File phương án CID ({tag}): không có cảnh / file giọng đọc số {r.scene} "
                "trong project — bỏ qua dòng này.")
            continue
        ln = lengths[f]
        base = int(-(-scene_tl[r.scene] // 1))          # giây nguyên đầu tiên của cảnh
        t = next((base + d for d in sorted(range(-NUDGE, NUDGE + 1), key=lambda d: (abs(d), -d))
                  if ok(base + d, ln)), None)
        if t is None:
            why = ("nằm trong 15% đầu / cuối video" if base < lo or base + ln > hi else
                   "đụng quảng cáo / intro / outro hoặc quá sát clip khác")
            log(f"[WARN] File phương án CID ({tag}): clip {r.clip} ở cảnh {r.scene} {why} — "
                "lấy dòng kế tiếp.")
            continue
        if r.backup:
            log(f"[WARN] Dùng clip dự phòng từ sheet {r.sheet}: {r.clip} (cảnh {r.scene}).")
        used.add(f)
        out.append((r, f, t, ln))
    return sorted(out, key=lambda x: x[2])
