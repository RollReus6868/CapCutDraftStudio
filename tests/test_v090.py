"""0.9.0: clip CID (Claim ID) chèn giữa video + khai báo tab Da_Dang_Claim + dò mốc mp4.

Luật UZU: 2–3 clip khác nhau, mỗi đoạn > 5 s (tool: số giây nguyên 6–18), không nằm
trong 15 % đầu / cuối, không liền kề, tràn màn hình, tắt tiếng, phụ đề / chữ / logo tắt
trong lúc clip hiện; mốc ghi MM:SS (< 60 phút) hoặc HH:MM:SS (≥ 60 phút).
"""
from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from capcut_draft_studio import cid_clips, config
from capcut_draft_studio.cid_clips import CidError, fmt_time, layout
from capcut_draft_studio.inserts import Piece
from capcut_draft_studio.models import Settings

from test_v059 import _real_pycapcut, _wav

FF = shutil.which("ffmpeg")


# --------------------------------------------------------------------------- #
# phần thuần
# --------------------------------------------------------------------------- #
def test_time_format_follows_each_mark_v28():
    """Quy chuẩn UZU v2.8: định dạng theo TỪNG MỐC, không theo độ dài video."""
    assert fmt_time(972) == "16:12"
    assert fmt_time(5) == "00:05"
    assert fmt_time(1065) == "17:45" and fmt_time(2867) == "47:47"   # ví dụ trong tài liệu
    assert fmt_time(3599) == "59:59"
    assert fmt_time(3600) == "01:00:00"
    assert fmt_time(3735) == "01:02:15"
    # video dài hơn 1 tiếng: mốc dưới 60 phút vẫn bỏ "00:"; một clip vắt qua mốc 60:00
    rep = cid_clips.Report([cid_clips.Entry("CS1 (1) - a", 1065, 1076),
                            cid_clips.Entry("CS2 (2) - b", 3595, 3605)], 3625.0, "draft",
                           "EP001")
    assert rep.rows("https://youtu.be/abcdefghijk") == [
        ["https://youtu.be/abcdefghijk", "CS1 (1) - a", "17:45", "17:56", "", "EP001"],
        ["https://youtu.be/abcdefghijk", "CS2 (2) - b", "59:55", "01:00:05", "", "EP001"]]
    assert rep.tsv().splitlines()[0] == "\tCS1 (1) - a\t17:45\t17:56\t\tEP001"


def test_clip_code_and_title():
    p = Path("/x/CS00960 (394) - Exploring the majestic Cologne Cathedral.mp4")
    assert cid_clips.clip_title(p) == "CS00960 (394) - Exploring the majestic Cologne Cathedral"
    assert cid_clips.clip_code(p.name) == "CS00960"
    assert cid_clips.clip_code("abc.mp4") == ""
    assert cid_clips.is_16x9(1920, 1080) and cid_clips.is_16x9(1280, 720)
    assert not cid_clips.is_16x9(1440, 1080) and not cid_clips.is_16x9(1080, 1920)


def _check_layout(starts, lens, total, allowed):
    lo, hi = cid_clips.EDGE_RULE * total, (1 - cid_clips.EDGE_RULE) * total
    ends = [s + n for s, n in zip(starts, lens)]
    for s, e in zip(starts, ends):
        assert isinstance(s, int)
        assert s >= lo and e <= hi
        assert any(a <= s and e <= b for a, b in allowed)
    for e, s in zip(ends, starts[1:]):
        assert s - e >= cid_clips.MIN_GAP


def test_layout_spreads_clips_inside_the_middle_70_percent():
    total = 3600.0
    starts = layout([11, 10, 15], [(0, total)], total, total)
    _check_layout(starts, [11, 10, 15], total, [(0, total)])
    # rải đều: mỗi clip nằm trong một phần ba của khoảng giữa
    third = (0.68 * total) / 3
    for i, s in enumerate(starts):
        assert 0.16 * total + i * third <= s <= 0.16 * total + (i + 1) * third


def test_layout_avoids_ads_intro_outro_and_rejects_short_videos():
    total = 600.0
    # nội dung bị quảng cáo chia ở 290–310; outro sau 580
    allowed = [(5.0, 290.0), (310.0, 580.0)]
    for lens in ([12, 12, 12], [18, 18], [6, 6, 6]):
        starts = layout(lens, allowed, total, total)
        _check_layout(starts, lens, total, allowed)
    # quảng cáo nằm đúng chỗ clip giữa định đặt → clip được dời ra khỏi quảng cáo
    starts = layout([15, 15, 15], [(0, 295.0), (305.0, 600.0)], total, total)
    assert all(not (s < 305 and s + 15 > 295) for s in starts)
    with pytest.raises(CidError, match="quá ngắn"):
        layout([15, 15, 15], [(0, 100.0)], 100.0, 100.0)
    # độ dài chưa chắc (nhạc CID đuôi) → lề đầu theo bản dài, lề cuối theo bản ngắn
    lo, hi = cid_clips.bounds(500.0, 700.0)
    assert lo >= 0.15 * 700 and hi <= 0.85 * 500


