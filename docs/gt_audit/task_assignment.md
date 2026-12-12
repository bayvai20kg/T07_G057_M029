# Tin nhắn giao việc: audit GT PILOT (dán vào nhóm)

> Bản đề xuất. Hạn đã ước theo khối lượng thật của từng task (giờ Việt Nam), chừa 1 ngày dự phòng trước hạn nộp 13/12.

---

Làm audit GT cho PILOT theo hướng "máy khoanh vùng, người chốt". Script đã viết và test xong, nằm trong repo: code ở `scripts/gt_audit/`, tài liệu ở `docs/gt_audit/` (đọc `docs/gt_audit/README.md`). Máy đã lọc sẵn: top 10% ảnh nghi vấn PILOT + ảnh đối chứng trộn ngẫu nhiên = **715 ảnh, 1.459 box cần bấm quyết định**, chia làm 3 task. Mô phỏng cho thấy kể cả GT sai nhiều thì O1, O2 gần như không đổi, nên việc này để **đo và báo cáo cho chắc**, không phải để chữa số.

## Lịch và hạn

| # | Việc | Ai | Công | Hạn |
| --- | --- | --- | --- | --- |
| 1 | Đọc và chốt `docs/gt_audit/correction_rules_v1.md` | Chi + Khang | 30 phút | **Thứ 3 08/12, 12:00** |
| 2 | Chạy `export_cvat build` + `stage` (chép ảnh BDD), tạo 6 task CVAT, giao việc | Phú | 1,5–2 giờ | **Thứ 3 08/12, 20:00** |
| 3 | Chấm Task A (task_01_A, task_02_A, task_03_A) | Dũng | 4–4,5 giờ | **Thứ 5 10/12, 12:00** |
| 4 | Chấm Task B (task_01_B, task_02_B, task_03_B) | Giáp | 4–4,5 giờ | **Thứ 5 10/12, 12:00** |
| 5 | Gộp A và B, đo đồng thuận, tạo task phân xử | Phú | 30–45 phút | **Thứ 5 10/12, 18:00** |
| 6 | Phân xử các box A và B bất đồng | Khang | 1–1,5 giờ | **Thứ 6 11/12, 12:00** |
| 7 | Chạy lệnh áp quyết định + chạy lại metric, gửi báo cáo | Phú | 30 phút | **Thứ 6 11/12, 18:00** |
| 8 | Dự phòng; đưa 2 cột GT gốc / GT sửa vào báo cáo | Chi + Khang | | Thứ 7 12/12 |

Cách ước: khoảng 5 giây cho mỗi box đỏ, cộng 5–10 giây liếc toàn ảnh, nên mỗi task 250 ảnh mất khoảng 1–1,5 giờ. Nếu kappa ở bước 5 < 0,6 thì phải họp thống nhất và chấm lại phần bất đồng, mất thêm khoảng nửa ngày, ăn vào ngày dự phòng 12/12.

## Task A và Task B là gì

Task A và Task B là **cùng một bộ ảnh, cùng box, cùng câu hỏi**, giao cho 2 người chấm **độc lập** để đo độ đồng thuận. A và B không chia nhau ảnh: mỗi người chấm đủ 715 ảnh.

| Task CVAT | Ảnh (theo tên file) | Số ảnh | Số box đỏ cần quyết định | Người chấm | Gợi ý làm |
| --- | --- | ---: | ---: | --- | --- |
| task_01_A / task_01_B | 00001 → 00250 | 250 | 498 | Dũng / Giáp | Thứ 4 09/12, sáng |
| task_02_A / task_02_B | 00251 → 00500 | 250 | 514 | Dũng / Giáp | Thứ 4 09/12, chiều |
| task_03_A / task_03_B | 00501 → 00715 | 215 | 447 | Dũng / Giáp | Thứ 5 10/12, sáng |

**Trong mỗi task, người chấm làm gì:**
1. Mở job, bật **Attribute annotation mode**, lọc `label == "MODEL"`. Box xanh lá = GT gốc, box đỏ = model.
2. Với từng box đỏ, chọn `quyet_dinh`:
   - `gt_dung`: GT đúng, model sai hoặc thừa.
   - `model_dung`: model đúng cả lớp lẫn vị trí, GT sai lớp, lệch hoặc thiếu.
   - `ca_hai_sai`: có vật thể nhưng cả hai sai, **bắt buộc vẽ box `SUA`** đúng và chọn `lop`.
   - `khong_ro`: không chắc chắn. Phân vân thì chọn cái này.
3. Liếc toàn ảnh 5–10 giây. Chỉ sửa lỗi GT **rõ ràng**: tick `xoa_box` nếu box GT không có vật thể, vẽ `SUA` nếu thiếu nhãn, gắn tag `LOI_KHAC`.
4. `Ctrl + S`, sang ảnh sau. Không bỏ trống box đỏ nào (để `chua_cham` thì bị đẩy sang phân xử).
5. **Không trao đổi với người kia trong lúc chấm.** Không mở `manifest.csv`.
6. Bấm giờ từng task vào `docs/gt_audit/review_timesheet_template.csv` (giờ bắt đầu, kết thúc, số ảnh xong).
7. Xong task: Export "CVAT for images 1.1", không kèm ảnh, đổi tên thành `A_task_0X.xml` (Dũng) hoặc `B_task_0X.xml` (Giáp), gửi Phú.

Quy tắc đầy đủ: `docs/gt_audit/correction_rules_v1.md`. Lệnh cho Phú: `docs/gt_audit/README.md` mục 2 và 3.

**Nhắc:** không sửa GT gốc, không động vào CALIB, báo cáo luôn 2 cột GT gốc và GT sửa. Số chính thức vẫn là GT gốc. EVAL làm sau 13/12 nếu cần, cùng quy tắc.
