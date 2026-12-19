"""Chọn clip CID HỢP NGỮ CẢNH (quy chuẩn UZU v2.8, quy tắc 4) — 0.10.3.

Luật mới: clip CID phải khớp bối cảnh đoạn video (hoặc có 1–2 câu dẫn nhắc tới hình
ảnh của clip), và tránh ±30 giây quanh lời thoại nhạy cảm chính sách. Tool không hiểu
nghĩa câu, nhưng tên clip trong kho rất mô tả ("Exploring the majestic Cologne
Cathedral", "Person finds comfort in a pink Bible"…), nên:

* rút từ khoá từ tên clip (bỏ mã CSxxxxx và từ rỗng) + từ đồng nghĩa Anh / Tây Ban Nha /
  Việt cho các chủ đề hay gặp trong kho;
* với mỗi chỗ có thể đặt, xem lời thoại của các cảnh quanh đó (±15 s): clip nào có từ
  khoá xuất hiện thì được điểm cao;
* trừ điểm nặng khi trong ±30 s có từ nhạy cảm chính sách (giết, máu, tự tử…);
* mỗi phần ba của khoảng giữa video (bỏ 15 % đầu/cuối) đặt một clip, chọn cặp (clip,
  chỗ) điểm cao nhất; không khớp được gì thì vẫn rải đều như cũ.

Kết quả chỉ là gợi ý có căn cứ: tool ghi rõ từ khoá đã khớp, đoạn lời thoại quanh chỗ
chèn, và cảnh báo khi chưa khớp để người dùng thêm câu dẫn hoặc đổi clip.
Thuần (không I/O), dễ kiểm.
"""
from __future__ import annotations

import bisect
import re
import unicodedata
from dataclasses import dataclass, field

#: khoảng lời thoại xét khớp ngữ cảnh quanh clip, và vùng tránh lời nhạy cảm (giây)
CONTEXT_PAD = 15.0
SENSITIVE_PAD = 30.0

STOP = set("""
a an the of in on at to for from by with and or but into onto over under through during
its it is are was were be been being this that these those his her their our your my
very vast unique majestic historic historical beautiful old new sunny day night view
people person persons man men woman women someone they them he she we you i
exploring explore explores discovering discover discovers finds find found riding ride
walk walks walking await awaits awaiting tour touring inside outside interior exterior
pov year years built
el la los las un una unos unas de del y o en con por para al se su sus es son
và của là có những các một trong với cho người đã được
""".split())

#: từ đồng nghĩa (khoá tiếng Anh) — Tây Ban Nha / Việt; cụm nhiều chữ được.
SYN: dict[str, tuple[str, ...]] = {
    "church": ("churches", "iglesia", "templo", "nhà thờ", "giáo đường", "chapel"),
    "cathedral": ("catedral", "nhà thờ chính tòa", "thánh đường", "church", "iglesia"),
    "chapel": ("capilla", "nhà nguyện", "church"),
    "methodist": ("metodista", "giám lý"),
    "priest": ("priests", "sacerdote", "cura", "linh mục", "thầy tế lễ", "tư tế"),
    "bless": ("blessing", "blessed", "bendición", "bendecir", "ban phước", "phước lành"),
    "holy": ("santo", "santa", "sagrado", "thánh"),
    "water": ("agua", "nước"),
    "communion": ("comunión", "eucaristía", "rước lễ", "tiệc thánh", "bread", "pan"),
    "ceremony": ("ceremonia", "ritual", "nghi lễ", "lễ"),
    "cross": ("crucifix", "cruz", "crucifijo", "thập giá", "thập tự"),
    "jesus": ("christ", "jesús", "cristo", "giê-xu", "giê-su", "chúa giê-xu"),
    "rosary": ("rosario", "chuỗi mân côi", "tràng hạt", "prayer", "oración"),
    "shrine": ("santuario", "altar", "bàn thờ", "điện thờ"),
    "bible": ("scripture", "scriptures", "biblia", "escritura", "kinh thánh", "lời chúa"),
    "book": ("libro", "sách", "scroll", "pergamino", "cuộn sách"),
    "comfort": ("consolation", "consuelo", "an ủi", "peace", "paz", "bình an"),
    "candles": ("candle", "vela", "velas", "nến", "đèn", "lamp", "lámpara"),
    "gothic": ("gótico", "gô-tích"),
    "desert": ("wilderness", "desierto", "sa mạc", "đồng vắng", "hoang mạc"),
    "dunes": ("dune", "dunas", "đụn cát", "sand", "arena", "cát"),
    "sunset": ("atardecer", "ocaso", "hoàng hôn", "dusk"),
    "camel": ("camels", "camello", "lạc đà"),
    "horse": ("horses", "caballo", "ngựa"),
    "moroccan": ("morocco", "marruecos", "ma-rốc", "nomad", "nómada"),
    "ruins": ("ruin", "ruinas", "tàn tích", "phế tích", "ancient", "antiguo", "cổ xưa"),
    "storm": ("tormenta", "tempestad", "bão", "giông"),
    "lightning": ("rayo", "relámpago", "sấm sét", "sét", "thunder", "trueno"),
    "courtyard": ("patio", "sân", "atrio", "court"),
    "mountains": ("mountain", "montaña", "montañas", "núi", "đồi"),
    "rome": ("roma", "rô-ma", "la mã", "roman", "romano"),
    "cologne": ("colonia", "köln", "koln", "cô-lô-nhơ"),
    "spain": ("españa", "tây ban nha", "bilbao"),
    "ukrainian": ("ukraine", "ucrania", "ucraniano", "u-crai-na"),
    "etiquette": ("manners", "modales", "phép lịch sự", "lễ nghi"),
    "abandoned": ("abandonado", "bỏ hoang", "hoang phế"),
    "children": ("child", "niños", "niño", "trẻ em", "con trẻ"),
}

