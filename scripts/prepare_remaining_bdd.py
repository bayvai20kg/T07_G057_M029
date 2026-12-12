"""Tách riêng phần ảnh & nhãn Object Detection còn lại trong BDD100K (loại trừ bộ 2,000 ảnh bdd100k_det_20_labels)."""
import argparse
import json
import os
import zipfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Separate remaining BDD100K detection images & labels.")
    parser.add_argument("--archive", type=Path, default=Path("dataset/_archive/BDD100K.zip"))
    parser.add_argument("--det20-dir", type=Path, default=Path("dataset/train"))
    parser.add_argument("--labels-dir", type=Path, default=Path("dataset/train/labels"))
    parser.add_argument("--out-dir", type=Path, default=Path("dataset/_archive/bdd_remaining_det"))
    parser.add_argument("--extract-images", action="store_true", help="Giải nén toàn bộ ảnh còn lại (~5GB) ra out-dir")
    parser.add_argument("--limit-train", type=int, default=0, help="Giới hạn số ảnh train muốn giải nén (0 = tất cả)")
    parser.add_argument("--limit-val", type=int, default=0, help="Giới hạn số ảnh val muốn giải nén (0 = tất cả)")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(args.archive, "r") as z:
        jpgs = [n for n in z.namelist() if n.lower().endswith(".jpg")]
        split_zip_map = {
            "train": {os.path.basename(n): n for n in jpgs if "/100k/train/" in n},
            "val": {os.path.basename(n): n for n in jpgs if "/100k/val/" in n},
        }

        summary = {}
        for split in ("train", "val"):
            det20_split_dir = args.det20_dir / split
            det20_names = {
                f.replace("-0000100.jpg", ".jpg")
                for f in os.listdir(det20_split_dir)
                if f.lower().endswith(".jpg")
            } if det20_split_dir.exists() else set()

            lbl_path = args.labels_dir / f"bdd100k_labels_images_{split}.json"
            with open(lbl_path, "r", encoding="utf-8") as f:
                raw = json.load(f)

            zip_map = split_zip_map[split]
            remaining_records = [
                item for item in raw
                if item["name"] in zip_map
                and item["name"] not in det20_names
                and any("box2d" in lbl for lbl in item.get("labels", []))
            ]

            out_json = args.out_dir / f"bdd100k_remaining_{split}.json"
            out_json.write_text(json.dumps(remaining_records), encoding="utf-8")
            summary[split] = {
                "remaining_labeled_count": len(remaining_records),
                "excluded_det20_count": len(det20_names),
                "label_file": str(out_json),
            }

            if args.extract_images:
                limit = args.limit_train if split == "train" else args.limit_val
                to_extract = remaining_records[:limit] if limit > 0 else remaining_records
                img_out = args.out_dir / "images" / split
                img_out.mkdir(parents=True, exist_ok=True)
                for item in to_extract:
                    member = zip_map[item["name"]]
                    dst = img_out / item["name"]
                    if not dst.exists():
                        with z.open(member) as src_f, open(dst, "wb") as dst_f:
                            dst_f.write(src_f.read())
                summary[split]["extracted_images"] = len(to_extract)

    manifest_path = args.out_dir / "manifest_remaining.json"
    manifest_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
