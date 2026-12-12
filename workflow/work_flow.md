# Quy trình M29 · Stage 5 epoch 11

1. **Pre-label** bằng YOLO11l Stage 5 epoch 11, ảnh toàn khung 1280, FP32, ngưỡng lấy box 0,10. Quy trình chấm lỗi dùng box từ 0,25 và ghép 1–1.
2. **CALIB** trên 4.000 ảnh BDD. Fit Platt và điểm C dự đoán tổng số lỗi trên ảnh. Fit riêng một mô hình dự đoán lỗi/GT với các thuộc tính box chuẩn hóa theo số box dự đoán. Lưu bộ hệ số và ngưỡng C ứng với mục tiêu review 40% ảnh.
3. **EVAL** trên 6.500 ảnh BDD và 1.500 ảnh KITTI. Báo error recall ở ngưỡng khóa, tại cùng ngân sách ảnh và theo trần số vật thể GT được kiểm. Trần GT dùng khi đối chiếu, vì vận hành thực tế chưa có GT. Hai oracle dùng GT để tạo mốc tham chiếu.
4. **PILOT** áp dụng chính sách khóa từ CALIB. Báo riêng BDD và KITTI, dùng 5 lớp chung trên KITTI. Trên BDD, đối chiếu điểm C với confidence thô, đếm box và công thức C trọng số cũ bằng paired bootstrap 2.000 lần tại 30%, 40% và 50% ảnh.
5. **CVAT** dùng cặp review và gán tay trên cùng bộ ảnh Stage 5. Ghi số ảnh hoàn thành, thời gian và số thao tác thêm/sửa/xóa. Đối chiếu các nhãn trước và sau với cùng GT. Số đo bản cũ nằm trong kho lưu trữ.
