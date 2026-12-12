"""Build the Kaggle YOLO dataset from the three annotated BDD100K pools."""

import csv
import hashlib
import io
import json
import math
import random
import tempfile
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "kaggle_upload/bdd-m29-posttrain.zip"
OUTPUT = ROOT / "kaggle_upload/bdd-posttrain-15k-2k.zip"
NAMES = ["person", "rider", "car", "bus", "truck", "bike", "motor", "traffic light", "traffic sign", "train"]
VAL_QUOTA = {"calib": 470, "eval": 765, "pilot": 765}
EXPECTED = {"calib": 4000, "eval": 6500, "pilot": 6500}


def split_records(source):
    groups = defaultdict(list)
    rows = []
    for pool, expected in EXPECTED.items():
        annotations = json.loads(source.read(f"{pool}/annotations_bdd10.json"))
        selected = [r for r in annotations if r["domain"] == "bdd100k"]
        if len(selected) != expected:
            raise ValueError(f"{pool}: expected {expected} BDD100K images, found {len(selected)}")
        for r in selected:
            name = Path(r["rel_path"]).name
            if r["rel_path"] != f"images/{name}" or name.count("-") != 1 or not name.endswith(".jpg"):
                raise ValueError(f"Unexpected BDD100K path: {r['rel_path']}")
            row = (pool, name, r)
            groups[name.split("-")[0]].append(row)
            rows.append(row)
    if len({name for _, name, _ in rows}) != len(rows):
        raise ValueError("Duplicate BDD100K filename")
    families = sorted(groups)
    random.Random(42).shuffle(families)
    remaining = Counter(VAL_QUOTA)
    val = set()
    for family in families:
        count = Counter(pool for pool, _, _ in groups[family])
        if all(n <= remaining[pool] for pool, n in count.items()):
            remaining.subtract(count)
            val.update(name for _, name, _ in groups[family])
        if not any(remaining.values()):
            break
    if any(remaining.values()):
        raise ValueError(f"Unfilled validation quotas: {remaining}")
    return rows, val


def encode_labels(record):
    w, h = record["width"], record["height"]
    lines = []
    for box in record["boxes"]:
        cls = box["cls_id"]
        if not 0 <= cls < len(NAMES) or NAMES[cls] != box["category"]:
            raise ValueError(f"Invalid class: {box}")
        x1, y1, x2, y2 = (box["box2d"][k] for k in ("x1", "y1", "x2", "y2"))
        if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
            raise ValueError(f"Non-finite box in {record['rel_path']}")
        x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
        if x1 >= x2 or y1 >= y2:
            raise ValueError(f"Empty box in {record['rel_path']}")
        lines.append(f"{cls} {(x1+x2)/(2*w):.8f} {(y1+y2)/(2*h):.8f} {(x2-x1)/w:.8f} {(y2-y1)/h:.8f}\n")
    return "".join(lines)


def build():
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as tmp:
        pending = Path(tmp) / OUTPUT.name
        manifest = io.StringIO(newline="")
        writer = csv.writer(manifest, lineterminator="\n")
        writer.writerow(["source", "name", "split", "image_sha256", "label_sha256"])
        hashes = set()
        with zipfile.ZipFile(INPUT) as source, zipfile.ZipFile(pending, "w") as out:
            rows, val = split_records(source)
            for pool, name, record in rows:
                split = "val" if name in val else "train"
                data = source.read(f"{pool}/{record['rel_path']}")
                with Image.open(io.BytesIO(data)) as image:
                    if image.size != (record["width"], record["height"]):
                        raise ValueError(f"Incorrect dimensions for {name}")
                digest = hashlib.sha256(data).hexdigest()
                if digest in hashes:
                    raise ValueError(f"Duplicate image content: {name}")
                hashes.add(digest)
                labels = encode_labels(record).encode()
                out.writestr(f"images/{split}/{name}", data)
                out.writestr(f"labels/{split}/{Path(name).stem}.txt", labels, zipfile.ZIP_DEFLATED)
                writer.writerow([pool, name, split, digest, hashlib.sha256(labels).hexdigest()])
            out.writestr("manifest.csv", manifest.getvalue(), zipfile.ZIP_DEFLATED)
            # JSON is valid YAML and preserves the ordered class names.
            config = dict(train="images/train", val="images/val", names=NAMES)
            out.writestr("data.yaml", json.dumps(config, indent=2))
        pending.replace(OUTPUT)
    print(OUTPUT, hashlib.sha256(manifest.getvalue().encode()).hexdigest())


if __name__ == "__main__":
    build()
