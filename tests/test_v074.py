"""0.7.4: hộp nền không che chữ khi hai đồ họa cùng lúc; chữ trích dẫn hiện trước giọng đọc."""
from __future__ import annotations

import json

import pytest

from capcut_draft_studio import motion as mo
from capcut_draft_studio import overlays as ov
from capcut_draft_studio.capcut_engine import OVERLAY_LAYER, overlay_index
from capcut_draft_studio.models import Settings

from test_v062 import _plan, _words


# --------------------------------------------------------------------------- #
# thứ tự track trong draft
# --------------------------------------------------------------------------- #
def test_overlay_index_is_layer_major():
    """Mọi track của lớp sau nằm trên mọi track của lớp trước, dù mở bao nhiêu track."""
    for lo, hi in zip(ov.LAYERS, ov.LAYERS[1:]):
        for a in range(12):
            for b in range(12):
                assert overlay_index(hi, a) > overlay_index(lo, b), (lo, a, hi, b)
    assert overlay_index("frame", 0) == OVERLAY_LAYER           # vẫn trên claim/logo/QR
    assert overlay_index("stamp", 999) < 10000                   # dưới track hiệu ứng của CapCut


def _render_index(d, prefix):
    out = []
    for t in d["tracks"]:
        if t["name"].startswith(prefix):
            out += [seg["render_index"] for seg in t["segments"]]
    return out


def test_real_draft_second_graphic_box_stays_under_text(tmp_path, monkeypatch):
    """Lỗi người dùng gặp: PLACE 'NEBO' + TITLE cùng cảnh, STAT '120' + QUOTE cùng cảnh →
    hộp của đồ họa thứ hai sang chu_main_2 và che mờ chữ của chính nó."""
    from test_v059 import _project, _real_pycapcut
    _real_pycapcut(monkeypatch)      # test_engine_mock để lại pycapcut giả trong sys.modules
    from test_v060 import _write_csv
    from capcut_draft_studio.capcut_engine import build
    from capcut_draft_studio.media import scan_assets, validate
    _project(tmp_path, n=3, sec=6.0)
    _write_csv(tmp_path / "overlay.csv", [
        ["scene", "type", "text", "sub", "label", "until"],
        ["1", "PLACE", "Nebo", "Jordan today", "", ""],
        ["1", "TITLE", "The last climb", "Deuteronomy 34", "", ""],
        ["2", "STAT", "120", "years old", "", ""],
        ["2", "QUOTE", "his eye was not dim, nor his natural force abated", "Deut 34:7", "", ""]])
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="d",
                 capcut_drafts=tmp_path / "drafts", register_root_meta=False, gap_mode="fixed",
                 enable_claim=False, enable_subtitles=False, enable_bgm=False, overlay_sync=False)
    assets = scan_assets(s, lambda m: None)
    plan = validate(s, assets, lambda m: None)
    d = json.loads((build(s, assets, plan, lambda m: None) / "draft_content.json")
                   .read_text(encoding="utf-8"))
    names = {t["name"] for t in d["tracks"]}
    assert "chu_main_2" in names                     # đúng tình huống: hộp thứ hai sang track 2
    main = _render_index(d, "chu_main")
    text = _render_index(d, "chu_text")
    assert main and text
    assert max(main) < min(text), (sorted(set(main)), sorted(set(text)))


# --------------------------------------------------------------------------- #
# chữ trích dẫn hiện trước giọng đọc
# --------------------------------------------------------------------------- #
QUOTE = "They shall not be able to behold the face of the holy"


def _quote(lead=None, at=6, typewriter=True):
    plan = _plan(2, dur=12.0)
    pre = " ".join("so then and here it says".split()[:at])
    words = {1: _words((pre + " " if pre else "") + QUOTE + " and that is all", step=0.4)}
    items, _ = ov.parse_overlay_rows([["1", "QUOTE", QUOTE, "1 Enoch 38:4"]])
    st = ov.OverlayStyle(typewriter=typewriter) if lead is None else \
        ov.OverlayStyle(typewriter=typewriter, quote_lead=lead)
    return plan, ov.schedule(items, plan, st, lambda m: None, words=words)


