# CapCut Draft Studio 0.10.4

Tool tạo draft CapCut tự động từ thư mục audio/video/ảnh đánh số — và từ bản
0.4.0 thì **render thẳng ra file mp4** luôn được, không cần mở CapCut.

Chạy trên **Windows** và **macOS**, có bộ cài riêng cho từng hệ và tự kiểm tra
bản mới qua GitHub Releases.

Bản **clean-room reimplementation**: code được viết mới dựa trên hành vi quan
sát được và API công khai của `pycapcut`, không chứa bytecode hay source trích
nguyên văn từ file gốc.

---

## Cài đặt

### Cách 1 — dùng bộ cài (khuyến nghị)

Vào tab **Releases** của repo, tải file hợp với máy bạn:

| Hệ điều hành | File | Ghi chú |
|---|---|---|
| Windows | `CapCutDraftStudio-x.y.z-windows-setup.exe` | Đã kèm sẵn ffmpeg, cài xong là dùng được ngay |
| macOS | `CapCutDraftStudio-x.y.z-macos.dmg` | Cần chạy thêm `brew install ffmpeg` một lần nếu muốn render |

Cách tạo repo và để GitHub tự build hai file này: xem
[`HUONG-DAN-GITHUB.md`](HUONG-DAN-GITHUB.md).

Hai bộ cài chưa được ký số nên Windows SmartScreen hoặc Gatekeeper của macOS sẽ
cảnh báo ở lần mở đầu tiên — đây là hiện tượng chung của mọi app không mua
chứng chỉ ký số, không phải virus.

### Cách 2 — chạy từ mã nguồn

**Windows**: cài Python 3.10–3.12 bản 64-bit (nhớ tick *Add Python to PATH* và
giữ mục *tcl/tk and IDLE*), rồi nhấp đúp `install.bat` một lần, sau đó nhấp đúp
`run.bat`.

**macOS / Linux**:

```bash
./scripts/install.sh      # tạo .venv và cài thư viện
./scripts/run.sh          # mở tool
```

### Cách 3 — tự build bộ cài trên máy Windows của bạn