def test_cut_pieces_keeps_source_continuous():
    pcs = cid_clips.cut_pieces([Piece(10.0, 0.0, 40.0)], [(20.0, 30.0)])
    assert pcs == [Piece(10.0, 0.0, 10.0), Piece(30.0, 20.0, 20.0)]
    assert cid_clips.cut_pieces([Piece(0.0, 0.0, 5.0)], [(20.0, 30.0)]) == [Piece(0.0, 0.0, 5.0)]
    assert cid_clips.cut_pieces([Piece(21.0, 3.0, 5.0)], [(20.0, 30.0)]) == []
    assert cid_clips.cut_pieces([Piece(1.0, 0.0, 2.0)], []) == [Piece(1.0, 0.0, 2.0)]


def test_trim_srt_removes_subtitles_under_clips(tmp_path):
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:10,000 --> 00:00:16,000\nmot\n\n"
                   "2\n00:00:16,000 --> 00:00:22,000\nhai\n\n"
                   "3\n00:00:22,000 --> 00:00:30,000\nba\n\n"
                   "4\n00:00:30,000 --> 00:00:31,000\nbon\n\n", encoding="utf-8")
    assert cid_clips.trim_srt(srt, [(15.0, 27.0)]) == 3
    cues = re.findall(r"(\S+) --> (\S+)\n(\w+)", srt.read_text(encoding="utf-8"))
    assert cues == [("00:00:10,000", "00:00:15,000", "mot"),
                    ("00:00:27,000", "00:00:30,000", "ba"),
                    ("00:00:30,000", "00:00:31,000", "bon")]


def test_rule_check_flags_every_broken_rule():
    E = cid_clips.Entry
    ok = cid_clips.Report([E("a", 200, 210), E("b", 400, 412), E("c", 600, 615)], 1000.0, "mp4")
    assert cid_clips.check_rules(ok) == []
    bad = cid_clips.Report([E("a", 100, 105), E("a", 120, 150), E("c", 900, 910)], 1000.0, "mp4")
    msgs = " | ".join(cid_clips.check_rules(bad))
    for part in ("lặp", "lớn hơn 5", "tối đa 20", "15% đầu", "15% cuối", "quá sát"):
        assert part in msgs


def test_settings_and_persisted_keys():
    s = Settings(input_dir=Path("."), channel_dir=Path("."), draft_name="EP9",
                 capcut_drafts=Path("."))
    assert not s.enable_cid_clips and s.cid_clip_count == 3
    assert cid_clips.ma_tap_of(s) == "EP9"
    s.cid_ma_tap = " EP001 "
    assert cid_clips.ma_tap_of(s) == "EP001"
    for key in ("enable_cid_clips", "cid_pool_dir", "cid_clip_count", "cid_clip_min",
                "cid_clip_max"):
        assert key in config.DEFAULT_CHANNEL_KEYS
    assert (s.cid_clip_min, s.cid_clip_max) == (6, 10)       # v2.8: khuyến nghị 5,5–10 s
    s.cid_clip_min, s.cid_clip_max, s.cid_clip_count = 25, 2, 7
    assert cid_clips.settings_lengths(s) == (3, 6, 20)


def test_report_roundtrip_and_files(tmp_path):
    rep = cid_clips.Report([cid_clips.Entry("CS1 (1) - Thử, có dấu phẩy", 61, 72, "/p.mp4",
                                            61.0, 72.0)], 200.0, "mp4", "EP001",
                           video_url="https://www.youtube.com/watch?v=abcdefghijk")
    mp4 = tmp_path / "out" / "video.mp4"
    mp4.parent.mkdir()
    path = cid_clips.write_report(rep, tmp_path / "proj", also=mp4, log=lambda m: None)
    assert path == tmp_path / "proj" / "cid-khai-bao.json"
    assert cid_clips.sidecar(mp4).is_file()
    assert (mp4.parent / "video.cid-khai-bao.csv").is_file()
    back = cid_clips.load_report(path)
    assert back.entries == rep.entries and back.video_url == rep.video_url
    csv_text = (tmp_path / "proj" / "cid-khai-bao.csv").read_text(encoding="utf-8-sig")
    assert csv_text.splitlines()[0] == ",".join(cid_clips.HEADERS)
    assert '"CS1 (1) - Thử, có dấu phẩy",01:01,01:12,,EP001' in csv_text


