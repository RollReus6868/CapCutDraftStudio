"""0.8.0: bộ giao diện đồ họa chữ theo video (sheet GIAO DIEN) + cột motion từng dòng."""
from __future__ import annotations

import json

import pytest

from capcut_draft_studio import overlay_draw as od
from capcut_draft_studio import overlays as ov
from capcut_draft_studio.models import Settings

from test_v062 import _plan

ROWS = [["1", "CHAPTER", "The last climb", "Deuteronomy 34"],
        ["2", "PLACE", "Nebo", "Jordan today"],
        ["3", "QUOTE", "his eye was not dim, nor his *natural force* abated", "Deut 34:7"],
        ["4", "LOWER", "A burial no one witnessed", "", "The grave"],
        ["5", "NAME", "Michael the archangel", "", "Jude 1:9"],
        ["6", "TITLE", "Nobody knows where *he* was buried", "Not even Joshua."],
        ["7", "STAT", "120", "years old"],
        ["8", "LIST", "He saw the land", "", "Three things"],
        ["9", "SOURCE", "Josephus, Antiquities 4.8.48"],
        ["10", "KEYWORD", "*Hidden*", "by God", "The grave"],
        ["11", "VS", "What Moses wanted", "What God gave", "Two endings"],
        ["12", "TERM", "Logos | λόγος", "the word", "Greek"],
        ["13", "STAMP", "Buried by God"],
        ["14", "NOTE", "I saw the mountain and *no one* came down.", "A letter"],
        ["15", "TIMELINE", "1446 BC | *1406 BC* | 586 BC", "", "Exodus"],
        ["16", "SUBSCRIBE", "", "New study every week"],
        ["17", "CINEMA", "Moab · 1406 BC"]]


def _items():
    items, err = ov.parse_overlay_rows(ROWS)
    assert not err
    return items


def _alpha(img):
    return img.getchannel("A").tobytes()


# --------------------------------------------------------------------------- #
# bộ giao diện
# --------------------------------------------------------------------------- #
def test_six_packs_and_aliases():
    assert list(od.PACKS) == ["co-dien", "dien-anh", "bao-chi", "hien-dai", "ho-so", "su-thi"]
    for raw, want in [("Điện ảnh", "dien-anh"), ("CINEMATIC", "dien-anh"), ("bao_chi", "bao-chi"),
                      ("Hồ sơ", "ho-so"), ("epic", "su-thi"), ("co-dien", "co-dien"),
                      ("file", ""), ("", ""), ("xyz", "")]:
        assert od.pack_name(raw) == want, raw
    assert od.fonts_ok()


def test_classic_key_unchanged_other_packs_differ():
    """Cổ điển giữ đúng khoá 0.7.4 (tên PNG, draft cũ không đổi); bộ khác khoá khác."""
    base = od.OverlayStyle()
    assert base.key() == "#C9A45C|#B3261E|0.800|1.000|0|v064"
    keys = {od.OverlayStyle(pack=p).key() for p in od.PACKS}
    assert len(keys) == len(od.PACKS)


@pytest.mark.parametrize("pack", list(od.PACKS))
def test_every_kind_draws_in_every_pack(pack):
    st = od.OverlayStyle(pack=pack)
    for it in _items():
        img = od.render_frame(od.Frame(it), 960, 540, st)
        assert img.getchannel("A").getbbox(), (pack, it.kind)
    assert od._ROLES == {} and od.WHITE == od._WHITE0      # vẽ xong trả về Cổ điển


def test_packs_look_different_from_classic():
    lower = next(i for i in _items() if i.kind == "LOWER")
    base = _alpha(od.render_frame(od.Frame(lower), 960, 540, od.OverlayStyle()))
    for p in od.PACKS:
        if p == "co-dien":
            continue
        got = od.render_frame(od.Frame(lower), 960, 540, od.OverlayStyle(pack=p))
        assert got.tobytes() != od.render_frame(od.Frame(lower), 960, 540,
                                                od.OverlayStyle()).tobytes(), p
    assert base                                                 # sanity