#: lời nhạy cảm chính sách (bạo lực, tự hại, ma tuý, tình dục…) — Anh / TBN / Việt
SENSITIVE = (
    "kill", "killed", "killing", "murder", "murdered", "slaughter", "massacre", "genocide",
    "rape", "raped", "suicide", "torture", "tortured", "behead", "beheaded", "terrorist",
    "terrorism", "bomb", "gun", "guns", "shooting", "drug", "drugs", "cocaine", "heroin",
    "sex", "sexual", "naked", "nude", "porn", "abuse", "abused", "violence", "violent",
    "blood", "bloody", "gore", "corpse", "corpses", "self-harm", "overdose",
    "matar", "asesinato", "asesinar", "masacre", "violación", "violar", "suicidio",
    "tortura", "decapitar", "terrorista", "bomba", "droga", "drogas", "sexo", "sexual",
    "desnudo", "abuso", "violencia", "sangre", "cadáver",
    "giết", "sát hại", "thảm sát", "hiếp", "cưỡng hiếp", "tự tử", "tự sát", "tra tấn",
    "chặt đầu", "khủng bố", "bom", "súng", "ma túy", "tình dục", "khỏa thân", "bạo lực",
    "máu", "xác chết",
)


def norm(text: str) -> str:
    return unicodedata.normalize("NFC", str(text)).lower()


def _pattern(words) -> re.Pattern:
    alts = sorted({re.escape(norm(w)) for w in words if w}, key=len, reverse=True)
    # \b không hiểu dấu tiếng Việt trọn vẹn → ranh giới = không phải chữ/số
    return re.compile(r"(?<![\w])(" + "|".join(alts) + r")(?:s|es)?(?![\w])", re.UNICODE)


_SENS = _pattern(SENSITIVE)


def title_keywords(title: str) -> dict[str, set[str]]:
    """{từ khoá gốc: mọi dạng để dò} rút từ tên clip (bỏ mã đầu "CS00960 (394) -")."""
    t = re.sub(r"^\s*[A-Za-z]{1,4}[\w-]*\d[\w-]*\s*(\(\s*\d+\s*\))?\s*[-–—]?\s*", "", str(title))
    out: dict[str, set[str]] = {}
    for w in re.findall(r"[^\W\d_]+", norm(t)):
        if len(w) < 3 or w in STOP:
            continue
        forms = {w}
        if w in SYN:
            forms |= {norm(x) for x in SYN[w]}
        for k, vs in SYN.items():          # "candle" → khoá "candles"
            if w in {norm(v) for v in vs}:
                forms |= {k} | {norm(v) for v in vs}
        out[w] = forms
    return out


@dataclass
class Scene:
    start: float      # trục timeline
    end: float
    text: str


