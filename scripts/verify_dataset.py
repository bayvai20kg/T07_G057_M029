"""Kiểm tra toàn diện tính toàn vẹn, khớp nhãn và chống rò rỉ dữ liệu (data leakage) cho bộ 22,000 ảnh."""
import argparse
import json
import zipfile
from pathlib import Path

import cv2


def verify_train_dir(train_dir: Path) -> set[str]:
    print("=== 1. KIỂM TRA dataset/train/ (2,000 ảnh) ===")
    all_train_names: set[str] = set()
    for split in ("train", "val", "test"):
        img_dir = train_dir / split
        lbl_path = train_dir / "labels" / f"bdd100k_labels_images_{split}.json"
        imgs = {p.name for p in img_dir.glob("*.jpg")}
        data = json.loads(lbl_path.read_text(encoding="utf-8"))
        lbl_map = {x["name"]: x for x in data}

        matched = imgs & set(lbl_map.keys())
        bad_boxes = 0
        total_boxes = 0
        for name in matched:
            for lbl in lbl_map[name].get("labels", []):
                if "box2d" in lbl:
                    total_boxes += 1
                    b = lbl["box2d"]
                    if not (0 <= b["x1"] < b["x2"] <= 1280 and 0 <= b["y1"] < b["y2"] <= 720):
                        bad_boxes += 1

        all_train_names.update(imgs)
        status = "OK" if len(imgs) == len(matched) and bad_boxes == 0 else "FAIL"
        print(f"  [{status}] {split:5s}: imgs={len(imgs):4d} | matched={len(matched):4d} | boxes={total_boxes:5d} | bad_boxes={bad_boxes}")
    return all_train_names


def verify_eval_split(split_dir: Path, name: str) -> set[str]:
    ann_path = split_dir / "annotations_bdd10.json"
    items = json.loads(ann_path.read_text(encoding="utf-8"))
    missing_imgs = 0
    bad_boxes = 0
    total_boxes = 0
    filenames = set()

    for item in items:
        img_p = split_dir / item["rel_path"]
        if not img_p.exists():
            missing_imgs += 1
        filenames.add(Path(item["rel_path"]).name)
        w, h = item["width"], item["height"]
        for b in item["boxes"]:
            total_boxes += 1
            box = b["box2d"]
            if not (0 <= box["x1"] < box["x2"] <= w and 0 <= box["y1"] < box["y2"] <= h) or not (0 <= b["cls_id"] <= 9):
                bad_boxes += 1

    bdd_cnt = sum(1 for x in items if x["domain"] == "bdd100k")
    kitti_cnt = sum(1 for x in items if x["domain"] == "kitti")
    status = "OK" if missing_imgs == 0 and bad_boxes == 0 else "FAIL"
    print(f"  [{status}] {name:5s}: total={len(items):5d} (BDD={bdd_cnt}, KITTI={kitti_cnt}) | missing={missing_imgs} | boxes={total_boxes:6d} | bad_boxes={bad_boxes}")
    return filenames


def verify_zip(zip_path: Path):
    if not zip_path.exists():
        return
    print(f"\n=== 3. KIỂM TRA {zip_path} ===")
    with zipfile.ZipFile(zip_path, "r") as z:
        names = set(z.namelist())
        for split in ("train", "val", "test"):
            imgs = {n.split("/")[-1] for n in names if n.startswith(f"train/{split}/") and n.endswith(".jpg")}
            lbls = json.loads(z.read(f"train/labels/bdd100k_labels_images_{split}.json").decode("utf-8"))
            matched = imgs & {x["name"] for x in lbls}
            print(f"  [OK] zip/{split:5s}: imgs={len(imgs):4d} | json={len(lbls):4d} | exact_match={len(matched):4d}")


def draw_sample_overlay(dataset_dir: Path, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    val_lbls = json.loads((dataset_dir / "train/labels/bdd100k_labels_images_val.json").read_text(encoding="utf-8"))
    val_imgs = {p.name: p for p in (dataset_dir / "train/val").glob("*.jpg")}
    for item in val_lbls:
        if item["name"] in val_imgs:
            im = cv2.imread(str(val_imgs[item["name"]]))
            for lbl in item.get("labels", []):
                if "box2d" in lbl:
                    b = lbl["box2d"]
                    cv2.rectangle(im, (int(b["x1"]), int(b["y1"])), (int(b["x2"]), int(b["y2"])), (0, 255, 0), 2)
                    cv2.putText(im, lbl["category"], (int(b["x1"]), max(15, int(b["y1"]) - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
            out_p = out_dir / f"sample_val_{item['name']}"
            cv2.imwrite(str(out_p), im)
            print(f"\nSaved visual check image: {out_p}")
            break


def main():
    parser = argparse.ArgumentParser(description="Verify BDD100K & KITTI dataset integrity.")
    parser.add_argument("--dataset-dir", type=Path, default=Path("dataset"))
    parser.add_argument("--draw-sample", action="store_true", help="Vẽ thử box lên 1 ảnh val để kiểm tra trực quan")
    args = parser.parse_args()

    train_names = verify_train_dir(args.dataset_dir / "train")

    print("\n=== 2. KIỂM TRA calib / eval / pilot (20,000 ảnh) ===")
    calib_names = verify_eval_split(args.dataset_dir / "calib", "calib")
    eval_names = verify_eval_split(args.dataset_dir / "eval", "eval")
    pilot_names = verify_eval_split(args.dataset_dir / "pilot", "pilot")

    print("\n=== KIỂM TRA CHỐNG RÒ RỈ DỮ LIỆU (OVERLAP = 0) ===")
    print("  train & calib:", len(train_names & calib_names))
    print("  train & eval :", len(train_names & eval_names))
    print("  train & pilot:", len(train_names & pilot_names))
    print("  calib & eval :", len(calib_names & eval_names))
    print("  calib & pilot:", len(calib_names & pilot_names))
    print("  eval  & pilot:", len(eval_names & pilot_names))

    verify_zip(Path("kaggle_upload/bdd-train-2k.zip"))
    if args.draw_sample:
        draw_sample_overlay(args.dataset_dir, Path("kaggle_upload/debug_samples"))


if __name__ == "__main__":
    main()
