# Báo cáo audit công cụ xử lý GT sai trên EVAL và PILOT

Ngày lập báo cáo 08/12/2026, giờ Việt Nam.

## 1. Kết luận sử dụng

**Commit có thể dùng để khoanh vùng nghi vấn GT sai, chuẩn bị task kiểm tra và chạy các kịch bản phân tích độ nhạy. Chưa đủ điều kiện dùng làm quy trình tự động xuất bộ GT sửa đã được duyệt hoặc kết luận benchmark đã được làm sạch.**

Hướng tiếp cận phù hợp với vấn đề thực tế của dự án. Khi model và GT bất đồng, người kiểm cần xem ảnh để xác định model sai, GT sai hay cả hai cùng sai. Công cụ hỗ trợ tìm các vị trí cần kiểm tra, lưu bản GT sửa riêng và chấm lại bằng logic hiện hành. Tuy nhiên, có bốn vấn đề được trình bày trong mục 5, gồm hai lỗi có thể làm quy trình chấp nhận hoặc báo cáo kết quả chưa đủ căn cứ.

Trong các tệp đã commit, kết quả hiện có gồm danh sách nghi vấn và mô phỏng. Tài liệu kết quả sơ bộ ghi rõ chưa có người xác nhận. Chưa tìm thấy bộ kết quả chấm người hoàn tất và bản GT sửa tương ứng trong nhánh được audit.

## 2. Phạm vi và phiên bản

- Repository `bayvai20kg/Buildphase_ConfidenceHumanBaseReview`.
- Nhánh được audit `feat/gt-audit`.
- Commit được audit `0da4a5df273b7440672804da4ead7d5f69876c55`.
- Nhánh `main` tại lần kiểm tra ở commit `1366018a12fb1d385b171cdefa60baf7c5aa526e`.
- Các phần được đọc gồm bộ script `scripts/gt_audit/`, bốn kiểm thử GT audit, tài liệu quy tắc và các kết quả nghi vấn, mô phỏng.
- Các phép tái hiện dùng mã của commit được audit trong bản sao kiểm tra và cache EVAL/PILOT của dự án. Báo cáo này ghi nhận kết quả audit, chưa bao gồm sửa các lỗi trong nhánh đó.

Commit mới nhất trong phạm vi audit bổ sung các CSV được sinh lại. Chức năng xử lý GT được đưa vào ở commit `2f478d94`, nằm trong lịch sử của nhánh này.

