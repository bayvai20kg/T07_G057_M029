"""Build the Stage 5 Kaggle ZIP from the local BDD sources. Run as a module."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import random
import tempfile
import zipfile

import cv2

from scripts.prepare_train_expansion import (
    BDD_CLASSES, file_fingerprint, fingerprint, group_id, identity, records, yolo_labels,
)

ROOT = Path("dataset")
BASE = ROOT / "train_expanded"
SOURCE = ROOT / "_archive"
OUTPUT = Path("kaggle_upload/bdd-stage5.zip")
FROZEN = {"calib": 4000, "eval": 8000, "pilot": 8000}
BASE_DIGEST = "d5413359213987829557655c9ea68ff0633ab3625147fd14aa2ea09d8cef2f08"
NEW_TRAIN = 31000
VAL = 2000
SEED = 42


class Index:
    def __init__(self):
        self.names = set()
        self.groups = set()
        self.files = set()
        self.pixels = set()
        self.bands = defaultdict(set)

    @staticmethod
    def keys(value):
        # Four flipped bits leave at least one of five disjoint bands unchanged.
        return [(offset, (value >> offset) & 8191) for offset in range(0, 64, 13)]

    def add(self, name, f):
        self.names.add(identity(name))
        self.groups.add(group_id(name))
        self.files.add(f["sha256"])
        self.pixels.add(f["pixel_sha256"])
        for key in self.keys(f["phash"]):
            self.bands[key].add(f["phash"])

    def match(self, name, f, *, groups=True):
        if identity(name) in self.names:
            return "id"
        if groups and group_id(name) in self.groups:
            return "prefix"
        if f["sha256"] in self.files or f["pixel_sha256"] in self.pixels:
            return "sha256"
        h = f["phash"]
        if any((h ^ other).bit_count() <= 4 for key in self.keys(h)
               for other in self.bands.get(key, ())):
            return "phash_le_4"
        return None


def frozen_rows():
    for split, expected in FROZEN.items():
        root = ROOT / split
        paths = [root / row["rel_path"] for row in records(root / "annotations_bdd10.json")]
        files = {p for p in (root / "images").rglob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png"}}
        if len(paths) != expected or set(paths) != files or len(files) != expected:
            raise ValueError(f"Incomplete frozen split: {split}")
        with ThreadPoolExecutor(6) as pool:
            for path, info in zip(paths, pool.map(file_fingerprint, paths)):
                yield {"name": path.name, "split": split, **info}


def candidates(partition, blocked_names, blocked_groups, rng):
    pool = []
    path = SOURCE / "bdd_remaining_det" / f"bdd100k_remaining_{partition}.json"
    for row in records(path):
        name = row["name"]
        if identity(name) in blocked_names or group_id(name) in blocked_groups:
            continue
        try:
            lines = yolo_labels(row)
        except (ValueError, KeyError, TypeError):
            continue
        if lines:
            pool.append((name, ("\n".join(lines) + "\n").encode()))
    rng.shuffle(pool)
    return pool


def build(protected=None):
    cv2.setNumThreads(1)
    if OUTPUT.exists():
        raise FileExistsError(OUTPUT)
    base_bytes = (BASE / "manifest.json").read_bytes()
    if hashlib.sha256(base_bytes).hexdigest() != BASE_DIGEST:
        raise ValueError("Stage 4 manifest mismatch")
    base = json.loads(base_bytes)
    frozen, train, val, historical = Index(), Index(), Index(), Index()
    counts = Counter()
    for row in frozen_rows() if protected is None else protected:
        frozen.add(row["name"], row)
        counts[row["split"]] += 1
    if counts != FROZEN:
        raise ValueError(f"Unexpected protected counts: {counts}")

    # Screen new validation even against original training images excluded from Stage 4.
    old_paths = [p for split in ("train", "test") for p in (ROOT / "train" / split).glob("*.jpg")]
    if len(old_paths) != 1800:
        raise ValueError("Incomplete original training set")
    with ThreadPoolExecutor(6) as pool:
        for path, info in zip(old_paths, pool.map(file_fingerprint, old_paths)):
            historical.add(path.name, info)
    rng = random.Random(SEED)
    manifest = []
    rejected = Counter()
    class_counts = {"train": Counter(), "val": Counter()}

    def write_pair(out, split, name, image, label, info, source):
        if (info["width"], info["height"]) != (1280, 720) or Path(name).name != name:
            raise ValueError(name)
        lines = label.decode().splitlines()
        if not lines:
            raise ValueError(f"No boxes: {name}")
        for line in lines:
            cls, x, y, w, h = map(float, line.split())
            if not (cls.is_integer() and 0 <= cls < len(BDD_CLASSES) and w > 0 and h > 0
                    and -1e-7 <= x-w/2 <= x+w/2 <= 1+1e-7 and -1e-7 <= y-h/2 <= y+h/2 <= 1+1e-7):
                raise ValueError(f"Invalid YOLO box in {name}")
            class_counts[split][BDD_CLASSES[int(cls)]] += 1
        out.writestr(f"images/{split}/{name}", image)
        out.writestr(f"labels/{split}/{Path(name).stem}.txt", label)
        manifest.append(dict(name=name, partition=split, source=source, boxes=len(lines),
                             label_sha256=hashlib.sha256(label).hexdigest(), **info))
        (val if split == "val" else train).add(name, info)

    OUTPUT.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as temp:
        staged = Path(temp) / OUTPUT.name
        with zipfile.ZipFile(staged, "x") as out, zipfile.ZipFile(SOURCE / "BDD100K.zip") as archive:
            for row in sorted(base, key=lambda r: r["partition"]):
                split, name = row["partition"], row["name"]
                data = (BASE / "images" / split / name).read_bytes()
                if hashlib.sha256(data).hexdigest() != row["sha256"]:
                    raise ValueError(name)
                f = {k: row[k] for k in ("width", "height", "sha256", "pixel_sha256", "phash")}
                conflict = frozen.match(name, f) or train.match(name, f, groups=split == "val")
                if split == "val":
                    conflict = conflict or historical.match(name, f) or val.match(name, f, groups=False)
                if conflict:
                    rejected[f"stage4_{split}_{conflict}"] += 1
                    continue
                label = (BASE / "labels" / split / (Path(name).stem + ".txt")).read_bytes()
                if len(label.splitlines()) != row["boxes"]:
                    raise ValueError(name)
                write_pair(out, split, name, data, label, f, f"stage4_{split}")
            for split in ("val", "train"):
                other, own = (train, val) if split == "val" else (val, train)
                groups = frozen.groups | other.groups
                if split == "val":
                    groups |= historical.groups
                excluded = frozen.names | historical.names | train.names | val.names | {identity(r["name"]) for r in base}
                pool = candidates(split, excluded, groups, rng)
                names = {Path(m).name: m for m in archive.namelist() if f"/100k/{split}/" in m and m.endswith(".jpg")}
                wanted = VAL - len(val.names) if split == "val" else NEW_TRAIN
                print(f"{split}: selecting {wanted} from {len(pool)}", flush=True)
                kept = 0
                with ThreadPoolExecutor(6) as workers:
                    for start in range(0, len(pool), 48):
                        batch = pool[start:start+48]
                        images = [archive.read(names[n]) for n, _ in batch]
                        for (name, label), image, f in zip(batch, images, workers.map(fingerprint, images)):
                            conflict = frozen.match(name, f) or other.match(name, f) or own.match(name, f, groups=False)
                            if split == "val":
                                conflict = conflict or historical.match(name, f)
                            if conflict:
                                rejected[f"new_{split}_{conflict}"] += 1
                                continue
                            write_pair(out, split, name, image, label, f, f"new_bdd_{split}")
                            kept += 1
                            if kept % 2500 == 0:
                                print(f"{split}: {kept}/{wanted}", flush=True)
                            if kept == wanted:
                                break
                        if kept == wanted:
                            break
                if kept != wanted:
                    raise ValueError(f"Only {kept}/{wanted} eligible {split} images")
            counts = Counter(r["partition"] for r in manifest)
            if counts["train"] <= 30000 or counts["val"] != VAL:
                raise ValueError(counts)
            report = dict(seed=SEED, partition_counts=counts, frozen_counts=FROZEN,
                          sources=Counter(r["source"] for r in manifest), rejected=rejected,
                          boxes_by_class=class_counts, historical_train_screened=len(old_paths),
                          checks=["normalized ID", "BDD filename prefix across splits", "file SHA-256",
                                  "RGB pixel SHA-256", "64-bit DCT pHash Hamming distance <= 4"],
                          cross_split_matches={"train_vs_val": 0, "train_vs_frozen": 0, "val_vs_frozen": 0},
                          stage4_manifest_sha256=BASE_DIGEST)
            for name, obj in (("manifest.json", manifest), ("leakage_report.json", report)):
                out.writestr(name, json.dumps(obj, ensure_ascii=False, indent=2), compress_type=zipfile.ZIP_DEFLATED)
            out.write(BASE / "data.yaml", "data.yaml")
        with zipfile.ZipFile(staged) as check:
            if len(check.namelist()) != len(manifest)*2+3 or check.testzip() is not None:
                raise ValueError("ZIP verification failed")
        staged.rename(OUTPUT)
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    build()
