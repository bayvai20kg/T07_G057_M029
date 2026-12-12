# Quy tắc sửa GT, phiên bản v1 (chốt TRƯỚC khi xem kết quả)

> **Trạng thái: NHÁP, chờ Chi và Khang chốt.** Sau khi chốt: không sửa file này nữa. Script `apply_and_rescore` ghi mã sha256 của file vào từng bản GT sửa và log, nên ai cũng kiểm được bản GT nào dùng quy tắc nào. Muốn đổi quy tắc thì tạo `correction_rules_v2.md` và chạy lại từ đầu, không sửa v1.

## 1. Nguyên tắc chung

1. **Đo trước khi sửa.** Máy chỉ khoanh vùng (nghi vấn), người quyết định. Không có box nào bị đổi nếu chưa có người chấm.
2. **Chỉ sửa khi chắc chắn.** Phân vân giữa 2 lớp, vật thể quá nhỏ, quá mờ, bị che trên 80%, hoặc mất quá 30 giây cho 1 box mà vẫn chưa chắc → chọn `khong_ro`. `khong_ro` = giữ GT gốc.
3. **Định nghĩa lớp và cách vẽ box** theo `workflow/review_guideline.md` mục 1 và 2 trong repo (ví dụ: xe bán tải, SUV, van nhỏ = `car`; `rider` là người đang ngồi trên `bike`/`motor`; box ôm sát mép, sai số 2–3 px; không vẽ phần bị che; vật thể < 15×15 px không chắc chắn thì không gán, trừ đèn và biển báo nhìn rõ).
4. **Giữ GT gốc.** GT gốc (`results/<split>/<split>_cache.json`) không bao giờ bị ghi đè. Bản sửa là file riêng `<split>_gt_<version>.json` kèm log từng thay đổi.
5. **Không động vào CALIB.** τ* = 9,7721 và Platt (T = 0,6650, b = 0,8718) đã khóa trên CALIB. Script từ chối chạy trên CALIB. Chỉ audit EVAL và PILOT.
6. **Báo cáo song song.** Mọi số liệu báo cáo cả 2 cột: GT gốc và GT sửa. **Số chính thức vẫn là GT gốc** (đã đăng ký trước trong memo); GT sửa là phân tích độ nhạy. Nếu muốn đổi số chính thức sang GT sửa, phải được Chi và mentor duyệt trước khi xem kết quả.
7. **Thiên lệch đã biết.** Bộ lọc chỉ bắt chỗ model bất đồng với GT, nên GT sửa có xu hướng làm model trông tốt hơn. Vì vậy phải trộn 10% ảnh đối chứng (không nghi vấn) và báo cáo tỷ lệ lỗi GT tìm thấy ở ảnh đối chứng cùng với kết quả.

## 2. Cách chấm từng box MODEL (màu đỏ) trên CVAT

Mỗi box MODEL có thuộc tính `quyet_dinh`. Box GT (xanh lá) là nhãn gốc. Chọn 1 trong:

| Quyết định | Khi nào chọn | Script sẽ làm gì |
| --- | --- | --- |
| `gt_dung` | GT đúng (đúng lớp, box khít trong sai số 2–3 px) hoặc box MODEL là sai/thừa | Không đổi (R4) |
| `model_dung` | Box MODEL đúng cả lớp lẫn vị trí, GT sai lớp / lệch / thiếu | Có GT ghép: thay box + lớp GT bằng của model (R1). Không có GT: thêm box model vào GT (R2) |
| `ca_hai_sai` | Có vật thể thật nhưng cả GT và model đều sai (lớp hoặc box) | Bắt buộc vẽ 1 box `SUA` đúng (chọn `lop`) đè lên vật thể. Script thay GT ghép bằng box SUA, hoặc thêm nếu không có GT (R3). Không vẽ SUA thì không đổi |
| `khong_ro` | Không chắc chắn, mơ hồ theo nguyên tắc 2 | Không đổi (R4) |

Ngưỡng "lệch" để chọn `model_dung` cho box lệch: mép box GT lệch rõ (trên khoảng 5 px hoặc cắt mất phần vật thể / thừa nền rõ ràng) và box model khít hơn. Hai box đều tạm được → `gt_dung`.

## 3. Lỗi khác ngoài box MODEL (sửa tự do)

Sau khi chấm các box đỏ, liếc toàn ảnh 5–10 giây. Chỉ sửa lỗi GT **rõ ràng**:

- **GT thừa** (box không chứa vật thể nào, hoặc trùng 2 box cho 1 vật): tick `xoa_box` trên box GT đó.
- **Thiếu nhãn** khác: vẽ box `SUA` với đúng `lop`.
- **Sai lớp / box lệch** ở box GT khác: đổi `lop` hoặc kéo lại box GT đó.
- Gắn tag ảnh `LOI_KHAC` (ghi chú ngắn) nếu có bất kỳ sửa tự do nào.

Sửa tự do chỉ được áp khi **cả 2 người chấm cùng sửa** (cùng box, cùng lớp, IoU ≥ 0,5) hoặc **người phân xử xác nhận** (R5).

## 4. Hai người chấm và phân xử

1. Hai người chấm độc lập trên cùng ảnh (task A và B giống nhau), không trao đổi trong khi chấm.
2. Cùng quyết định (và với `ca_hai_sai` thì box SUA trùng IoU ≥ 0,5, cùng lớp) → chốt.
3. Khác nhau, hoặc một người chưa chấm → vào task phân xử. Người phân xử thấy ý kiến A và B (`y_kien_A`, `y_kien_B`), chọn quyết định cuối; với box SUA đề xuất, tick `giu` nếu đồng ý. Với đề xuất sửa box GT, kéo trực tiếp box GT.
4. Quyết định của người phân xử là cuối cùng. Thứ tự ưu tiên khi 1 box GT bị 2 thay đổi: phân xử > đồng ý > một người (R6). Box thêm trùng (IoU ≥ 0,7 cùng lớp) bị bỏ qua (R7).

## 5. Chỉ số chất lượng phải báo cáo

- Tỷ lệ đồng ý thô và Cohen kappa giữa 2 người chấm. **Kappa < 0,6** → dừng, họp thống nhất cách hiểu quy tắc, chấm lại phần bất đồng.
- Box đối chứng (model và GT đồng ý): tỷ lệ người chấm không chọn `gt_dung` (đo độ cẩn thận).
- Lỗi GT tìm thấy / ảnh ở ảnh đối chứng (ước lượng phần bộ lọc bỏ sót) so với ở ảnh nghi vấn.
- Thời gian chấm (giây / ảnh) theo file bấm giờ.

## 6. Phạm vi đợt 1 (đề xuất)

- PILOT trước (số chính thức), top 10% ảnh nghi vấn (650 ảnh, conf lớn nhất ≥ 0,80) + 65 ảnh đối chứng = 715 ảnh, 2 người chấm toàn bộ.
- EVAL làm sau, cùng quy tắc, nếu còn thời gian.
- Ngưỡng lọc: thiếu nhãn conf ≥ 0,70; sai lớp conf ≥ 0,50 với IoU ≥ 0,50; box lệch conf ≥ 0,50 với IoU 0,30–0,50. Seed chọn đối chứng: 2026.
