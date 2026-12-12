# Hướng dẫn Gán nhãn & Review (Labeling & Review Guideline — M29)

| Mục | Giá trị |
|---|---|
| Phiên bản guideline | `v1.0` (bản nháp chờ duyệt, 08/12/2026) |
| Áp dụng cho policy | Điểm C fit trên CALIB Stage 5 epoch 11 |
| Tham số đã khóa | Platt `T* = 0,6650`, `b* = 0,8718` (D09); ngưỡng rủi ro `τ* = 9,7721` (D12); nguồn: `results/calib/review_policy_config.json` |
| Người soạn / duyệt | Khang (soạn), Chi (QC/QA) |

> **Áp dụng cho** hệ thống *Confidence-Based Human Review* trên **BDD100K** và **KITTI** (đối chiếu 5 lớp chung), dùng **CVAT** với pre-label từ **YOLO11l Stage 5 epoch 11, 1280 px**.
> **Phạm vi:** chỉ **2D bounding box** cho **10 lớp giao thông**.
> **Quy ước số:** trong văn bản dùng dấu phẩy thập phân (`0,55`) và dấu chấm hàng nghìn (`1.500`); trong `code`, tên trường và file cấu hình giữ dấu chấm thập phân (`0.55`).

### Thay đổi so với bản trước (commit `1366018`)
- Bỏ quy tắc "không gán vật thể nhỏ hơn 15 × 15 px". Chuẩn gán nhãn bây giờ theo GT BDD, là GT dùng để chấm mọi chỉ số. Ngưỡng 225 px² chỉ dùng để bật cờ.
- Reviewer phải rà **toàn bộ ảnh**. Cờ chỉ cho biết nên xem chỗ nào trước.
- Thêm cờ thứ 6 `high_risk_density`, ghi rõ ngưỡng nào dùng confidence thô, ngưỡng nào dùng `p_cal`.
- Viết lại Mục 5: pilot theo `docs/pilot_protocol.md`, spot-check theo từng bước, vòng siết ngưỡng có điều kiện dừng.
- Mục 4: KITTI chỉ để tham khảo, thêm bảng map lớp.

---

## 1. Danh mục 10 lớp và ranh giới các cặp dễ nhầm

Nhãn và màu đã cấu hình sẵn trong [cvat_classes.json](../cvat_classes.json). CVAT map nhãn theo **tên lớp**. ID 0–9 bên dưới là ID của model; file COCO export đánh `category_id` từ 1 đến 10.

| ID | Lớp | Định nghĩa ngắn gọn | Lưu ý tránh nhầm |
|---:|---|---|---|
| 0 | `person` | Người đi bộ, người đứng hoặc ngồi trên vỉa hè, người đang băng qua đường. | **Không** gán `person` cho người đang lái hoặc ngồi trên xe đạp, xe máy (dùng `rider`). |
| 1 | `rider` | Người đang ngồi hoặc điều khiển `bike`, `motor`. | Vẽ **box riêng** cho `rider` và **box riêng** cho xe (`bike`/`motor`) bên dưới. |
| 2 | `car` | Ô tô con: sedan, hatchback, SUV, crossover, taxi, van chở khách cỡ nhỏ. | Xem quy tắc ca khó `car`/`truck` ngay dưới bảng. |
| 3 | `bus` | Xe buýt công cộng, xe khách cỡ lớn, xe buýt trường học. | Phân biệt với `truck` nhờ hàng cửa sổ dọc thân xe và khoang hành khách. |
| 4 | `truck` | Xe tải thùng, xe tải nặng, xe đầu kéo, xe chở hàng chuyên dụng cỡ lớn. | Xe đầu kéo có rơ-moóc: vẽ 1 box bao cả đầu kéo và thùng hàng. |
| 5 | `bike` | Xe đạp, có hoặc không có người lái. | Chỉ vẽ phần xe đạp; có người lái thì thêm box `rider` riêng. |
| 6 | `motor` | Xe máy, xe tay ga, mô tô, có hoặc không có người lái. | Phân biệt với `bike` nhờ bánh dày hơn, đèn pha, động cơ, ống xả, biển số. |
| 7 | `traffic light` | Đèn tín hiệu giao thông (cho xe và cho người đi bộ). | Chỉ vẽ **hộp đèn**, không bao cột hoặc cần treo. |
| 8 | `traffic sign` | Biển báo giao thông (cấm, chỉ dẫn, tên đường, tốc độ, dừng). | Chỉ vẽ **mặt biển**, không bao cột; **không** gán biển quảng cáo cửa hàng. |
| 9 | `train` | Tàu hỏa, tàu điện mặt đất (tram, light rail). | Lớp rất hiếm: kiểm tra kỹ để không nhầm với `bus` dài. |

