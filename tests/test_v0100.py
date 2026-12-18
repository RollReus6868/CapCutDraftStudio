"""0.10.0: nhạc theo chặng + hiệu ứng âm thanh đặt theo file *_am_thanh.xlsx.

Kiểm phần thuần (đọc file, chặng nhạc, cột nghỉ, khớp file hiệu ứng, lịch phát), rồi dựng
draft thật và render mp4 thật để chắc tiếng nằm đúng cảnh.
"""
from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from capcut_draft_studio import config, soundplan as snd
from capcut_draft_studio.models import Settings
from test_v059 import _mp4, _real_pycapcut, _segs, _wav

HEAD = ["scene", "until", "vi_tri", "loai", "am_thanh", "tu_khoa", "muc", "nghi", "ghi_chu"]


def _xlsx(path: Path, rows: list[list], nhac: list[list] | None = None) -> Path:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "AM THANH"
    ws.append(HEAD)
    for r in rows:
        ws.append(r)
    if nhac is not None:
        n = wb.create_sheet("NHAC")
        n.append(["bai", "tu_canh", "den_canh", "file"])
        for r in nhac:
            n.append(r)
    wb.create_sheet("HUONG DAN").append(["cot", "y nghia"])
    wb.save(path)
    return path


def _tone(path: Path, seconds: float, freq: float, amp: float = 0.5, rate: int = 8000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(rate * seconds)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * freq * i / rate)))
                               for i in range(n)))
    return path


ROWS = [
    ["0001", "0002", "dau", "NEN", "Gió", "desert wind ambience; wind", "nhe", "", ""],
    ["0002", "", "dau", "NHAN", "Boom", "deep cinematic boom", "vua", "1.2", ""],
    ["0003", "", "dau", "NGAT_NHAC", "Ngắt", "", "vua", "long", ""],
    ["0003", "", "cuoi", "DAN", "Riser", "short riser", "nhe", "", ""],
    ["0004", "", "dau", "LANG_NHAC", "Lặng", "", "vua", "", ""],
    ["0005", "", "dau", "CHUYEN", "Whoosh", "soft whoosh transition", "nhe", "", ""],
    ["0005", "", "dau", "NOI_NHAC", "Nối", "", "vua", "", ""],
    ["0006", "", "dau", "SFX", "Cửa", "stone door slide", "nhe", "", ""],
]


class P:
    """ScenePlan giả: giọng đọc 3s, nghỉ 0.5s."""
    def __init__(self, n, start, audio=3.0, gap=0.5):
        self.number, self.start, self.audio_duration, self.gap = n, start, audio, gap

    @property
    def audio_end(self):
        return self.start + self.audio_duration

    @property
    def end(self):
        return self.start + self.audio_duration + self.gap


def _plan(n=6):
    return [P(i, (i - 1) * 3.5, gap=0.5 if i < n else 0.0) for i in range(1, n + 1)]


# --------------------------------------------------------------------------- #
# phần thuần
# --------------------------------------------------------------------------- #
def test_find_and_load_file_derives_music_sections(tmp_path):
    f = _xlsx(tmp_path / "Ten_video_am_thanh.xlsx", ROWS)
    (tmp_path / "overlay.xlsx").write_bytes(b"x")
    assert snd.find_sound_file(tmp_path) == f
    sf = snd.load_sound_file(f)
    assert sf.errors == []
    assert [r.loai for r in sf.rows][:2] == ["NEN", "NHAN"]
    assert sf.rows[0].tu_khoa == ["desert wind ambience", "wind"]
    # chặng: mở ở cảnh 1, rồi ở mỗi dòng nối / ngắt nhạc (3, 4, 5)
    assert [(c.bai, c.first, c.last, c.into) for c in sf.chang] == [
        (1, 1, 2, "NGAT"), (2, 3, 3, "LANG"), (3, 4, 4, "NOI"), (4, 5, None, "END")]
    assert sf.kinds_by_scene()[3] == ["ngắt nhạc", "dẫn"]


