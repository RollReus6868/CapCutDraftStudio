from __future__ import annotations
import json, math, os, random, shutil, time
from dataclasses import replace
from pathlib import Path
from . import animations, cid_clips, inserts, motion, overlays, soundplan
from .models import Settings, Assets, ScenePlan, LogFn
from .media import BuildError, media_duration_sec, natural_key, _check, _noop_progress
from .subtitles import build_srt
from .styles import inject_subtitle_style, merge_shadow

def _cc():
    try:
        import pycapcut as cc
        return cc
    except Exception as e:
        raise BuildError("Thiếu pycapcut 0.0.3. Chạy install.bat hoặc: pip install -r requirements.txt") from e

def _sec(v: float) -> str: return f"{max(0.0,float(v)):.6f}s"

def apply_anim_key(seg, key: str, duration: float, zoom: float=1.0) -> str:
    """Gắn keyframe của MỘT hiệu ứng cụ thể vào segment. Trả về key đã dùng.

    `zoom` (vd 1.02) nhân vào keyframe phóng to; keyframe `uniform_scale` đè lên
    clip_settings nên phải nhân ở đây, nếu không ảnh có hiệu ứng mất phần phóng to.
    """
    cc=_cc()
    if key==animations.MODE_OFF or duration<=0: return animations.MODE_OFF
    specs=animations.keyframes_for(key)
    if not specs: return animations.MODE_OFF
    end=_sec(duration)
    for prop_name,start_val,end_val in specs:
        prop=getattr(cc.KeyframeProperty,prop_name)
        mul=zoom if prop_name=="uniform_scale" else 1.0
        seg.add_keyframe(prop,"0s",float(start_val)*mul)
        seg.add_keyframe(prop,end,float(end_val)*mul)
    return key

def apply_image_anim(seg, mode: str, duration: float, idx: int=0, picker=None, zoom: float=1.0) -> str:
    """Gắn hiệu ứng Ken Burns cho ảnh tĩnh.

    `picker` giữ trạng thái giữa các cảnh (cần cho chế độ ngẫu nhiên không lặp
    liền kề). Nếu không truyền, hàm tự tạo picker mới theo `mode` — giữ tương
    thích ngược với cách gọi cũ.
    """
    if picker is None: picker=animations.AnimPicker(mode)
    return apply_anim_key(seg,picker.pick(idx),duration,zoom)

_AUDIO_MATERIALS: dict[str, object] = {}

def _audio_material(cc, path: Path):
    """AudioMaterial có cache — một bài nhạc nền được dùng lại nhiều lần."""
    st=Path(path).stat()
    key=(str(path),st.st_size,st.st_mtime_ns)
    mat=_AUDIO_MATERIALS.get(key)
    if mat is None:
        mat=cc.AudioMaterial(str(path)); _AUDIO_MATERIALS[key]=mat
    return mat

def audio_len(path: Path) -> float:
    """Độ dài dùng được của file âm thanh trên timeline CapCut.

    pycapcut đo theo LUỒNG ÂM THANH, còn media_duration_sec đọc độ dài cả file
    (General) — với mp3 có ảnh bìa / khung trống hai số lệch nhau vài giây
    (180s vs 178.67s) và pycapcut báo "超出了素材时长". Lấy số nhỏ hơn.
    """
    dur=media_duration_sec(path)
    try:
        mdur=getattr(_audio_material(_cc(),path),"duration",None)
        if isinstance(mdur,(int,float)) and mdur>0: dur=min(dur,mdur/1e6)
    except Exception:
        pass
    return dur

_VIDEO_MATERIALS: dict[tuple, object] = {}

def video_len(path: Path) -> float:
    """Như audio_len nhưng cho video: pycapcut đo theo LUỒNG HÌNH, file có tiếng dài
    hơn hình vài ms (vd VIdeo_QC.mp4: 26.053s vs 26.050s) làm VideoSegment báo
    "超出了素材时长" — đó là lỗi chèn video intro của 0.5.6."""
    dur=media_duration_sec(path)
    try:
        st=Path(path).stat(); key=(str(path),st.st_size,st.st_mtime_ns)
        mat=_VIDEO_MATERIALS.get(key)
        if mat is None:
            mat=_cc().VideoMaterial(str(path)); _VIDEO_MATERIALS[key]=mat
        mdur=getattr(mat,"duration",None)
        if isinstance(mdur,(int,float)) and mdur>0: dur=min(dur,mdur/1e6)
    except Exception:
        pass
    return max(0.0,dur-1e-6)

def list_audio_files(folder) -> list[Path]:
    from .models import AUDIO_EXTS
    p=Path(folder) if folder else None
    if not p or not p.is_dir():return []
    return sorted([f for f in p.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS],
                  key=lambda f:natural_key(f.name))

def pick_cid(s: Settings, rng=None) -> Path | None:
    """Bài nhạc CID: chọn NGẪU NHIÊN 1 bài trong folder đã chọn (mỗi lần dựng)."""
    if not getattr(s,"enable_cid",False):return None
    files=list_audio_files(getattr(s,"cid_dir",None))
    if not files:raise BuildError("Đã bật nhạc CID nhưng folder nhạc CID không có file âm thanh nào.")
    return (rng or random.Random()).choice(files)