[Commit được audit](https://github.com/bayvai20kg/Buildphase_ConfidenceHumanBaseReview/commit/0da4a5df273b7440672804da4ead7d5f69876c55)

## 3. GT dơ ảnh hưởng benchmark như thế nào

### Model sai, GT đúng

Ví dụ GT ghi đúng lớp `bus`, model dự đoán `truck`. Sai lệch này cần được tính vào lỗi của model. Giữ GT đúng giúp benchmark phản ánh chất lượng prelabel.

### Model đúng, GT sai

Ví dụ ảnh chứa xe con, GT ghi `truck`, model dự đoán đúng `car`. Bộ chấm theo GT gốc sẽ ghi nhận một lỗi sai lớp cho model. Nếu người kiểm xác nhận GT sai, sửa GT sẽ thay đổi số lỗi và các chỉ số được tính từ số lỗi.

### Cả model và GT cùng sai

Người kiểm cần tạo box và lớp đúng theo ảnh cùng quy tắc gán nhãn. Việc sao chép dự đoán model vào GT chỉ phù hợp khi người kiểm đã xác nhận dự đoán đó đúng.

Với dự đoán, Platt và ngưỡng giữ cố định, sửa riêng GT không làm đổi điểm rủi ro hay số ảnh vào hàng đợi review. Do đó O1 giữ nguyên trong phép chấm lại này. Error recall O2, mật độ lỗi O4, ECE và khoảng tin cậy spot-check có thể thay đổi.

## 4. Những phần có thể sử dụng

- **Khoanh vùng nghi vấn.** Bộ lọc tìm các trường hợp nghi thiếu nhãn, sai lớp và lệch box dựa trên bất đồng giữa model với GT.
- **Chuẩn bị kiểm tra bằng người.** Công cụ sinh task CVAT, có ảnh đối chứng, phân công người chấm và các trường quyết định.
- **Giữ tham số đánh giá cố định.** Mã đọc Platt và ngưỡng từ cấu hình CALIB. Hàm đọc cache từ chối split CALIB trong quy trình audit này.
- **Lưu dấu vết sửa.** Thiết kế xuất GT phiên bản riêng, log thay đổi và mã băm của cache, tệp quy tắc.
- **Chạy mô phỏng.** Có thể dùng để xem chỉ số thay đổi thế nào dưới từng giả định cụ thể. Phạm vi giả định phải đi cùng kết quả.

Khi bộ lọc chỉ tìm nơi model bất đồng với GT, các lỗi mà model và GT cùng mắc có thể bị bỏ sót. Một danh sách nghi vấn đầy đủ theo bộ lọc vẫn cần được bổ sung bằng kiểm tra ảnh đối chứng và rà soát toàn ảnh.

[Quy trình công bố trong nhánh](https://github.com/bayvai20kg/Buildphase_ConfidenceHumanBaseReview/blob/0da4a5df273b7440672804da4ead7d5f69876c55/docs/gt_audit/README.md)

## 5. Phát hiện cần sửa

### F1 — P1 — Mô phỏng toàn bộ nghi vấn chưa xác lập được cận trên

Tài liệu gọi kịch bản mọi nghi vấn đều là GT sai và model đúng là cận trên ảnh hưởng. Đồng thời, tài liệu nhận định error recall PILOT chỉ tăng khoảng 0,07–0,2 điểm phần trăm trong các kịch bản đã chạy.

Đã tái tính trên cache PILOT, dùng cùng hàm áp thay đổi và cùng bộ chấm lỗi của nhánh.

- GT gốc có 76.542 lỗi, trong đó 45.993 lỗi nằm trong review. Error recall là **60,0886%**.
- Giả định chỉ 2.438 nghi vấn thuộc auto-accept là GT sai cho error recall **62,0529%**.
- Giả định chỉ 3.302 nghi vấn thuộc review là GT sai cho error recall **58,2960%**.
- Giả định toàn bộ 5.740 nghi vấn là GT sai cho error recall **60,2903%**.

Đây đều là kết quả mô phỏng. Chúng chứng minh rằng ảnh hưởng của hai vùng có thể bù trừ khi sửa đồng thời. Chênh lệch nhỏ ở kịch bản sửa toàn bộ chưa đủ để giới hạn ảnh hưởng của các tập con.

Công thức đang dùng là `error recall = lỗi nằm trong review / tổng lỗi`. Sửa lỗi GT ở auto-accept làm thay đổi mẫu số. Sửa lỗi GT ở review có thể thay đổi cả tử số và mẫu số. Vì vậy, cần xét riêng vị trí lỗi GT khi phân tích độ nhạy.

**Cách sửa cần thiết.** Đổi cách diễn giải thành kịch bản theo giả định, bổ sung kịch bản theo vùng review/auto và giới hạn kết luận theo đúng những trường hợp đã kiểm tra.

[Đoạn sinh tuyên bố cận trên](https://github.com/bayvai20kg/Buildphase_ConfidenceHumanBaseReview/blob/0da4a5df273b7440672804da4ead7d5f69876c55/scripts/gt_audit/apply_and_rescore.py#L234-L236) · [Kết luận sơ bộ](https://github.com/bayvai20kg/Buildphase_ConfidenceHumanBaseReview/blob/0da4a5df273b7440672804da4ead7d5f69876c55/docs/gt_audit/preliminary_results.md#L33-L49)

### F2 — P1 — Thiếu người chấm B vẫn áp sửa GT

Với task được gán hai người `AB`, nhánh xử lý khi thiếu dữ liệu của một người chuyển quyết định còn lại sang trạng thái `mot_nguoi`. Hàm áp GT tiếp tục nhận quyết định đó.

**Tái hiện.** Tạo task yêu cầu AB, người A chọn `model_dung`, export B thiếu ảnh tương ứng. Kết quả cuối có `status=mot_nguoi`, `final=model_dung`, và GT bị đổi từ `truck` thành `car`.

Điều này trái với quy trình chấm đôi đã mô tả. Tình huống thiếu export cần được phân biệt với task vốn được thiết kế chỉ có một người chấm.

**Cách sửa cần thiết.** Đối với task yêu cầu AB, giữ quyết định ở trạng thái chờ khi thiếu một phía. Trước khi áp GT, kiểm tra việc chấm và phân xử đã đủ điều kiện theo quy tắc của đợt audit.

[Nhánh nhận quyết định một người](https://github.com/bayvai20kg/Buildphase_ConfidenceHumanBaseReview/blob/0da4a5df273b7440672804da4ead7d5f69876c55/scripts/gt_audit/merge_reviews.py#L156-L174) · [Đọc quyết định để tạo thay đổi GT](https://github.com/bayvai20kg/Buildphase_ConfidenceHumanBaseReview/blob/0da4a5df273b7440672804da4ead7d5f69876c55/scripts/gt_audit/apply_and_rescore.py#L38-L65)

### F3 — P2 — Còn mục chưa phân xử nhưng báo số ảnh chờ bằng 0

Khi đã có bất kỳ dữ liệu export của người phân xử, code ngừng xuất task phân xử tiếp theo và đặt `pending_adjudication_images` về 0.

**Tái hiện.** Tạo hai box có bất đồng A/B. Người phân xử mới xử lý một box. Kết quả có một mục `phan_xu`, một mục `cho_phan_xu`, nhưng `pending_adjudication_images=0` và không xuất task tiếp cho mục còn lại.

Người vận hành dựa vào số ảnh chờ có thể hiểu nhầm rằng công việc đã hoàn tất.

**Cách sửa cần thiết.** Tính lại các mục còn thiếu từ trạng thái quyết định cuối, xuất tiếp task và kiểm tra tính đầy đủ trước khi phát hành GT sửa.

[Điều kiện xuất task](https://github.com/bayvai20kg/Buildphase_ConfidenceHumanBaseReview/blob/0da4a5df273b7440672804da4ead7d5f69876c55/scripts/gt_audit/merge_reviews.py#L238-L240) · [Trường đếm ảnh chờ](https://github.com/bayvai20kg/Buildphase_ConfidenceHumanBaseReview/blob/0da4a5df273b7440672804da4ead7d5f69876c55/scripts/gt_audit/merge_reviews.py#L266)

### F4 — P2 — Sửa lớp và tọa độ cùng một GT bị mất một phần

Một GT có thể cần sửa đồng thời lớp và vị trí. Pipeline tạo hai hành động riêng cho trường hợp này. Hàm áp thay đổi đánh dấu toàn bộ GT đã được xử lý sau hành động đầu tiên và bỏ hành động tiếp theo theo quy tắc xung đột R6.

**Tái hiện.** Cho một GT nhận hai thay đổi đã đồng thuận, gồm đổi lớp thành `car` và đổi tọa độ từ `[0,0,100,100]` thành `[10,10,110,110]`. Kết quả đổi lớp thành công nhưng giữ tọa độ cũ. Log ghi hành động thứ hai bị bỏ theo R6.

**Cách sửa cần thiết.** Gộp các sửa đổi tương thích thành một box cuối cùng trước khi xử lý ưu tiên. Chỉ áp quy tắc xung đột khi các quyết định thực sự mâu thuẫn.

[Logic đánh dấu GT đã xử lý](https://github.com/bayvai20kg/Buildphase_ConfidenceHumanBaseReview/blob/0da4a5df273b7440672804da4ead7d5f69876c55/scripts/gt_audit/apply_and_rescore.py#L104-L117)

## 6. Kiểm chứng đã thực hiện và giới hạn

- Chạy bốn kiểm thử có sẵn trong `tests/test_gt_audit.py`. Kết quả **4/4 pass**.
- Kiểm thử có sẵn đối chiếu hàm ghép box với bộ chấm của dự án trên toàn bộ 16.000 ảnh EVAL và PILOT.
- Tái hiện riêng trường hợp thiếu B, phân xử chưa đủ và sửa đồng thời lớp/tọa độ bằng dữ liệu kiểm tra có kiểm soát. Đây là các trường hợp bổ sung mà bốn kiểm thử hiện tại chưa bao phủ.
- Chạy lại kịch bản sửa nghi vấn riêng theo vùng auto-accept, riêng theo vùng review và toàn bộ nghi vấn trên cache PILOT thực.
- Đã kiểm tra nội dung XML và luồng xuất, đọc, gộp trong kiểm thử. Chưa xác minh thao tác import/export bằng giao diện CVAT thực tế trong lần audit này.
- Chưa có lượt chấm người hoàn tất trong các kết quả đã commit để xác định tỷ lệ GT sai thực tế. Báo cáo này chưa đánh giá độ chính xác của người chấm.

## 7. Điều kiện trước khi dùng GT sửa cho báo cáo benchmark

1. Sửa bốn phát hiện trong mục 5 và thêm kiểm thử hồi quy cho các tình huống đã tái hiện.
2. Chốt quy tắc gán nhãn, phân công chấm và cách xử lý bất đồng. Tệp quy tắc trong commit đang ghi trạng thái nháp.
3. Chạy thử một task nhỏ qua CVAT thực tế, đối chiếu box cuối với quyết định được duyệt và log xuất ra.
4. Hoàn tất chấm người, phân xử các mục còn thiếu và kiểm tra chất lượng chấm theo quy tắc đã chốt.
5. Xuất GT sửa riêng có phiên bản, rồi chấm lại với cùng dự đoán, Platt và ngưỡng. Báo cáo rõ phạm vi ảnh đã audit, cách chọn ảnh và các thay đổi so với GT gốc.
6. Giữ kết quả trên GT gốc bên cạnh kết quả trên GT sửa để người đọc đánh giá ảnh hưởng của việc sửa nhãn.

Quy trình này có thể giúp đánh giá công bằng hơn khi GT dơ. Mức ảnh hưởng thực tế chỉ xác định được sau khi có nhãn đã được người kiểm xác nhận và luồng áp sửa hoạt động đúng.

[Quy tắc sửa GT trong commit](https://github.com/bayvai20kg/Buildphase_ConfidenceHumanBaseReview/blob/0da4a5df273b7440672804da4ead7d5f69876c55/docs/gt_audit/correction_rules_v1.md)