def test_nhac_sheet_wins_and_bad_rows_are_reported(tmp_path):
    rows = ROWS + [["0007", "", "giua", "SFX", "", "x", "nhe", "", ""],
                   ["0008", "", "dau", "BUM", "", "x", "nhe", "", ""],
                   ["abc", "", "dau", "SFX", "", "x", "nhe", "", ""],
                   ["0009", "0004", "dau", "NEN", "", "x", "nhe", "", ""]]
    f = _xlsx(tmp_path / "a_am_thanh.xlsx", rows,
              nhac=[[1, 1, 3, "intro.wav"], [2, 4, 6, ""]])
    sf = snd.load_sound_file(f)
    assert len(sf.errors) == 4
    assert any("vi_tri" in e for e in sf.errors) and any("BUM" in e for e in sf.errors)
    assert [(c.bai, c.first, c.last, c.into, c.file) for c in sf.chang] == [
        (1, 1, 3, "LANG", "intro.wav"), (2, 4, 6, "END", "")]
    errs, _ = snd.check(sf, [1, 2, 3, 4, 5])
    assert any("cảnh số 6" in e for e in errs)


def test_gap_column_goes_to_scene_before_a_music_cut(tmp_path):
    sf = snd.load_sound_file(_xlsx(tmp_path / "x_am_thanh.xlsx", ROWS))
    # NGAT_NHAC ở cảnh 3 (đầu chặng mới) → khoảng nghỉ SAU cảnh 2; NHAN ở cảnh 2 → sau cảnh 2
    # nhưng dòng NGAT đứng sau trong file nên thắng
    assert snd.gap_overrides(sf, [1, 2, 3, 4, 5, 6]) == {"2": "long"}
    rows = [["0002", "", "dau", "NHAN", "", "boom", "vua", "1.2", ""],
            ["0004", "", "dau", "NGAT_NHAC", "", "", "vua", "long", ""]]
    sf = snd.load_sound_file(_xlsx(tmp_path / "y_am_thanh.xlsx", rows))
    assert snd.gap_overrides(sf, [1, 2, 3, 4]) == {"2": "1.2", "3": "long"}


def test_sfx_index_matches_keywords_and_explicit_file(tmp_path):
    lib = tmp_path / "SFX"
    for name in ("Deep Cinematic Boom 01.wav", "deep_cinematic_boom_02.wav",
                 "whoosh-transition-soft.mp3", "ambience/desert wind.wav", "stone door.wav"):
        (lib / name).parent.mkdir(parents=True, exist_ok=True)
        (lib / name).write_bytes(b"RIFF")
    idx = snd.SfxIndex([lib])
    row = lambda kw, scene=1, file="": snd.SoundRow(scene, None, "dau", "SFX", "", kw, file=file)
    a = idx.find(row(["deep cinematic boom"], 1))
    b = idx.find(row(["deep cinematic boom"], 2))
    assert {a.name, b.name} == {"Deep Cinematic Boom 01.wav", "deep_cinematic_boom_02.wav"}
    assert idx.find(row(["soft whoosh transition"])).name == "whoosh-transition-soft.mp3"
    # thư mục cha cũng tính là chữ của file: "ambience" + "desert wind"
    assert idx.find(row(["desert wind ambience"])).name == "desert wind.wav"
    assert idx.find(row(["stone door slide"])).name == "stone door.wav"      # 2/3 chữ
    assert idx.find(row(["thunder clap"])) is None
    assert idx.find(row(["x"], file="stone door.wav")).name == "stone door.wav"


def test_map_music_by_number_then_order(tmp_path):
    ch = [snd.Chang(1, 1), snd.Chang(2, 5), snd.Chang(3, 9, file="dac biet.mp3")]
    d = tmp_path / "Music"
    d.mkdir()
    for n in ("002.mp3", "001 - Warm.mp3", "dac biet.mp3"):
        (d / n).write_bytes(b"x")
    m = snd.map_music(ch, snd.music_files(d), d)
    assert {k: v.name for k, v in m.items()} == {1: "001 - Warm.mp3", 2: "002.mp3",
                                                 3: "dac biet.mp3"}
    e = tmp_path / "E"
    e.mkdir()
    for n in ("b.mp3", "a.mp3"):
        (e / n).write_bytes(b"x")
    assert [v.name for v in snd.map_music(ch[:2], snd.music_files(e), e).values()] == \
        ["a.mp3", "b.mp3"]