# --------------------------------------------------------------------------- #
# dựng draft / render thật
# --------------------------------------------------------------------------- #
def _clip(path: Path, src: str, seconds: float, size="320x180") -> Path:
    if not FF:
        pytest.skip("cần ffmpeg")
    subprocess.run([FF, "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"{src}=s={size}:r=30" + (f":d={seconds}" if "testsrc" in src else ""),
                    "-f", "lavfi", "-i", f"sine=f=1000:d={seconds}", "-t", str(seconds),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
                   check=True)
    return path


def _project(tmp_path: Path, n: int, sec: float):
    from PIL import Image, ImageDraw
    rng = random.Random(7)
    for i in range(1, n + 1):
        _wav(tmp_path / "Audio" / f"{i}.wav", sec)
        (tmp_path / "Images").mkdir(exist_ok=True)
        im = Image.new("RGB", (320, 180), tuple(rng.randint(0, 255) for _ in range(3)))
        ImageDraw.Draw(im).text((10, 10), f"SCENE {i}", fill="white")
        im.save(tmp_path / "Images" / f"{i}.png")
        (tmp_path / "Texts").mkdir(exist_ok=True)
        (tmp_path / "Texts" / f"{i}.txt").write_text(f"Day la cau {i}.", encoding="utf-8")
    _wav(tmp_path / "CH" / "BGM" / "1.wav", 60)
    (tmp_path / "CH" / "Logo").mkdir(parents=True)
    Image.new("RGB", (20, 20), "white").save(tmp_path / "CH" / "Logo" / "logo.png")
    pool = tmp_path / "pool"
    pool.mkdir()
    _clip(pool / "CS00960 (394) - Exploring the majestic Cologne Cathedral.mp4", "testsrc2", 20)
    # kho UZU phần lớn là clip DỌC 9:16 (0.10.1)
    _clip(pool / "CS00536 (333) - People walk past the White House.mp4", "mandelbrot", 18,
          size="180x320")
    _clip(pool / "CS00862 (1107) - Panoramic view of misty mountains.mp4", "life", 16,
          size="180x320")
    _clip(pool / "CS00001 (1) - Four by three.mp4", "testsrc", 12, size="240x180")
    (tmp_path / "drafts").mkdir()
    return pool


def _segs(track):
    return sorted(((x["target_timerange"]["start"] / 1e6,
                    x["target_timerange"]["duration"] / 1e6, x) for x in track["segments"]),
                  key=lambda t: t[0])


def _overlaps(a, b, holes):
    return any(a < y - 1e-3 and b > x + 1e-3 for x, y in holes)


def test_draft_places_cid_clips_by_the_six_rules(tmp_path, monkeypatch):
    _real_pycapcut(monkeypatch)
    pool = _project(tmp_path, 30, 6.0)
    ad = _clip(tmp_path / "ad.mp4", "testsrc", 7)
    from PIL import Image
    Image.new("RGB", (64, 36), "red").save(tmp_path / "intro.png")
    from capcut_draft_studio.capcut_engine import build
    from capcut_draft_studio.media import scan_assets, validate
    logs: list[str] = []
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="ep",
                 capcut_drafts=tmp_path / "drafts", register_root_meta=False,
                 gap_mode="fixed", enable_claim=False, image_anim="zoom_in",
                 enable_intro=True, intro_path=tmp_path / "intro.png", intro_img_dur=3.0,
                 enable_ad=True, ad_path=ad, ad_after="10",
                 enable_cid_clips=True, cid_pool_dir=pool, cid_ma_tap="EP001")
    assets = scan_assets(s, logs.append)
    plan = validate(s, assets, logs.append)
    d = json.loads((build(s, assets, plan, logs.append) / "draft_content.json")
                   .read_text(encoding="utf-8"))
    tracks = {t["name"]: t for t in d["tracks"]}
    assert any("không phải 16:9 sẽ được làm vừa khung" in m for m in logs)
    cid = _segs(tracks[cid_clips.TRACK])
    assert len(cid) == 3
    mats = {m["id"]: m for m in d["materials"]["videos"]}
    names = [Path(mats[x["material_id"]]["path"]).stem for _, _, x in cid]
    assert len(set(names)) == 3
    total = 3.0 + plan[-1].end + 7.0
    trans_ids = {m["id"] for m in d["materials"].get("transitions", [])}
    holes = []
    for st, du, x in cid:
        assert st == int(st) and du == int(du) and 6 <= du <= 18      # tròn giây
        assert x["volume"] == 0.0 and x["speed"] == 1.0                # tắt tiếng, tốc độ gốc
        assert x["source_timerange"]["start"] == 0
        assert x["source_timerange"]["duration"] == x["target_timerange"]["duration"]
        assert st >= 0.15 * total and st + du <= 0.85 * total
        assert x["common_keyframes"] == []                             # không zoom / trượt
        assert not trans_ids & set(x["extra_material_refs"])           # không chuyển cảnh
        assert x["clip"]["flip"] == {"horizontal": False, "vertical": False}
        m = mats[x["material_id"]]
        k = cid_clips.cover_scale(m["width"], m["height"], 1920, 1080)
        assert x["clip"]["scale"]["x"] == pytest.approx(k) == x["clip"]["scale"]["y"]
        assert x["clip"]["transform"] == {"x": 0.0, "y": 0.0}         # đúng giữa khung
        holes.append((st, st + du))
    for (a, b), (c, _) in zip(holes, holes[1:]):
        assert c - b >= cid_clips.MIN_GAP
    # không đè intro (0–3 s) và quảng cáo (sau cảnh 10)
    ad_at = 3.0 + plan[9].end
    assert not _overlaps(ad_at, ad_at + 7.0, holes)
    # track clip CID nằm trên mọi track hình khác
    ri = {n: t["segments"][0]["render_index"] for n, t in tracks.items()
          if t["type"] == "video" and t["segments"]}
    assert ri[cid_clips.TRACK] == max(ri.values())
    # logo + phụ đề tắt trong lúc clip CID hiện
    for st, du, _ in _segs(tracks["logo"]):
        assert not _overlaps(st, st + du, holes)
    subs = [t for n, t in tracks.items() if t["type"] == "text"]
    assert subs
    for t in subs:
        for st, du, _ in _segs(t):
            assert not _overlaps(st, st + du, holes)
    # file khai báo
    rep = cid_clips.load_report(tmp_path / "_capcut_draft_studio" / "cid-khai-bao.json")
    assert rep.source == "draft" and rep.ma_tap == "EP001" and not rep.long
    assert [(e.start, e.end) for e in rep.entries] == [(int(a), int(b)) for a, b in holes]
    assert [e.title for e in rep.entries] == names
    csv_rows = (tmp_path / "_capcut_draft_studio" / "cid-khai-bao.csv").read_text(
        encoding="utf-8-sig").splitlines()[1:]
    assert all(re.fullmatch(r',[^,]+,\d\d:\d\d,\d\d:\d\d,,EP001', r) for r in csv_rows)