**Ca khó `car` / `truck` (pickup, van):** chưa có tài liệu chính thức của BDD100K mà nhóm đã kiểm chứng về cách gán xe bán tải (pickup) và van, và GT BDD cũng có chỗ không nhất quán. Quy tắc tạm thời:
- Ô tô con và van chở khách cỡ nhỏ: `car`. Xe tải thùng hoặc xe chở hàng cỡ lớn: `truck`.
- Pickup, hoặc xe mà bạn không chắc là `car` hay `truck`: **giữ lớp của pre-label** và ghi `car_truck_uncertain` vào cột `notes`. Không tự đổi lớp.
- Nhóm sẽ chốt quy tắc pickup sau khi xem lại các ca có ghi chú này, và cập nhật guideline thành phiên bản mới.

**Lớp BDD nằm ngoài 10 lớp** (`trailer`, `other vehicle`, `other person`): **không vẽ box**. Nếu model đã gán chúng thành một trong 10 lớp, xóa box đó, trừ khi vật thể thật sự thuộc lớp đó.

---

## 2. Quy tắc vẽ và siết bounding box

1. **Độ khít:** 4 cạnh box ôm sát mép ngoài cùng của vật thể. Kiểm tra ở mức zoom tối thiểu 200%; sai số cho phép khoảng 2–3 px. Không cắt vào thân vật thể, không để thừa mặt đường hoặc bầu trời.
2. **Che khuất và cắt mép ảnh:**
   - Chỉ vẽ **phần nhìn thấy**. Không kéo box sang phần bị che hoặc ra ngoài biên ảnh.
   - Vẫn gán nếu còn nhận ra được lớp. Chỉ bỏ qua khi phần nhìn thấy quá ít đến mức **không xác định được lớp**. Ví dụ: chỉ thấy một mảng thân xe, không thấy bánh, đèn hay kính.
3. **Vật thể nhỏ, ở xa:** **gán mọi vật thể mà bạn nhận ra được lớp, bất kể kích thước**, kể cả đèn giao thông, biển báo hay xe ở rất xa. GT BDD dùng để chấm điểm có gán các vật thể này: trên PILOT-BDD, 21,9% box GT nhỏ hơn 225 px², trong đó đèn giao thông 48,8%, biển báo 31,5%. Chỉ bỏ qua khi mắt thường không xác định được lớp (đốm sáng, nhiễu).
4. **Không gán trùng, không gán phản chiếu:**
   - Mỗi vật thể thật chỉ có **1 box**. Box thứ hai trên cùng vật thể bị chấm là lỗi (ghép 1–1, xem Mục 5C).
   - **Không** gán ảnh phản chiếu trên gương, kính tòa nhà, hay bóng trên mặt đường.

Ảnh minh họa có sẵn trong repo: [results/eval/visual_rejected/](../results/eval/visual_rejected/) (bỏ sót, nhầm lớp, box lệch, box thừa) và [models/visual/](../models/visual/) (so sánh pre-label với GT).

---

## 3. Review theo cờ trên CVAT