def test_default_quote_lead_is_three_quarters_of_a_second():
    assert ov.OverlayStyle().quote_lead == pytest.approx(0.75)
    assert Settings.__dataclass_fields__["overlay_quote_lead"].default == pytest.approx(0.75)


@pytest.mark.parametrize("lead", [0.5, 0.75, 1.0])
def test_each_quote_word_appears_lead_seconds_before_it_is_spoken(lead):
    plan, pls = _quote(lead)
    box = next(p for p in pls if p.frame.part == "box")
    text = sorted([p for p in pls if p.frame.part == "text"], key=lambda p: p.start)
    first = plan[0].start + 6 * 0.4
    typed = [p for p in text if p.frame.chars]
    assert typed[0].start == pytest.approx(first - lead, abs=0.04)
    assert box.start + mo.get("pop").din <= typed[0].start + 1e-6      # hộp hiện xong trước
    toks = QUOTE.split()
    offs = [len(" ".join(toks[:i])) + (1 if i else 0) for i in range(len(toks))]
    for p in text:
        c = p.frame.chars if p.frame.chars is not None else len(QUOTE)
        if c == 0:
            continue
        wi = max(i for i, o in enumerate(offs) if o < c)
        spoken = plan[0].start + (6 + wi) * 0.4
        assert p.start <= spoken - lead + 0.4 + 1e-6          # sớm hơn tiếng đọc ~lead giây
        assert p.start >= spoken - lead - 1e-6
    for a, b in zip(text, text[1:]):                          # chuỗi ảnh vẫn nối liền
        assert ov.us_span(a.start, a.length)[1] == ov.us_span(b.start, b.length)[0]


def test_quote_at_scene_start_never_types_before_box_or_scene():
    plan, pls = _quote(1.0, at=0)                              # trích dẫn đọc ngay đầu cảnh
    box = next(p for p in pls if p.frame.part == "box")
    typed = sorted([p for p in pls if p.frame.part == "text" and p.frame.chars],
                   key=lambda p: p.start)
    assert box.start == pytest.approx(plan[0].start)
    assert typed[0].start >= box.start + mo.get("pop").din - 1e-6


def test_typewriter_off_whole_quote_also_shows_earlier():
    plan, pls = _quote(0.75, typewriter=False)
    first = plan[0].start + 6 * 0.4
    (q,) = pls
    assert q.start == pytest.approx(first - ov._vis("QUOTE") - 0.75, abs=1e-6)


def test_note_keeps_its_old_short_lead():
    plan = _plan(2, dur=12.0)
    body = "The scribes copied every letter by hand"
    words = {1: _words("and it says " + body + " and that is all", step=0.4)}
    items, _ = ov.parse_overlay_rows([["1", "NOTE", body, "Ref"]])
    pls = ov.schedule(items, plan, ov.OverlayStyle(quote_lead=1.0), lambda m: None, words=words)
    typed = sorted([p for p in pls if p.frame.part == "text" and p.frame.chars],
                   key=lambda p: p.start)
    assert typed[0].start == pytest.approx(plan[0].start + 1.2 - ov.TYPE_LEAD, abs=0.04)


def test_quote_lead_setting_persisted_and_clamped():
    from capcut_draft_studio import config
    from capcut_draft_studio.ui.app import STR_DEFAULTS
    assert "overlay_quote_lead" in config.DEFAULT_CHANNEL_KEYS
    assert STR_DEFAULTS["overlay_quote_lead"] == pytest.approx(0.75)
    for raw, want in [(0.6, 0.6), (5, 2.0), (-1, 0.0)]:
        s = Settings(input_dir=".", channel_dir=".", draft_name="d", capcut_drafts=".",
                     overlay_quote_lead=raw)
        assert ov.OverlayStyle.from_settings(s).quote_lead == pytest.approx(want)