def test_schedule_music_transitions_and_effects(tmp_path):
    sf = snd.load_sound_file(_xlsx(tmp_path / "x_am_thanh.xlsx", ROWS))
    plan = _plan(6)
    music = {k: tmp_path / f"m{k}.wav" for k in (1, 2, 3, 4)}
    lens = {**{str(v): 30.0 for v in music.values()}}

    class Idx:
        def find(self, r):
            return tmp_path / f"{r.loai}.wav"
    lens.update({str(tmp_path / f"{k}.wav"): ln for k, ln in
                 (("NEN", 2.0), ("NHAN", 9.0), ("DAN", 2.0), ("CHUYEN", 1.0), ("SFX", 1.5))})
    sch = snd.schedule(sf, plan, music, Idx(), music_vol=0.2, sfx_vol=1.0, crossfade=2.0,
                       dur_of=lambda p: lens[str(p)])
    nhac = [e for e in sch.events if e.kind == "nhac"]
    assert [(e.label, round(e.start, 3), round(e.end, 3)) for e in nhac] == [
        ("bài 001", 0.0, 6.55),     # NGAT: dừng 0.05s sau giọng cảnh 2 (hết đọc ở 6.5s)
        ("bài 002", 7.0, 10.5),     # LANG: mờ hết đúng ranh giới cảnh 4
        ("bài 003", 10.5, 16.0),    # NOI: chạy quá ranh giới 2s để chồng mờ với bài sau
        ("bài 004", 14.0, 20.5)]    # bài cuối tới hết video
    assert nhac[0].fade_out == snd.NGAT_FADE and nhac[1].fade_in == snd.FADE_IN_AFTER["NGAT"]
    assert nhac[1].fade_out == pytest.approx(min(snd.LANG_FADE, 3.5 / 2)) and nhac[2].fade_in == 1.0
    assert nhac[2].fade_out == 2.0 and nhac[3].fade_in == 2.0
    assert nhac[3].fade_out == pytest.approx(min(snd.END_FADE, 6.5 / 2))
    assert all(e.volume == 0.2 for e in nhac)
    by = {e.label: e for e in sch.events if e.kind == "sfx"}
    assert by["Boom"].start == 3.5 and by["Boom"].length == 6.0          # cắt còn 6s
    assert by["Boom"].volume == pytest.approx(snd.LEVELS["vua"])
    assert by["Riser"].end == pytest.approx(plan[2].end)                 # dẫn: hết đúng cảnh 4
    assert by["Whoosh"].start == plan[4].start
    nen = [e for e in sch.events if e.kind == "nen"]
    # tiếng nền 2s phủ cảnh 1–2 (7s) bằng cách lặp, các lượt chồng mờ nhau
    assert nen[0].start == 0.0 and nen[-1].end == pytest.approx(plan[1].end)
    assert all(b.start < a.end for a, b in zip(nen, nen[1:]))
    assert sch.music_used == 4 and not sch.sfx_missing


def test_music_shorter_than_section_loops_and_missing_files_are_counted(tmp_path):
    rows = [["0004", "", "dau", "NOI_NHAC", "", "", "vua", "", ""],
            ["0002", "", "dau", "SFX", "", "nothing here", "nhe", "", ""]]
    sf = snd.load_sound_file(_xlsx(tmp_path / "x_am_thanh.xlsx", rows))
    plan = _plan(6)

    class Idx:
        def find(self, r):
            return None
    sch = snd.schedule(sf, plan, {1: tmp_path / "short.wav"}, Idx(), music_vol=0.2,
                       sfx_vol=1.0, crossfade=2.0, dur_of=lambda p: 4.0)
    loop = [e for e in sch.events if e.kind == "nhac"]
    assert loop[0].start == 0.0 and loop[-1].end == pytest.approx(plan[3].start + 2.0)
    for a, b in zip(loop, loop[1:]):
        assert b.start == pytest.approx(a.end - min(snd.LOOP_FADE, 1.0))
    assert sch.music_missing == [2] and len(sch.sfx_missing) == 1