@dataclass
class Pick:
    index: int                  # chỉ số clip trong danh sách đầu vào
    start: int                  # giây nguyên, trục timeline
    matched: list[str] = field(default_factory=list)
    sensitive: list[str] = field(default_factory=list)
    context: str = ""


class Narration:
    """Lời thoại theo timeline + bảng tra từ khoá cho từng cảnh."""

    def __init__(self, scenes: list[Scene], vocab: dict[str, set[str]]):
        self.scenes = sorted(scenes, key=lambda x: x.start)
        self.starts = [x.start for x in self.scenes]
        self.ends = [x.end for x in self.scenes]
        pats = {k: _pattern(forms) for k, forms in vocab.items()}
        self.keys: list[set[str]] = []
        self.sens: list[list[str]] = []
        for sc in self.scenes:
            txt = norm(sc.text)
            self.keys.append({k for k, p in pats.items() if p.search(txt)})
            self.sens.append([m.group(1) for m in _SENS.finditer(txt)])

    def _idx(self, a: float, b: float) -> range:
        """Cảnh giao [a, b]."""
        i = max(0, bisect.bisect_right(self.starts, b) - 1)
        lo = bisect.bisect_left(self.ends, a)
        return range(lo, i + 1)

    def keys_in(self, a: float, b: float) -> set[str]:
        out: set[str] = set()
        for i in self._idx(a, b):
            out |= self.keys[i]
        return out

    def sens_in(self, a: float, b: float) -> list[str]:
        out: list[str] = []
        for i in self._idx(a, b):
            out += self.sens[i]
        return out

    def text_in(self, a: float, b: float, limit: int = 220) -> str:
        t = " ".join(self.scenes[i].text.strip() for i in self._idx(a, b)).strip()
        t = re.sub(r"\s+", " ", t)
        return t if len(t) <= limit else t[:limit - 1].rstrip() + "…"


def place(titles: list[str], lengths: list[int], n: int, narration: Narration,
          allowed: list[tuple[float, float]], lo: int, hi: int, min_gap: int,
          order: list[int]) -> list[Pick]:
    """Chọn n clip (trong `titles`) + chỗ đặt, ưu tiên khớp ngữ cảnh.

    `order` = thứ tự ưu tiên khi hoà điểm (đã xáo ngẫu nhiên ở ngoài). Trả [] nếu không
    xếp được."""
    kw = [title_keywords(t) for t in titles]
    rank = {ci: r for r, ci in enumerate(order)}

    def fits(t: int, ln: int) -> bool:
        return t >= lo and t + ln <= hi and any(a - 1e-6 <= t and t + ln <= b + 1e-6
                                                 for a, b in allowed)

    picks: list[Pick] = []
    used: set[int] = set()
    prev_end = -10 ** 9
    for slot in range(n):
        rest_min = (n - 1 - slot) * (min_gap + min(lengths))
        best = None
        for ci in order:
            if ci in used:
                continue
            ln = lengths[ci]
            earliest = max(lo, prev_end + min_gap)
            latest = hi - rest_min - ln
            s_lo = int(lo + (hi - lo) * slot / n)
            s_hi = int(lo + (hi - lo) * (slot + 1) / n) - ln
            a, b = max(earliest, s_lo), min(latest, s_hi)
            if a > b:
                a, b = earliest, latest
            if a > b:
                continue
            center = (s_lo + s_hi) / 2.0
            step = 1 if b - a <= 400 else 2
            for t in range(a, b + 1, step):
                if not fits(t, ln):
                    continue
                ks = set(kw[ci])
                direct = narration.keys_in(t, t + ln) & ks          # đúng lúc clip hiện
                keys = narration.keys_in(t - CONTEXT_PAD, t + ln + CONTEXT_PAD) & ks
                sens = narration.sens_in(t - SENSITIVE_PAD, t + ln + SENSITIVE_PAD)
                score = (10.0 * len(direct) + 4.0 * len(keys - direct)
                         - 25.0 * min(len(sens), 3)
                         - 2.0 * abs(t - center) / max(1.0, hi - lo) - 0.001 * rank[ci])
                if best is None or score > best[0]:
                    best = (score, ci, t, sorted(keys), sens)
        if best is None:
            return []
        _, ci, t, keys, sens = best
        used.add(ci)
        prev_end = t + lengths[ci]
        picks.append(Pick(ci, t, keys, sorted(set(sens)),
                          narration.text_in(t - 8, t + lengths[ci] + 8)))
    return picks
