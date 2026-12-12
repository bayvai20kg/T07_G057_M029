# M29 Review Studio

Mini web điều phối confidence-based human review. Bản ZIP chạy bằng Python 3.11+ trên máy điều phối. Lô mẫu có sẵn 20 ảnh đường phố được tạo bằng code, GT và prelabel giả lập, gồm 8 ảnh có GT và 12 ảnh chưa có GT. Lần chạy đầu cần Internet để cài thư viện Python.

## 1. Chạy trên máy khác

Giải nén toàn bộ ZIP, mở terminal trong thư mục chứa `review_demo`, rồi chạy một trong hai lệnh:

**Windows**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\review_demo\run.ps1
```

**Ubuntu / macOS**

```bash
bash review_demo/run.sh
```

Mở địa chỉ hiện ở dòng **Mở mini web** trong terminal. Mini web ưu tiên cổng `8765` và tự chọn cổng trống nếu cổng này đã được sử dụng. Dùng `-Port` nếu bạn muốn chọn một cổng cụ thể. Giữ terminal mở trong lúc dùng. Chế độ chạy thử dùng SQLite và một bộ ảnh nhỏ, không cần Docker, CVAT, token hay checkpoint YOLO.

### Kịch bản trình diễn

1. Chọn lô **DEMO · 20 ảnh mẫu**. Bên cạnh hàng đợi có các nhánh **Cần review**, **Đối chiếu GT**, **Lấy mẫu không GT** và **Tự chấp nhận**. Đổi tỷ lệ 10%, 15% hoặc 20%, rồi bấm **Tạo lô mẫu mới** để thử lại.
2. Bấm **Chia thử cho 3 người**. Hệ thống chia các ảnh cần review cho An, Bình và Chi. Tab **Thống kê** hiện số ảnh của từng người. Đây là giao việc mô phỏng ngay trong mini web.
3. Chọn một ảnh trong bảng tiến độ. Thử chuyển lớp, vẽ hoặc xóa box, rồi **Lưu kết quả**. Mini web điền sẵn tên người được giao. Thời gian và số thao tác cập nhật sau khi lưu. Có thể review thêm ảnh của các thành viên khác.
4. Vào **Thống kê**, tải **Xuất CSV**, **Ảnh và nhãn đã duyệt** hoặc **ZIP fine-tune mẫu**. Gói mẫu có nhãn YOLO và metadata đánh dấu dữ liệu tổng hợp. Ảnh `minh-hoa-01.png` cố ý trùng ảnh của tập giữ riêng giả lập để trình diễn bộ lọc trùng.

## 2. Giao job thật trên CVAT Online

Nút **Mở CVAT Online** mở [app.cvat.ai](https://app.cvat.ai/), trang đăng nhập và giao việc của CVAT. Đường dẫn chỉ mở trang. Để mini web tạo task, gán người và kéo nhãn tự động, cần API token và Organization của bạn.

1. Tạo hoặc chọn Organization trên CVAT Online và thêm ba tài khoản làm review. Tài khoản điều phối cần quyền tạo task và gán job. Kiểm tra giới hạn cộng tác theo [gói CVAT Online](https://docs.cvat.ai/docs/account_management/subscription-management/).
2. Tạo [Personal Access Token](https://docs.cvat.ai/docs/api_sdk/access_tokens/) có quyền ghi trong tài khoản điều phối. Token nhập ẩn tại terminal, chỉ giữ trong phiên chạy.
3. Dừng mini web bằng Ctrl+C, sau đó khởi động lại theo chế độ Online:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\review_demo\run.ps1 -Cvat Online
```

```bash
bash review_demo/run.sh online
```