def cid_window(total: float, off: float, length: float) -> tuple[float,float]:
    """(bắt đầu, độ dài) của nhạc CID: kết thúc đúng lúc cảnh cuối kết thúc;
    bài dài hơn phần nội dung thì bắt đầu ngay cảnh đầu và bị cắt."""
    avail=max(0.0,total-off)
    ln=min(length,avail)
    return total-ln, ln

def add_audio(script, track: str, path: Path, start: float, want_len: float, volume: float=1.0, fade_in: float=0, fade_out: float=0,
              src_start: float=0.0):
    """`src_start` > 0: đọc file từ giây đó (phần sau của bài nhạc bị quảng cáo cắt đôi)."""
    cc=_cc(); dur=audio_len(path)
    try:mat=_audio_material(cc,path)
    except Exception:mat=str(path)
    src_start=max(0.0,float(src_start))
    seg_len=max(0.02,min(want_len,dur-src_start)-1e-6)
    if src_start>0:
        seg=cc.AudioSegment(mat,cc.trange(_sec(start),_sec(seg_len)),
                            source_timerange=cc.trange(_sec(src_start),_sec(seg_len)),volume=float(volume))
    else:
        seg=cc.AudioSegment(mat,cc.trange(_sec(start),_sec(seg_len)),volume=float(volume))
    if fade_in or fade_out: seg.add_fade(_sec(min(fade_in,seg_len/2)),_sec(min(fade_out,seg_len/2)))
    script.add_segment(seg,track); return seg

def _resolve_transition(cc,name: str):
    try:return getattr(cc.TransitionType,name)
    except Exception:
        try:return cc.TransitionType.叠化
        except Exception:return None

OVERLAY_LAYER=5   # relative_index track chữ đầu tiên (trên claim 2, logo 3, QR 4)
#: 0.7.4: mỗi lớp đồ họa chiếm một dải relative_index riêng (lớp trước → lớp sau), track
#: thứ 2, 3… của một lớp nằm TRONG dải đó. Trước đây track 2 của lớp 'main' (hộp nền)
#: nhảy lên trên lớp 'text' → hộp đồ họa thứ hai che mờ chữ của chính nó.
OVERLAY_TRACK_STRIDE=50


def overlay_index(layer: str, idx: int) -> int:
    """relative_index của track đồ họa chữ: lớp quyết định trước, số track sau —
    mọi track 'text' luôn nằm trên mọi track 'main' (CapCut vẽ index cao lên trên)."""
    return (OVERLAY_LAYER+overlays.LAYERS.index(layer)*OVERLAY_TRACK_STRIDE
            +min(max(0,idx),OVERLAY_TRACK_STRIDE-1))
BGM_LAYER=1   # relative_index của các track nhạc nền (xem chú thích ở build())

def resolve_music_roles(s: Settings, files: list[Path], rng=None):
    """[(file, là intro?, là nhạc nền?, hệ số âm lượng)] theo thứ tự sẽ chèn.

    `s.bgm_order`: "number" = theo số trong tên file (1, 2 … 10, 11 — không phải
    1, 10, 11, 2 như sắp xếp chữ); "random" = xáo trộn (truyền `rng` để cố định).
    """
    files=sorted(files,key=lambda f:natural_key(f.name)); out=[]
    if s.music_roles:
        for f in files:
            r=s.music_roles.get(f.name)
            if r is None:continue
            out.append((f,bool(r.get("intro")),bool(r.get("bg",True)),float(r.get("volume",r.get("volume_db",1.0)))))
    if not out:
        out=[(f,False,True,1.0) for f in files]
        if str(getattr(s,"bgm_order","number"))=="random":
            (rng or random.Random()).shuffle(out)
        # mặc định bài ĐẦU TIÊN (sau khi sắp/xáo) làm intro như các bản trước
        if out:out[0]=(out[0][0],True,True,1.0)
        return out
    if str(getattr(s,"bgm_order","number"))=="random":
        (rng or random.Random()).shuffle(out)
    return out

def register_root_meta(draft_path: Path, log: LogFn=print) -> None:
    meta_path=draft_path/"draft_meta_info.json"; root=draft_path.parent/"root_meta_info.json"
    if not meta_path.is_file() or not root.is_file():return
    try:
        meta=json.loads(meta_path.read_text(encoding="utf-8")); data=json.loads(root.read_text(encoding="utf-8")); store=data.setdefault("all_draft_store",[])
        # CapCut stores paths with forward slashes in some versions
        meta["draft_json_file"]=str((draft_path/"draft_content.json").resolve()).replace("\\","/")
        meta["streaming_edit_draft_ready"]=True
        did=meta.get("draft_id")
        idx=next((i for i,x in enumerate(store) if x.get("draft_id")==did),None)
        if idx is None:store.append(meta)
        else:store[idx]=meta
        backup=root.with_suffix(".json.bak-capcut-draft-studio")
        if not backup.exists():shutil.copy2(root,backup)
        root.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
        log("[BUILD] Đã đăng ký project vào root_meta_info.json (có backup).")
    except Exception as e:log(f"[WARN] Không đăng ký được root_meta_info.json: {e}")

def clip_len(path: Path, label: str) -> float:
    """Độ dài (giây) của file intro/outro; báo lỗi dễ hiểu nếu không đọc được."""
    try:
        d=float(video_len(Path(path)))
    except Exception as e:
        raise BuildError(f"Không đọc được độ dài file {label}: {Path(path).name} ({e})") from e
    if d<=0.05:raise BuildError(f"File {label} quá ngắn hoặc hỏng: {Path(path).name}")
    return d