Nhấp đúp `BUILD_EXE.bat`, đợi 1–3 phút, kết quả nằm ở `dist\`. Build lỗi thì
mọi chi tiết được ghi vào `build.log` cạnh nó.

---

## Giao diện

Từ 0.5.0 giao diện theo phong cách Youwee: hai khung bo góc (thanh điều hướng
thu gọn được + nội dung), icon lucide, nút **TẠO PROJECT** tô gradient, chế độ
sáng/tối và menu **Chủ đề** (Studio mặc định, Ocean, Midnight, Aurora, Sunset,
Forest, Candy). Muốn dùng font Nunito thì chép file `.ttf` vào `assets/fonts/`,
không có thì tool dùng Segoe UI.

Cột trái là thanh điều hướng 5 trang; thanh dưới cùng luôn hiển thị tiến trình
và hai nút **KIỂM TRA** / **TẠO PROJECT**.

| Trang | Nội dung |
|---|---|
| **Tổng quan** | 3 đường dẫn bắt buộc (có huy hiệu báo hợp lệ), tên project, khung hình, FPS, hiệu ứng ảnh, bật/tắt từng chức năng, nhật ký tô màu theo mức |
| **Cài đặt** | Một trang, năm tab: *Cảnh quay*, *Nhạc nền*, *Hiệu ứng SFX*, *Phụ đề*, *Nâng cao* |
| **Render video** | Cài đặt xuất, hàng đợi render nhiều project, phần trăm và thời gian còn lại |
| **Preset kênh** | Lưu nhiều bộ cài đặt kênh; danh sách project gần đây |
| **Hướng dẫn** | Cấu trúc thư mục và quy trình, đọc được ngay trong app |

### Quy trình

1. Chọn **Folder VIDEO**, **Folder KÊNH**, **Folder CapCut Drafts**, đặt tên project.
2. Sang **Cài đặt** gán vai trò nhạc và SFX, chọn nguồn phụ đề, chỉnh khoảng nghỉ.
3. Bấm **KIỂM TRA** → mở *Cài đặt → Cảnh quay* soát lại từng cảnh.
4. Hết cảnh lỗi thì bấm **TẠO PROJECT**. Có thể bấm **Dừng** giữa chừng.
5. Mở CapCut Desktop (draft đã nằm sẵn trong danh sách), hoặc sang **Render
   video** để lấy luôn file mp4.

---

## Mới ở 0.10.4 — chèn clip CID theo file Excel phương án (22/12/2026)

- Trang **Claim CID** có thêm ô **Chọn clip CID**: "Tool tự chọn theo lời thoại" (như
  cũ) hoặc **"Theo file Excel phương án"**.
- File phương án: chọn ở ô "File Excel phương án", hoặc để trống — tool tự tìm file
  `.xlsx` có chữ `CID` trong tên nằm trong folder VIDEO (vd
  `Phuong_an_chen_CID_Judah_Identity_Exile_608.xlsx`).
- Tool đọc sheet "Phương án": cột tên clip (`Clip CID`) + cột số cảnh / file giọng đọc
  (`File voice gắn clip (filename)` = `0157`). Lấy **N dòng đầu** (N = Số clip, 2 hoặc 3),
  đặt mỗi clip ở giây chẵn đầu tiên của cảnh đó (lệch tối đa ±10 s nếu đụng quảng cáo /
  intro / clip trước).
- Dòng nào không đặt được (cảnh nằm trong 15% đầu/cuối, cách clip trước < 30 s, clip không
  có trong thư mục ngách) → nhật ký ghi `[WARN]` và tool lấy dòng kế tiếp, rồi tới các dòng
  "Dự phòng" ở sheet "Chấm điểm" (bỏ dòng "Không dùng").
- Tên clip khớp tên file trong ngách kể cả khác gạch ngang (– / -); trùng mã khác số
  (`CS01162 (577)` / `CS01162 (1212)`) phân biệt theo số trong ngoặc.
- Bảng **Khai báo cho tab Da_Dang_Claim** vẫn như cũ (tên clip + mốc để chép); cột Ngữ
  cảnh ghi "theo file Excel: cảnh 0157 (… mức khớp 4.5)".

## Mới ở 0.10.3 — quy chuẩn CID v2.8 của UZU (19/12/2026)

- **Mốc thời gian theo TỪNG MỐC** (quy tắc 1): mốc dưới 60:00 ghi `MM:SS` (vd `17:45`,
  kể cả khi video dài hơn 1 tiếng), chỉ mốc từ 1:00:00 mới ghi `HH:MM:SS` (`01:02:15`).
  Trước đây tool ghi `HH:MM:SS` cho mọi mốc của video dài từ 60 phút.
- **Độ dài clip** (quy tắc 3): 5–20 giây, > 5 giây, khuyến nghị 5,5–10 giây → tool cho
  chỉnh 6–20 giây, mặc định mới 6–10 giây (máy đã lưu số cũ thì giữ số cũ — nên đặt
  lại "Dài nhất" = 10).
- **Clip hợp ngữ cảnh** (quy tắc 4): tool đọc lời thoại (Texts / manifest / Excel), ưu
  tiên đặt clip đúng lúc lời thoại nhắc tới hình của clip (từ khoá trong tên clip,
  có từ đồng nghĩa Anh / Tây Ban Nha / Việt), né ±30 giây quanh lời nhạy cảm chính
  sách. Bảng khai báo có cột **Ngữ cảnh** ("khớp lời thoại: cathedral" hoặc "CHƯA
  khớp — thêm 1–2 câu dẫn"), bấm một dòng để xem lời thoại quanh chỗ chèn; nhật ký
  báo [WARN] cho clip chưa khớp. Tool không hiểu nghĩa câu — luôn tự xem lại.
- **Thẻ "Luật & quy trình kênh CID" viết lại theo v2.8**: 5 quy tắc, khoá cứng Hẹn lịch
  (luôn Không công khai, chỉ Hẹn lịch / Công khai khi cột kết quả duyệt XANH LÁ), bảng
  màu Trang_Thai_Net_CID, nhãn Dropdown cột Trang_Thai mới, ô Start / End để Văn bản
  thuần, ghim bình luận khi còn Không công khai.
- Kiểu "Giữ trọn hình, nền đen" ghi rõ là TRÁI quy chuẩn v2.8 (không để viền đen).

## Mới ở 0.10.2

- **Clip CID dọc — thêm kiểu "Giữ trọn hình, nền đen"**: clip giữ nguyên ở giữa, hai bên
  đen. Lưu ý: luật UZU ghi "tràn màn hình, không viền đen".
- **Sửa kiểu "Giữ trọn hình, nền mờ"**: 0.10.1 dùng "Nền → Mờ" của CapCut, nhưng CapCut
  chỉ vẽ nền đó cho clip ở track chính, nên trong CapCut chỉ thấy clip trơn. Giờ tool tự
  dựng nền ở track `cid_nen` ngay dưới clip: chính clip đó phóng to phủ kín khung + hiệu
  ứng **Mờ (模糊)**; bản render ffmpeg cũng làm như vậy.
- **Thanh "Độ mờ nền"** (0–100 %, mặc định 60) cho kiểu nền mờ.

## Mới ở 0.10.1

- **Clip CID dọc (9:16) dùng được**: kho clip CID phần lớn là clip dọc, bản 0.9.0–0.10.0
  bỏ qua hết nên báo "chỉ có 1 clip dùng được". Giờ clip không phải 16:9 được làm vừa
  khung 16:9, không viền đen, theo ô **Clip không phải 16:9** ở trang Claim CID:
  **Phóng to lấp đầy khung** (mặc định — cắt bớt trên–dưới, giống kéo phóng trong
  CapCut) hoặc **Giữ trọn hình, hai bên nền mờ** (Nền → Mờ của CapCut). Áp cho cả draft
  CapCut lẫn file mp4 render bằng ffmpeg; "Dò mốc trên file MP4" nhận ra cả hai kiểu.
- **Luật & quy trình kênh CID ngay trong tool**: thẻ mới cuối trang Claim CID — 6 luật
  vàng, 7 bước làm mỗi video (đăng Unlisted / Public, điền tab 1 và tab 2), 3 điều
  cấm sau khi đăng, lỗi thường gặp trên bảng, checklist 30 giây; ô lưu link bảng Google
  Sheet sản xuất (chỉ lưu trên máy) + nút **Mở bảng**.
- Dò mốc chắc hơn: khung hình trơn (ảnh màu đơn, cảnh mờ dần) không còn bị nhận nhầm là
  clip CID.
- Bản phát hành chỉ dựng bộ cài **Windows** (macOS dựng lại khi cần).

## Mới ở 0.10.0

- **Nhạc và hiệu ứng âm thanh tự đặt theo file.** Bật ở *Cài đặt → Nâng cao → Nhạc & âm thanh
  theo file*. Tool đọc file `<tên>_am_thanh.xlsx` trong folder VIDEO (skill chia kịch bản xuất ở
  chế độ chỉ ảnh) và tự đặt cho cả draft CapCut lẫn file mp4:
  - **nhạc từng chặng**: bài 001, 002… (folder `Music` trong folder VIDEO) bắt đầu đúng cảnh đầu
    chặng, thay nhạc nền của kênh. `NOI_NHAC` chồng mờ hai bài, `LANG_NHAC` cho bài trước mờ hết
    đúng ranh giới, `NGAT_NHAC` dừng gọn ngay sau giọng đọc rồi lặng một nhịp. Bài ngắn hơn chặng
    tự lặp, dài hơn thì cắt và mờ dần;
  - **hiệu ứng** `CHUYEN`, `NHAN`, `DAN`, `SFX` ở đầu cảnh hoặc trong khoảng nghỉ sau lời đọc,
    **tiếng nền** `NEN` lặp từ cảnh `scene` tới cảnh `until`; âm lượng theo cột `muc`. File hiệu
    ứng tìm theo cột `tu_khoa` trong folder `SFX` (VIDEO, KÊNH hoặc folder chọn trong Cài đặt);
  - **cột `nghi`** thành khoảng nghỉ (dòng nối / ngắt nhạc áp cho cảnh ngay trước); mức bạn đặt
    tay ở tab Cảnh quay vẫn thắng.
- KIỂM TRA báo bài nhạc và dòng hiệu ứng chưa có file; cột Ghi chú ở tab Cảnh quay có dấu ♪.
- Tắt mặc định: project không bật thì draft và mp4 y hệt 0.9.0. Quảng cáo giữa video vẫn làm
  nhạc và hiệu ứng tạm dừng rồi chạy tiếp như nhạc nền.

## Mới ở 0.9.0

- **Gắn clip CID (Claim ID) cho kênh CID** — trang mới **Claim CID**. Bật "Gắn clip CID
  vào video", chọn thư mục ngách của kênh trong `_CID-Pool/` (mỗi kênh một ngách). Mỗi lần
  TẠO PROJECT tool chọn 2–3 clip KHÁC NHAU và đặt theo đúng 6 luật vàng: mỗi đoạn dài số
  giây chẵn (mặc định 8–15 giây, chỉnh được 6–18), bắt đầu tròn giây; không nằm trong 15%
  đầu / 15% cuối video, rải đều, hai clip cách nhau ít nhất 30 giây, không đè intro,
  quảng cáo, outro; tràn màn hình, tốc độ gốc, không lật / đổi màu / hiệu ứng / chuyển
  cảnh; **tắt tiếng clip** (giọng đọc và nhạc nền vẫn chạy); **phụ đề, đồ họa chữ, logo,
  claim tắt** trong lúc clip hiện. Clip không phải 16:9 bị bỏ qua (từ 0.10.1: làm vừa khung). Trong CapCut clip nằm
  trên track `cid_clip`. Áp cho cả draft CapCut lẫn file mp4 render bằng ffmpeg.
- **Khai báo sẵn cho tab Da_Dang_Claim**: trang Claim CID hiện Title Clip CID (đúng tên
  file), Start, End, Ma_Tap; nút **Chép dòng cho Google Sheet** chép đủ 6 cột A–F (kèm
  link YouTube nếu đã dán) để Ctrl+V từ ô cột A. Mốc ghi `MM:SS` khi video dưới 60 phút,
  `HH:MM:SS` khi từ 60 phút trở lên. File cũng nằm ở
  `_capcut_draft_studio/cid-khai-bao.csv`.
- **Dò mốc trên file MP4**: xuất bằng CapCut mà có sửa timeline thì bấm "Dò mốc trên file
  MP4…" — tool tìm lại từng clip trên chính file đã xuất (so khung hình với clip gốc) và
  ghi mốc đúng tới từng khung hình, kèm cảnh báo nếu file vi phạm luật nào. Engine CapCut
  ở trang Render tự dò sau khi xuất. Dòng lệnh: `cli cid-scan --mp4 … --input …`.
- Tắt "Gắn clip CID" thì draft và file mp4 giống hệt 0.8.0.

## Mới ở 0.8.0

- **Mỗi video một giao diện đồ họa chữ.** Sáu bộ giao diện: Cổ điển (như cũ), Điện ảnh,
  Báo chí, Hiện đại, Hồ sơ, Sử thi — mỗi bộ đổi font, màu chữ, hộp nền (độ đặc, bo góc,
  viền, ánh màu nhấn) và kiểu chuyển động của từng loại đồ họa. File đồ họa chọn bộ cho
  video bằng sheet **GIAO DIEN** (`bo`, `mau_nhan`, `mau_dau`, `do_dam`), nên mỗi video
  mang màu nhấn và giao diện riêng mà không phải chỉnh tay trong app.
- **Cột `motion`** (tùy chọn) trong sheet OVERLAY đổi kiểu hiện của riêng một đồ họa
  (fade, rise, slide_left, slide_right, drop, pop, settle, slam).
- Ô mới **Bộ giao diện** (Cài đặt → Phụ đề → Đồ họa chữ): mặc định "Theo file đồ họa";
  chọn một bộ thì bộ đó thắng file.
- File không có sheet GIAO DIEN vẽ y hệt 0.7.4 (draft và mp4 không đổi). Chữ mà font của
  bộ không có (vd chữ Hy Lạp với Cinzel) tự dùng font Cổ điển. Thêm font OFL: Cinzel,
  Cormorant Garamond, Playfair Display, Bebas Neue, Inter.

## Mới ở 0.7.4

- **Chữ không còn bị hộp nền che mờ trong draft CapCut.** Khi hai đồ họa hiện cùng lúc
  (vd. mốc nơi chốn "NEBO" cùng tiêu đề, hoặc số "120" cùng khung trích dẫn), hộp nền của
  đồ họa thứ hai được đặt sang track thứ hai và nằm TRÊN track chữ — chữ bị phủ một lớp nền
  tối nên trông mờ. Nay mọi track chữ luôn nằm trên mọi track hộp nền (file mp4 xuất bằng
  ffmpeg vốn không bị lỗi này). Cần **dựng lại draft** để áp dụng.
- **Chữ trong khung trích dẫn hiện trước giọng đọc** để người xem kịp đọc: ô mới "Chữ trích
  dẫn hiện trước giọng đọc" (Cài đặt → Phụ đề → Đồ họa chữ), mặc định 0,75 giây, chỉnh được
  0–2 giây. Từng chữ vẫn chạy theo nhịp giọng đọc, chỉ sớm hơn đúng khoảng đó; hộp luôn hiện
  xong trước chữ đầu tiên và không hiện trước đầu cảnh. Thẻ ghi chú (NOTE) giữ như cũ.

## Mới ở 0.7.3

- **Đồ họa chữ không còn che nhau** (ô "Không để đồ họa che nhau", mặc định bật). Nguyên
  nhân cũ: mỗi đồ họa ở lại tới hết cảnh, trong khi nhiều kiểu có chỗ cố định trùng nhau
  (TERM bên phải đè hộp giữa của QUOTE / TITLE / NOTE / VS; dải CHAPTER, TIMELINE đè nhãn
  dưới…). Nay đồ họa trước tắt mờ khi đồ họa sau hiện (đã hiện đủ lâu để đọc); quá sát nhau
  thì chia đôi thời gian của cảnh và nén nhịp đánh máy cho câu trích dẫn vẫn gõ xong.
- **Danh sách (LIST) trùng tên được tách riêng.** Trước đây hai danh sách cùng nhãn ở hai
  chỗ (vd. "Tres lugares del texto" ở cảnh 14 và 377) bị gộp làm một và hiện liền gần 40
  phút, đè lên trích dẫn, mốc nơi chốn.
- **Danh sách tự ẩn khi lời đọc chuyển ý**: hiện khoảng 10 giây quanh mỗi lần một dòng được
  nhắc, nhắc dòng sau thì hiện lại đủ các dòng. Đo trên một video 42 phút thật: số chỗ đồ
  họa che nhau từ 63 về 0.
- **Clip Remotion nhẹ hơn nhiều**: tự cắt bỏ phần trong suốt quanh đồ họa (clip TERM còn
  khoảng 1/6 khung, giải mã nhẹ hơn khoảng 4 lần); nền tối của dòng thời gian là ảnh tĩnh
  thay vì nằm trong clip (clip TIMELINE từ ~250 Mbps xuống ~26 Mbps). CapCut phát mượt hơn.

## Mới ở 0.7.2

(0.7.1 không ra được bộ cài vì một bài kiểm tra cần thư viện máy build không có; 0.7.2 là
đúng bản sửa đó.)

- **Chữ Hy Lạp ở bản vẽ thường**: phông EB Garamond của tool nay có bộ chữ Hy Lạp (kể cả
  dấu thở, dấu nhấn của Hy Lạp cổ: ὁ λόγος, ἐγένετο), nên thẻ từ gốc `TERM`, trích dẫn và
  mọi đồ họa chữ serif không còn ra ô vuông khi không bật Remotion. Chữ Latin và tiếng Việt
  giữ nguyên từng điểm ảnh (đã so 14 kiểu đồ họa trước/sau).

## Mới ở 0.7.0

- **Đồ họa chuyển động bằng Remotion** (tuỳ chọn, Cài đặt → Phụ đề → Đồ họa chữ): thẻ từ
  gốc `TERM` và dòng thời gian `TIMELINE` được vẽ thành clip chuyển động nền trong suốt
  (`.mov` ProRes 4444 — CapCut nhận nền trong suốt của định dạng này). Thẻ trượt vào, chữ
  gốc quét hiện (Hebrew quét từ phải sang), ánh sáng chạy qua chữ, gạch nhấn chạy ra; dòng
  thời gian có vạch chạy, mốc bật ra khi vạch tới, mốc đang nói sáng nhịp. Chữ Hebrew có
  dấu và chữ Hy Lạp vẽ bằng trình duyệt nên đúng chuẩn (bản vẽ thường chưa có chữ Hy Lạp).
- Áp cho cả draft CapCut (clip nằm trên track `chu_main`, bị quảng cáo cắt đôi thì đọc tiếp
  đúng chỗ) lẫn file mp4. Giờ hiện / tắt giữ nguyên như bản vẽ thường (khớp giọng đọc).
- **Cài một lần**: cài Node.js bản LTS (nodejs.org), mở lại tool, bấm **Cài Remotion**
  (tải khoảng 300 MB vào thư mục dữ liệu của tool). Tool tự tải Chrome Headless Shell cho
  Remotion; không tải được thì dùng Chrome hoặc Edge có sẵn trên máy.
- **Chậm hơn bản vẽ thường**: khoảng 25 giây cho mỗi đồ họa trên máy 2 nhân. Clip được giữ
  trong `_capcut_draft_studio/remotion/` của folder VIDEO, dựng lại hoặc render lại không
  phải vẽ lại clip không đổi (clip 21 ngày không dùng thì tự dọn).
- **Không bao giờ làm hỏng việc dựng**: chưa cài, thiếu Node, hay một clip vẽ hỏng thì mục
  đó tự dùng bản vẽ thường, nhật ký ghi `[WARN]`. Tắt ô Remotion thì draft và mp4 y hệt 0.6.4.
- Dòng lệnh: `remotion-status`, `remotion-install`, và `--remotion` / `--no-remotion` cho
  `build`, `render`.
- Giấy phép Remotion: miễn phí cho cá nhân và nhóm tới 3 người (kể cả kiếm tiền); từ 4 người
  trở lên cần mua Company License (remotion.dev/license).

## Mới ở 0.6.4

- **Chữ đồ họa to hơn 30 %** ở mọi kiểu (ô "Cỡ chữ" trong Cài đặt vẫn nhân thêm như cũ).
- **Chuyển động mượt bằng keyframe**: mỗi đồ họa hiện/tắt theo đường cong chậm dần —
  nhãn trượt vào từ cạnh, thẻ chương nhô lên, hộp trích dẫn và giấy cổ phóng nhẹ, câu
  chốt lắng xuống rồi phóng rất chậm, dấu mộc đóng xuống có nảy. Draft CapCut dùng
  keyframe thật (độ mờ, vị trí, tỉ lệ — mở ra chỉnh tay được), mp4 dùng đúng công thức đó.
- **Trích dẫn đánh máy từng ký tự** (không còn hiện từng cụm), có con trỏ nhấp sau chữ
  vừa gõ; khớp giọng đọc thì mỗi từ được gõ đúng lúc giọng nói tới nó. Hộp hiện trước,
  chữ gõ sau, tham chiếu hiện lên khi gõ xong.
- **9 kiểu đồ họa mới**: `PLACE` (mốc nơi chốn + năm, chữ máy đánh), `TERM` (thẻ từ gốc
  Hebrew/Hy Lạp — `Nephilim | נְפִילִים`), `VS` (so sánh hai cột), `TIMELINE` (dòng thời
  gian, vạch chạy), `KEYWORD` (từ khóa rất lớn, gạch chân chạy ra), `SOURCE` (chú thích
  nguồn), `NOTE` (tờ giấy cổ, chữ mực hiện dần), `CINEMA` (khung điện ảnh 2,39:1) và
  `SUBSCRIBE` (nút đăng ký). `*Chữ giữa hai dấu sao*` được tô màu nhấn.
- Danh sách `LIST`: mỗi mục là một dòng riêng trượt vào đúng lúc được nhắc.
- Lưu ý: `PLACE`/`DATE` trước đây là tên khác của `NAME`, `TERM` là tên khác của `LOWER`;
  nay chúng là kiểu riêng.

## Mới ở 0.6.3

- **Đồ họa chữ khớp giọng theo MỐC THẬT của từng từ.** 0.6.2 chỉ ước lượng lúc từng
  từ được đọc (theo quãng lặng và độ dài chữ) nên câu dài có thể lệch 0,5–1 giây. Nay
  TTS Clone Studio 3.3+ ghi mốc thời gian của từng từ ngay trong file MP3 (Inworld trả
  sẵn; OmniVoice dùng Whisper nghe lại) và tool đọc mốc đó: đồ họa hiện đúng tới từng
  phần trăm giây. Chỉ cần chép MP3 vào `Audio/` như mọi khi — không có file phụ nào.
  Cũng nhận file `<số>.words.json` cạnh file giọng. Lời thoại hơi khác giọng đọc (số
  viết khác cách đọc…) vẫn khớp: từ lệch được đặt giữa hai từ khớp hai bên.
- **Chữ đã hiện RÕ trước khi giọng nói tới** (0,1 giây): đồ họa bắt đầu mờ dần sớm
  hơn 0,45 giây thay vì 0,12 giây như 0.6.2, nên không còn cảnh chữ hiện "muộn". Hộp
  trích dẫn: mỗi chữ hiện trước tiếng của nó 0,08 giây.
- **Báo cáo khớp giọng** `_capcut_draft_studio/khop-giong-doc.csv` (mở bằng Excel):
  mỗi đồ họa một dòng — giây giọng nói tới, giây chữ hiện, chữ hiện rõ trước tiếng
  bao lâu, khớp bằng mốc chính xác hay ước lượng. Nhật ký cũng báo bao nhiêu mục theo
  mốc chính xác; file giọng cũ (không có mốc) vẫn chạy kiểu ước lượng như 0.6.2.

## Mới ở 0.6.2

- **Đồ họa chữ hiện đúng lúc giọng đọc nói tới.** Trước đây mọi đồ họa hiện 0,35 giây
  sau khi cảnh bắt đầu, nên nhiều khi chữ lên trước rồi giọng mới đọc tới. Nay tool
  tìm chữ của đồ họa trong lời thoại của cảnh (Texts/, Excel hoặc manifest, kể cả khi
  tắt phụ đề), đo các quãng lặng trong file giọng đọc bằng ffmpeg rồi suy ra lúc
  từng từ được đọc: đồ họa hiện trước tiếng nói khoảng 0,12 giây, hộp trích dẫn hiện
  từng chữ theo giọng, mục danh sách hiện đúng lúc được nhắc. Số viết bằng chữ số
  khớp cả cách đọc (1952 ↔ "nineteen fifty-two", ~11 ↔ "eleven"). Đo trên giọng tổng
  hợp: sai lệch trung bình khoảng 0,1 giây.
- Chữ không có trong lời thoại thì hiện ở đầu cảnh như cũ; ô `start` trong file
  overlay vẫn thắng. Muốn quay về kiểu cũ: bỏ tích *Hiện đúng lúc giọng đọc nói tới*
  (Cài đặt → Phụ đề → Đồ họa chữ). Nhật ký ghi số mục khớp được.

## Mới ở 0.6.1

- **Sửa lỗi TẠO PROJECT dừng với `SegmentOverlap: New segment overlaps with existing
  segment` khi có file đồ họa chữ.** Các bước hiện chữ của hộp trích dẫn nối liền
  nhau; tool làm tròn riêng giờ bắt đầu và độ dài sang micro giây nên đôi khi đoạn
  trước dài lố 1 µs, chồng lên đoạn sau, và pycapcut từ chối. Nay mọi đồ họa tính
  bằng micro giây nguyên theo từng đầu mút (luôn khít), và khi ghi draft tool tự
  kiểm từng track: chồng vài mili giây thì cắt cho khít, chồng nhiều hơn (hai đồ họa
  cùng giờ) thì chuyển sang track `chu_main_2`… và ghi cảnh báo, không bao giờ dừng
  giữa chừng. File mp4 render bằng ffmpeg không bị lỗi này.

## Mới ở 0.6.0

- **Đồ họa chữ trên hình.** Ảnh cảnh nay để full khung, chữ do tool vẽ đè lên theo
  một file `overlay.xlsx` (hoặc `.csv`, tên có chữ *overlay*) đặt trong folder VIDEO,
  mỗi dòng một đồ họa: `scene | type | text | sub | label | until | start | dur`.
  Tám loại: **CHAPTER** (thẻ mở chương), **LOWER** (nhãn dưới), **NAME** (nhãn tên
  serif nghiêng), **QUOTE** (hộp trích dẫn, chữ hiện dần như đánh máy, tham chiếu bên
  dưới), **TITLE** (câu chốt in hoa giữa màn hình), **STAMP** (dấu mộc đỏ),
  **LIST** (danh sách 01, 02… cộng dần qua nhiều cảnh), **STAT** (ô số liệu). Màu
  nhấn, màu dấu mộc, độ đậm hộp nền, cỡ chữ chỉnh ở *Cài đặt → Phụ đề → Đồ họa
  chữ*; có nút **Tạo file mẫu** và **Xem thử đồ họa**. Áp cho cả draft CapCut
  (track `chu_list`, `chu_main`, `chu_stamp`, có hiện dần / mờ dần) lẫn file mp4.
  KIỂM TRA báo dòng sai; bảng *Cảnh quay* ghi "✎ chữ: …" ở cảnh có đồ họa. Không
  có file overlay thì draft và mp4 y hệt bản cũ. Font đi kèm (OFL): EB Garamond,
  Montserrat, Oswald — có đủ dấu tiếng Việt.
- **Sửa lỗi phụ đề khi render mp4 bằng ffmpeg.** Phụ đề in lên hình từng to gấp
  khoảng 3,75 lần và bị đẩy lên giữa khung (libass tính cỡ chữ của file .srt theo
  khung chuẩn 384×288, tool lại ghi số pixel). Nay chữ cao khoảng 4,5% khung, cách
  đáy 10% như dự định, ở mọi độ phân giải xuất. Draft CapCut không bị ảnh hưởng.
- **Chạy không cần giao diện.** `python -m capcut_draft_studio.cli check|build|render|
  overlay-preview|overlay-template --input <folder VIDEO>` (bản cài đặt:
  `"CapCut Draft Studio.exe" --cli build --input …`, nhật ký ghi vào `cli-last.log`).
  Dùng đúng cấu hình đang lưu của giao diện, chỉ thay những gì truyền vào.

## Mới ở 0.5.11

- **Sửa lỗi video quảng cáo bị dồn ra cuối video trong CapCut.** Track hình chính của CapCut xếp các đoạn theo thứ tự trong file draft (không theo thời điểm bắt đầu), mà 0.5.9/0.5.10 ghi đoạn quảng cáo sau cảnh cuối cùng. Nay quảng cáo được ghi ngay sau cảnh đã chọn, nên nằm đúng vào khoảng trống trên hàng giọng đọc. File mp4 render bằng ffmpeg không bị lỗi này. Project đã tạo bằng bản cũ cần bấm TẠO PROJECT lại.

## Mới ở 0.5.10

- Bản phát hành chính thức của các tính năng 0.5.9 bên dưới (bản 0.5.9 không build được bộ cài macOS vì GitHub ngừng máy build macOS 14; nay build trên macOS 15).

## Mới ở 0.5.9

- **Intro bằng ảnh.** *Cài đặt → Nâng cao → Intro & Outro*: file intro giờ nhận cả
  ảnh (png/jpg/webp…), ảnh đứng yên đúng số giây ở ô *Giây hiện ảnh intro*
  (mặc định 5). Intro video vẫn như cũ. Mã QR (nếu bật) dài bằng phần intro.
- **Video quảng cáo giữa video.** *Cài đặt → Nâng cao → Video quảng cáo giữa video*:
  chọn file video và gõ số cảnh ở ô *Sau cảnh số* (vd `5`, nhiều chỗ thì `5, 12`).
  Quảng cáo chèn ngay sau cảnh đó; các cảnh phía sau lùi lại **cả hình lẫn giọng
  đọc**, nên giọng vẫn khớp đúng cảnh, phụ đề lùi theo. Nhạc nền và logo tạm dừng
  trong lúc quảng cáo phát rồi chạy tiếp đúng chỗ; cảnh ngay trước quảng cáo cắt
  thẳng, không hoà chuyển cảnh. Áp cho cả draft CapCut lẫn file mp4 (cả hai cách
  render). Số cảnh sai được báo ngay khi bấm **KIỂM TRA**; bảng *Cảnh quay* ghi
  "▶ chèn quảng cáo sau cảnh này" ở cảnh đã chọn.

## Mới ở 0.5.8

- **Nhạc CID nằm sau cùng:** bài CID (ngẫu nhiên trong folder) được đặt SAU điểm kết thúc video (sau cảnh cuối / outro), nguyên bài; nhạc nền trong video chạy bình thường tới hết. File mp4 render ra có đoạn đuôi màn hình đen phát nhạc CID, giống khi CapCut xuất.
- **Chèn mã QR đầu video** (Cài đặt → Nâng cao → Mã QR đầu video): góc dưới bên phải, dài bằng video intro (không có intro thì theo số giây cài đặt); chỉnh được vị trí và cỡ.

## Mới ở 0.5.7

- **Nhạc CID cuối video** (Cài đặt → Nâng cao): chọn folder nhạc, mỗi lần dựng tool chọn ngẫu nhiên 1 bài đặt ở cuối video (kết thúc cùng cảnh cuối), có chỉnh âm lượng; nhạc nền mờ dần khi nhạc CID vào. Áp cho cả draft CapCut lẫn mp4.
- **Sửa lỗi chèn video intro/outro:** file có tiếng dài hơn hình vài phần nghìn giây (vd 26,053s so với 26,050s) làm CapCut báo vượt độ dài tư liệu.
- Nhật ký in rõ âm lượng giọng đọc / nhạc nền / bài intro mỗi lần TẠO PROJECT.

## Mới ở 0.5.6

- **Phóng to hình/video** (Cài đặt → Nâng cao → Hình ảnh, mặc định 102%) để lấp viền đen khi ảnh/video không đúng khung Full HD; áp cho cả draft CapCut lẫn mp4.
- **Thứ tự chèn nhạc nền** (tab Nhạc nền): theo số thứ tự file 1, 2, 3 … 10, 11 hoặc ngẫu nhiên.
- **Nhạc nền nằm dưới giọng đọc** trong timeline CapCut (0.5.5 bị ngược).
- **Âm lượng nhạc intro:** to theo *Intro to* trong *Intro giữ to* giây đầu rồi hạ về *Intro nhỏ* (trước đây mức nhỏ không được dùng).
- **Logo:** nhận mọi ảnh trong thư mục `Logo/` (vd `WM.png`), không bắt buộc tên `logo.png`; tương tự `Text Claim/`.
- **Render:** việc trong hàng đợi của project đang mở lấy cài đặt mới nhất khi bấm render.

## Mới ở 0.5.5

- **Sửa lỗi `超出了素材时长` khi TẠO PROJECT có nhạc nền.** Một số file mp3 ghi độ dài cả file dài hơn phần âm thanh thật (vd 180s nhưng chỉ có 178,67s tiếng); tool nay luôn lấy đúng độ dài mà CapCut đọc được.
- **Nhạc nền nằm dưới layer giọng đọc** trong timeline CapCut.

## Mới ở 0.5.4

- **Sửa lỗi `SegmentOverlap` khi TẠO PROJECT có nhạc nền.** Nhạc intro (kéo dài tới 59s) và nhạc thân bài (vào từ giây 12) từng bị đặt chồng lên cùng một track; nay mỗi đoạn tự vào track còn trống. Bỏ luôn các mẩu nhạc vụn dưới 1 giây ở cuối video.
- **Sửa lỗi tải bản cập nhật xong mà bộ cài không mở.** Bản 0.5.2 gọi tiến trình chờ sai cách nên nó tắt ngay. Nay tool kiểm tra tiến trình chờ còn sống, không thì mở bộ cài trực tiếp; và nếu lần trước đã tải mà chưa cài, tool hỏi mở luôn bộ cài thay vì tải lại.

## Mới ở 0.5.3

- **Bản Windows đóng gói dạng thư mục.** Không còn giải nén vào thư mục tạm
  `%TEMP%\_MEI…` mỗi lần mở, nên hết lỗi *"Failed to load Python DLL …
  python312.dll"* (do diệt virus / dọn rác chạm vào thư mục tạm). Tool cũng mở
  nhanh hơn. Bộ cài tự xoá thư viện của bản cũ trước khi chép bản mới.
- **Tự cập nhật chắc chắn hơn:** bộ cài luôn đợi tool đóng hẳn rồi mới chạy.

## Mới ở 0.5.2

- **Excel lời thoại không cần dòng tiêu đề.** Mặc định cột A = số thứ tự cảnh,
  cột B = lời thoại (đúng dạng file phân cảnh). File có tiêu đề kiểu
  "STT | Lời thoại" vẫn được nhận theo tên. Ở *Cài đặt → Phụ đề* có thể gõ tên
  cột, chữ cái cột (B) hoặc số cột (2) để chỉ định thẳng.
- **Intro & Outro.** *Cài đặt → Nâng cao → Intro & Outro*: chọn video chèn trước
  cảnh đầu và sau cảnh cuối, giữ tiếng gốc của file. Áp cho cả draft CapCut lẫn
  file mp4 render ra; nhạc nền, logo, claim và phụ đề vẫn chỉ nằm trên phần nội dung.
- **Cập nhật êm hơn.** Bộ cài chỉ chạy khi tool đã thoát hẳn, nên không còn báo
  lỗi "file đang được sử dụng" khi cài đè bản mới.

## Mới ở 0.4.0

### Khoảng nghỉ thông minh giữa các cảnh

*Cài đặt → Nâng cao → Nhịp hội thoại*. Mặc định **thông minh, nghỉ đủ 0.40 giây**.

Sau mỗi cảnh có một quãng lặng để lời thoại không nghe như máy đọc, và **hình
của cảnh đó được kéo dài để lấp chỗ trống** nên không bao giờ bị đen màn.

Chèn cùng một khoảng nghỉ sau mọi cảnh lại tách rời hai câu vốn nối nhau. Nên
từ 0.4.3 tool **đọc lời thoại của từng cảnh** rồi tự chọn một trong bốn mức:

| Mức | Hệ số | Khi nào |
|---|---|---|
| **Nối liền** | 0 | Câu chưa kết thúc — hết bằng `,` `;` `:` `-`, không có dấu chấm câu, hoặc cảnh sau mở đầu bằng chữ thường |
| **Nghỉ ngắn** | ×0.5 | Hết câu nhưng cảnh sau nối ý bằng từ nối: *và, rồi, nhưng, nên, sau đó, tiếp theo, tuy nhiên, vì vậy…* |
| **Nghỉ đủ** | ×1 | Hết câu, sang ý khác |
| **Nghỉ dài** | ×1.6 | Lời thoại bỏ lửng (`…`) hoặc cảnh sau mở sang phần mới (*Chương, Phần, Tóm lại, Kết luận*) |

Muốn đổi riêng một cảnh: tab **Cảnh quay**, **nhấp đúp** vào dòng đó rồi chọn
mức hoặc tự nhập số giây. Lựa chọn lưu theo kênh; cột **Nghỉ** có dấu ✎ ở những
cảnh bạn đã đặt tay, và cột **Ghi chú** nói rõ vì sao tool chọn mức đó.

Chế độ thông minh cần lời thoại trong `Texts/`, `_manifest.json` hoặc Excel —
không có thì tool tự quay về nghỉ đều nhau và báo ở nhật ký. Chọn *Cố định* để
giữ nguyên cách cũ; đặt nghỉ đủ về `0.00` là nối liền hết như trước 0.4.0.

Lưu ý: khoảng nghỉ làm mỗi ô thời gian dài thêm, nên một video vốn vừa khít có
thể phải làm chậm hơn, hoặc rơi sang dùng ảnh.

### Âm lượng tiếng gốc của video

*Cài đặt → Nâng cao*. Hệ số nhân, mặc định `1.00` (giữ nguyên như bản cũ),
đặt `0.00` để tắt hẳn tiếng của file video.

### Bóng đổ phụ đề

*Cài đặt → Phụ đề → Bóng đổ chữ*. Mặc định **bật, độ mờ 90%**, đổ chéo xuống
phải. Tool ghi bóng theo **cả hai schema** mà các bản CapCut khác nhau đang đọc
(`shadow_*` ở cấp material và `content.styles[0].shadows`) nên bản nào cũng
hiện. Bản render mp4 cũng có bóng tương ứng.

### Render video ngay trong tool

Trang **Render video**, chọn một trong hai engine:

| Engine | Ưu | Nhược |
|---|---|---|
| **ffmpeg** (mặc định) | Không cần mở CapCut, chạy hàng loạt, % và thời gian còn lại thật, chạy cả Windows lẫn macOS | Chuyển cảnh và kiểu chữ là bản mô phỏng, không giống CapCut 100% |
| **CapCut** | File ra đúng y CapCut xuất | Chỉ Windows, không được đụng chuột trong lúc chạy, và tool phải đóng CapCut rồi mở lại để nó thấy draft mới |

Engine CapCut tự tìm `CapCut.exe`, tự đóng và mở lại CapCut, tự chọn project,
bấm Export và chờ xong. Nhận diện cửa sổ dựa vào **tên lớp cửa sổ + tên tiến
trình**, không dựa vào tiêu đề — bản `pycapcut` gốc so tiêu đề đúng bằng chuỗi
tiếng Trung `"CapCut专业版"` nên không bao giờ chạy được với CapCut quốc tế.

Khi không chạy, bấm **Chẩn đoán CapCut** ở trang Render: tool liệt kê CapCut.exe
tìm thấy ở đâu, tiến trình nào đang chạy và mọi cửa sổ đang mở, rồi chép vào
clipboard để gửi đi nhờ sửa.

Render hàng loạt: bấm **Thêm nhiều folder…** rồi chọn thư mục **cha** chứa
nhiều folder VIDEO — mỗi thư mục con có `Audio/` thành một việc trong hàng đợi.

Cách engine ffmpeg dựng lại video, theo đúng thứ tự:

1. render từng cảnh (scale, tốc độ, Ken Burns) ra clip tạm;
2. ghép các clip bằng `xfade` — phần đuôi thêm ở bước 1 vừa đúng bằng thời
   lượng chuyển cảnh nên **tổng thời lượng không đổi**, tiếng và hình không lệch;
3. dựng riêng từng đường tiếng: giọng đọc, tiếng gốc video, nhạc nền, SFX;
4. trộn lại, chèn claim + logo, ghi phụ đề lên hình.

### Tự cập nhật

Tool kiểm tra bản mới trên GitHub Releases khi mở (tắt được ở *Cài đặt → Nâng
cao*). File tải về **chỉ được chạy khi SHA-256 khớp đúng** bảng băm
`SHA256SUMS.txt` công bố kèm bản phát hành — không khớp thì tool tự xoá file.
Bản phát hành thiếu bảng băm bị coi như không có bản cập nhật.

---

## Cấu trúc thư mục đầu vào

```text
VIDEO_FOLDER/
  Audio/     1.mp3, 2.mp3, …     ← bắt buộc, quyết định số cảnh
  Videos/    1.mp4, 2.mp4, …     ← tùy chọn
  Images/    1.jpg, 2.jpg, …     ← ảnh dự phòng khi video lỗi / quá ngắn
  Texts/     1.txt, 2.txt, …     ← lời thoại từng cảnh
  _manifest.json                 ← tùy chọn, ưu tiên cao nhất cho phụ đề

