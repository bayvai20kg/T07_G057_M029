"""Tách 20,000 ảnh khó & đa dạng (17,000 BDD100K còn lại + 3,000 KITTI) thành 3 folder: calib / eval / pilot."""
import json
import os
import random
import shutil
import zipfile
from collections import defaultdict
from pathlib import Path

import cv2

SEED = 42
random.seed(SEED)

BDD_CLASSES = [
    "person", "rider", "car", "bus", "truck",
    "bike", "motor", "traffic light", "traffic sign", "train",
]
RARE_BDD = {"bike", "motor", "rider", "bus", "train"}
BDD_CLASS_TO_ID = {c: i for i, c in enumerate(BDD_CLASSES)}

KITTI_TO_BDD_ID = {
    0: 2,   # car -> car
    1: 2,   # van -> car
    2: 4,   # truck -> truck
    3: 0,   # pedestrian -> person
    4: 0,   # Person_sitting -> person
    5: 1,   # cyclist -> rider
    6: 9,   # tram -> train
    7: -1,  # misc -> ignore
}


def bdd_hardness_score(item: dict) -> float:
    attr = item.get("attributes", {})
    labels = [l for l in item.get("labels", []) if "box2d" in l and l.get("category") in BDD_CLASS_TO_ID]
    score = 0.0
    if attr.get("timeofday") in {"night", "dawn/dusk"}:
        score += 3.0
    if attr.get("weather") in {"rainy", "snowy", "foggy"}:
        score += 3.0
    cats = set()
    for l in labels:
        cat = l["category"]
        cats.add(cat)
        if cat in RARE_BDD:
            score += 2.5
        la = l.get("attributes", {})
        if la.get("occluded"):
            score += 0.3
        if la.get("truncated"):
            score += 0.3
        b = l["box2d"]
        if (b["x2"] - b["x1"]) * (b["y2"] - b["y1"]) < 400:
            score += 0.5
    score += len(cats) * 0.6 + min(len(labels), 20) * 0.1
    return score


def select_bdd_hard_and_diverse(rem_dir: Path, n_total: int = 17000):
    records = []
    for split in ("val", "train"):
        p = rem_dir / f"bdd100k_remaining_{split}.json"
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            for item in data:
                item["_split"] = split
                records.append(item)

    n_hard = n_total // 2
    sorted_hard = sorted(records, key=bdd_hardness_score, reverse=True)
    hard_selected = sorted_hard[:n_hard]
    used = {r["name"] for r in hard_selected}

    strata = defaultdict(list)
    for r in records:
        if r["name"] in used:
            continue
        a = r.get("attributes", {})
        key = (a.get("scene", "unknown"), a.get("weather", "unknown"), a.get("timeofday", "unknown"))
        strata[key].append(r)

    for v in strata.values():
        random.shuffle(v)

    diverse_selected = []
    keys = list(strata.keys())
    idx = 0
    while len(diverse_selected) < (n_total - len(hard_selected)) and keys:
        k = keys[idx % len(keys)]
        if strata[k]:
            diverse_selected.append(strata[k].pop())
            idx += 1
        else:
            keys.remove(k)

    combined = hard_selected + diverse_selected
    random.shuffle(combined)
    return combined


