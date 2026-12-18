"""0.10.0: nhạc nền theo chặng và hiệu ứng âm thanh đặt theo file `<tên>_am_thanh.xlsx`.

File do skill chia kịch bản xuất ở chế độ chỉ ảnh, nằm trong folder VIDEO:

* sheet ``AM THANH``: ``scene | until | vi_tri | loai | am_thanh | tu_khoa | muc | nghi | ghi_chu``
  (thêm cột ``file`` nếu muốn chỉ đích danh file âm thanh);
* sheet ``NHAC`` (tùy chọn): ``bai | tu_canh | den_canh | file`` — bài nhạc số mấy nằm dưới
  dải cảnh nào. Không có sheet này thì chặng nhạc suy ra từ các dòng NOI_NHAC / LANG_NHAC /
  NGAT_NHAC (mỗi dòng mở một chặng mới ở cảnh của nó).

Module này THUẦN: chỉ đọc file và tính lịch (giây trên trục nội dung của các ScenePlan được
truyền vào). Đặt lên draft CapCut ở ``capcut_engine.build``, trộn ra mp4 ở ``render.py``.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .models import AUDIO_EXTS

SOUND_EXTS = (".xlsx", ".xlsm")
#: tên file có một trong các cụm này (đã bỏ dấu, viết thường) là file âm thanh theo cảnh
SOUND_PATTERNS = ("am_thanh", "am thanh", "am-thanh", "amthanh")

#: loại dòng nối / ngắt nhạc ở ranh giới chặng → cách nối
TRANSITIONS = {"NOI_NHAC": "NOI", "LANG_NHAC": "LANG", "NGAT_NHAC": "NGAT"}
#: loại dòng là tiếng thật (cần file âm thanh)
EFFECTS = ("CHUYEN", "NHAN", "DAN", "SFX", "NEN")
KINDS = tuple(TRANSITIONS) + EFFECTS
KIND_LABELS = {"NOI_NHAC": "nối nhạc", "LANG_NHAC": "lặng nhạc", "NGAT_NHAC": "ngắt nhạc",
               "CHUYEN": "chuyển cảnh", "NHAN": "nhấn", "DAN": "dẫn", "SFX": "tiếng vật",
               "NEN": "tiếng nền"}
POSITIONS = ("dau", "cuoi")
#: hệ số âm lượng theo cột `muc` (nhân thêm với âm lượng hiệu ứng trong Cài đặt)
LEVELS = {"nhe": 0.35, "vua": 0.6, "ro": 0.9}
#: độ dài tối đa (giây) của một hiệu ứng ngắn theo loại — file dài hơn bị cắt và mờ dần
MAX_LEN = {"CHUYEN": 3.0, "DAN": 4.0, "NHAN": 6.0, "SFX": 6.0}

#: chặng nhạc: tiếng mờ vào ở đầu chặng tuỳ cách nối của chặng trước
FADE_IN_AFTER = {"LANG": 1.0, "NGAT": 0.05}
LANG_FADE = 2.5        # LANG_NHAC: bài trước mờ hết trong chừng này giây, kết thúc đúng ranh giới
NGAT_FADE = 0.12       # NGAT_NHAC: bài trước dừng gọn (mờ cực ngắn để khỏi tiếng "tách")
END_FADE = 4.0         # bài cuối mờ dần trước khi hết video
LOOP_FADE = 1.5        # bài ngắn hơn chặng: lặp lại, hai lượt chồng mờ chừng này giây
NEN_FADE = 1.5         # tiếng nền mờ vào / mờ ra
NEN_LOOP_FADE = 1.0

_COLS = {
    "scene": {"scene", "canh", "cảnh", "so canh", "số cảnh"},
    "until": {"until", "den", "đến", "den canh", "đến cảnh", "toi", "tới"},
    "vi_tri": {"vi_tri", "vi tri", "vị trí", "vitri", "position"},
    "loai": {"loai", "loại", "type", "kind"},
    "am_thanh": {"am_thanh", "am thanh", "âm thanh", "mo ta", "mô tả", "sound"},
    "tu_khoa": {"tu_khoa", "tu khoa", "từ khoá", "từ khóa", "keywords", "keyword"},
    "muc": {"muc", "mức", "level", "volume"},
    "nghi": {"nghi", "nghỉ", "pause", "gap"},
    "file": {"file", "tep", "tệp"},
}
_NHAC_COLS = {
    "bai": {"bai", "bài", "track", "so bai", "số bài"},
    "tu_canh": {"tu_canh", "tu canh", "từ cảnh", "from", "start"},
    "den_canh": {"den_canh", "den canh", "đến cảnh", "to", "end"},
    "file": {"file", "tep", "tệp"},
    "noi": {"noi", "nối", "noi_sang", "nối sang", "transition"},
}


def fold(text: str) -> str:
    """Bỏ dấu tiếng Việt + viết thường (đ → d)."""
    t = unicodedata.normalize("NFD", str(text or "")).replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in t if unicodedata.category(c) != "Mn").lower().strip()


# --------------------------------------------------------------------------- #
# đọc file
# --------------------------------------------------------------------------- #
@dataclass
class SoundRow:
    scene: int
    until: int | None
    vi_tri: str
    loai: str
    am_thanh: str = ""
    tu_khoa: list[str] = field(default_factory=list)
    muc: str = "nhe"
    nghi: str = ""
    file: str = ""
    line: int = 0


@dataclass
class Chang:
    """Một chặng nhạc: bài số `bai` nằm dưới các cảnh first..last (last None = tới cảnh cuối)."""
    bai: int
    first: int
    last: int | None = None
    into: str = ""          # cách nối sang chặng SAU: NOI | LANG | NGAT | END ("" = theo dòng nối)
    file: str = ""


@dataclass
class SoundFile:
    path: Path | None = None
    rows: list[SoundRow] = field(default_factory=list)
    chang: list[Chang] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def effects(self) -> list[SoundRow]:
        return [r for r in self.rows if r.loai in EFFECTS]

    def kinds_by_scene(self) -> dict[int, list[str]]:
        out: dict[int, list[str]] = {}
        for r in self.rows:
            out.setdefault(r.scene, []).append(KIND_LABELS.get(r.loai, r.loai))
        return out


def find_sound_file(input_dir) -> Path | None:
    """File âm thanh trong folder VIDEO: tên có 'am_thanh' (vd `Ten_video_am_thanh.xlsx`)."""
    if not input_dir:
        return None
    d = Path(input_dir)
    if not d.is_dir():
        return None
    found = [f for f in d.iterdir()
             if f.is_file() and f.suffix.lower() in SOUND_EXTS
             and not f.name.startswith(("~$", "."))
             and any(p in fold(f.stem) for p in SOUND_PATTERNS)]
    found.sort(key=lambda f: f.name.lower())
    return found[0] if found else None


def sound_file(s) -> Path | None:
    explicit = getattr(s, "sound_file", None)
    if explicit and Path(explicit).is_file():
        return Path(explicit)
    return find_sound_file(getattr(s, "input_dir", None))


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def read_sheets(path: Path) -> dict[str, list[list[str]]]:
    """{TÊN SHEET (bỏ dấu, in hoa, '_'→' '): các dòng}"""
    from openpyxl import load_workbook
    wb = load_workbook(str(path), read_only=True, data_only=True)
    try:
        out = {}
        for name in wb.sheetnames:
            key = fold(name).replace("_", " ").upper().strip()
            out[key] = [[_cell(v) for v in row] for row in wb[name].iter_rows(values_only=True)]
        return out
    finally:
        wb.close()


def _header(row: list[str], cols: dict[str, set[str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    folded = {k: {fold(n) for n in names} for k, names in cols.items()}
    for i, v in enumerate(row):
        key = fold(v).replace("_", " ")
        for name, names in folded.items():
            if name not in out and (key in names or key.replace(" ", "_") in names
                                    or key in {n.replace("_", " ") for n in names}):
                out[name] = i
    return out


def _int(raw: str) -> int | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        v = float(raw.replace(",", "."))
    except ValueError:
        raise ValueError(f"'{raw}' không phải số cảnh")
    if v != int(v) or v < 1:
        raise ValueError(f"'{raw}' không phải số cảnh")
    return int(v)


def parse_rows(rows: list[list[str]]) -> tuple[list[SoundRow], list[str]]:
    """(các dòng, lỗi) từ sheet AM THANH. Dòng đầu phải là tiêu đề."""
    out: list[SoundRow] = []
    errors: list[str] = []
    if not rows:
        return out, errors
    h = _header(rows[0], _COLS)
    if "scene" not in h or "loai" not in h:
        return out, ["sheet AM THANH thiếu cột scene hoặc loai ở dòng tiêu đề"]

    def get(row, key):
        i = h.get(key)
        return row[i].strip() if i is not None and i < len(row) and row[i] else ""

    for n, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        loai = fold(get(row, "loai")).upper().replace(" ", "_")
        if not loai and not get(row, "scene"):
            continue
        try:
            scene = _int(get(row, "scene"))
            until = _int(get(row, "until"))
        except ValueError as e:
            errors.append(f"dòng {n}: {e}")
            continue
        if scene is None:
            errors.append(f"dòng {n}: thiếu số cảnh")
            continue
        if loai not in KINDS:
            errors.append(f"dòng {n}: loại '{get(row, 'loai')}' không hợp lệ "
                          f"(dùng {', '.join(KINDS)})")
            continue
        vi = fold(get(row, "vi_tri")) or "dau"
        if vi not in POSITIONS:
            errors.append(f"dòng {n}: vi_tri '{get(row, 'vi_tri')}' phải là dau hoặc cuoi")
            continue
        muc = fold(get(row, "muc")) or "nhe"
        if muc not in LEVELS:
            errors.append(f"dòng {n}: muc '{get(row, 'muc')}' phải là nhe, vua hoặc ro")
            continue
        if until is not None and until < scene:
            errors.append(f"dòng {n}: until {until} nhỏ hơn scene {scene}")
            continue
        kws = [k.strip() for k in re.split(r"[;\n]", get(row, "tu_khoa")) if k.strip()]
        out.append(SoundRow(scene, until, vi, loai, get(row, "am_thanh"), kws, muc,
                            get(row, "nghi"), get(row, "file"), n))
    out.sort(key=lambda r: (r.scene, 0 if r.vi_tri == "dau" else 1, r.line))
    return out, errors


def parse_nhac(rows: list[list[str]]) -> tuple[list[Chang], list[str]]:
    out: list[Chang] = []
    errors: list[str] = []
    if not rows:
        return out, errors
    h = _header(rows[0], _NHAC_COLS)
    if "tu_canh" not in h:
        return out, ["sheet NHAC thiếu cột tu_canh"]

    def get(row, key):
        i = h.get(key)
        return row[i].strip() if i is not None and i < len(row) and row[i] else ""

    for n, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        try:
            first = _int(get(row, "tu_canh"))
            last = _int(get(row, "den_canh"))
            bai = _int(get(row, "bai"))
        except ValueError as e:
            errors.append(f"NHAC dòng {n}: {e}")
            continue
        if first is None:
            continue
        noi = fold(get(row, "noi")).upper().replace("_NHAC", "")
        out.append(Chang(bai or len(out) + 1, first, last,
                         noi if noi in ("NOI", "LANG", "NGAT", "END") else "", get(row, "file")))
    out.sort(key=lambda c: c.first)
    return out, errors


def derive_chang(rows: list[SoundRow], nhac: list[Chang], first_scene: int = 1) -> list[Chang]:
    """Danh sách chặng nhạc. Có sheet NHAC thì theo sheet; không thì mỗi dòng nối/ngắt nhạc
    mở một chặng mới. Cách nối sang chặng sau lấy từ dòng NOI/LANG/NGAT_NHAC ở cảnh đầu của
    chặng sau (sheet NHAC ghi cột noi thì cột đó thắng)."""
    trans = {r.scene: TRANSITIONS[r.loai] for r in rows if r.loai in TRANSITIONS}
    if nhac:
        chang = [Chang(c.bai, c.first, c.last, c.into, c.file) for c in nhac]
    else:
        starts = sorted({first_scene, *trans})
        chang = [Chang(i + 1, a) for i, a in enumerate(starts)]
    for i, c in enumerate(chang):
        if i + 1 < len(chang):
            nxt = chang[i + 1]
            if c.last is None or c.last >= nxt.first:
                c.last = nxt.first - 1
            if not c.into or c.into == "END":
                c.into = trans.get(nxt.first, "NOI")
        else:
            c.into = "END"
    return chang


def load_sound_file(path: Path) -> SoundFile:
    sf = SoundFile(path=Path(path))
    try:
        sheets = read_sheets(Path(path))
    except Exception as e:
        sf.errors.append(f"không đọc được file: {e}")
        return sf
    am = next((v for k, v in sheets.items() if k in ("AM THANH", "AMTHANH", "SOUND")), None)
    if am is None:
        am = next((v for k, v in sheets.items() if k not in ("NHAC", "HUONG DAN")), [])
    sf.rows, errs = parse_rows(am)
    sf.errors += errs
    nhac, errs = parse_nhac(sheets.get("NHAC", []))
    sf.errors += errs
    sf.chang = derive_chang(sf.rows, nhac)
    return sf


def check(sf: SoundFile, scenes: list[int]) -> tuple[list[str], list[str]]:
    """(lỗi, cảnh báo) so với danh sách cảnh của project."""
    errors, warns = [], []
    have = set(scenes)
    for r in sf.rows:
        for n in (r.scene, r.until):
            if n is not None and n not in have:
                errors.append(f"dòng {r.line}: không có cảnh số {n} "
                              f"(project có cảnh {min(scenes)}–{max(scenes)})" if scenes
                              else f"dòng {r.line}: không có cảnh số {n}")
                break
    for c in sf.chang:
        if c.first not in have:
            errors.append(f"chặng nhạc bài {c.bai}: không có cảnh số {c.first}")
    if sf.rows and not any(r.loai in TRANSITIONS for r in sf.rows) and len(sf.chang) <= 1:
        warns.append("không có dòng NOI_NHAC / LANG_NHAC / NGAT_NHAC nào → cả video là một chặng nhạc")
    return errors, warns


def gap_overrides(sf: SoundFile, scenes: list[int]) -> dict[str, str]:
    """{số cảnh: mức nghỉ} từ cột `nghi`. Dòng nối / ngắt nhạc (đặt ở đầu cảnh mở chặng mới)
    áp mức nghỉ cho CẢNH NGAY TRƯỚC — khoảng lặng nằm đúng chỗ đổi nhạc. Các dòng khác áp cho
    chính cảnh của dòng (khoảng nghỉ sau cảnh đó)."""
    order = sorted(scenes)
    prev = {b: a for a, b in zip(order, order[1:])}
    out: dict[str, str] = {}
    for r in sf.rows:
        raw = (r.nghi or "").strip()
        if not raw:
            continue
        target = r.scene
        if r.loai in TRANSITIONS and r.vi_tri == "dau":
            target = prev.get(r.scene)
            if target is None:
                continue
        out[str(target)] = raw
    return out


# --------------------------------------------------------------------------- #
# tìm file nhạc và file hiệu ứng
# --------------------------------------------------------------------------- #
def _audio_files(folder: Path, recursive: bool) -> list[Path]:
    if not folder or not Path(folder).is_dir():
        return []
    it = Path(folder).rglob("*") if recursive else Path(folder).iterdir()
    return [f for f in it if f.is_file() and f.suffix.lower() in AUDIO_EXTS
            and not f.name.startswith(("~$", "."))]


def music_dir(s) -> Path | None:
    """Folder nhạc theo chặng: ô Cài đặt, không có thì folder Music / Nhac trong folder VIDEO."""
    raw = getattr(s, "sound_music_dir", None)
    if raw and Path(raw).is_dir():
        return Path(raw)
    base = getattr(s, "input_dir", None)
    if base and Path(base).is_dir():
        for name in ("Music", "music", "Nhac", "nhac", "Nhạc", "BGM"):
            if (Path(base) / name).is_dir():
                return Path(base) / name
    return None


def music_files(folder: Path | None) -> list[Path]:
    from .media import natural_key
    return sorted(_audio_files(folder, False), key=lambda f: natural_key(f.name)) if folder else []


def map_music(chang: list[Chang], files: list[Path], folder: Path | None = None) -> dict[int, Path]:
    """{số bài: file}. Thứ tự ưu tiên: cột file của sheet NHAC → số đầu tiên trong tên file
    (001.mp3, bai 3.wav…) → thứ tự file trong folder."""
    out: dict[int, Path] = {}
    by_num: dict[int, Path] = {}
    for f in files:
        m = re.search(r"\d+", f.stem)
        if m and int(m.group()) not in by_num:
            by_num[int(m.group())] = f
    for i, c in enumerate(chang):
        if c.file:
            p = Path(c.file)
            if not p.is_absolute() and folder:
                p = Path(folder) / c.file
            if p.is_file():
                out[c.bai] = p
                continue
        if c.bai in by_num:
            out[c.bai] = by_num[c.bai]
        elif not by_num and i < len(files):
            out[c.bai] = files[i]
    return out


def sfx_dirs(s) -> list[Path]:
    """Nơi tìm file hiệu ứng, theo thứ tự: ô Cài đặt → SFX trong folder VIDEO → SFX trong
    folder KÊNH → kho SFX của tool."""
    out: list[Path] = []
    for p in (getattr(s, "sound_sfx_dir", None),
              Path(s.input_dir) / "SFX" if getattr(s, "input_dir", None) else None,
              Path(s.channel_dir) / "SFX" if getattr(s, "channel_dir", None) else None,
              getattr(s, "sfx_library_dir", None)):
        if p and Path(p).is_dir() and Path(p).resolve() not in [q.resolve() for q in out]:
            out.append(Path(p))
    return out


_STOP = {"a", "an", "the", "of", "and", "sound", "sounds", "effect", "effects", "sfx", "fx",
         "free", "hd", "loop"}


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", fold(text)) if t and t not in _STOP]


class SfxIndex:
    """Danh sách file hiệu ứng và chữ trong tên file — để khớp với cột tu_khoa."""

    def __init__(self, dirs: list[Path]):
        self.files: list[tuple[Path, set[str]]] = []
        seen = set()
        for d in dirs:
            for f in sorted(_audio_files(d, True), key=lambda p: str(p).lower()):
                key = str(f.resolve()).lower()
                if key in seen:
                    continue
                seen.add(key)
                toks = set(_tokens(f.stem)) | set(_tokens(f.parent.name))
                self.files.append((f, toks))

    def __len__(self):
        return len(self.files)

    def find(self, row: SoundRow) -> Path | None:
        """File hợp nhất với dòng: cột file (nếu có) → cụm từ khoá khớp đủ chữ → khớp
        nhiều chữ nhất (≥ 60 % chữ của cụm). Nhiều file ngang điểm: chọn theo số cảnh để
        hai dòng cùng từ khoá không luôn ra cùng một tiếng."""
        if row.file:
            p = Path(row.file)
            if p.is_file():
                return p
            for f, _ in self.files:
                if f.name.lower() == p.name.lower() or f.stem.lower() == p.stem.lower():
                    return f
        best: list[tuple[float, int, Path]] = []
        for rank, phrase in enumerate(row.tu_khoa):
            words = _tokens(phrase)
            if not words:
                continue
            for f, toks in self.files:
                hit = sum(1 for w in words if w in toks or (len(w) > 4 and w.rstrip("s") in toks))
                score = hit / len(words)
                if score >= 0.6:
                    best.append((score, -rank, f))
        if not best:
            return None
        top = max((b[0], b[1]) for b in best)
        ties = sorted({b[2] for b in best if (b[0], b[1]) == top}, key=lambda p: str(p).lower())
        return ties[row.scene % len(ties)]


# --------------------------------------------------------------------------- #
# lập lịch
# --------------------------------------------------------------------------- #
@dataclass
class AudioEvent:
    kind: str          # nhac | sfx | nen
    path: Path
    start: float       # giây trên trục của plan được truyền vào
    length: float
    volume: float
    fade_in: float = 0.0
    fade_out: float = 0.0
    label: str = ""
    scene: int = 0

    @property
    def end(self) -> float:
        return self.start + self.length


@dataclass
class SoundSchedule:
    events: list[AudioEvent] = field(default_factory=list)
    music_used: int = 0
    music_total: int = 0
    music_missing: list[int] = field(default_factory=list)
    sfx_found: int = 0
    sfx_missing: list[SoundRow] = field(default_factory=list)

    @property
    def has_music(self) -> bool:
        return any(e.kind == "nhac" for e in self.events)

    def summary(self) -> str:
        n_sfx = sum(e.kind == "sfx" for e in self.events)
        n_nen = len({(e.scene, e.label) for e in self.events if e.kind == "nen"})
        txt = f"{self.music_used}/{self.music_total} bài nhạc theo chặng"
        txt += f" · {n_sfx} hiệu ứng · {n_nen} tiếng nền"
        if self.sfx_missing:
            txt += f" · {len(self.sfx_missing)} dòng chưa có file"
        return txt


def _loop(kind, path, dur, start, end, volume, fi, fo, loop_fade, label, scene) -> list[AudioEvent]:
    """Phủ [start, end) bằng file dài `dur` giây: ngắn hơn thì lặp, hai lượt chồng mờ."""
    out: list[AudioEvent] = []
    if dur <= 0.05 or end - start <= 0.02:
        return out
    lf = min(loop_fade, dur / 4)
    cursor = start
    guard = 0
    while cursor < end - 0.02 and guard < 500:
        ln = min(dur, end - cursor)
        last = cursor + ln >= end - 1e-6
        out.append(AudioEvent(kind, path, cursor, ln, volume,
                              fi if not out else lf, fo if last else lf, label, scene))
        if last:
            break
        cursor += ln - lf
        guard += 1
    return out


def schedule(sf: SoundFile, plan, music: dict[int, Path], sfx: SfxIndex, *, music_vol: float,
             sfx_vol: float, crossfade: float, dur_of) -> SoundSchedule:
    """Lịch phát nhạc và hiệu ứng. `plan` = các ScenePlan (đã có start/audio_end/end trên
    cùng một trục); `dur_of(path)` = độ dài dùng được của file âm thanh."""
    out = SoundSchedule()
    if not plan:
        return out
    by_num = {p.number: p for p in plan}
    nums = [p.number for p in plan]
    prev = {b: a for a, b in zip(nums, nums[1:])}
    total = plan[-1].end
    xf = max(0.0, float(crossfade))

    # ---- nhạc theo chặng ------------------------------------------------- #
    chang = [c for c in sf.chang if c.first in by_num]
    out.music_total = len(chang)
    starts = [by_num[c.first].start for c in chang]
    for k, c in enumerate(chang):
        path = music.get(c.bai)
        if path is None:
            out.music_missing.append(c.bai)
            continue
        try:
            d = float(dur_of(path))
        except Exception:
            out.music_missing.append(c.bai)
            continue
        t0 = starts[k]
        window = starts[k + 1] if k + 1 < len(chang) else total
        into = c.into if k + 1 < len(chang) else "END"
        if into == "NOI":
            end, fo = min(total, window + xf), xf
        elif into == "LANG":
            end, fo = window, LANG_FADE
        elif into == "NGAT":
            before = by_num.get(prev.get(chang[k + 1].first))
            end = min(window, (before.audio_end + 0.05) if before else window)
            fo = NGAT_FADE
        else:
            end, fo = total, END_FADE
        before_into = chang[k - 1].into if k > 0 else "LANG"
        fi = xf if before_into == "NOI" else FADE_IN_AFTER.get(before_into, 1.0)
        if end - t0 <= 0.05:
            continue
        fo = min(fo, (end - t0) / 2)
        out.events += _loop("nhac", path, d, t0, end, music_vol, fi, fo, LOOP_FADE,
                            f"bài {c.bai:03d}", c.first)
        out.music_used += 1

    # ---- hiệu ứng và tiếng nền ------------------------------------------ #
    for r in sf.effects:
        p = by_num.get(r.scene)
        if p is None:
            continue
        path = sfx.find(r)
        if path is None:
            out.sfx_missing.append(r)
            continue
        try:
            d = float(dur_of(path))
        except Exception:
            out.sfx_missing.append(r)
            continue
        out.sfx_found += 1
        vol = LEVELS.get(r.muc, LEVELS["nhe"]) * float(sfx_vol)
        label = r.am_thanh or r.loai
        if r.loai == "NEN":
            last = by_num.get(r.until) if r.until else p
            t1 = (last or p).end
            t0 = p.audio_end if r.vi_tri == "cuoi" else p.start
            fade = min(NEN_FADE, max(0.05, (t1 - t0) / 4))
            out.events += _loop("nen", path, d, t0, min(t1, total), vol, fade, fade,
                                NEN_LOOP_FADE, label, r.scene)
            continue
        ln = min(d, MAX_LEN.get(r.loai, 6.0))
        if r.vi_tri == "cuoi":
            t0 = max(p.start, p.end - ln) if r.loai == "DAN" else p.audio_end
        else:
            t0 = p.start
        ln = min(ln, max(0.0, total - t0))
        if ln <= 0.05:
            continue
        fo = min(0.3, ln / 3) if ln < d - 1e-3 else min(0.08, ln / 4)
        out.events.append(AudioEvent("sfx", path, t0, ln, vol, 0.02, fo, label, r.scene))
    out.events.sort(key=lambda e: (e.start, e.kind))
    return out


def assign_tracks(events: list[AudioEvent]) -> list[tuple[AudioEvent, int]]:
    """Mỗi sự kiện một số track (0, 1, 2…) trong nhóm cùng loại, để hai tiếng chồng giờ
    không nằm cùng một track (pycapcut báo SegmentOverlap)."""
    ends: dict[str, list[float]] = {}
    out: list[tuple[AudioEvent, int]] = []
    for e in sorted(events, key=lambda e: (e.start, e.kind)):
        lanes = ends.setdefault(e.kind, [])
        for i, t in enumerate(lanes):
            if t <= e.start - 1e-3:   # chừa 1 ms: pycapcut làm tròn µs từng đầu mút
                lanes[i] = e.end
                out.append((e, i))
                break
        else:
            lanes.append(e.end)
            out.append((e, len(lanes) - 1))
    return out


def prepare(s, plan, dur_of, log=print) -> SoundSchedule | None:
    """Đọc file + lập lịch cho `plan`. None khi tắt hoặc không có file."""
    if not getattr(s, "enable_sound_plan", False):
        return None
    path = sound_file(s)
    if not path:
        log("[WARN] Đã bật nhạc & âm thanh theo file nhưng không thấy file *_am_thanh.xlsx "
            "trong folder VIDEO → dùng nhạc nền như thường.")
        return None
    sf = load_sound_file(path)
    for e in sf.errors:
        log(f"[WARN] Âm thanh ({path.name}): {e}")
    folder = music_dir(s)
    music = map_music(sf.chang, music_files(folder), folder)
    idx = SfxIndex(sfx_dirs(s))
    sch = schedule(sf, plan, music, idx,
                   music_vol=float(getattr(s, "sound_music_vol", 0.18)),
                   sfx_vol=float(getattr(s, "sound_sfx_vol", 1.0)),
                   crossfade=float(getattr(s, "sound_crossfade", 2.0)), dur_of=dur_of)
    log(f"[BUILD] Âm thanh theo file {path.name}: {sch.summary()}")
    if sch.music_missing:
        where = folder if folder else "folder Music trong folder VIDEO"
        log(f"[WARN] Âm thanh: chưa có file nhạc cho bài "
            + ", ".join(f"{b:03d}" for b in sch.music_missing[:20]) + f" (tìm trong {where})")
    for r in sch.sfx_missing[:15]:
        log(f"[WARN] Âm thanh cảnh {r.scene:04d} ({r.loai}): không tìm thấy file khớp "
            f"'{'; '.join(r.tu_khoa) or r.am_thanh}'")
    if len(sch.sfx_missing) > 15:
        log(f"[WARN] Âm thanh: còn {len(sch.sfx_missing) - 15} dòng khác chưa có file")
    return sch