CHANNEL_FOLDER/
  Logo/                          ← logo.png
  Text Claim/                    ← claim.png hoặc "text claim.png"
  BGM/                           ← nhạc nền; file tên impact.* dùng làm impact
  SFX/                           ← hiệu ứng riêng của kênh
  channel-settings.json          ← tạo khi bấm "Lưu cài đặt kênh"
```

Tên file phải là **số thuần** (`1.mp3`, `02.mp4`…). Số của audio quyết định
cảnh đó lấy video/ảnh nào.

---

## Hiệu ứng ảnh (Ken Burns)

Ô **Hiệu ứng ảnh** ở trang Tổng quan chỉ áp dụng cho các cảnh dùng **ảnh tĩnh**,
không đụng tới cảnh dùng video.

| Lựa chọn | Ý nghĩa |
|---|---|
| **Ngẫu nhiên (không lặp liền kề)** | Mỗi cảnh bốc một hiệu ứng bất kỳ, nhưng không bao giờ trùng với cảnh ngay trước đó |
| **Luân phiên theo thứ tự** | Chạy vòng lần lượt qua đủ 8 hiệu ứng |
| Một hiệu ứng cụ thể | Mọi cảnh ảnh đều dùng đúng hiệu ứng đó |
| **Tắt hiệu ứng** | Ảnh đứng yên hoàn toàn |

Kho có 8 hiệu ứng: phóng to dần, thu nhỏ dần, trượt trái, trượt phải, trượt lên,
trượt xuống, phóng to + trượt chéo, thu nhỏ + trượt chéo.

Các hiệu ứng có trượt đều được phóng nhẹ **1.12 lần** trong suốt cảnh, để ảnh
luôn dư viền mà trượt — không lộ mép đen ở rìa khung hình. Muốn đổi mức phóng
hoặc thêm hiệu ứng mới, sửa `capcut_draft_studio/animations.py`; bản render
ffmpeg tự đọc lại đúng thông số đó.

---

## Cách tool chọn chế độ cho mỗi cảnh

| Chế độ | Khi nào |
|---|---|
| **Cắt** | Video dài hơn hoặc bằng *giọng đọc + khoảng nghỉ* → cắt bớt phần thừa |
| **Chậm** | Video ngắn hơn nhưng tốc độ cần dùng vẫn ≥ *Tốc độ chậm tối thiểu* |
| **Ảnh** | Video quá ngắn hoặc lỗi → dùng ảnh cùng số + hiệu ứng Ken Burns |
| **Nhanh** | Khi tắt *Cắt video*: video dài bị tăng tốc cho vừa giọng đọc |

---

## Lưu ý tương thích

- Nên **đóng CapCut** trong lúc tool ghi draft. Tool cảnh báo nếu phát hiện
  CapCut đang chạy (kiểm tra được trên cả Windows và macOS).
- `pycapcut 0.0.3` là thư viện beta và format draft CapCut đổi theo phiên bản.
  Nếu CapCut mới báo *media inaccessible / relink*, cần cập nhật adapter
  `draft_meta_info.json` theo schema của phiên bản đang dùng.
- Engine **CapCut** của trang Render chỉ chạy trên Windows và chỉ tự động hoá
  tốt với CapCut bản 6 trở xuống.
- Bản render bằng ffmpeg là bản **dựng lại**, không phải bản CapCut xuất ra.

---

## File cấu hình tool sinh ra

Tool ghi dữ liệu vào **thư mục cài đặt** khi thư mục đó ghi được (bản portable,
chạy từ mã nguồn). Khi cài vào `C:\Program Files` hoặc `/Applications` — là nơi
Windows/macOS **cấm ghi** với tài khoản thường — tool tự chuyển sang:

| Hệ điều hành | Thư mục dữ liệu |
|---|---|
| Windows | `%LOCALAPPDATA%\CapCutDraftStudio` |
| macOS | `~/Library/Application Support/CapCutDraftStudio` |
| Linux | `~/.local/share/CapCutDraftStudio` |

Đường dẫn thật được in ra dòng đầu của nhật ký mỗi lần mở tool.

| File / thư mục | Vai trò |
|---|---|
| `tool-config.json` | Trạng thái lần dùng gần nhất (đường dẫn, theme, chức năng) |
| `presets/*.json` | Các preset kênh đã lưu |
| `recent-projects.json` | Lịch sử project gần đây |
| `assets/sfx-library/` | Thư viện SFX dùng chung |
| `assets/sub-styles/` | Style phụ đề đã nhập từ CapCut |
| `bin/` | ffmpeg + ffprobe đi kèm bộ cài Windows |
| `updates/` | Bộ cài tải về khi tự cập nhật |
| `crash.log` | Chỉ sinh ra nếu bản đóng gói lỗi lúc khởi động — gửi file này khi app không mở được |
| `build.log` | Nhật ký của `BUILD_EXE.bat` — gửi file này khi build lỗi |

---

## Chạy test

```bash
pip install -r requirements.txt pytest
pytest tests -q                 # 142 test (vài test tạo video mẫu bằng ffmpeg)

# kiểm tra render thật (cần ffmpeg):
python tests/manual_render_check.py <thư-mục-project> 0.4

# kiểm tra ảnh intro + quảng cáo giữa video (tự tạo project giả, đo màu/tiếng từng cảnh):
python tests/manual_insert_check.py

# kiểm tra giao diện dựng được ở cả 2 theme (Linux, cần Xvfb):
Xvfb :99 -screen 0 1440x920x24 &
DISPLAY=:99 python tests/smoke_gui.py shots
```