def test_assign_tracks_never_overlaps_on_one_lane():
    ev = lambda s, l: snd.AudioEvent("sfx", Path("a"), s, l, 1.0)
    out = snd.assign_tracks([ev(0, 2), ev(1, 2), ev(2, 1), ev(2.0005, 1), ev(5, 1)])
    lanes: dict[int, list] = {}
    for e, i in out:
        lanes.setdefault(i, []).append(e)
    for es in lanes.values():
        es.sort(key=lambda e: e.start)
        for a, b in zip(es, es[1:]):
            assert a.end <= b.start - 1e-3
    # sát nhau dưới 1 ms cũng tách track (pycapcut làm tròn µs từng đầu mút)
    assert max(i for _, i in out) == 3


def test_settings_are_persisted_per_channel():
    for k in ("enable_sound_plan", "sound_music_vol", "sound_sfx_vol", "sound_crossfade",
              "sound_apply_gaps", "sound_sfx_dir"):
        assert k in config.DEFAULT_CHANNEL_KEYS
    s = Settings(Path("."), Path("."), "d", Path("."))
    assert s.enable_sound_plan is False and s.sound_music_vol == 0.18


# --------------------------------------------------------------------------- #
# validate + draft thật + render thật
# --------------------------------------------------------------------------- #
def _project(tmp_path: Path, n: int = 6, sec: float = 3.0):
    Image = pytest.importorskip("PIL.Image")
    for i in range(1, n + 1):
        _wav(tmp_path / "Audio" / f"{i}.wav", sec)
        (tmp_path / "Images").mkdir(exist_ok=True)
        Image.new("RGB", (64, 36), (200, 200, 200)).save(tmp_path / "Images" / f"{i}.png")
        (tmp_path / "Texts").mkdir(exist_ok=True)
        (tmp_path / "Texts" / f"{i}.txt").write_text(f"Cau so {i} day.", encoding="utf-8")
    _wav(tmp_path / "CH" / "BGM" / "1.wav", 60)
    (tmp_path / "CH").mkdir(exist_ok=True)
    (tmp_path / "drafts").mkdir()
    for k, f in ((1, 220), (2, 440), (3, 660), (4, 880)):
        _tone(tmp_path / "Music" / f"{k:03d}.wav", 20.0, f, 0.4)
    _tone(tmp_path / "SFX" / "deep cinematic boom.wav", 1.5, 1500, 0.6)
    _tone(tmp_path / "SFX" / "soft whoosh transition.wav", 0.8, 2500, 0.6)
    _tone(tmp_path / "SFX" / "short riser.wav", 1.0, 3000, 0.6)
    _tone(tmp_path / "SFX" / "desert wind ambience.wav", 2.0, 120, 0.3)
    _tone(tmp_path / "SFX" / "stone door slide.wav", 1.0, 1800, 0.6)
    _xlsx(tmp_path / "video_am_thanh.xlsx", ROWS)
    return Image


def _settings(tmp_path, **kw):
    base = dict(input_dir=tmp_path, channel_dir=tmp_path / "CH", draft_name="d",
                capcut_drafts=tmp_path / "drafts", register_root_meta=False,
                scene_gap=0.4, gap_mode="fixed", enable_claim=False, enable_logo=False,
                enable_subtitles=False, image_anim="off", enable_sound_plan=True)
    base.update(kw)
    return Settings(**base)