Ảnh vào **hàng đợi review** khi điểm rủi ro `≥ τ*`. Hàng đợi (`results/pilot/review_queue_pilot.json`) đã xếp theo `risk_score` giảm dần, và mỗi ảnh có danh sách cờ (`flags`) ở **mức ảnh**.

> **Quy tắc bắt buộc:** cờ chỉ cho biết **nên xem chỗ nào trước**. Trước khi lưu, reviewer phải **rà toàn bộ ảnh** và sửa mọi lỗi thấy được theo Mục 1–2. Lý do: chỉ số O2 (tỷ lệ lỗi bắt được) được tính với giả định mọi lỗi trong ảnh đã review đều đã được sửa.

**Reviewer xem cờ và confidence ở đâu:** bản cấu hình CVAT hiện tại chưa hiển thị cờ hay confidence trên ảnh. Người xuất job (Khang hoặc Phú) phải làm một trong hai việc sau trước khi giao job:
- gắn cờ vào tên job hoặc tag mức ảnh trong CVAT, hoặc
- gửi reviewer file CSV có cột `flags`, sắp đúng thứ tự ảnh trong job (`cvat_pilot_timing_log.csv` đã có cột này).

Nếu không có cờ, reviewer vẫn làm đúng quy tắc rà toàn ảnh.

Điều kiện bật cờ được tính trong `scripts/review_policy.py` (`score_image`). "Box tin cậy" là box có confidence thô `≥ 0,25`. "Ứng viên yếu" là box có confidence thô trong khoảng `[0,10; 0,25)`.

| Cờ (`flag`) | Điều kiện bật | Tỷ lệ trong hàng đợi PILOT (3.273 ảnh BDD + KITTI) | Việc reviewer làm |
|---|---|---:|---|
| `spatial_overlap` | Có cặp box tin cậy cùng lớp với IoU **> 0,55**, hoặc khác lớp với IoU **> 0,70** | 22% | Xem cặp box chồng nhau: xóa box thừa, giữ 1 box khít nhất và đúng lớp. |
| `false_negative_risk` | Có **≥ 8** ứng viên yếu (confidence **thô**) | 72% | Quét vùng đông xe, vỉa hè khuất bóng, cuối đường: vẽ bổ sung `person`, `car`, `traffic sign`, `traffic light` bị bỏ sót. |
| `rare_class` | Có box tin cậy thuộc `bike`, `motor`, `rider`, `bus`, `train` | 38% | Kiểm ranh giới lớp: `rider` tách khỏi `bike`/`motor`, `bus` không nhầm `truck`/`car`, `train` không nhầm `bus`. |
| `low_confidence` | Có box tin cậy với `p_cal` (sau Platt) **< 0,55**, hoặc ảnh không có box tin cậy nào | 99% | Kiểm các box confidence thấp: xóa box nền hoặc quảng cáo, sửa lớp sai. Nếu ảnh không có box nào, quét cả ảnh tìm vật thể bị sót. |
| `abnormal_size` | Có box tin cậy diện tích **< 225 px²** | 92% | Zoom vào box nhỏ: **giữ và siết khít** nếu nhận ra được lớp; chỉ xóa nếu là nhiễu hoặc đốm sáng. |
| `high_risk_density` | Không cờ nào ở trên bật, nhưng điểm cộng dồn vẫn `≥ τ*` | < 0,1% | Rà kỹ toàn ảnh. |

Vì `low_confidence` và `abnormal_size` gần như ảnh nào cũng có, thứ tự ưu tiên thực tế là: `spatial_overlap` → `false_negative_risk` → `rare_class` → phần còn lại của ảnh.

**Thứ tự thao tác cho 1 ảnh:**
1. Đọc cờ và xử lý vùng có cờ trước.
2. Xóa box thừa (FP, trùng) → sửa lớp sai → siết box lệch → vẽ bổ sung vật thể bị sót (FN).
3. Rà lại toàn ảnh một lượt.
4. Lưu (`Ctrl + S`), chuyển sang ảnh tiếp theo.

