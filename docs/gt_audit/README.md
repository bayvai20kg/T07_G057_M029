# Audit GT BDD100K: máy khoanh vùng, người chốt

Bộ script tự động hóa việc kiểm GT của EVAL và PILOT: lọc và xếp hạng nghi vấn GT sai, xuất task CVAT có sẵn đáp án, gộp 2 người chấm + phân xử, áp quyết định thành GT bản sửa có version, rồi chạy lại toàn bộ metric trên GT gốc và GT sửa bằng một lệnh. Đây chính là logic confidence-based review của đề tài, áp ngược cho GT.

**Đọc trước:** [preliminary_results.md](preliminary_results.md) (số nghi vấn + mô phỏng độ nhạy), [correction_rules_v1.md](correction_rules_v1.md) (quy tắc phải chốt trước khi chấm), [task_assignment.md](task_assignment.md) (giao việc).

## Cấu trúc

```
scripts/gt_audit/common.py             ghép 1-1 (giống hệt scripts/review_policy.match_predictions), schema CVAT, đọc/ghi XML
scripts/gt_audit/find_suspects.py      Bước 1: lọc + xếp hạng nghi vấn, thống kê
scripts/gt_audit/export_cvat.py        Bước 2: tạo task CVAT (box GT xanh + box MODEL đỏ + 10% ảnh đối chứng)
scripts/gt_audit/merge_reviews.py      Bước 3a: gộp A/B, kappa, tạo task phân xử, quyết định cuối
scripts/gt_audit/apply_and_rescore.py  Bước 3b: áp quyết định -> GT sửa có version + log -> metric GT gốc vs GT sửa
tests/test_gt_audit.py                 4 test (kể cả end-to-end)
docs/gt_audit/                         hướng dẫn, quy tắc sửa GT, giao việc, kết quả sơ bộ, mẫu bấm giờ
results/gt_audit/suspects/             danh sách nghi vấn EVAL/PILOT (đã chạy sẵn)
results/gt_audit/sensitivity/          mô phỏng độ nhạy (KHÔNG phải kết quả thật)
results/gt_audit/cvat/                 task CVAT sinh ra ở bước 2 (không commit, tạo lại được nhờ seed cố định)
```

Yêu cầu: Python 3.9+, `numpy`. Chạy mọi lệnh từ **thư mục gốc repo** (`--repo` mặc định là `.`). Script dùng thẳng code tính metric trong `scripts/` nên số luôn khớp notebook.

## Quy trình

### 0. Chốt quy tắc (Chi + Khang)
Đọc và chốt `docs/gt_audit/correction_rules_v1.md` **trước khi** mở CVAT. Sau khi chốt không sửa file.

### 1. Lọc nghi vấn (đã chạy sẵn, chạy lại nếu đổi ngưỡng)
```bash
python -m scripts.gt_audit.find_suspects --out results/gt_audit/suspects
# tùy chọn: --conf-missing 0.7 --conf-class 0.5 --conf-shift 0.5 --min-area 0
# tùy chọn model thứ 2 bỏ phiếu: --second-preds preds_model2.json  ({rel_path: [{cls,conf,box}]})
```
Ra: `suspects_<split>.csv` (mỗi box nghi vấn), `images_<split>.csv` (ảnh xếp hạng, cột `cum_pct_images`), `suspect_summary.md`.

### 2. Tạo task CVAT (không commit; lệnh build cho kết quả giống hệt nhờ seed 2026)
```bash
python -m scripts.gt_audit.export_cvat build \
       --suspects results/gt_audit/suspects --split pilot --top-pct 10 --out results/gt_audit/cvat/pilot
# chép ảnh BDD vào từng task (cần thư mục ảnh BDD 1280x720 trên máy):
python -m scripts.gt_audit.export_cvat stage --task-dir results/gt_audit/cvat/pilot --images-dir /duong/dan/bdd100k/images
```
Ảnh được trộn ngẫu nhiên và đổi tên `<số thứ tự>_<tên gốc>.jpg` để người chấm không biết ảnh nào là đối chứng. `manifest.csv` là "đáp án" (sid → loại, đối chứng): **không đưa cho người chấm**.

