# Kết quả sơ bộ: lọc nghi vấn GT sai trên EVAL và PILOT (07/12/2026)

> Đây là kết quả **máy lọc**, chưa có người xác nhận. "Nghi vấn" = chỗ model bất đồng với GT, chưa chắc là GT sai.

## 1. Số nghi vấn (BDD100K, mỗi tập 6.500 ảnh)

| | EVAL | PILOT |
| --- | ---: | ---: |
| Ảnh có ít nhất 1 nghi vấn (ngưỡng mặc định) | 3.472 (53,4%) | 3.452 (53,1%) |
| Box nghi vấn | 5.750 (3,6 / 100 box GT) | 5.740 (3,6 / 100 box GT) |
| Thiếu nhãn (conf ≥ 0,70, không có GT) | 564 | 561 |
| Sai lớp (IoU ≥ 0,50, khác lớp, conf ≥ 0,50) | 2.081 | 2.045 |
| Box lệch (IoU 0,30–0,50, conf ≥ 0,50) | 3.105 | 3.134 |
| Ảnh có nghi vấn conf ≥ 0,70 | 1.686 (25,9%) | 1.694 (26,1%) |
| Ảnh có nghi vấn conf ≥ 0,80 (= top 10%, đợt 1) | 651 (10,0%) | 626 (9,6%) |

- **Con số "5–15% số ảnh" trong tin nhắn trước là quá lạc quan** nếu lấy hết nghi vấn: với ngưỡng mặc định là khoảng 53% ảnh, vì "box lệch" và "sai lớp" ở conf 0,5–0,7 rất nhiều (phần lớn là lỗi của model, không phải của GT). Cắt theo đầu danh sách thì đúng: **top 10% ảnh** (conf lớn nhất ≥ 0,80) là phần đáng xem nhất. Đợt 1 đề xuất chỉ xem phần này.
- Cặp nhầm lớp hay gặp nhất (GT → model): truck → car (~580 mỗi tập), bus → truck (~260), bus → car (~220), rider → person (~215), car → truck (~205). Nhiều cặp trong số này là ranh giới mơ hồ (xe bán tải, van), nên quy tắc yêu cầu `khong_ro` khi không chắc.
- Nghi vấn có ở cả vùng auto-accept (43% ảnh của vùng) và vùng review (67%), nên lỗi GT ảnh hưởng cả O2 lẫn O4.
- Bộ lọc **không** bắt được GT thừa (GT có box nhưng không có vật thể) vì lỗi `fn_err` của model (43 nghìn box) chủ yếu là vật nhỏ model bỏ sót. Phần này chỉ đo được qua ảnh đối chứng và sửa tự do.

## 2. Kiểm bằng mắt

Repo và thư mục dự án không có ảnh BDD gốc (chỉ có cache dự đoán), và máy của tôi không tải được ảnh (HuggingFace bị chặn). Tôi chỉ kiểm được 2 ảnh EVAL có sẵn trong `demo-0712/site/img/`:

- `2890344b-4377e24b`: **GT sai thật.** Chiếc sedan bạc ngay giữa ảnh bị GT gán `truck`, model nói `car` 0,90. Cùng ảnh có thêm 3 xe con khác cũng bị GT gán `truck` (có vẻ người gán chọn nhầm lớp cho cả ảnh).
- `2954b457-c58e8b45`: **GT đúng.** Xe buýt thành phố GT gán `bus`, model nói `truck` 0,81, model sai.

2 ảnh là quá ít để ước tỷ lệ. Tỷ lệ thật sẽ có sau khi 2 người chấm xong đợt 1 (script tự tính trong `agreement_report.md`).

## 3. Mô phỏng độ nhạy: nếu GT sai thì kết luận có đổi không?

Chạy đúng code tính metric của Khang, giữ nguyên τ* và Platt, giả định **mọi nghi vấn đều là GT sai và model đúng** trong từng kịch bản:

| PILOT (số chính thức) | GT gốc | Top 10% là GT sai | Toàn bộ 5.740 nghi vấn là GT sai |
| --- | ---: | ---: | ---: |
| O1 workload reduction | 58,88% | 58,88% | 58,88% |
| O2 error recall | 60,09% | 60,16% | 60,29% |
| O4 lỗi / 100 GT phần auto | 46,91 | 45,96 | 43,00 |
| Spot-check 5%: cận trên CI95 | 49,33 | 48,77 | 45,17 |
| SC @40%: C hơn đếm box | +0,38 điểm | +0,44 | +0,57 |
| ECE Platt | 0,0029 | 0,0106 | 0,0437 |

Kết luận sơ bộ:
- **O1 không đổi** trong mọi trường hợp vì điểm rủi ro của policy không dùng GT.
- Trên PILOT, nếu chỉ sửa 2.438 nghi vấn thuộc auto-accept, O2 đạt **62,05%**. Nếu chỉ sửa 3.302 nghi vấn thuộc review, O2 đạt **58,30%**. Sửa cả hai nhóm cho **60,29%**, so với **60,09%** trên GT gốc. Sửa ở review thay đổi cả tử số và mẫu số của O2, còn sửa ở auto chỉ thay đổi mẫu số.
- O4 lần lượt là 45,96 và 43,00 lỗi/100 GT trong hai kịch bản ở bảng. Các chênh lệch O2, O4, ECE và spot-check chỉ mô tả các giả định đã chạy. Độ lớn và chiều thay đổi thực tế cần được đo sau khi người chấm xác nhận GT.
- Ở ngân sách 40%, mức chênh của C so với đếm box lần lượt là +0,44 và +0,57 điểm trong hai kịch bản.

Chi tiết: `results/gt_audit/sensitivity/sim_top10pct/rescore_report_sim_top10pct.md`, `results/gt_audit/sensitivity/sim_all_suspects/rescore_report_sim_all_suspects.md`.

## 4. Đã kiểm

- Số gốc tái tạo đúng số chính thức: PILOT WR 58,88%, recall 60,09%, O4 46,91, spot-check 46,58 [CI trên 49,33]; EVAL WR 58,35%, recall 60,12%.
- Hàm ghép 1-1 của bộ lọc cho kết quả giống hệt `match_predictions` của Khang trên toàn bộ 16.000 ảnh EVAL + PILOT (test tự động).
- Test end-to-end: xuất CVAT → giả lập 2 người chấm có bất đồng → phân xử → áp quyết định → chạy lại metric. 4/4 test pass.
