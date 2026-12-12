# Decision log — Calibrated Risk-Based Review (#334)

WBS 1.3.1 (mẫu) và 1.3.2 (cập nhật). Người giữ log: Chi. Mỗi quyết định một dòng, chỉ thêm dòng mới, không sửa dòng cũ; quyết định bị thay thì ghi dòng mới và trỏ về mã dòng cũ ở cột "Thay cho".

Quy tắc (BRD RULE-04, RULE-06):
- Đổi policy hoặc ngưỡng = phiên bản mới + một dòng log, ghi TRƯỚC khi chạy trên EVAL.
- Ngưỡng (T\*, τ\*) chỉ chọn trên CALIB, không chọn trên EVAL.
- Mục tiêu số chốt ở 1.1.4 trước khi chạy 5.1.1 và không sửa sau khi đã thấy kết quả.

## 1. Data contract (mọi file kết quả phải mang đủ các trường này)

| Trường | Định dạng | Ví dụ | Ai ghi |
| --- | --- | --- | --- |
| `model_version` | `<kiến trúc>_<stage>_<imgsz>_<commit ngắn>` | `yolo11l_stage2_1280_85d4287` | Khang (M1) |
| `policy_version` | `review_policy_<Tên>_ver<N>`; bản đóng băng của nhóm: `policy_v1` + commit hash | `review_policy_Khang_ver0` | Người sửa policy |
| `dataset_version` | Tên Kaggle dataset + số version | (điền ở 2.1.6) | Khang |
| `split` | `calib` / `eval` / `pilot` (và `domain`: `bdd100k` / `kitti`) | `eval`, `kitti` | Notebook |
| `seed` | Số nguyên | `42` (chia tập), seed lấy mẫu spot-check ghi riêng | Người chạy |
| `T_star`, `tau_star` | Số thực, chọn trên CALIB | — | Phú |
| `run_id` | `<ngày>_<người>_<việc>` | `0712_Khang_infer_calib` | Người chạy |
| `commit` | Hash commit của notebook/code đã chạy | — | Người chạy |

## 2. Log