def test_validate_applies_gap_column_and_user_override_wins(tmp_path):
    _project(tmp_path)
    from capcut_draft_studio.media import scan_assets, validate
    logs: list[str] = []
    s = _settings(tmp_path)
    plan = validate(s, scan_assets(s, lambda m: None), logs.append, collect_errors=True)
    assert plan.errors == []
    gaps = {p.number: (round(p.gap, 3), p.gap_reason) for p in plan}
    assert gaps[2][0] == pytest.approx(0.4 * 1.6) and "theo file âm thanh" in gaps[2][1]
    assert gaps[1][0] == pytest.approx(0.4)
    assert plan.sounds[3] == ["ngắt nhạc", "dẫn"]
    assert any("4 chặng nhạc, có file 4" in m and "tìm thấy file 5" in m for m in logs)
    s = _settings(tmp_path, gap_overrides={"2": "0.1"})
    plan = validate(s, scan_assets(s, lambda m: None), lambda m: None)
    assert plan[1].gap == pytest.approx(0.1) and "bạn đặt riêng" in plan[1].gap_reason
    s = _settings(tmp_path, sound_apply_gaps=False)
    plan = validate(s, scan_assets(s, lambda m: None), lambda m: None)
    assert plan[1].gap == pytest.approx(0.4)
    # tắt tính năng: file nằm đó cũng không đổi gì
    s = _settings(tmp_path, enable_sound_plan=False)
    plan = validate(s, scan_assets(s, lambda m: None), lambda m: None, collect_errors=True)
    assert plan[1].gap == pytest.approx(0.4) and plan.sounds == {}


def test_validate_reports_unknown_scene(tmp_path):
    _project(tmp_path)
    _xlsx(tmp_path / "video_am_thanh.xlsx", ROWS + [["0040", "", "dau", "SFX", "", "x", "nhe", "", ""]])
    from capcut_draft_studio.media import scan_assets, validate
    s = _settings(tmp_path)
    plan = validate(s, scan_assets(s, lambda m: None), lambda m: None, collect_errors=True)
    assert any("Âm thanh (video_am_thanh.xlsx)" in e and "cảnh số 40" in e for e in plan.errors)


def _draft(tmp_path, s):
    from capcut_draft_studio.capcut_engine import build
    from capcut_draft_studio.media import scan_assets, validate
    assets = scan_assets(s, lambda m: None)
    plan = validate(s, assets, lambda m: None)
    logs: list[str] = []
    d = json.loads((build(s, assets, plan, logs.append) / "draft_content.json")
                   .read_text(encoding="utf-8"))
    return {t["name"]: t for t in d["tracks"]}, plan, logs


def test_draft_places_music_sections_and_effects_on_their_scenes(tmp_path, monkeypatch):
    _real_pycapcut(monkeypatch)
    _project(tmp_path)
    tracks, plan, logs = _draft(tmp_path, _settings(tmp_path))
    assert not [n for n in tracks if n.startswith("bgm")]       # nhạc nền kênh không dùng
    nhac = sorted((x for n, t in tracks.items() if n.startswith("am_nhac") for x in _segs(t)),
                  key=lambda x: x[0])
    starts = [round(st, 3) for st, _, _ in nhac]
    assert starts == pytest.approx([0.0, plan[2].start, plan[3].start, plan[4].start], abs=1e-3)
    names = [Path(x[2]["material_id"]).name for x in nhac]      # material id, không phải tên
    assert len(names) == 4
    # NGAT: bài 1 dừng ngay sau giọng cảnh 2, trước khi cảnh 3 bắt đầu (có khoảng lặng)
    assert nhac[0][0] + nhac[0][1] == pytest.approx(plan[1].audio_end + 0.05, abs=1e-3)
    assert nhac[0][0] + nhac[0][1] < plan[2].start - 0.3
    # NOI: bài 3 chồng 2s lên bài 4, nằm khác track
    assert nhac[2][0] + nhac[2][1] == pytest.approx(plan[4].start + 2.0, abs=1e-3)
    sfx = sorted((x for n, t in tracks.items() if n.startswith("am_sfx") for x in _segs(t)),
                 key=lambda x: x[0])
    assert [round(st, 3) for st, _, _ in sfx] == pytest.approx(
        [plan[1].start, plan[2].end - 1.0, plan[4].start, plan[5].start], abs=1e-3)
    nen = [x for n, t in tracks.items() if n.startswith("am_nen") for x in _segs(t)]
    assert min(x[0] for x in nen) == 0.0
    assert max(x[0] + x[1] for x in nen) == pytest.approx(plan[1].end, abs=1e-3)
    assert any("Đã đặt" in m for m in logs)
    # khoảng nghỉ sau cảnh 2 = mức "long" của dòng ngắt nhạc
    assert plan[1].gap == pytest.approx(0.64)