def test_cover_scale_fills_the_frame():
    assert cid_clips.cover_scale(1920, 1080) == 1.0
    assert cid_clips.cover_scale(1280, 720) == pytest.approx(1.0)
    # 9:16 vừa khít (cao 1080, rộng 607.5) → phóng 1920/607.5 = 3.16 lần để phủ kín
    assert cid_clips.cover_scale(720, 1280) == pytest.approx(1920 / 607.5)
    assert cid_clips.cover_scale(1440, 1080) == pytest.approx(1920 / 1440)


@pytest.mark.parametrize("fit,blur", [("blur", 60), ("blur", 0), ("black", 60)])
def test_whole_clip_modes_build_their_own_background_track(tmp_path, monkeypatch, fit, blur):
    """0.10.2: CapCut không vẽ "Nền → Mờ" cho clip ở track phủ, nên tool tự dựng nền ở
    track cid_nen ngay dưới clip: chính clip phóng to + hiệu ứng 模糊, hoặc ảnh đen."""
    _real_pycapcut(monkeypatch)
    pool = _project(tmp_path, 30, 6.0)
    from capcut_draft_studio.capcut_engine import build
    from capcut_draft_studio.media import scan_assets, validate
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="ep",
                 capcut_drafts=tmp_path / "drafts", register_root_meta=False,
                 enable_claim=False, enable_cid_clips=True, cid_pool_dir=pool,
                 cid_fit=fit, cid_blur=blur)
    assets = scan_assets(s, lambda m: None)
    plan = validate(s, assets, lambda m: None)
    d = json.loads((build(s, assets, plan, lambda m: None) / "draft_content.json")
                   .read_text(encoding="utf-8"))
    tracks = {t["name"]: t for t in d["tracks"]}
    mats = {m["id"]: m for m in d["materials"]["videos"]}
    effects = {e["id"]: e for e in d["materials"].get("video_effects", [])}
    top = _segs(tracks[cid_clips.TRACK])
    bg = {st: x for st, _, x in _segs(tracks[cid_clips.BG_TRACK])}
    assert not d["materials"].get("canvases")             # không dùng Nền → Mờ nữa
    odd = 0
    for st, du, x in top:
        m = mats[x["material_id"]]
        assert x["clip"]["scale"] == {"x": 1.0, "y": 1.0}  # clip giữ trọn, ở giữa
        if cid_clips.is_16x9(m["width"], m["height"]):
            assert st not in bg
            continue
        odd += 1
        b = bg[st]
        assert b["target_timerange"] == x["target_timerange"]
        bm = mats[b["material_id"]]
        fx = [effects[r] for r in b["extra_material_refs"] if r in effects]
        if fit == "black":
            assert bm["type"] == "photo" and "cid-nen-den" in bm["path"] and not fx
            from PIL import Image
            assert Image.open(bm["path"]).getextrema() == ((0, 0), (0, 0), (0, 0))
        else:
            assert bm["path"] == m["path"] and b["volume"] == 0.0
            k = cid_clips.cover_scale(m["width"], m["height"], 1920, 1080)
            assert b["clip"]["scale"]["x"] == pytest.approx(k)
            if blur:
                assert len(fx) == 1 and fx[0]["name"] == "模糊"
                assert fx[0]["adjust_params"][0]["value"] == pytest.approx(blur / 100)
            else:
                assert not fx
    assert odd
    ri = {n: t["segments"][0]["render_index"] for n, t in tracks.items()
          if t["type"] == "video" and t["segments"]}
    assert ri[cid_clips.TRACK] > ri[cid_clips.BG_TRACK] > max(
        v for n, v in ri.items() if n not in (cid_clips.TRACK, cid_clips.BG_TRACK))
    rep = cid_clips.load_report(tmp_path / "_capcut_draft_studio" / "cid-khai-bao.json")
    assert rep.fit == fit and len(rep.entries) == len(top)


def test_draft_without_cid_has_no_cid_track_or_report(tmp_path, monkeypatch):
    _real_pycapcut(monkeypatch)
    pool = _project(tmp_path, 6, 3.0)
    from capcut_draft_studio.capcut_engine import build
    from capcut_draft_studio.media import scan_assets, validate
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="ep",
                 capcut_drafts=tmp_path / "drafts", register_root_meta=False,
                 enable_claim=False, cid_pool_dir=pool)
    assets = scan_assets(s, lambda m: None)
    plan = validate(s, assets, lambda m: None)
    d = json.loads((build(s, assets, plan, lambda m: None) / "draft_content.json")
                   .read_text(encoding="utf-8"))
    assert cid_clips.TRACK not in {t["name"] for t in d["tracks"]}
    assert not (tmp_path / "_capcut_draft_studio" / "cid-khai-bao.json").exists()