Thời gian mỗi ảnh **chưa có số đo**. `pilot_protocol.md` đang giả định 60–90 giây/ảnh; số chính thức lấy từ pilot (Mục 5A).

**Ca khó và báo cáo:** khi không chắc (lớp, che khuất, ảnh lỗi), làm theo quy tắc gần nhất, ghi mã ngắn vào cột `notes` (ví dụ `car_truck_uncertain`, `occluded_unsure`, `bad_image`), rồi báo người phân xử là Khang. Không tự đặt quy tắc mới.

---

## 4. Ảnh KITTI (chỉ tham khảo)

Mỗi tập EVAL và PILOT có **1.500 ảnh KITTI** (`1224 × 370`, không dùng để train). KITTI chỉ dùng để **thử độ chịu đổi miền (domain shift)**. KITTI **không** dùng để đánh giá đạt/không đạt, và **không** gộp vào O1–O4.

- **Cách chọn hàng đợi KITTI:** lấy **40% ảnh có điểm rủi ro cao nhất**, không dùng `τ*` (`kaggle/5_pilot.ipynb`). Platt fit trên BDD làm ECE trên KITTI xấu đi (từ 0,2319 lên 0,3355), nên điểm rủi ro trên KITTI chỉ dùng để xếp thứ tự.
- **Map lớp KITTI sang 10 lớp** (`scripts/prepare_datasets_22k.py`):

| KITTI | Lớp dùng | Ghi chú |
|---|---|---|
| Car, Van | `car` | |
| Truck | `truck` | |
| Pedestrian, Person_sitting | `person` | |
| Cyclist | `rider` | Box GT của KITTI bao **cả người lẫn xe đạp**, khác quy tắc tách box ở Mục 1. Lỗi box lệch của `rider` trên KITTI phần lớn do điểm khác chuẩn này. |
| Tram | `train` | |
| Misc, DontCare | bỏ | |

- Khi chấm điểm, chỉ tính 5 lớp chung (`person`, `rider`, `car`, `truck`, `train`; `KITTI_SHARED_IDS`).
- Khi review KITTI trên CVAT: sửa 5 lớp chung theo Mục 1–2. Với `bus`, `bike`, `motor`, `traffic light`, `traffic sign`, giữ các box đúng nhưng không bắt buộc vẽ bổ sung. Dùng KITTI trong production cần một policy riêng (Platt và τ fit lại trên KITTI).

---

## 5. Pilot, log thời gian, spot-check 5% và vòng siết ngưỡng

### A. Pilot và log thời gian
- **Nguồn quy trình duy nhất:** `docs/pilot_protocol.md` (WBS 6.1.2, đang chờ mentor đồng ý). Cỡ batch, cách chia nhánh hàng đợi (Q) và tự chấp nhận (R), seed, ảnh khởi động, cách đo giây/ảnh: **làm theo protocol**. Mục này chỉ nêu các trường phải ghi.
- File log: `results/pilot/cvat_pilot_timing_log.csv` cho ảnh review, `results/pilot/cvat_pilot_spot_timing_log.csv` cho ảnh spot-check. Mỗi ảnh ghi:
  - Đã có sẵn: `domain`, `rel_path`, `flags`, `n_pred_boxes` (số box ban đầu).
  - Reviewer điền: `review_sec` (hoặc `spot_sec`) là số giây thực tế, từ lúc mở ảnh đến lúc chuyển ảnh tiếp theo; `notes`.
  - **Cần thêm cột** (chưa có trong CSV hiện tại): `reviewer`, `n_added`, `n_deleted`, `n_box_edited`, `n_class_changed`.