def intro_len(s: Settings) -> float:
    """Độ dài phần intro: video → độ dài file; ảnh → s.intro_img_dur giây; tắt → 0."""
    intro=s.intro_file()
    if not intro:return 0.0
    if s.intro_is_image():
        d=float(getattr(s,"intro_img_dur",5.0) or 0.0)
        if d<0.1:raise BuildError("Thời lượng ảnh intro phải từ 0.1 giây trở lên.")
        return d
    return clip_len(intro,"intro")

def ad_timemap(s: Settings, plan: list[ScenePlan]) -> tuple[inserts.TimeMap, Path|None, float]:
    """(TimeMap, file quảng cáo, độ dài) — TimeMap rỗng khi không chèn quảng cáo.

    `plan` phải ở cùng trục thời gian với chỗ dùng TimeMap (CapCut: đã cộng intro;
    render ffmpeg: video chính, chưa có intro)."""
    ad=s.ad_file()
    if not ad:return inserts.TimeMap(),None,0.0
    try:nums=s.ad_scenes()
    except ValueError as e:raise BuildError(f"Ô \"Sau cảnh số\" của quảng cáo: {e}") from e
    if not nums:raise BuildError("Đã bật chèn video quảng cáo nhưng chưa nhập số cảnh (ô \"Sau cảnh số\").")
    length=clip_len(ad,"quảng cáo")
    try:breaks=inserts.plan_breaks(plan,nums,length)
    except ValueError as e:raise BuildError(str(e)) from e
    return inserts.TimeMap(breaks),ad,length

#: Hai đồ họa chữ chồng nhau ít hơn mức này (≈ 1 khung hình 25fps) thì cắt bớt
#: đầu đoạn sau cho khít, nhiều hơn thì đặt sang track khác.
OVERLAY_TRIM_US=40_000

#: thuộc tính keyframe của motion.keyframes → pycapcut
_KF_PROPS={"alpha":"alpha","x":"position_x","y":"position_y","scale":"uniform_scale"}

def add_motion_keyframes(seg, cc, pl, piece, size, first: bool, last: bool) -> int:
    """Keyframe hiện/tắt mượt (motion.py) cho một mẩu ảnh đồ họa. Trả về số keyframe."""
    w,h=size
    m,fi,fo=overlays.placement_motion(pl,w,h)
    anchor=pl.anchor or (w/2.0,h/2.0)
    kfs=motion.keyframes(m,pl.length,(w,h),anchor,piece=piece,fade_in=fi and first,
                         fade_out=fo and last)
    n=0
    for key,pts in kfs.items():
        prop=getattr(cc.KeyframeProperty,_KF_PROPS[key])
        for t,v in pts:
            seg.add_keyframe(prop,overlays.us(t),v); n+=1
    return n

def clip_placement(cc, box, size):
    """0.7.3: clip Remotion đã cắt gọn → đặt đúng chỗ, đúng cỡ điểm ảnh trên khung.

    CapCut co giãn tư liệu cho VỪA khung (giữ tỉ lệ), nên cỡ thật = 1 / hệ số vừa khung;
    vị trí tính theo nửa khung (như keyframe đồ họa chữ), y dương là lên."""
    if not box:
        return None
    W,H=size
    k=W/float(box["W"])                     # clip vẽ ở cỡ khác khung project (hiếm)
    x,y,w,h=box["x"]*k,box["y"]*k,box["w"]*k,box["h"]*k
    fit=min(W/w,H/h)
    cx,cy=x+w/2.0,y+h/2.0
    return cc.ClipSettings(transform_x=(cx-W/2.0)/(W/2.0),transform_y=(H/2.0-cy)/(H/2.0),
                           scale_x=1.0/fit,scale_y=1.0/fit)

