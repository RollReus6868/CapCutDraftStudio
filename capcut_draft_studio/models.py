from __future__ import annotations
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Callable, Literal

LogFn = Callable[[str], None]
Mode = Literal["CUT", "SLOW", "SPEEDUP", "IMAGE"]

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
SFX_EXTS = AUDIO_EXTS
FORBIDDEN = '<>:"/\\|?*'

@dataclass
class Settings:
    input_dir: Path
    channel_dir: Path
    draft_name: str
    capcut_drafts: Path
    sfx_library_dir: Path = Path("assets/sfx-library")
    sub_styles_dir: Path = Path("assets/sub-styles")
    logo_path: Path | None = None
    claim_path: Path | None = None
    bgm_dir: Path | None = None
    subtitle_file: Path | None = None
    width: int = 1920
    height: int = 1080
    fps: int = 30
    claim_dur: float = 1.1
    min_speed: float = 0.75
    trans_dur: float = 0.47
    voice_vol: float = 3.16
    bgm_intro_vol_high: float = 1.0
    bgm_intro_vol_low: float = 0.56
    bgm_body_vol: float = 0.18
    bgm_intro_high_dur: float = 12.0
    bgm_intro_max_dur: float = 59.0
    impact_times: list[float] = field(default_factory=list)
    impact_vol: float = 1.48
    logo_x: float = 0.949
    logo_y: float = -0.91
    logo_scale: float = 0.09
    sub_max_words: int = 12
    sub_target_sec: float = 3.0
    hook_overrides: dict[str, int] = field(default_factory=dict)
    crossfade_sec: float = 1.5
    # Khoảng lặng chèn sau mỗi cảnh để hội thoại không dính liền nhau.
    # Hình của cảnh đó được kéo dài để lấp khoảng lặng (không bao giờ đen màn).
    # Đặt 0.0 để quay lại đúng hành vi các bản trước 0.4.0.
    scene_gap: float = 0.4
    # "smart" = tự đoán theo lời thoại (xem gaps.py); "fixed" = nghỉ đều nhau
    gap_mode: str = "smart"
    gap_short_mul: float = 0.5
    gap_long_mul: float = 1.6
    #: {"số cảnh": "join|short|full|long|<số giây>"} — người dùng đặt riêng
    gap_overrides: dict[str, str] = field(default_factory=dict)
    video_vol: float = 1.0
    image_anim: str = "variety"
    # --- bóng đổ phụ đề (mặc định bật, độ mờ 90%) ---
    sub_shadow: bool = True
    sub_shadow_alpha: float = 0.9
    sub_shadow_angle: float = -45.0
    sub_shadow_distance: float = 5.0
    sub_shadow_smoothing: float = 0.45
    sub_shadow_color: str = "#000000"
    # --- render video ---
    render_engine: str = "ffmpeg"      # ffmpeg | capcut
    render_out_dir: Path | None = None
    render_res: str = "source"          # source | 2160 | 1440 | 1080 | 720 | 480
    render_fps: int = 0                 # 0 = dùng fps của project
    render_crf: int = 20
    render_preset: str = "medium"
    render_codec: str = "h264"          # h264 | h265
    render_audio_kbps: int = 192
    render_burn_subs: bool = True
    render_hw: str = "auto"             # auto | cpu
    music_roles: dict[str, dict] = field(default_factory=dict)
    sfx_roles: dict[str, str] = field(default_factory=dict)
    subtitle_source: str = "auto"
    subtitle_style: str = ""
    excel_script_col: str = ""
    excel_scene_col: str = ""
    excel_sheet: str = ""
    transition_type: str = "叠化"
    logo_choice: str = ""
    claim_choice: str = ""
    enable_subtitles: bool = True
    enable_logo: bool = True
    enable_claim: bool = True
    enable_bgm: bool = True
    enable_impact: bool = True
    enable_voice: bool = True
    enable_transition: bool = True
    enable_slow: bool = True
    enable_cut: bool = True
    register_root_meta: bool = True
    # --- 0.5.6 ---
    #: Phóng to mọi ảnh/video (phần trăm). 100 = như cũ; giao diện mặc định 102
    #: để lấp viền đen khi ảnh/video không đúng tỉ lệ khung hình.
    visual_zoom: float = 100.0
    #: "number" = chèn nhạc nền theo số thứ tự file (1, 2, 3 … 10); "random" = xáo trộn
    bgm_order: str = "number"
    # --- 0.5.7: nhạc CID — 1 bài ngẫu nhiên trong folder, đặt ở cuối video ---
    enable_cid: bool = False
    cid_dir: Path | None = None
    cid_vol: float = 1.0
    # --- 0.5.8: mã QR góc dưới phải, dài bằng video intro ---
    enable_qr: bool = False
    qr_path: Path | None = None
    qr_x: float = 0.84          # toạ độ CapCut (-1..1), dương = phải
    qr_y: float = -0.74         # âm = xuống dưới
    qr_scale: float = 0.135     # 0.135 ≈ cao 13.5% khung hình
    qr_dur: float = 5.0         # dùng khi không có video intro

    def qr_file(self) -> Path | None:
        p = self.qr_path
        return Path(p) if self.enable_qr and p and Path(p).is_file() else None
    # --- intro / outro (0.5.2): video chèn trước cảnh đầu / sau cảnh cuối ---
    enable_intro: bool = False
    intro_path: Path | None = None
    enable_outro: bool = False
    outro_path: Path | None = None
    # --- 0.5.9: intro có thể là ẢNH (đứng yên intro_img_dur giây) ---
    intro_img_dur: float = 5.0
    # --- 0.5.9: video quảng cáo chèn SAU cảnh số ad_after ("5" hoặc "5, 12") ---
    enable_ad: bool = False
    ad_path: Path | None = None
    ad_after: str = ""

    # --- 0.6.0: đồ họa chữ (thẻ chương, trích dẫn, câu chốt, dấu mộc, danh sách…)
    #: Bật = đọc file overlay*.xlsx/.csv trong folder VIDEO (không có file thì bỏ qua)
    enable_overlays: bool = True
    #: Chỉ định file khác thay vì tự tìm trong folder VIDEO
    overlay_file: Path | None = None
    overlay_accent: str = "#C9A45C"
    overlay_stamp: str = "#B3261E"
    overlay_box_alpha: float = 0.80
    overlay_scale: float = 1.0
    overlay_typewriter: bool = True
    #: 0.6.2: chữ hiện đúng lúc giọng đọc nói tới (False = luôn hiện ở đầu cảnh)
    overlay_sync: bool = True
    #: 0.7.0: vẽ TERM, TIMELINE bằng Remotion (clip chuyển động); cần cài Node.js + Remotion
    enable_remotion: bool = False
    #: 0.7.3: hai đồ họa chồng vùng hình + thời gian → đồ họa trước tắt khi đồ họa sau hiện
    overlay_avoid_overlap: bool = True
    #: 0.7.4: chữ trích dẫn hiện trước giọng đọc (giây) để người xem kịp đọc
    overlay_quote_lead: float = 0.75
    #: 0.8.0: bộ giao diện đồ họa chữ — "file" = theo sheet GIAO DIEN của file đồ họa
    overlay_pack: str = "file"
    # --- 0.9.0: clip CID (Claim ID) chèn giữa video — xem cid_clips.py ---
    enable_cid_clips: bool = False
    #: thư mục NGÁCH trong _CID-Pool/ (vd "_CID-Pool/1. Kinh thánh") — mỗi kênh một ngách
    cid_pool_dir: Path | None = None
    cid_clip_count: int = 3          # 2 hoặc 3 clip mỗi video
    cid_clip_min: int = 6            # độ dài mỗi đoạn (giây nguyên), kẹp 6–20 (v2.8: 5–20 s, > 5 s)
    cid_clip_max: int = 10           # v2.8 khuyến nghị 5,5–10 s
    #: Ma_Tap khai báo ở cột F (trống = tên project)
    cid_ma_tap: str = ""
    #: 0.10.1: clip không phải 16:9 (kho UZU phần lớn là clip dọc): "fill" = phóng to lấp
    #: đầy khung, cắt bớt trên–dưới; "blur" = giữ trọn hình, hai bên nền mờ
    cid_fit: str = "fill"
    #: 0.10.2: kiểu "black" = giữ trọn hình, nền đen; độ mờ nền của kiểu "blur" (0–100)
    cid_blur: int = 60
    #: 0.10.4: "auto" = tool tự chọn clip theo lời thoại; "excel" = theo file Excel phương án
    #: (N dòng đầu); cid_excel_path trống = tự tìm *CID*.xlsx trong folder VIDEO
    cid_source: str = "auto"
    cid_excel_path: Path | None = None
    # --- 0.10.0: nhạc theo chặng + hiệu ứng âm thanh theo file *_am_thanh.xlsx (chế độ chỉ ảnh)
    #: Bật = đọc file âm thanh trong folder VIDEO: đặt nhạc từng chặng (thay nhạc nền),
    #: hiệu ứng / tiếng nền theo cảnh và áp cột `nghi` vào khoảng nghỉ
    enable_sound_plan: bool = False
    #: Chỉ định file khác thay vì tự tìm file có chữ "am_thanh" trong folder VIDEO
    sound_file: Path | None = None
    #: Folder các bài nhạc theo chặng (001, 002…); trống = folder Music trong folder VIDEO
    sound_music_dir: Path | None = None
    #: Folder file hiệu ứng; trống = SFX trong folder VIDEO / folder KÊNH / kho SFX của tool
    sound_sfx_dir: Path | None = None
    sound_music_vol: float = 0.18
    sound_sfx_vol: float = 1.0
    #: NOI_NHAC: hai bài chồng mờ vào nhau chừng này giây
    sound_crossfade: float = 2.0
    #: áp cột `nghi` của file vào khoảng nghỉ sau cảnh (mức bạn đặt tay vẫn thắng)
    sound_apply_gaps: bool = True

    def intro_file(self) -> Path | None:
        p = self.intro_path
        return Path(p) if self.enable_intro and p and Path(p).is_file() else None

    def intro_is_image(self) -> bool:
        p = self.intro_file()
        return bool(p and p.suffix.lower() in IMAGE_EXTS)

    def ad_file(self) -> Path | None:
        p = self.ad_path
        return Path(p) if self.enable_ad and p and Path(p).is_file() else None

    def ad_scenes(self) -> list[int]:
        """Các số cảnh mà SAU nó chèn quảng cáo (rỗng nếu tắt / chưa chọn file)."""
        if not self.ad_file():
            return []
        from .inserts import parse_scene_list
        return parse_scene_list(self.ad_after)

    def outro_file(self) -> Path | None:
        p = self.outro_path
        return Path(p) if self.enable_outro and p and Path(p).is_file() else None

    def jsonable(self) -> dict:
        d = asdict(self)
        for k, v in list(d.items()):
            if isinstance(v, Path): d[k] = str(v)
        return d