def test_too_short_video_gives_a_clear_build_error(tmp_path, monkeypatch):
    _real_pycapcut(monkeypatch)
    pool = _project(tmp_path, 4, 3.0)
    from capcut_draft_studio.capcut_engine import build
    from capcut_draft_studio.media import BuildError, scan_assets, validate
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="ep",
                 capcut_drafts=tmp_path / "drafts", register_root_meta=False,
                 enable_claim=False, enable_cid_clips=True, cid_pool_dir=pool)
    assets = scan_assets(s, lambda m: None)
    plan = validate(s, assets, lambda m: None)
    with pytest.raises(BuildError, match="quá ngắn"):
        build(s, assets, plan, lambda m: None)


def _volume(path: Path, start: float, dur: float) -> float:
    out = subprocess.run([FF, "-ss", str(start), "-t", str(dur), "-i", str(path), "-af",
                          "volumedetect", "-f", "null", "-"], capture_output=True, text=True)
    return float(re.search(r"max_volume: (-?[\d.]+) dB", out.stderr).group(1))


@pytest.mark.parametrize("fit", ["fill", "blur", "black"])
def test_render_then_scan_finds_exact_marks(tmp_path, fit):
    _project(tmp_path, 14, 6.0)
    pool = tmp_path / "pool_doc"            # chỉ clip dọc, như kho UZU
    pool.mkdir()
    _clip(pool / "CS02052 (3329) - Shrine with Jesus cross.mp4", "testsrc2", 9, size="180x320")
    _clip(pool / "CS04703 (105) - POV hidden church.mp4", "mandelbrot", 7, size="144x256")
    from capcut_draft_studio import cid_scan, render
    from capcut_draft_studio.media import scan_assets, validate
    from capcut_draft_studio.subtitles import build_srt
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="ep",
                 capcut_drafts=tmp_path / "drafts", register_root_meta=False,
                 gap_mode="fixed", enable_claim=False, image_anim="zoom_in",
                 enable_bgm=False, render_res="360", render_preset="ultrafast",
                 enable_cid_clips=True, cid_pool_dir=pool, cid_clip_count=2,
                 cid_clip_min=8, cid_clip_max=8, cid_ma_tap="EP7", cid_fit=fit)
    assets = scan_assets(s, lambda m: None)
    plan = validate(s, assets, lambda m: None)
    out = tmp_path / "_render" / "ep.mp4"
    srt = out.parent / "ep.srt"
    build_srt(s, plan, srt, lambda m: None)
    render.Renderer(render.RenderJob("ep", s, assets, list(plan), out, srt_path=srt),
                    log=lambda m: None).run()
    rep = cid_clips.load_report(cid_clips.sidecar(out))
    assert rep.source == "render" and len(rep.entries) == 2
    assert rep.fit == fit
    for e in rep.entries:
        # tiếng của clip (sine 1000 Hz) không lọt ra: giọng đọc mẫu là im lặng
        assert _volume(out, e.start + 0.5, 5.0) < -80
        if "Shrine" in e.title:
            # clip dọc phủ kín khung: không còn hai dải đen hai bên
            png = tmp_path / f"f{e.start}.png"
            subprocess.run([FF, "-loglevel", "error", "-y", "-ss", str(e.start + 2), "-i",
                            str(out), "-frames:v", "1", str(png)], check=True)
            from PIL import Image, ImageStat
            im = Image.open(png).convert("L")
            w, h = im.size
            for box in ((0, 0, w // 10, h), (w - w // 10, 0, w, h)):
                side = ImageStat.Stat(im.crop(box)).mean[0]
                # lấp đầy / nền mờ: không còn dải đen; nền đen: hai bên đen
                assert side < 3 if fit == "black" else side > 20
    # dò lại trên mp4: có khai báo → đúng chỗ; khai báo sai → dò keyframe; không có → cả ngách
    wrong = cid_clips.Report([cid_clips.Entry(e.title, e.start + 20, e.end + 20, e.path)
                              for e in rep.entries], rep.total, "draft", "EP7", fit=fit)
    for hint, pool_dir in ((rep, None), (wrong, None), (None, pool)):
        got = cid_scan.scan_report(out, hint, pool_dir, "EP7", log=lambda m: None)
        assert [(e.title, e.start, e.end) for e in got.entries] == \
            [(e.title, e.start, e.end) for e in rep.entries]
        for e in got.entries:
            assert e.exact_start == pytest.approx(e.start, abs=0.04)
            assert e.exact_end == pytest.approx(e.end, abs=0.04)
        assert got.warnings == []


def test_ui_settings_clamp_cid_values(tmp_path):
    from capcut_draft_studio.ui.app import App, STR_DEFAULTS
    from capcut_draft_studio.media import BuildError
    for sub in ("in", "ch", "dr", "pool"):
        (tmp_path / sub).mkdir()
    fake = SimpleNamespace(_num=App._num, log=lambda m: None)
    data = {k: str(v) for k, v in STR_DEFAULTS.items()}
    data |= {"input_dir": str(tmp_path / "in"), "channel_dir": str(tmp_path / "ch"),
            "capcut_drafts": str(tmp_path / "dr"), "draft_name": "x",
            "enable_cid_clips": True, "cid_pool_dir": str(tmp_path / "pool"),
            "cid_clip_count": "2", "cid_clip_min": "30", "cid_clip_max": "3",
            "cid_ma_tap": " EP002 "}
    s = App.make_settings(fake, data, log=lambda m: None)
    assert (s.enable_cid_clips, s.cid_clip_count, s.cid_clip_min, s.cid_clip_max,
            s.cid_ma_tap) == (True, 2, 6, 20, "EP002")
    data["cid_pool_dir"] = str(tmp_path / "missing")
    with pytest.raises(BuildError, match="_CID-Pool"):
        App.make_settings(fake, data, log=lambda m: None)


def test_flat_frames_never_count_as_a_cid_match():
    """0.10.1: một cảnh ảnh màu trơn từng khớp nhầm khung tối của một clip CID."""
    from capcut_draft_studio import cid_scan
    W, H = cid_scan.W, cid_scan.H
    r = random.Random(1)
    # số đo thật: cảnh ảnh màu trơn độ lệch ~4, khung tối của clip CS03571 ~7.6
    scene = bytes([40 + r.randint(-6, 6) for _ in range(W * H)])
    dark = bytes([40 + r.randint(-13, 13) for _ in range(W * H)])
    rich = bytes([(i * 37) % 256 for i in range(W * H)])
    assert cid_scan.Bank([(0, 1.0, dark)]).diffs(scene)[0] < cid_scan.MATCH   # "giống" nhau
    assert cid_scan._flat(scene) and cid_scan._flat(dark) and not cid_scan._flat(rich)
    bank = cid_scan.Bank([(0, 1.0, dark), (0, 2.0, rich)])
    assert bank.flat == [True, False]
    assert cid_scan._votes([(10.0, scene)], bank) == {}         # khung trơn: không phiếu
    assert cid_scan._votes([(11.0, rich)], bank) == {0: [9.0]}  # khung có chi tiết: có phiếu


def test_scan_geometry_matches_how_the_clip_was_fitted(tmp_path):
    from capcut_draft_studio import cid_scan
    v = _clip(tmp_path / "v.mp4", "testsrc2", 2, size="180x320")
    h = _clip(tmp_path / "h.mp4", "testsrc2", 2, size="320x180")
    assert cid_scan.geometry(h, "fill") == ("", "") == cid_scan.geometry(h, "blur")
    assert cid_scan.geometry(v, "fill") == (cid_scan.FILL_CROP, "")
    assert cid_scan.geometry(v, "blur") == ("", "crop=ih*180/320:ih")
    assert cid_scan.geometry(v, "black") == cid_scan.geometry(v, "blur")


# --------------------------------------------------------------------------- #
# 0.10.3 — quy chuẩn v2.8, quy tắc 4: clip hợp ngữ cảnh, né lời nhạy cảm
# --------------------------------------------------------------------------- #
def test_title_keywords_strip_code_and_add_synonyms():
    from capcut_draft_studio import cid_context as cx
    kw = cx.title_keywords("CS00960 (394) - Exploring the majestic Cologne Cathedral")
    assert "exploring" not in kw and "the" not in kw and "cs00960" not in kw
    assert {"cologne", "cathedral"} <= set(kw)
    assert "catedral" in kw["cathedral"] and "nhà thờ chính tòa" in kw["cathedral"]
    kw = cx.title_keywords("CS02450_32 - Gothic and Venus candles in unique setting")
    assert "candles" in kw and "vela" in kw["candles"] and "unique" not in kw
    kw = cx.title_keywords("VRL-VVV685-1608365 - Lightning strikes over a courtyard")
    assert "lightning" in kw and "vrl" not in kw


def _narr(scenes, titles):
    from capcut_draft_studio import cid_context as cx
    vocab = {}
    for t in titles:
        for k, f in cx.title_keywords(t).items():
            vocab.setdefault(k, set()).update(f)
    return cx.Narration([cx.Scene(a, b, txt) for a, b, txt in scenes], vocab)


def test_place_prefers_matching_narration_and_avoids_sensitive_lines():
    from capcut_draft_studio import cid_context as cx
    titles = ["CS1 (1) - Exploring the majestic Cologne Cathedral",
              "CS2 (2) - Person finds comfort in a pink Bible",
              "CS3 (3) - Riding a quad bike through vast desert dunes at sunset",
              "CS4 (4) - Lightning strikes over a courtyard during a storm"]
    scenes = [(t, t + 10, "Một câu dẫn chuyện bình thường.") for t in range(0, 1000, 10)]
    scenes[25] = (250, 260, "Pablo entró en la catedral de Colonia.")      # slot 1
    scenes[48] = (480, 490, "He opened his Bible and found comfort.")      # slot 2
    scenes[50] = (500, 510, "Then they murdered the prophet.")            # nhạy cảm
    scenes[75] = (750, 760, "Giữa sa mạc, đoàn người đi tới.")             # slot 3
    narr = _narr(scenes, titles)
    lo, hi = 160, 840
    picks = cx.place(titles, [8, 8, 8, 8], 3, narr, [(0, 1000)], lo, hi, 30, [3, 2, 1, 0])
    assert [p.index for p in picks] == [0, 1, 2]
    assert picks[0].matched == ["cathedral", "cologne"]
    assert picks[1].matched == ["bible", "comfort"] and picks[2].matched == ["desert"]
    for p in picks:
        # nằm gần câu nhắc tới clip (±15 s) …
        assert any(abs(p.start - a) <= 25 for a, _, txt in scenes if "Một câu" not in txt)
        # … và cách câu nhạy cảm (500–510) hơn 30 s
        assert p.start + 8 + 30 <= 500 or p.start - 30 >= 510
        assert p.sensitive == []
    assert "catedral" in picks[0].context
    # không có câu nào khớp → vẫn rải đều, đánh dấu chưa khớp
    flat = _narr([(t, t + 10, "Một câu dẫn chuyện.") for t in range(0, 1000, 10)], titles)
    picks = cx.place(titles, [8, 8, 8, 8], 3, flat, [(0, 1000)], lo, hi, 30, [3, 2, 1, 0])
    assert len(picks) == 3 and all(p.matched == [] for p in picks)
    third = (hi - lo) / 3
    assert all(lo + i * third <= p.start <= lo + (i + 1) * third for i, p in enumerate(picks))
    assert cid_clips.context_note([], []).startswith("CHƯA khớp")
    assert "nhạy cảm" in cid_clips.context_note(["bible"], ["murdered"])


def test_draft_puts_the_matching_clip_where_the_narration_mentions_it(tmp_path, monkeypatch):
    _real_pycapcut(monkeypatch)
    pool = _project(tmp_path, 40, 6.0)
    # cảnh 20 (giữa video) nhắc tới nhà thờ chính tòa Cologne
    (tmp_path / "Texts" / "20.txt").write_text("Paul walked into the great cathedral of "
                                               "Cologne.", encoding="utf-8")
    (tmp_path / "Texts" / "21.txt").write_text("They killed him there.", encoding="utf-8")
    from capcut_draft_studio.capcut_engine import build
    from capcut_draft_studio.media import scan_assets, validate
    logs: list[str] = []
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="ep",
                 capcut_drafts=tmp_path / "drafts", register_root_meta=False,
                 gap_mode="fixed", enable_claim=False, enable_cid_clips=True,
                 cid_pool_dir=pool, enable_subtitles=False)
    assets = scan_assets(s, logs.append)
    plan = validate(s, assets, logs.append)
    build(s, assets, plan, logs.append)
    rep = cid_clips.load_report(tmp_path / "_capcut_draft_studio" / "cid-khai-bao.json")
    cath = [e for e in rep.entries if "Cathedral" in e.title]
    assert cath and cath[0].matched == ["cathedral", "cologne"]
    s20 = next(p for p in plan if p.number == 20)
    assert abs(cath[0].start - s20.start) <= 20
    assert "cathedral" in cath[0].context.lower()
    for e in rep.entries:
        assert e.matched is not None
    assert any("CHƯA khớp" in m for m in logs if m.startswith("[WARN]")) or \
        all(e.matched for e in rep.entries)


# --------------------------------------------------------------------------- #
# 0.10.4 — chèn theo file Excel phương án đã phân loại sẵn
# --------------------------------------------------------------------------- #
PLAN_HEAD = ["#", "Clip CID", "Vì sao khớp với kịch bản", "File voice gắn clip (filename)",
             "Nội dung file voice", "Vị trí trong video", "Mốc ước tính", "Câu liền trước",
             "Câu liền sau", "Mức khớp (1–5)", "Cần sửa voice?", "Ghi chú dựng", "Dự phòng"]
RANK_HEAD = ["Hạng", "Mã clip", "Tiêu đề clip", "File voice khớp nhất", "Nội dung file voice",
             "Vị trí trong video", "Điểm (1–5)", "Nhận xét", "Kết luận"]


def _plan_xlsx(path, plan_rows, rank_rows=()):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Phương án"
    ws.append(["Phương án chèn 3 clip CID vào kịch bản “Thử”"])
    ws.append(["Sắp theo thứ tự xuất hiện trong video."])
    ws.append(PLAN_HEAD)
    for i, (clip, f, score) in enumerate(plan_rows, 1):
        ws.append([i, clip, "vì khớp", f, "=INDEX(x)", "=INDEX(y)", "=INDEX(z)", None, None,
                   score, "Không", "ghi chú", "dự phòng"])
    ws.append(["Ghi chú"])
    ws.append(["• Đổi số file ở cột D (ví dụ 0157) thì…"])
    rk = wb.create_sheet("Chấm điểm CID")
    rk.append(["Chấm điểm"])
    rk.append(["mô tả"])
    rk.append(RANK_HEAD)
    for i, (code, title, f, verdict) in enumerate(rank_rows, 1):
        rk.append([i, code, title, f, "=INDEX()", "=INDEX()", 3, "nx", verdict])
    ck = wb.create_sheet("Kiểm tra")
    ck.append(["Clip CID", "File voice (filename)", "% bắt đầu", "Kết luận"])
    ck.append(["Khoảng cách nhỏ nhất", 124, None, "ĐẠT"])
    vg = wb.create_sheet("Voice gốc")
    vg.append(["filename", "text", "Số từ", "Clip CID gắn vào file này"])
    vg.append(["0001", "Hello", 1, "CS00960 (394) – Exploring"])
    wb.save(path)
    return path


def test_excel_plan_is_read_in_order_with_backups(tmp_path):
    from capcut_draft_studio import cid_excel
    x = _plan_xlsx(tmp_path / "Phuong_an_chen_CID_Thu.xlsx",
                   [("CS03147 (4) – Butler Wash 1,000 year old ruins", "0157", 4.5),
                    ("CS02269A (789) – Person finds comfort in a pink Bible", "0283", 4),
                    ("CS02879 (7) – Abandoned Methodist church built in the 1880s", "0407", 4)],
                   [("CS00960 (394)", "Exploring the majestic Cologne Cathedral", "0407",
                     "Dự phòng 1"),
                    ("CS01162 (577)", "Priests bless people with holy water", "0447",
                     "Không dùng")])
    assert cid_excel.find_file(tmp_path) == x
    rows = cid_excel.load(x)
    assert [(r.scene, r.backup) for r in rows] == [(157, False), (283, False), (407, False),
                                                  (407, True)]
    assert rows[0].score == "4.5" and rows[3].clip.startswith("CS00960 (394) - Exploring")
    files = [Path(f"/p/{n}.mp4") for n in (
        "CS03147 (4) - Butler Wash 1,000 year old ruins",
        "CS01162 (1212) - Children and adults await communion",
        "CS01162 (577) - Priests bless people with holy water at outdoor ceremony",
        "CS02450_32 - Gothic and Venus candles in unique setting",
        "CS02269A (789) - Person finds comfort in a pink Bible")]
    m = cid_excel.match_clip
    assert m(rows[0].clip, files) == files[0]                       # gạch ngang – ≠ -
    assert m("CS01162 (577) – Priests bless", files) == files[2]   # trùng mã, khác số
    assert m("CS01162", files) is None                              # mơ hồ
    assert m("CS02450_32 - Gothic and Venus candles", files) == files[3]
    assert m("CS02269A (789)", files) == files[4]
    assert m("CS99999 (1) - Không có", files) is None


def test_draft_follows_the_excel_plan_first_rows(tmp_path, monkeypatch):
    _real_pycapcut(monkeypatch)
    pool = _project(tmp_path, 40, 6.0)
    for n in ("CS02052 (3329) - Shrine with Jesus cross", "CS04703 (105) - POV hidden church"):
        _clip(pool / f"{n}.mp4", "testsrc2", 12)
    _plan_xlsx(tmp_path / "Phuong_an_chen_CID_Thu.xlsx",
               [("CS00960 (394) – Exploring the majestic Cologne Cathedral", "0003", 4),  # 15% đầu
                ("CS00536 (333) – People walk past the White House", "0012", 4),
                ("CS02052 (3329) – Shrine with Jesus cross", "0021", 4),
                ("CS04703 (105) – POV hidden church", "0030", 3.5),
                ("CS00862 (1107) – Panoramic view of misty mountains", "0033", 3)])
    from capcut_draft_studio.capcut_engine import build
    from capcut_draft_studio.media import scan_assets, validate
    logs: list[str] = []
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="ep",
                 capcut_drafts=tmp_path / "drafts", register_root_meta=False, gap_mode="fixed",
                 enable_claim=False, enable_cid_clips=True, cid_pool_dir=pool,
                 cid_source="excel", cid_clip_min=8, cid_clip_max=8)
    assets = scan_assets(s, logs.append)
    plan = validate(s, assets, logs.append)
    build(s, assets, plan, logs.append)
    rep = cid_clips.load_report(tmp_path / "_capcut_draft_studio" / "cid-khai-bao.json")
    start = {p.number: p.start for p in plan}
    # dòng 1 (cảnh 3) nằm trong 15% đầu → bỏ, lấy 3 dòng kế tiếp theo đúng thứ tự
    assert [e.title.split(" ")[0] for e in rep.entries] == ["CS00536", "CS02052", "CS04703"]
    for e, sc in zip(rep.entries, (12, 21, 30)):
        assert e.start == int(-(-start[sc] // 1))          # giây chẵn đầu tiên của cảnh
        assert e.end - e.start == 8
        assert e.plan_note.startswith(f"theo file Excel: cảnh {sc:04d}")
    assert any("CS00960" in m and "15% đầu" in m for m in logs if m.startswith("[WARN]"))
    assert any("Clip CID theo file phương án: Phuong_an_chen_CID_Thu.xlsx" in m for m in logs)
    # bảng khai báo vẫn như cũ: 6 cột A–F, tên clip đúng tên file
    assert rep.rows()[0][1] == "CS00536 (333) - People walk past the White House"
    assert rep.rows()[0][2] == cid_clips.fmt_time(rep.entries[0].start)


def test_excel_mode_without_a_file_explains_itself(tmp_path, monkeypatch):
    _real_pycapcut(monkeypatch)
    pool = _project(tmp_path, 30, 6.0)
    from capcut_draft_studio.capcut_engine import build
    from capcut_draft_studio.media import BuildError, scan_assets, validate
    s = Settings(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="ep",
                 capcut_drafts=tmp_path / "drafts", register_root_meta=False,
                 enable_claim=False, enable_cid_clips=True, cid_pool_dir=pool,
                 cid_source="excel")
    assets = scan_assets(s, lambda m: None)
    plan = validate(s, assets, lambda m: None)
    with pytest.raises(BuildError, match="file Excel phương án"):
        build(s, assets, plan, lambda m: None)