4. Điền slug Organization, ba username cách nhau bằng dấu phẩy và token. Mở lại mini web, bấm **Kiểm tra kết nối**. Để thử với ảnh tổng hợp, bấm **Tạo lô mẫu mới**. Để chạy dữ liệu riêng, chọn **Nạp dữ liệu**.
5. Bấm **Giao job trên CVAT** và xác nhận số ảnh cùng nơi nhận. Demo gửi ảnh trong hàng đợi và prelabel, không gửi GT gốc. Mỗi người nhận một job chứa các ảnh được giao. CVAT lưu job bên trong một task. Bấm link job trong dashboard để vào thẳng trình chỉnh sửa, chuyển qua các ảnh, lưu nhãn rồi đặt job thành **Completed**.
6. Mini web tự đồng bộ khoảng 30 giây một vòng hoặc chọn **Đồng bộ CVAT**. Số giây hoạt động và box thêm, sửa, xóa lấy từ sự kiện CVAT. Chúng phụ thuộc vào quyền xuất sự kiện và [Analytics của CVAT](https://docs.cvat.ai/docs/qa-analytics/analytics/). Thiếu Analytics hoặc quyền xuất vẫn có thể theo dõi trạng thái job và nhận nhãn đã hoàn tất.

Với CVAT tự host có Analytics, dùng `-Cvat Custom` hoặc `bash review_demo/run.sh custom` để nhập URL máy chủ.

### CVAT Local Lite trong Ubuntu hoặc WSL

Mở CVAT rồi tạo [Personal Access Token](https://docs.cvat.ai/docs/api_sdk/access_tokens/) có quyền ghi bằng tài khoản điều phối. Chạy từ thư mục gốc. Thay `TEN_NHOM` bằng slug Organization và `https://TEN_MAY.TEN_MANG.ts.net` bằng địa chỉ CVAT mà các Worker truy cập được.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\review_demo\run.ps1 -Cvat LocalLite -CvatOrg TEN_NHOM -CvatLinkUrl https://TEN_MAY.TEN_MANG.ts.net
```

```bash
M29_CVAT_ORG=TEN_NHOM M29_CVAT_LINK_URL=https://TEN_MAY.TEN_MANG.ts.net bash review_demo/run.sh local-lite
```

Mini web gọi API tại `http://localhost:8080`. Link trên từng job sử dụng địa chỉ đã khai báo cho nhóm. Nếu các Worker cùng dùng máy điều phối, có thể bỏ địa chỉ riêng cho nhóm. PAT được nhập ẩn ở terminal.

1. Mở địa chỉ mini web trong terminal và bấm **Tải thành viên CVAT**. Mini web lấy các Worker đang hoạt động từ Organization.
2. Chọn lô và người nhận rồi bấm **Giao job trên CVAT**. Các Worker có thể mở link job trên mini web hoặc vào CVAT, chọn Organization và mở mục **Jobs**.
3. Ở **Thống kê**, xem trạng thái, công đoạn, người được giao, lần cập nhật gần nhất và ảnh đã nhận nhãn. CVAT gửi trả nhãn khi Worker lưu và đánh dấu job **Completed**. Dùng **Xuất CSV** để tải ảnh chụp tiến độ hiện tại.

CVAT Lite theo dõi tiến độ qua API. Thời lượng làm việc, tài khoản thực hiện thao tác và số box thêm, sửa, xóa cần [CVAT Analytics](https://docs.cvat.ai/docs/administration/community/advanced/analytics/). Với task nhiều ảnh, dashboard tổng hợp các số liệu này theo task, còn CSV ghi tổng một lần trên dòng ảnh đầu tiên của job. Các cột đó để trống trong CSV của Lite khi chưa có dữ liệu Analytics. Lô đã giao trước khi chuyển sang task nhiều ảnh giữ cách xem theo từng ảnh.

## 3. Check GT chéo A/B

1. Chọn một lô chưa giao có GT, bấm **Check GT chéo A/B** rồi chọn hai Worker khác nhau trong Organization.
2. Mini web giao cùng các ảnh có GT thành hai task CVAT riêng. Mỗi Worker mở job của mình và sửa bản GT ban đầu, lưu nhãn rồi chọn **Finish the job**. Ảnh có GT rỗng vẫn được giao, còn ảnh chưa có GT được bỏ qua.
3. Vào **Thống kê → Check GT chéo A/B**. Sau khi nhận đủ hai bản của một ảnh, mini web ghép các box một đối một theo lớp với IoU tối thiểu 0,50. Ảnh có box thừa, thiếu hoặc ghép không đủ được đánh dấu **Cần phân xử**.
4. Khi cả hai lượt đã nộp, bấm **Chọn người phân xử** và chọn một Worker khác A và B. Job C chỉ chứa ảnh bất đồng. Trong CVAT, các lớp có tiền tố **A -** và **B -** hiển thị box tham chiếu; người phân xử sửa các box mang lớp chuẩn rồi chọn **Finish the job**.
5. **Tải báo cáo GT** xuất nhãn A, B và nhãn chuẩn đã được phân xử. Các box tham chiếu bị loại khỏi kết quả C. Nếu A/B thay đổi sau khi giao C, ảnh được đánh dấu để kiểm tra lại. Báo cáo độc lập với GT gốc và gói fine-tune.

## 4. Gán nhãn từ đầu

1. Kết nối mini web ở chế độ `Custom` tới máy CVAT có Analytics. Nạp ảnh cùng manifest prelabel, đặt nguồn **PILOT** nếu dùng tập Pilot.
2. Chọn lô chưa giao, bấm **Gán nhãn từ đầu** và chọn hai hoặc ba Worker. Mini web chia đều ảnh thành các nhóm. Mỗi người nhận một job chứa ảnh và danh sách lớp để gán nhãn từ đầu.
3. Hoàn tất từng job trong CVAT bằng **Finish the job**. Ở **Thống kê**, xem thời gian CVAT Analytics, giây trên một ảnh và tải CSV. Báo cáo dùng thời gian hoạt động của đúng người được giao, với số giây mỗi ảnh là thời gian job chia số ảnh đã hoàn tất.

## 5. Dữ liệu thực và chống leakage

- Nạp JPEG/PNG với [manifest mẫu](web/manifest-example.json). `gt: []` là GT xác nhận ảnh không có box. Dùng `gt: null` hoặc bỏ trường nếu chưa có GT. Điểm C vượt ngưỡng CALIB đưa ảnh vào review. Ở nhóm tự chấp nhận chưa có GT, mini web lấy mẫu ngẫu nhiên theo tỷ lệ cấu hình.
- Nạp pre-label từ checkpoint tương ứng với CALIB trong manifest, hoặc cài `ultralytics==8.4.210` để sinh nhãn. Đường dẫn mặc định là `models/weights/best.pt` cho session.4 và `models/stage5_epoch11_best.pt` cho epoch 11. Có thể đặt `M29_MODEL_WEIGHTS` để trỏ tới checkpoint cùng SHA-256 với CALIB.
- Session.4 lưu phiên tại `review_demo/.local/stage5_session4/`, còn epoch 11 dùng `review_demo/.local/stage5_epoch11/`. Có thể chọn thư mục phiên qua `M29_DEMO_STATE`.
- Gói **Ảnh và nhãn đã duyệt** giữ ảnh, nhãn YOLO đã review và bản JSON prelabel/GT gốc. **Ứng viên fine-tune** cho dữ liệu thật chỉ nhận lô Production và cần thư mục dataset của repo với đầy đủ calib, eval, pilot và validation. Có thể trỏ tới thư mục đó bằng `M29_DATASET_DIR`. Demo từ chối xuất ứng viên nếu thiếu bộ ảnh đối chiếu. Gói fine-tune mẫu dùng bộ ảnh đối chiếu tổng hợp có sẵn.
- ZIP không chứa token, lịch sử review, ảnh dự án, database hay trọng số. Dữ liệu review mới được lưu trong `review_demo/.local/`.
