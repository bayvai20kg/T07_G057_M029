# Dữ liệu của dự án

CALIB, EVAL và PILOT giữ nguyên cấu trúc thư mục của dự án. Các tệp annotations_bdd10.json chứa bộ nhãn mô phỏng dùng trong thử nghiệm.

| Tập | Số ảnh | Nhãn |
| --- | ---: | --- |
| `calib/images` | 4.000 | `calib/annotations_bdd10.json` |
| `eval/images` | 8.000 | `eval/annotations_bdd10.json` |
| `pilot/images` | 8.000 | `pilot/annotations_bdd10.json` |

## Nguồn và giấy phép

- **BDD100K.** Ảnh và nhãn BDD100K được chọn theo các tập của dự án. Nhóm đã quy đổi nhãn sang 10 lớp và dùng định dạng YOLO hoặc JSON tùy tập. Xem [giấy phép BDD100K](LICENSE-BDD100K.rst) và [bài báo của Yu và cộng sự (CVPR 2020)](https://openaccess.thecvf.com/content_CVPR_2020/html/Yu_BDD100K_A_Diverse_Driving_Dataset_for_Heterogeneous_Multitask_Learning_CVPR_2020_paper.html).
- **KITTI.** `eval` và `pilot` mỗi tập có 1.500 ảnh KITTI. Các mục có `domain: kitti` trong JSON là nhãn KITTI đã quy đổi lớp và định dạng. Ảnh và các nhãn KITTI đã quy đổi được phân phối theo [CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/). Nguồn là [The KITTI Vision Benchmark Suite, Geiger, Lenz và Urtasun (CVPR 2012)](https://www.cvlibs.net/datasets/kitti/).