def test_missing_glyphs_fall_back_to_classic_fonts():
    """Cinzel / Cormorant không có chữ Hy Lạp → đồ họa đó dùng font Cổ điển, không ra ô vuông."""
    assert not od.pack_covers(od.PACKS["dien-anh"], "Logos λόγος")
    assert od.pack_covers(od.PACKS["hien-dai"], "Logos λόγος")          # Inter có Hy Lạp
    assert od.pack_covers(od.PACKS["dien-anh"], "¿Por qué Moisés? Ñ")    # tiếng Tây Ban Nha
    term = next(i for i in _items() if i.kind == "TERM")
    with od._LOCK:
        od._activate(od.OverlayStyle(pack="dien-anh"), term)
        assert od._ROLES == {}
        od._activate(None, None)


def test_small_labels_keep_readable_font():
    st = od.OverlayStyle(pack="dien-anh")
    with od._LOCK:
        od._activate(st, _items()[0], 1.3)
        try:
            small = od.font("sans_bold", 19 * 1.3)
            big = od.font("sans_bold", 38 * 1.3)
        finally:
            od._activate(None, None)
    assert "Montserrat" in small.path and "Cinzel" in big.path


# --------------------------------------------------------------------------- #
# sheet GIAO DIEN
# --------------------------------------------------------------------------- #
def _xlsx(path, style_rows=None, rows=None, motion_col=False):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "OVERLAY"
    ws.append(["scene", "type", "text", "sub", "label", "until", "start", "dur"]
              + (["motion"] if motion_col else []))
    for r in rows or [["1", "LOWER", "Hello there"]]:
        ws.append(r)
    if style_rows is not None:
        g = wb.create_sheet("GIAO DIEN")
        g.append(["khoa", "gia_tri", "ghi chú"])
        for r in style_rows:
            g.append(r)
    wb.save(str(path))
    return path


def test_style_sheet_read(tmp_path):
    f = _xlsx(tmp_path / "v_overlay.xlsx", [["bo", "Hồ sơ"], ["mau_nhan", "c8372d"],
                                            ["mau_dau", "#AA0000"], ["do_dam", "0,9"],
                                            ["ghi chú", "bất kỳ"]])
    got, err = ov.load_overlay_style(f)
    assert err == []
    assert got == {"pack": "ho-so", "accent": "#C8372D", "stamp": "#AA0000", "box_alpha": 0.9}


def test_style_sheet_errors(tmp_path):
    f = _xlsx(tmp_path / "v_overlay.xlsx", [["bo", "neon"], ["mau_nhan", "gold"], ["do_dam", "x"]])
    got, err = ov.load_overlay_style(f)
    assert got == {} and len(err) == 3
    assert "neon" in err[0] and "co-dien" in err[0]


def test_no_sheet_or_csv_means_classic(tmp_path):
    f = _xlsx(tmp_path / "v_overlay.xlsx")
    assert ov.load_overlay_style(f) == ({}, [])
    c = tmp_path / "x_overlay.csv"
    c.write_text("scene,type,text\n1,LOWER,Hi\n", encoding="utf-8")
    assert ov.load_overlay_style(c) == ({}, [])
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path, draft_name="d", capcut_drafts=tmp_path)
    assert ov.style_for(s, f).pack == "co-dien"


def test_style_for_file_then_app_choice(tmp_path):
    f = _xlsx(tmp_path / "v_overlay.xlsx", [["bo", "bao-chi"], ["mau_nhan", "#E0533D"]])
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path, draft_name="d", capcut_drafts=tmp_path)
    st = ov.style_for(s, f)
    assert (st.pack, st.accent) == ("bao-chi", "#E0533D")
    s.overlay_pack = "hien-dai"                       # chọn tay trong app thắng bộ trong file
    st = ov.style_for(s, f)
    assert (st.pack, st.accent) == ("hien-dai", "#E0533D")


def test_validate_reports_bad_style_sheet(tmp_path):
    from test_v059 import _project
    from capcut_draft_studio.media import scan_assets, validate
    _project(tmp_path, n=2, sec=3.0)
    _xlsx(tmp_path / "v_overlay.xlsx", [["bo", "neon"]])
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="d",
                 capcut_drafts=tmp_path / "drafts", gap_mode="fixed", enable_claim=False)
    assets = scan_assets(s, lambda m: None)
    with pytest.raises(Exception):
        validate(s, assets, lambda m: None)