- **`manual_sec`** (thời gian gán từ đầu, dùng để tính % Time Saving) đo theo quy trình **riêng**: một người **chưa xem** ảnh đó, gán từ đầu không có pre-label, trên mẫu ngẫu nhiên lấy từ **toàn bộ** PILOT-BDD. Không đo trên ảnh hàng đợi, vì ảnh hàng đợi khó hơn trung bình nên sẽ làm Time Saving bị thổi phồng.
- Estimator (`scripts/build_pilot_estimator.py`) tính phút công, số người và MAPE. MAPE cần **ít nhất 20 ảnh** có `review_sec`.

### B. Spot-check 5% trên nhánh tự chấp nhận
1. **Lấy mẫu:** chọn ngẫu nhiên **5% ảnh tự chấp nhận** của mỗi batch (PILOT-BDD: 191 / 3.827 ảnh). Ghi seed vào log. BDD và KITTI lấy mẫu và báo cáo **riêng**; chỉ BDD tính cho O4.
2. **Gán nhãn chuẩn:** QA (không phải người review batch đó) mở ảnh trong **job CVAT riêng** và sửa ảnh về đúng chuẩn Mục 1–2, như annotator chính. QA **không** xem cờ hay điểm rủi ro.
3. **Chấm bằng script, không chấm bằng mắt:** so pre-label (chỉ box có confidence thô `≥ 0,25`) với bản QA bằng `match_predictions` (`scripts/review_policy.py`), tức ghép 1–1 tham lam theo confidence giảm dần (D10).
4. **Ghi log** thời gian `spot_sec` cho mỗi ảnh.

### C. Bốn loại lỗi và cách tính
Mỗi box dự đoán được ghép với **tối đa 1** box chuẩn chưa ghép, theo IoU lớn nhất:
1. **`wrong_cls` (sai lớp):** IoU `≥ 0,50` nhưng sai lớp.
2. **`loc_err` (lệch box):** `0,10 ≤ IoU < 0,50`, bất kể lớp.
3. **`fp_err` (box thừa):** IoU `< 0,10` với mọi box chuẩn còn lại. Gồm cả box thứ hai trên cùng một vật thể.
4. **`fn_err` (bỏ sót):** box chuẩn không được ghép với dự đoán nào.

- **Mật độ lỗi** = (tổng 4 loại lỗi trong mẫu) / (tổng box chuẩn trong mẫu) × 100, đơn vị lỗi/100 GT. Ảnh không có box chuẩn mà có box thừa vẫn cộng lỗi vào tử số.
- **CI 95%** tính theo **cụm ảnh**, có hiệu chỉnh lấy mẫu hữu hạn (`scripts/pilot_audit.py`, `spot_check`).

### D. Vòng siết ngưỡng (chỉ chạy khi mentor đã duyệt trần)
- Trần nằm ở `production_audit.approved_ceiling_errors_per_100_gt` trong `review_policy_config.json`. **Khi trần còn `null`, dùng nguyên `τ*` đã khóa và không siết.**
- Khi trần đã có, mà **cận trên CI 95%** của spot-check **vượt trần**:
  1. Nhân `τ` với `0,85`. Lặp lại cho đến khi có thêm ảnh chuyển sang hàng đợi.
  2. Chuyển các ảnh đó sang review.
  3. Lấy **mẫu spot-check mới**, QA gán chuẩn lại theo 5B. Không dùng lại mẫu cũ.
- **Điều kiện dừng:** cận trên `≤` trần; hoặc toàn bộ ảnh đã vào review; hoặc nhân thêm cũng không thay đổi hàng đợi. Code có giới hạn an toàn 64 vòng.
- **Người quyết:** Khang chạy, Chi duyệt. **Mỗi lần siết là một dòng mới trong `docs/decision_log.md`**, ghi `τ` mới và kết quả spot-check, trước khi áp dụng (RULE-06).
- Báo cáo giữ riêng kết quả ở `τ*` ban đầu và kết quả sau mỗi lần siết. Trên PILOT, `pilot_audit.feedback_loop` chỉ **mô phỏng** quy trình này bằng GT có sẵn.