@dataclass
class Assets:
    audios: dict[int, Path] = field(default_factory=dict)
    videos: dict[int, Path] = field(default_factory=dict)
    images: dict[int, Path] = field(default_factory=dict)
    texts: dict[int, Path] = field(default_factory=dict)
    claim: Path | None = None
    logo: Path | None = None
    bgm_files: list[Path] = field(default_factory=list)
    impact: Path | None = None
    sfx_items: list[dict] = field(default_factory=list)

@dataclass
class ScenePlan:
    number: int
    audio_path: Path
    audio_duration: float
    mode: Mode
    visual_path: Path
    video_duration: float | None = None
    speed: float = 1.0
    start: float = 0.0
    gap: float = 0.0
    """Khoảng lặng sau giọng đọc của cảnh này (cảnh cuối luôn bằng 0)."""
    gap_level: str = "full"
    """join | short | full | long | manual — xem gaps.py."""
    gap_reason: str = ""
    """Vì sao chọn mức đó, để hiện trong bảng Cảnh quay."""

    @property
    def slot_duration(self) -> float:
        """Độ dài HÌNH của cảnh: giọng đọc + khoảng lặng."""
        return self.audio_duration + self.gap

    @property
    def audio_end(self) -> float:
        """Thời điểm giọng đọc kết thúc — phụ đề phải dừng ở đây."""
        return self.start + self.audio_duration

    @property
    def end(self) -> float:
        """Thời điểm cảnh (hình) kết thúc trên timeline."""
        return self.start + self.audio_duration + self.gap