def main():
    dataset_root = Path("dataset")
    archive_root = dataset_root / "_archive"
    old_test_root = dataset_root / "test"

    # Build fast lookup of already-extracted images in dataset/test/images/{bdd,kitti}
    existing_bdd = {p.name: p for p in (old_test_root / "images" / "bdd").glob("*.jpg")} if (old_test_root / "images" / "bdd").exists() else {}
    existing_kitti = {p.name: p for p in (old_test_root / "images" / "kitti").glob("*.png")} if (old_test_root / "images" / "kitti").exists() else {}

    # 1. Prepare 17,000 BDD100K annotations
    bdd_selected = select_bdd_hard_and_diverse(archive_root / "bdd_remaining_det", n_total=17000)
    bdd_records = []
    with zipfile.ZipFile(archive_root / "BDD100K.zip", "r") as z_bdd:
        jpgs = [n for n in z_bdd.namelist() if n.lower().endswith(".jpg")]
        zip_lookup = {
            "train": {os.path.basename(n): n for n in jpgs if "/100k/train/" in n},
            "val": {os.path.basename(n): n for n in jpgs if "/100k/val/" in n},
        }
        for item in bdd_selected:
            boxes = []
            for l in item.get("labels", []):
                cat = l.get("category")
                if "box2d" in l and cat in BDD_CLASS_TO_ID:
                    boxes.append({"cls_id": BDD_CLASS_TO_ID[cat], "category": cat, "box2d": l["box2d"]})
            bdd_records.append({
                "domain": "bdd100k",
                "filename": item["name"],
                "_split": item["_split"],
                "_zip_member": zip_lookup[item["_split"]][item["name"]],
                "width": 1280,
                "height": 720,
                "attributes": item.get("attributes", {}),
                "boxes": boxes,
            })

    # 2. Prepare 3,000 KITTI records (1,496 val + 1,504 hardest train)
    kitti_records = []
    with zipfile.ZipFile(archive_root / "kitti.zip", "r") as z_kitti:
        all_names = set(z_kitti.namelist())
        kitti_candidates = []
        for split in ("val", "train"):
            imgs = sorted(n for n in all_names if n.startswith(f"images/{split}/") and n.endswith(".png"))
            for img_m in imgs:
                stem = Path(img_m).stem
                lbl_m = f"labels/{split}/{stem}.txt"
                if lbl_m not in all_names:
                    continue
                txt = z_kitti.read(lbl_m).decode("utf-8", errors="ignore")
                raw_lines = [ln.strip().split() for ln in txt.splitlines() if len(ln.strip().split()) == 5]
                k_score = 1000.0 if split == "val" else 0.0
                for parts in raw_lines:
                    kid = int(parts[0])
                    if kid in {4, 5, 6}:
                        k_score += 3.0
                    k_score += 0.2
                kitti_candidates.append((k_score, split, img_m, raw_lines))

        kitti_candidates.sort(key=lambda x: x[0], reverse=True)
        for _, split, img_m, raw_lines in kitti_candidates[:3000]:
            out_name = f"{split}_{Path(img_m).name}"
            kitti_records.append({
                "domain": "kitti",
                "filename": out_name,
                "_zip_member": img_m,
                "_raw_lines": raw_lines,
                "attributes": {"split": split},
            })
    random.shuffle(kitti_records)

    # 3. Split 20,000 into calib (4k BDD), eval (6.5k BDD + 1.5k KITTI), pilot (6.5k BDD + 1.5k KITTI)
    splits = {
        "calib": bdd_records[:4000],
        "eval": bdd_records[4000:10500] + kitti_records[:1500],
        "pilot": bdd_records[10500:17000] + kitti_records[1500:3000],
    }

    z_bdd = zipfile.ZipFile(archive_root / "BDD100K.zip", "r")
    z_kitti = zipfile.ZipFile(archive_root / "kitti.zip", "r")
    summary = {}

    try:
        for split_name, items in splits.items():
            split_dir = dataset_root / split_name
            img_dir = split_dir / "images"
            img_dir.mkdir(parents=True, exist_ok=True)
            out_annotations = []

            for rec in items:
                if rec["domain"] == "bdd100k":
                    dst = img_dir / rec["filename"]
                    if not dst.exists():
                        if rec["filename"] in existing_bdd and existing_bdd[rec["filename"]].exists():
                            shutil.move(str(existing_bdd[rec["filename"]]), str(dst))
                        else:
                            with z_bdd.open(rec["_zip_member"]) as src_f, open(dst, "wb") as dst_f:
                                dst_f.write(src_f.read())
                    out_annotations.append({
                        "domain": "bdd100k",
                        "rel_path": f"images/{rec['filename']}",
                        "width": 1280,
                        "height": 720,
                        "attributes": rec["attributes"],
                        "boxes": rec["boxes"],
                    })
                else:
                    dst = img_dir / f"kitti_{rec['filename']}"
                    if not dst.exists():
                        if rec["filename"] in existing_kitti and existing_kitti[rec["filename"]].exists():
                            shutil.move(str(existing_kitti[rec["filename"]]), str(dst))
                        else:
                            with z_kitti.open(rec["_zip_member"]) as src_f, open(dst, "wb") as dst_f:
                                dst_f.write(src_f.read())
                    im = cv2.imread(str(dst))
                    h, w = im.shape[:2]
                    boxes = []
                    for parts in rec["_raw_lines"]:
                        kid = int(parts[0])
                        bid = KITTI_TO_BDD_ID.get(kid, -1)
                        if bid == -1:
                            continue
                        xc, yc, bw, bh = map(float, parts[1:])
                        x1, y1 = (xc - bw / 2.0) * w, (yc - bh / 2.0) * h
                        x2, y2 = (xc + bw / 2.0) * w, (yc + bh / 2.0) * h
                        if x2 > x1 and y2 > y1:
                            boxes.append({"cls_id": bid, "category": BDD_CLASSES[bid], "box2d": {"x1": x1, "y1": y1, "x2": x2, "y2": y2}})
                    out_annotations.append({
                        "domain": "kitti",
                        "rel_path": f"images/kitti_{rec['filename']}",
                        "width": w,
                        "height": h,
                        "attributes": rec["attributes"],
                        "boxes": boxes,
                    })

            (split_dir / "annotations_bdd10.json").write_text(json.dumps(out_annotations), encoding="utf-8")
            summary[split_name] = {
                "total": len(out_annotations),
                "bdd100k": sum(1 for x in out_annotations if x["domain"] == "bdd100k"),
                "kitti": sum(1 for x in out_annotations if x["domain"] == "kitti"),
            }
    finally:
        z_bdd.close()
        z_kitti.close()

    if old_test_root.exists():
        shutil.rmtree(old_test_root, ignore_errors=True)

    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