def add_overlays(script, cc, pls, tmap, log: LogFn=print, size: tuple[int,int]=(1920,1080),
                 holes=()) -> int:
    """Đặt các ảnh đồ họa chữ lên track chu_* — KHÔNG BAO GIỜ ném SegmentOverlap.

    * thời gian tính bằng micro giây nguyên, làm tròn từng đầu mút (overlays.us_span),
      nên các đoạn nối liền nhau khít tuyệt đối;
    * tự giữ sổ các khoảng đã đặt trên từng track: đoạn mới chồng lên đoạn cũ
      ≤ OVERLAY_TRIM_US thì cắt bớt đầu cho khít, chồng nhiều hơn thì chuyển
      sang track kế tiếp cùng lớp (mở thêm track khi cần) và ghi cảnh báo.
    `holes` (0.9.0) = khoảng clip CID trên timeline: đồ họa tắt trong lúc đó.
    Trả về số đoạn đã đặt."""
    used: dict[str,list[tuple[int,int]]]={}
    moved: set[int]=set(); n=0

    def free(name,s0,e0):
        return all(e<=s0 or e0<=st for st,e in used.get(name,()))

    def track_name(layer,idx):
        name=f"chu_{layer}"+(f"_{idx+1}" if idx else "")
        if name not in used:
            script.add_track(cc.TrackType.video,name,
                             relative_index=overlay_index(layer,idx))
            used[name]=[]
        return name

    for pl in pls:
        pieces=tmap.split(pl.start,pl.length)
        if holes:pieces=cid_clips.cut_pieces(pieces,holes)
        for k,pc in enumerate(pieces):
            s0,e0=overlays.us_span(pc.start,pc.length)
            if e0-s0<1000:continue          # mẩu < 1 ms: bỏ
            idx=pl.track; name=track_name(pl.layer,idx)
            # chồng rất ít lên đoạn trước (sai số làm tròn): cắt bớt đầu cho khít
            for st,e in used[name]:
                if st<s0<e and e-s0<=OVERLAY_TRIM_US and e<e0-1000:s0=e
            while not free(name,s0,e0):
                idx+=1; name=track_name(pl.layer,idx)
                if pl.scene not in moved:
                    moved.add(pl.scene)
                    log(f"[WARN] Đồ họa chữ cảnh {pl.scene} chồng giờ với đồ họa khác "
                        f"→ đặt sang track {name}")
            if pl.clip is not None:
                # 0.7.0: clip Remotion — chuyển động nằm sẵn trong clip; mẩu sau quảng cáo
                # đọc clip từ chỗ mẩu trước dừng (pc.src). Clip không có tiếng.
                src_us=overlays.us(max(0.0,pc.src))
                seg=cc.VideoSegment(str(pl.clip),cc.trange(s0,e0-s0),
                                    source_timerange=cc.trange(src_us,e0-s0),volume=0.0,
                                    clip_settings=clip_placement(cc,pl.clip_box,size))
            else:
                seg=cc.VideoSegment(str(pl.png),cc.trange(s0,e0-s0))
                ln=(e0-s0)/1e6
                try:add_motion_keyframes(seg,cc,pl,(pc.src,ln),size,k==0,k==len(pieces)-1)
                except Exception as e:log(f"[WARN] Chuyển động đồ họa chữ cảnh {pl.scene}: {e}")
            script.add_segment(seg,name)
            used[name].append((s0,e0)); n+=1
    return n