def test_draft_sound_pauses_around_mid_roll_ad(tmp_path, monkeypatch):
    _real_pycapcut(monkeypatch)
    _project(tmp_path)
    ad = _mp4(tmp_path / "ad.mp4", 2.0)
    s = _settings(tmp_path, enable_ad=True, ad_path=ad, ad_after="4")
    tracks, plan, _ = _draft(tmp_path, s)
    from capcut_draft_studio.capcut_engine import clip_len
    ad_at, ad_len = plan[3].end, clip_len(ad, "qc")
    every = [x for n, t in tracks.items() if n.startswith("am_") for x in _segs(t)]
    for st, du, _ in every:
        assert st + du <= ad_at + 1e-3 or st >= ad_at + ad_len - 1e-3
    # bài 3 (NOI, chạy qua điểm chèn) bị cắt đôi, phần sau đọc tiếp đúng chỗ dừng
    after = [x for x in every if abs(x[0] - (ad_at + ad_len)) < 1e-3]
    assert any(x[2]["source_timerange"]["start"] > 0 for x in after)


def test_feature_off_draft_is_unchanged(tmp_path, monkeypatch):
    _real_pycapcut(monkeypatch)
    _project(tmp_path)
    tracks, _, _ = _draft(tmp_path, _settings(tmp_path, enable_sound_plan=False))
    assert not [n for n in tracks if n.startswith("am_")]
    assert [n for n in tracks if n.startswith("bgm")]


def test_render_mixes_music_by_section_with_a_real_silence_at_the_cut(tmp_path):
    ff = shutil.which("ffmpeg")
    if not ff:
        pytest.skip("cần ffmpeg")
    np = pytest.importorskip("numpy")
    _project(tmp_path)
    from capcut_draft_studio import render
    from capcut_draft_studio.media import scan_assets, validate
    s = _settings(tmp_path, width=320, height=180, fps=10, enable_transition=False,
                  render_preset="veryfast")
    assets = scan_assets(s, lambda m: None)
    plan = validate(s, assets, lambda m: None)
    out = tmp_path / "out.mp4"
    render.Renderer(render.RenderJob("t", s, assets, plan, out), log=lambda m: None).run()
    pcm = subprocess.run([ff, "-loglevel", "error", "-i", str(out), "-ac", "1", "-ar", "16000",
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout
    x = np.frombuffer(pcm, dtype="<i2").astype(float) / 32768

    def spectrum(t, w=0.4):
        a = x[int(t * 16000):int((t + w) * 16000)]
        mag = np.abs(np.fft.rfft(a * np.hanning(len(a))))
        f = np.fft.rfftfreq(len(a), 1 / 16000)
        return f, mag, float(np.sqrt(np.mean(a ** 2)))

    def strong(t, freq):
        f, mag, _ = spectrum(t)
        band = mag[(f > freq - 15) & (f < freq + 15)].max()
        return band > 0.2 * mag.max()

    assert strong(0.3 + 1.0, 220)                     # chặng 1: bài 001
    assert strong(plan[2].start + 1.5, 440)           # chặng 2 sau tiếng ngắt: bài 002
    assert strong(plan[3].start + 1.5, 660)           # chặng 3: bài 003
    assert strong(plan[5].start + 1.6, 880)           # chặng 4: bài 004
    assert strong(plan[1].start + 0.1, 1500)          # nhấn ở đầu cảnh 2
    # khoảng lặng thật giữa chặng 1 và 2: sau giọng cảnh 2 tới đầu cảnh 3, nhạc (200 Hz
    # trở lên) im hẳn; chỉ còn tiếng nền 120 Hz đang mờ dần
    def music_level(t, w=0.2):
        f, mag, _ = spectrum(t, w)
        return float(mag[(f > 180) & (f < 1000)].max())
    assert music_level(plan[1].audio_end + 0.25) < 0.05 * music_level(plan[1].start + 2.0)