| # | Ngày | Quyết định | Người quyết | Lý do / bằng chứng | Phiên bản liên quan | Thay cho |
| --- | --- | --- | --- | --- | --- | --- |
| D01 | 29/11/2026 | Nhận đề rút gọn của mentor "Confidence-Based Human Review and Annotation cost estimation" (M29 + M48), thay đề gộp nhóm nộp | Mentor (Sponsor) | Mentor gửi lại bản rút gọn; nhóm dùng bản này | BRD v1.1 | — |
| D02 | 29/11/2026 | Bỏ K5 (chất lượng nhãn cuối, biên δ); chất lượng chứng minh qua K3/O4 dưới trần chốt trước | Mentor | Kiểm định δ cần cỡ mẫu lớn (BRD B-changelog) | BRD v1.1 | — |
| D03 | 03/12/2026 | Chia 22k ảnh theo ảnh, seed 42: Train 2k BDD (180 seed + 1.620 pool + 200 val), CALIB 4k BDD, EVAL 8k, PILOT 8k (mỗi tập 6,5k BDD + 1,5k KITTI); KITTI không dùng để train | Khang | `scripts/prepare_datasets_22k.py`; kiểm tra 0 ảnh trùng 06/12 | seed 42 | — |
| D04 | 06/12/2026 | Dữ liệu đánh giá luôn tách 3 tập calib / eval / pilot, mỗi tập chỉ một vai trò | Khang, Chi | Chống rò rỉ đáp án (RULE-04) | — | — |
| D05 | 06/12/2026 | Chọn YOLOv11l làm pre-label model (bỏ YOLOv12l 1280px khỏi phạm vi) | Khang | Cùng 640px, AL vòng 3: YOLOv11l mAP50-95 0,277 vs YOLOv12l 0,272 | — | — |
| D06 | 06/12/2026 | Đặt tên phiên bản policy theo người: `review_policy_<Tên>_ver<N>`; Khang commit bản sơ bộ `review_policy_Khang_ver0`, cả nhóm sửa trên bản này, gộp và đóng băng ở 4.2.1 | Khang, Chi | Nhiều người sửa song song vẫn truy vết được | `review_policy_Khang_ver0` | — |
| D07 | 06/12/2026 | Charter v2.0 và Plan v2.1 làm baseline sprint 06–13/12 | Chi, Khang | Chờ mentor phê duyệt (Charter mục 6) | Charter v2.0 | Charter v1.1 |
| D08 | 07/12/2026 | Model pre-label chốt: YOLOv11l Stage 3 Box Refine, 1280 px (đóng mục M1) | Khang | `README.md`: mAP50-95 0,2981 (TTA) | YOLOv11l Stage 3 1280 | — |
| D09 | 07/12/2026 | Hiệu chỉnh confidence bằng Platt 2 tham số thay cho temperature scaling, fit trên CALIB: T\* = 0,6650, b\* = 0,8718 | Khang, Chi | `results/calib/calibration_summary_platt.json`; ECE PILOT-BDD 0,1612 → 0,0029 | commit `1366018` | Charter (temperature scaling) |
| D10 | 07/12/2026 | Ghép dự đoán với GT 1–1 tham lam theo confidence giảm dần, dùng chung cho calib/eval/pilot; lỗi gồm 4 loại (sai lớp, lệch box IoU 0,10–0,50, box thừa, vật thể sót) | Khang, Chi | Audit 07/12 (`audit_khang_0712_v2`) | commit `1366018` | — |
| D11 | 07/12/2026 | Điểm rủi ro C dùng công thức SUM: Σ(1 − p_cal) + 0,35·n_low + 0,30·n_tiny + 0,50·n_overlap + 0,40·n_rare (bỏ biến thể chia theo mật độ) | Khang | `results/calib/review_policy_config.json` | commit `1366018` | — |
| D12 | 07/12/2026 | Khóa τ\* = 9,7721 (review 40% ảnh CALIB), áp nguyên cho EVAL và PILOT, không chọn lại | Khang, Chi | `results/calib/calib_cutoffs_final.json` | commit `1366018` | — |
| D13 | 07/12/2026 | Số chính thức lấy từ PILOT-BDD; EVAL chỉ để đối chiếu vì đã dùng để chọn công thức SUM (D11) | Chi, Khang | RULE-04; audit 07/12 | memo mục tiêu bản 3 | — |
| D14 | 07/12/2026 | Memo mục tiêu bản 3 gửi mentor: đề xuất O1 ≥ 55%, O2 ≥ 55%, SC (C ≥ confidence thô ở 30/40/50%), O3 (ECE sau < trước); O4/C1 chờ mentor chọn nghĩa của 3%, nhóm đề xuất cách (a) trần 49,93 lỗi/100 GT | Chi | `Memo đề xuất mục tiêu`; PILOT-BDD: O1 58,88%, O2 60,09%, O4 46,91, spot-check 46,58 [43,83; 49,33] | memo bản 3 | Memo bản 2 |
| D15 | 10/12/2026 | Dùng YOLO11l Stage 5 epoch 11 cho quy trình làm lại. Lưu bản cũ và số đo CVAT Stage 3 làm đối chứng | Khang | CALIB có 4.000 ảnh với đúng checkpoint Stage 5 epoch 11 | Stage 5 epoch 11 | D08, D09, D12 cho bản làm lại |
| D16 | 10/12/2026 | Fit điểm C theo số lỗi và mô hình đối chiếu theo mật độ lỗi trên CALIB. EVAL/PILOT so ở ngân sách theo ảnh và vật thể, PILOT-BDD báo CI chênh lệch | Khang | Góp ý mentor và kết quả CALIB epoch 11 | expected_error_nonnegative_ls_calib_v1 | D11 cho bản làm lại |

## 3. Đang chờ quyết (chuyển lên bảng trên khi chốt)

| Việc | Cần chốt | Ai chốt | Hạn | WBS |
| --- | --- | --- | --- | --- |
| Mục tiêu số | Chốt O1, O2 theo memo bản 3; chọn nghĩa của 3% cho O4 và quy tắc siết C1 (đề xuất cách (a), trần 49,93); điền `approved_ceiling_errors_per_100_gt` trong `results/calib/review_policy_config.json` (hiện `null`) | Mentor | trước 5.1.1 | 1.1.3, 1.1.4 |
| Đơn vị review | Ảnh (giả định BRD, memo bản 3 đang dùng) | Mentor | cùng 1.1.4 | 1.1.4 |
| Chính sách A/B/C | A = review 100%, B = confidence thô, C = hiệu chỉnh + 5 cờ (Charter). Repo đang gọi confidence thô là "A"; báo cáo cuối dùng tên theo Charter | Mentor | cùng 1.1.4 | 1.1.4 |
| Policy v1 | Đóng băng ngưỡng 5 cờ + commit hash dưới tên `policy_v1` | Khang, Chi duyệt | 4.2.1 | 4.2.1 |
| Giao thức pilot | `docs/pilot_protocol.md` | Mentor đồng ý | trước 09/12 | 6.1.2 |