def build(s: Settings, a: Assets, plan: list[ScenePlan], log: LogFn=print, srt_out_dir: Path|None=None,
          progress=None, cancel=None) -> Path:
    progress = progress or _noop_progress
    if not plan:raise BuildError("Plan rỗng")
    plan0=list(plan)      # trục video CHÍNH (chưa có intro) — cho lịch clip CID
    # Intro: đẩy toàn bộ timeline lùi lại đúng bằng độ dài intro. Outro: nối sau cảnh cuối.
    # Intro có thể là ảnh (đứng yên intro_img_dur giây) hoặc video.
    intro,outro=s.intro_file(),s.outro_file()
    off=intro_len(s)
    outro_len=clip_len(outro,"outro") if outro else 0.0
    if off>0:
        plan=[replace(p,start=p.start+off) for p in plan]
        kind="ảnh" if s.intro_is_image() else "video"
        log(f"[BUILD] Intro ({kind}): {intro.name} ({off:.2f}s) — các cảnh lùi lại {off:.2f}s")
    # Quảng cáo giữa video: `cplan` là trục NỘI DUNG (chưa có quảng cáo), `plan` là
    # trục TIMELINE. Cảnh sau quảng cáo lùi lại cả hình lẫn giọng nên vẫn khớp nhau.
    tmap,ad,ad_len=ad_timemap(s,plan)
    cplan=plan; plan=inserts.shift_plan(cplan,tmap)
    # Nhạc CID đuôi chọn sớm (0.9.0): độ dài của nó quyết định độ dài video, mà vị trí
    # clip CID (tránh 15% đầu/cuối) cần biết độ dài video.
    cid=pick_cid(s)
    placed=[it for it in a.sfx_items if s.sfx_roles.get(it["name"])=="placed"]
    muted=[it for it in a.sfx_items if s.sfx_roles.get(it["name"])=="muted"]
    cidp=None
    if cid_clips.enabled(s):
        try:
            cidp=cid_clips.make_plan(s,plan0,log,tail_len=audio_len(cid) if cid else 0.0,
                                     tail_extra_max=(1.0+2.2*len(muted)) if muted else 0.0)
        except cid_clips.CidError as e:
            raise BuildError(str(e)) from e
        cid_clips.log_plan(cidp,log)
    holes=cidp.holes() if cidp else []
    ad_after={b.after_scene for b in tmap.breaks}
    # thời điểm đặt quảng cáo trên timeline, theo số cảnh đứng ngay trước nó
    ad_slot={b.after_scene:(tl,b.length) for tl,b in tmap.timeline_breaks()}
    for tl,b in tmap.timeline_breaks():
        log(f"[BUILD] Quảng cáo: {ad.name} ({ad_len:.2f}s) sau cảnh {b.after_scene}, "
            f"từ {tl:.2f}s — các cảnh sau lùi lại")
    if not s.capcut_drafts.is_dir():raise BuildError(f"Không thấy CapCut drafts folder: {s.capcut_drafts}")
    cc=_cc(); log(f"[BUILD] Tạo draft '{s.draft_name}' ({s.width}x{s.height} @{s.fps}fps)...")
    anim_picker=animations.AnimPicker(s.image_anim); anim_used: dict[str,int]={}
    if any(p.mode=="IMAGE" for p in plan):
        log(f"[BUILD] Hiệu ứng ảnh: {anim_picker.describe()}")
    folder=cc.DraftFolder(str(s.capcut_drafts)); script=folder.create_draft(s.draft_name,s.width,s.height,s.fps,allow_replace=True)
    script.add_track(cc.TrackType.video,"main",relative_index=0)
    # 0.10.0: nhạc theo chặng + hiệu ứng theo file *_am_thanh.xlsx (trục NỘI DUNG như BGM)
    snd=soundplan.prepare(s,cplan,audio_len,log)
    sound_music=bool(snd and snd.has_music)
    use_bgm=bool(s.enable_bgm and a.bgm_files and not sound_music)
    if sound_music and s.enable_bgm and a.bgm_files:
        log("[BUILD] Nhạc theo chặng của file âm thanh thay cho nhạc nền của kênh")
    # Thứ tự hàng audio trong timeline CapCut: track có render_index NHỎ hơn nằm
    # TRÊN (sát video). 0.5.5 làm ngược nên nhạc nền nằm trên giọng đọc. Nay:
    # giọng đọc (0) → SFX (0) → nhạc nền (1) → kho SFX tắt tiếng (2).
    if s.enable_voice:script.add_track(cc.TrackType.audio,"voice",relative_index=0)
    if placed:script.add_track(cc.TrackType.audio,"sfx",relative_index=0)
    if use_bgm:
        script.add_track(cc.TrackType.audio,"bgm_a",relative_index=BGM_LAYER)
        script.add_track(cc.TrackType.audio,"bgm_b",relative_index=BGM_LAYER)
    if muted:script.add_track(cc.TrackType.audio,"sfx_kho",mute=True,relative_index=BGM_LAYER+1)
    zoom=max(0.5,min(2.0,float(getattr(s,"visual_zoom",100.0) or 100.0)/100.0))
    zoom_cs=(lambda:cc.ClipSettings(scale_x=zoom,scale_y=zoom)) if abs(zoom-1.0)>1e-6 else (lambda:None)
    if abs(zoom-1.0)>1e-6:log(f"[BUILD] Phóng to hình/video: {zoom*100:.0f}%")
    # total = điểm kết thúc phần nội dung trên trục NỘI DUNG; end_all = trên timeline
    total=cplan[-1].end; end_all=total+tmap.extra; trans=_resolve_transition(cc,s.transition_type)

    def put_overlay(track: str, path: Path, start: float, length: float, cs=None):
        """Ảnh phủ (claim/logo/QR) đặt theo trục nội dung — bị quảng cáo cắt đôi."""
        pieces=tmap.split(start,length)
        if holes:pieces=cid_clips.cut_pieces(pieces,holes)
        for pc in pieces:
            script.add_segment(cc.VideoSegment(str(path),cc.trange(_sec(pc.start),_sec(pc.length)),
                                               clip_settings=cs() if cs else None),track)

    def put_audio(track: str, path: Path, start: float, want: float, volume: float,
                  fade_in: float=0, fade_out: float=0, env=None):
        """add_audio theo trục nội dung: bài nhạc chạy ngang quảng cáo được cắt làm hai,
        phần sau phát tiếp đúng chỗ đã dừng. `env` = [(giây, âm lượng)] keyframe."""
        want=min(want,audio_len(path)); pieces=tmap.split(start,want); segs=[]
        for k,pc in enumerate(pieces):
            seg=add_audio(script,track,path,pc.start,pc.length,volume,
                          fade_in if k==0 else 0,fade_out if k==len(pieces)-1 else 0,src_start=pc.src)
            if env:
                try:
                    for t,v in inserts.envelope_keyframes(env,pc.src,pc.length):
                        seg.add_keyframe(int(round(t*1e6)),v)
                except Exception as e:log(f"[WARN] Không đặt được âm lượng nhạc intro: {e}")
            segs.append(seg)
        return segs

    if intro:
        script.add_segment(cc.VideoSegment(str(intro),cc.trange("0s",_sec(off))),"main")
    # visuals + voice
    for idx,p in enumerate(plan):
        _check(cancel); progress("build", idx, len(plan))
        if s.enable_voice:add_audio(script,"voice",p.audio_path,p.start,p.audio_duration,s.voice_vol)
        # HÌNH dài bằng giọng đọc + khoảng nghỉ, tiếng nói vẫn đúng độ dài gốc.
        slot=p.slot_duration
        vvol=float(getattr(s,"video_vol",1.0))
        zkw={"clip_settings":zoom_cs()} if abs(zoom-1.0)>1e-6 else {}
        if p.mode=="IMAGE":
            seg=cc.VideoSegment(str(p.visual_path),cc.trange(_sec(p.start),_sec(slot)),**zkw)
            used=apply_image_anim(seg,s.image_anim,slot,idx,anim_picker,zoom=zoom)
            anim_used[used]=anim_used.get(used,0)+1
        elif p.mode=="CUT":
            vl=video_len(p.visual_path)
            if vl+1e-6<slot:
                # file "dài" hơn luồng hình vài ms → chậm lại cực nhẹ cho vừa ô cảnh,
                # thay vì để pycapcut báo vượt độ dài tư liệu
                seg=cc.VideoSegment(str(p.visual_path),cc.trange(_sec(p.start),_sec(slot)),source_timerange=cc.trange("0s",_sec(vl)),volume=vvol,**zkw)
            else:
                seg=cc.VideoSegment(str(p.visual_path),cc.trange(_sec(p.start),_sec(slot)),source_timerange=cc.trange("0s",_sec(slot)),speed=1.0,volume=vvol,**zkw)
        else:
            src_len=min(float(p.video_duration or slot),slot*p.speed,video_len(p.visual_path))
            # src_len hụt so với slot*speed (luồng hình ngắn hơn số đọc được) → để
            # pycapcut tự tính tốc độ cho đoạn vẫn dài đúng bằng ô cảnh
            sp=float(p.speed) if src_len>=slot*p.speed-1e-4 else None
            seg=cc.VideoSegment(str(p.visual_path),cc.trange(_sec(p.start),_sec(slot)),source_timerange=cc.trange("0s",_sec(src_len)),speed=sp,volume=vvol,**zkw)
        # cảnh ngay trước quảng cáo: cắt thẳng, không hoà vào quảng cáo
        if s.enable_transition and trans is not None and idx<len(plan)-1 and p.number not in ad_after:
            try:seg.add_transition(trans,duration=cc.tim(_sec(min(s.trans_dur,slot/3))))
            except Exception as e:log(f"[WARN] Transition scene {p.number}: {e}")
        script.add_segment(seg,"main")
        if p.number in ad_slot:
            # Thêm quảng cáo NGAY SAU cảnh này. Track chính của CapCut là track nam
            # châm: nó xếp đoạn theo THỨ TỰ TRONG FILE chứ không theo thời điểm
            # bắt đầu — 0.5.9/0.5.10 thêm quảng cáo sau cảnh cuối nên bị dồn ra cuối.
            # Tiếng gốc của quảng cáo giữ nguyên (âm lượng 1.0).
            tl,ln=ad_slot[p.number]
            script.add_segment(cc.VideoSegment(str(ad),cc.trange(_sec(tl),_sec(ln))),"main")
        if (idx+1)%50==0:log(f"[BUILD] ... {idx+1}/{len(plan)}")
    progress("build", len(plan), len(plan))
    if outro:
        script.add_segment(cc.VideoSegment(str(outro),cc.trange(_sec(end_all),_sec(outro_len))),"main")
        log(f"[BUILD] Outro: {outro.name} ({outro_len:.2f}s)")
    if anim_used:
        detail=", ".join(f"{animations.BY_KEY[k].label if k in animations.BY_KEY else k} {n}"
                         for k,n in sorted(anim_used.items(),key=lambda kv:-kv[1]))
        log(f"[BUILD] Phân bổ hiệu ứng ảnh: {detail}")
    # claim overlay
    if a.claim and s.enable_claim:
        script.add_track(cc.TrackType.video,"claim",relative_index=2)
        dur=min(s.claim_dur,total-off); put_overlay("claim",a.claim,off,dur)
    # logo overlay — không phủ lên quảng cáo
    if a.logo and s.enable_logo:
        script.add_track(cc.TrackType.video,"logo",relative_index=3)
        put_overlay("logo",a.logo,off,total-off,
                    lambda:cc.ClipSettings(transform_x=s.logo_x,transform_y=s.logo_y,scale_x=s.logo_scale,scale_y=s.logo_scale))
        log("[BUILD] Logo watermark OK")
    # Nhạc CID (0.5.8): 1 bài ngẫu nhiên trong folder CID, đặt SAU điểm kết thúc
    # video (sau cảnh cuối và outro), nguyên bài. Nhạc nền trong video giữ nguyên.
    if cid:
        cid_start=end_all+outro_len; cid_ln=audio_len(cid)
        script.add_track(cc.TrackType.audio,"cid",relative_index=BGM_LAYER)
        add_audio(script,"cid",cid,cid_start,cid_ln,float(getattr(s,"cid_vol",1.0)))
        log(f"[BUILD] Nhạc CID: {cid.name} ({cid_ln:.1f}s, âm lượng {float(getattr(s,'cid_vol',1.0)):.2f}) "
            f"đặt sau video, từ {cid_start:.1f}s")
    # Mã QR (0.5.8): góc dưới phải, dài bằng intro (không có intro → qr_dur giây)
    qr=s.qr_file() if hasattr(s,"qr_file") else None
    if qr:
        qlen=off if off>0 else max(0.5,float(getattr(s,"qr_dur",5.0)))
        script.add_track(cc.TrackType.video,"qr",relative_index=4)
        put_overlay("qr",qr,0.0,qlen,
                    lambda:cc.ClipSettings(transform_x=float(s.qr_x),transform_y=float(s.qr_y),
                                           scale_x=float(s.qr_scale),scale_y=float(s.qr_scale)))
        log(f"[BUILD] Mã QR: {qr.name} ({qlen:.1f}s)")
    # Đồ họa chữ (0.6.0): ảnh PNG trong suốt trên các track chu_*, lập lịch theo
    # trục NỘI DUNG (cplan) rồi cắt quanh quảng cáo như mọi lớp phủ khác.
    ov_dir=Path(srt_out_dir or (s.input_dir/"_capcut_draft_studio"))/"overlays"
    pls=overlays.prepare(s,cplan,ov_dir,log,cancel)
    if pls:add_overlays(script,cc,pls,tmap,log,size=(int(s.width),int(s.height)),holes=holes)
    # Clip CID (0.9.0): track riêng trên mọi lớp hình, tràn khung (CapCut tự co clip
    # 16:9 vừa khung 16:9), tắt tiếng, tốc độ gốc, không hiệu ứng / chuyển cảnh.
    if cidp:
        script.add_track(cc.TrackType.video,cid_clips.TRACK,relative_index=cid_clips.CID_LAYER)
        fit=cid_clips.fit_mode(s); cw,ch=int(s.width),int(s.height)
        odds=[c for c in cidp.clips if c.width and c.height and not cid_clips.is_16x9(c.width,c.height)]
        if odds and fit in ("blur","black"):
            # nền tự dựng ngay dưới clip: CapCut KHÔNG vẽ "Nền → Mờ" cho clip ở track phủ
            # (0.10.1 dùng add_background_filling nên trong CapCut chỉ thấy clip trơn)
            script.add_track(cc.TrackType.video,cid_clips.BG_TRACK,relative_index=cid_clips.BG_LAYER)
            black=cid_clips.black_png(Path(srt_out_dir or cid_clips.report_dir(s)),cw,ch) \
                if fit=="black" else None
            strength=cid_clips.blur_strength(s)
            for c in odds:
                tr=cc.trange(_sec(c.start),_sec(c.length))
                if black:
                    bg=cc.VideoSegment(str(black),tr)
                else:
                    k=cid_clips.cover_scale(c.width,c.height,cw,ch)
                    bg=cc.VideoSegment(str(c.path),tr,source_timerange=cc.trange("0s",_sec(c.length)),
                                       volume=0.0,clip_settings=cc.ClipSettings(scale_x=k,scale_y=k))
                    if strength>0:
                        bg.add_effect(cc.VideoSceneEffectType.模糊,[float(strength)])
                script.add_segment(bg,cid_clips.BG_TRACK)
        for c in cidp.clips:
            odd=c in odds
            kw={}
            if odd and fit=="fill":
                # clip dọc / 4:3…: phóng đều hai chiều cho phủ kín khung (cắt trên–dưới)
                k=cid_clips.cover_scale(c.width,c.height,cw,ch)
                kw["clip_settings"]=cc.ClipSettings(scale_x=k,scale_y=k)
            seg=cc.VideoSegment(str(c.path),cc.trange(_sec(c.start),_sec(c.length)),
                                source_timerange=cc.trange("0s",_sec(c.length)),volume=0.0,**kw)
            script.add_segment(seg,cid_clips.TRACK)
    # BGM: first intro track then round-robin background with crossfades.
    # Tính trên trục NỘI DUNG; put_audio tự cắt quanh quảng cáo.
    if use_bgm:
        roles=resolve_music_roles(s,a.bgm_files); intros=[x for x in roles if x[1]]; bgs=[x for x in roles if x[2]]
        log(f"[BUILD] Âm lượng: giọng đọc {float(s.voice_vol):.2f} · nhạc nền {float(s.bgm_body_vol):.2f}"
            + (f" · bài intro {intros[0][0].name} {float(s.bgm_intro_vol_high):.2f}→{float(s.bgm_intro_vol_low):.2f}"
               if intros else ""))
        if tmap:log("[BUILD] Nhạc nền tạm dừng trong lúc quảng cáo phát rồi chạy tiếp")
        bg_start=off      # nhạc nền bắt đầu cùng cảnh đầu tiên (sau video intro)
        # Mỗi track nhạc ghi nhớ thời điểm đoạn cuối của nó kết thúc. Nhạc intro
        # kéo dài tới bgm_intro_max_dur (59s) trong khi nhạc thân bài vào từ giây
        # bgm_intro_high_dur (12s) — hai đoạn CHỒNG nhau, nên không được nằm cùng
        # một track (pycapcut báo SegmentOverlap). Luôn đặt đoạn mới vào track đã
        # trống tại thời điểm đó, thiếu thì mở thêm track.
        track_end={"bgm_a":off,"bgm_b":off}
        def pick_track(at: float) -> str:
            for name,end in sorted(track_end.items(),key=lambda kv:kv[1]):
                if end<=at+1e-6:return name
            name=f"bgm_{chr(ord('a')+len(track_end))}"
            script.add_track(cc.TrackType.audio,name,relative_index=BGM_LAYER); track_end[name]=off
            return name
        if intros:
            f,_,_,mul=intros[0]; dur=min(audio_len(f),s.bgm_intro_max_dur,total-off)
            bg_start=off+min(s.bgm_intro_high_dur,dur)
            # Bài intro: to (Intro to) trong "Intro giữ to" giây đầu, rồi hạ về
            # "Intro nhỏ" trong 1 giây. Trước 0.5.6 mức nhỏ không được dùng nên
            # bài intro phát to suốt tới 59s, đè cả giọng đọc lẫn nhạc thân bài.
            hi,lo,hold=float(s.bgm_intro_vol_high)*mul,float(s.bgm_intro_vol_low)*mul,float(s.bgm_intro_high_dur)
            env=[]
            if dur>hold+0.5 and abs(hi-lo)>1e-6:
                ramp=min(1.0,dur-hold); env=[(0.0,hi),(hold,hi),(hold+ramp,lo)]
            put_audio("bgm_a",f,off,dur,hi,0,min(1.0,dur/3),env)
            track_end["bgm_a"]=off+dur
        if bgs and bg_start<total:
            cursor=bg_start; guard=0
            while cursor<total-0.02 and guard<2000:
                # Dưới 1 giây còn lại: đoạn trước đang mờ dần tới gần cuối rồi, thêm
                # một mẩu nhạc vụn chỉ sinh ra hàng loạt đoạn 0.1s chồng nhau.
                if guard>0 and total-cursor<1.0:break
                f,_,_,mul=bgs[guard%len(bgs)]; fd=audio_len(f); want=min(fd,total-cursor); xf=min(s.crossfade_sec,want/3)
                track=pick_track(cursor); put_audio(track,f,cursor,want,s.bgm_body_vol*mul,xf if cursor>bg_start else 0,xf)
                track_end[track]=cursor+want
                cursor += max(0.05,want-xf); guard+=1
    # 0.10.0: nhạc từng chặng, hiệu ứng, tiếng nền — mỗi nhóm một dãy track riêng, hai tiếng
    # chồng giờ nằm hai track khác nhau; put_audio tự cắt quanh quảng cáo như nhạc nền
    if snd and snd.events:
        fam={"nhac":("am_nhac",BGM_LAYER),"sfx":("am_sfx",0),"nen":("am_nen",BGM_LAYER)}
        made: set[str]=set(); n_ev=0
        for ev,lane in soundplan.assign_tracks(snd.events):
            base,ri=fam[ev.kind]; name=f"{base}_{lane+1}"
            if name not in made:
                script.add_track(cc.TrackType.audio,name,relative_index=ri); made.add(name)
            try:
                put_audio(name,ev.path,ev.start,ev.length,ev.volume,ev.fade_in,ev.fade_out); n_ev+=1
            except Exception as e:
                log(f"[WARN] Âm thanh cảnh {ev.scene:04d} ({ev.label}): không đặt được — {e}")
        log(f"[BUILD] Đã đặt {n_ev} đoạn âm thanh theo file trên {len(made)} track")
    # SFX placed at scene starts, muted library preloaded after timeline
    for i,it in enumerate(placed):
        t=cplan[i%len(cplan)].start; d=min(2.0,audio_len(Path(it["path"])),max(0.1,total-t))
        put_audio("sfx",Path(it["path"]),t,d,1.0)
    shelf_cursor=end_all+outro_len+(audio_len(cid) if cid else 0.0)+1.0
    for it in muted:
        try:d=min(2.0,audio_len(Path(it["path"]))); add_audio(script,"sfx_kho",Path(it["path"]),shelf_cursor,d,1.0); shelf_cursor+=d+0.2
        except Exception:pass
    # subtitles
    _check(cancel); progress("subtitles", 0, 1)
    srt_path=None
    if s.enable_subtitles and s.subtitle_source!="off":
        out=srt_out_dir or (s.input_dir/"_capcut_draft_studio"); srt_path=Path(out)/"subtitles.srt"
        if build_srt(s,plan,srt_path,log):
            if holes:
                n_cut=cid_clips.trim_srt(srt_path,holes)
                if n_cut:log(f"[BUILD] Phụ đề tắt trong lúc clip CID hiện ({n_cut} câu bị cắt)")
            script.import_srt(str(srt_path),track_name="subtitles",clip_settings=cc.ClipSettings(transform_y=-0.8))
    _check(cancel); progress("save", 0, 1); log("[BUILD] Đang ghi draft xuống đĩa…")
    # Lưới an toàn: mọi track theo đúng thứ tự thời gian (CapCut đọc track chính
    # theo thứ tự trong file). Track vốn đã đúng thứ tự thì giữ nguyên (sort ổn định).
    tracks=getattr(script,"tracks",None)
    for tr in (tracks.values() if isinstance(tracks,dict) else ()):
        segs=getattr(tr,"segments",None)
        if segs:segs.sort(key=lambda g:g.target_timerange.start)
    script.save(); draft_path=s.capcut_drafts/s.draft_name
    progress("save", 1, 1)
    if srt_path:
        harvested=None
        if s.subtitle_style:
            style_path=s.sub_styles_dir/(s.subtitle_style if s.subtitle_style.endswith(".json") else s.subtitle_style+".json")
            if style_path.is_file():
                try:harvested=json.loads(style_path.read_text(encoding="utf-8"))
                except Exception as e:log(f"[WARN] Không đọc được style '{s.subtitle_style}': {e}")
            else:
                log(f"[WARN] Không thấy file style: {style_path.name}")
        # Không chọn style nào thì vẫn áp bóng đổ mặc định (độ mờ 90%).
        final_style=merge_shadow(harvested,s)
        if final_style:
            try:inject_subtitle_style(draft_path,final_style,log)
            except Exception as e:log(f"[WARN] Inject subtitle style lỗi: {e}")
    if s.register_root_meta:register_root_meta(draft_path,log)
    if cidp:
        rep=cid_clips.report_from_plan(cidp,"draft",cid_clips.ma_tap_of(s),fit=cid_clips.fit_mode(s))
        try:cid_clips.write_report(rep,Path(srt_out_dir or cid_clips.report_dir(s)),log=log)
        except OSError as e:log(f"[WARN] Không ghi được file khai báo CID: {e}")
    log(f"[SUCCESS] Draft '{s.draft_name}' đã ghi: {draft_path}")
    return draft_path