**Trên CVAT, mỗi task (ví dụ `task_01_A`):**
1. Create new task, tên `gt_audit_pilot_task_01_A`. Phần Labels chọn tab **Raw**, dán nội dung `labels_cvat.json`, bấm Done.
2. Select files: chọn toàn bộ ảnh trong `task_01_A/images/`. Sorting method: Lexicographical. Submit.
3. Mở task → Actions → **Upload annotations** → format **CVAT 1.1** → chọn `task_01_A/annotations.xml`.
4. Giao job cho người chấm A. Làm tương tự `task_01_B` cho người chấm B (cùng ảnh).

**Người chấm:** dùng **Attribute annotation mode** (AAM) của CVAT, lọc `label == "MODEL"`, nhảy qua từng box đỏ và bấm phím số để chọn `quyet_dinh`. Box xanh là GT. Quy tắc ở `docs/gt_audit/correction_rules_v1.md` mục 2 và 3. Ghi giờ vào `docs/gt_audit/review_timesheet_template.csv`.

**Xuất kết quả:** Actions → Export task dataset → **CVAT for images 1.1**, không kèm ảnh. Giải nén, đổi tên `annotations.xml` thành ví dụ `A_task_01.xml`.

### 3. Gộp 2 người chấm, phân xử, áp và chạy lại metric
```bash
# vòng 1: gộp A/B -> agreement + task phân xử
python -m scripts.gt_audit.merge_reviews --task-dir results/gt_audit/cvat/pilot \
       --a exports/A_task_*.xml --b exports/B_task_*.xml --out results/gt_audit/review/pilot
# -> results/gt_audit/review/pilot/adjudication/annotations.xml: tạo 1 task CVAT với các ảnh trong images.txt, người phân xử chấm
# vòng 2: thêm file của người phân xử
python -m scripts.gt_audit.merge_reviews ... --adj exports/ADJ.xml --out results/gt_audit/review/pilot

# MỘT LỆNH: áp quyết định -> GT sửa có version + log -> metric GT gốc vs GT sửa
python -m scripts.gt_audit.apply_and_rescore \
       --rules docs/gt_audit/correction_rules_v1.md --version v1 --review results/gt_audit/review/pilot --splits pilot --out results/gt_audit/corrected_gt_v1
```
Ra: `pilot_gt_v1.json` (chỉ chứa ảnh bị đổi, kèm sha256 của cache gốc và của file quy tắc), `gt_change_log_v1.csv` (mỗi thay đổi: quy tắc, GT cũ, GT mới, nguồn), `rescore_report_v1.md` (bảng O1–O4, ECE, spot-check, baseline, SC @30/40/50% cho cả 2 cột).

### Hoàn tất một đợt chấm

Với ảnh giao cho A và B, cần có cả hai export. Báo cáo liệt kê export thiếu và số ảnh còn bất đồng. Khi phân xử nhiều lượt, truyền tất cả XML qua `--adj` theo thứ tự cũ đến mới. Task xuất lại chứa các mục còn chờ. Với tranh chấp sửa tự do, xử lý các đề xuất trên ảnh rồi tick `da_phan_xu` trên tag `LOI_KHAC` để xác nhận đã xem hết. Cập nhật schema label trước khi dùng task cũ có tranh chấp sửa tự do. Chạy lại bước merge cho các export cũ để tạo trường `review_complete`. Chỉ khi trường này bằng `true`, bước áp GT mới tiếp tục.

### Mô phỏng theo vùng

Dùng `--simulate-partition auto`, `review` hoặc `all` cùng `--simulate-from`. Công cụ chọn top ảnh của toàn tập trước, rồi lấy các nghi vấn thuộc vùng đã chọn. Chọn tên phiên bản hoặc thư mục đầu ra riêng cho từng kịch bản.

### Test
```bash
python -m unittest tests.test_gt_audit -v
```

## Giới hạn đã biết
- Bộ lọc chỉ thấy chỗ model bất đồng với GT, không thấy GT thừa ở chỗ model bỏ sót, và không thấy chỗ GT và model cùng sai giống nhau. Ảnh đối chứng đo phần này.
- GT sửa thiên về phía model; vì vậy số chính thức giữ GT gốc, GT sửa là phân tích độ nhạy.
- CALIB không được audit (đã khóa τ* và Platt). Nếu CALIB cũng có lỗi GT tương tự, Platt có thể lệch nhẹ; mô phỏng cho thấy ECE vẫn dưới 0,05.
- Model thứ 2 bỏ phiếu: script đã có chỗ nhận (`--second-preds`), nhưng chưa chạy vì cần GPU và ảnh.