# --------------------------------------------------------------------------- #
# cột motion
# --------------------------------------------------------------------------- #
def test_motion_column_parsed_and_validated():
    rows = [["scene", "type", "text", "sub", "label", "until", "start", "dur", "motion"],
            ["1", "LOWER", "A", "", "", "", "", "", "Trượt phải"],
            ["2", "LOWER", "B", "", "", "", "", "", ""],
            ["3", "LOWER", "C", "", "", "", "", "", "bounce"]]
    items, err = ov.parse_overlay_rows(rows)
    assert [i.motion for i in items] == ["slide_right", ""]
    assert len(err) == 1 and "bounce" in err[0]


def test_motion_priority_row_then_pack_then_default():
    it = ov.OverlayItem(1, "LOWER", "x")
    assert ov.motion_of("LOWER") == "slide_left"
    assert ov.motion_of("LOWER", od.OverlayStyle(pack="hien-dai"), it) == "rise"
    it.motion = "drop"
    assert ov.motion_of("LOWER", od.OverlayStyle(pack="hien-dai"), it) == "drop"


def test_schedule_uses_pack_and_row_motion():
    plan = _plan(3, dur=6.0)
    items, _ = ov.parse_overlay_rows([
        ["scene", "type", "text", "sub", "label", "until", "start", "dur", "motion"],
        ["1", "LOWER", "First note", "", "", "", "", "", ""],
        ["2", "LOWER", "Second note", "", "", "", "", "", "slam"],
        ["3", "STAT", "120", "years", "", "", "", "", ""]])
    pls = ov.schedule(items, plan, od.OverlayStyle(pack="ho-so"), lambda m: None)
    got = {p.scene: p.motion for p in pls}
    assert got == {1: "slide_left", 2: "slam", 3: "slam"}
    pls = ov.schedule(items, plan, od.OverlayStyle(), lambda m: None)
    assert {p.scene: p.motion for p in pls} == {1: "slide_left", 2: "slam", 3: "drop"}


def test_template_has_style_sheet_and_motion_column(tmp_path):
    f = ov.write_template(tmp_path / "mau_overlay.xlsx")
    items, err = ov.load_overlays(f)
    assert err == [] and items
    assert ov.load_overlay_style(f) == ({"pack": "co-dien", "accent": "#C9A45C",
                                         "stamp": "#B3261E", "box_alpha": 0.8}, [])


def test_setting_persisted():
    from capcut_draft_studio import config
    from capcut_draft_studio.ui.app import STR_DEFAULTS, _pack_value
    assert "overlay_pack" in config.DEFAULT_CHANNEL_KEYS
    assert STR_DEFAULTS["overlay_pack"] == "file"
    assert _pack_value("Sử thi") == "su-thi" and _pack_value("??") == "file"
    s = Settings(input_dir=".", channel_dir=".", draft_name="d", capcut_drafts=".",
                 overlay_pack="file")
    assert od.OverlayStyle.from_settings(s).pack == "co-dien"


# --------------------------------------------------------------------------- #
# draft thật với bộ giao diện lấy từ file
# --------------------------------------------------------------------------- #
def test_real_draft_with_style_sheet(tmp_path, monkeypatch):
    from test_v059 import _project, _real_pycapcut
    from capcut_draft_studio.capcut_engine import build
    from capcut_draft_studio.media import scan_assets, validate
    _real_pycapcut(monkeypatch)
    _project(tmp_path, n=3, sec=5.0)
    _xlsx(tmp_path / "v_overlay.xlsx", [["bo", "su-thi"], ["mau_nhan", "#D4A24C"]],
          rows=[["1", "LOWER", "A burial no one witnessed", "", "The grave", "", "", "", "pop"],
                ["2", "QUOTE", "his eye was not dim nor his natural force abated", "Deut 34:7"],
                ["3", "STAT", "120", "years old"]], motion_col=True)
    logs = []
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="d",
                 capcut_drafts=tmp_path / "drafts", register_root_meta=False, gap_mode="fixed",
                 enable_claim=False, enable_subtitles=False, enable_bgm=False, overlay_sync=False)
    assets = scan_assets(s, lambda m: None)
    plan = validate(s, assets, lambda m: None)
    d = json.loads((build(s, assets, plan, logs.append) / "draft_content.json")
                   .read_text(encoding="utf-8"))
    assert any("Sử thi" in m and "#D4A24C" in m for m in logs), logs
    assert any(t["name"].startswith("chu_") for t in d["tracks"])
    pngs = list((tmp_path / "_capcut_draft_studio" / "overlays").glob("ov_*.png"))
    assert pngs
