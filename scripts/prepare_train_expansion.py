"""Build a BDD training expansion while screening against frozen dataset splits."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import random
import shutil
import tempfile
import zipfile

import cv2
import numpy as np
from PIL import Image

from scripts.prepare_datasets_22k import BDD_CLASSES, bdd_hardness_score


def records(path):
    """Stream the large top-level JSON array without loading all annotations."""
    decoder = json.JSONDecoder()
    with path.open(encoding="utf-8") as stream:
        buffer = ""
        started = False
        while True:
            chunk = stream.read(1024 * 1024)
            buffer += chunk
            while True:
                buffer = buffer.lstrip()
                if not started:
                    if not buffer:
                        break
                    if buffer[0] != "[":
                        raise ValueError(f"Expected JSON array in {path}")
                    buffer = buffer[1:]
                    started = True
                    continue
                if buffer.startswith(","):
                    buffer = buffer[1:]
                    continue
                if buffer.startswith("]"):
                    return
                try:
                    item, end = decoder.raw_decode(buffer)
                except json.JSONDecodeError:
                    break
                yield item
                buffer = buffer[end:]
            if not chunk:
                raise ValueError(f"Incomplete JSON array in {path}")


def identity(name):
    return Path(name).stem.removesuffix("-0000100")


def group_id(name):
    # Conservative filename-family screen. This is not verified video metadata.
    return identity(name).split("-")[0]


def fingerprint(data):
    with Image.open(io.BytesIO(data)) as image:
        rgb = np.asarray(image.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    coefficients = cv2.dct(small)[:8, :8].ravel()
    bits = coefficients > np.median(coefficients[1:])
    return {"width": int(rgb.shape[1]), "height": int(rgb.shape[0]),
            "sha256": hashlib.sha256(data).hexdigest(),
            "pixel_sha256": hashlib.sha256(rgb.tobytes()).hexdigest(),
            "phash": int.from_bytes(np.packbits(bits).tobytes(), "big")}


def file_fingerprint(path):
    return fingerprint(path.read_bytes())


def yolo_labels(item):
    lines = []
    for label in item.get("labels", []):
        if label.get("category") not in BDD_CLASSES or "box2d" not in label:
            continue
        box = label["box2d"]
        x1, y1, x2, y2 = (float(box[key]) for key in ("x1", "y1", "x2", "y2"))
        if not 0 <= x1 < x2 <= 1280 or not 0 <= y1 < y2 <= 720:
            raise ValueError(f"Invalid source bounding box in {item['name']}: {box}")
        cls = BDD_CLASSES.index(label["category"])
        lines.append(f"{cls} {(x1+x2)/2560:.8f} {(y1+y2)/1440:.8f} {(x2-x1)/1280:.8f} {(y2-y1)/720:.8f}")
    return lines


def read_base(base, validation):
    if base is None:
        return []
    manifest = json.loads((base / "manifest.json").read_bytes())
    names = set()
    for item in manifest:
        name = item["name"]
        if (item["partition"] not in ("train", "val") or name in names
                or Path(name).name != name or Path(name).suffix.lower() != ".jpg"):
            raise ValueError(f"Invalid row in base manifest: {name}")
        names.add(name)
    for partition in ("train", "val"):
        expected = {item["name"] for item in manifest if item["partition"] == partition}
        if partition == "val" and expected != {path.name for path in validation}:
            raise ValueError("Base validation does not match the frozen validation set")
        images = {path.name for path in (base / "images" / partition).glob("*.jpg")}
        labels = {path.stem for path in (base / "labels" / partition).glob("*.txt")}
        if expected != images or {Path(name).stem for name in expected} != labels:
            raise ValueError(f"Base manifest/image/label mismatch in {partition}")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("dataset"))
    parser.add_argument("--new-images", type=int, default=4000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--base-expanded", type=Path, help="Preserve every image and label from an existing expansion")
    parser.add_argument("--out", type=Path, default=Path("dataset/train_expanded"))
    parser.add_argument("--zip", type=Path, default=Path("kaggle_upload/bdd-train-expanded.zip"))
    args = parser.parse_args()
    if args.new_images < 1:
        parser.error("--new-images must be positive")
    if args.out.exists() or args.zip.exists():
        parser.error("Output already exists. Choose a new --out and --zip for another version.")

    root = args.dataset
    rng = random.Random(args.seed)
    protected = []
    protected_bdd = []
    old_train = []
    validation_records = {}
    for split in ("train", "test", "val"):
        label_path = root / "train/labels" / f"bdd100k_labels_images_{split}.json"
        annotations = {item["name"]: item for item in records(label_path)}
        for path in sorted((root / "train" / split).glob("*.jpg")):
            item = {"path": path, "record": annotations[path.name], "split": split}
            if split == "val":
                protected.append(path)
                protected_bdd.append(path)
                validation_records[path.name] = item["record"]
            else:
                old_train.append(item)
    if len(old_train) != 1800 or len(protected) != 200:
        raise ValueError("Expected the existing 1800 training and 200 validation images")
    validation = list(protected)
    for split in ("calib", "eval", "pilot"):
        for item in records(root / split / "annotations_bdd10.json"):
            path = root / split / item["rel_path"]
            if not path.is_file():
                raise FileNotFoundError(path)
            protected.append(path)
            if item["domain"] == "bdd100k":
                protected_bdd.append(path)
    if len(set(protected)) != 20200 or len(set(protected_bdd)) != 17200:
        raise ValueError("Expected all 20200 unique protected files, including 17200 BDD images")
    base = read_base(args.base_expanded, validation)
    base_train = [item for item in base if item["partition"] == "train"]
    protected_names = {identity(path.name) for path in protected_bdd}
    protected_groups = {group_id(path.name) for path in protected_bdd}
    old_names = {identity(item["path"].name) for item in old_train}
    unavailable_names = old_names | protected_names | {identity(item["name"]) for item in base_train}
    print(f"Fingerprinting {len(protected)} protected images", flush=True)
    cv2.setNumThreads(1)
    protected_fingerprints = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        for index, info in enumerate(executor.map(file_fingerprint, protected), start=1):
            protected_fingerprints.append(info)
            if index % 4000 == 0:
                print(f"Protected: {index}/{len(protected)}", flush=True)
    exact_bytes = {f["sha256"] for f in protected_fingerprints}
    exact_pixels = {f["pixel_sha256"] for f in protected_fingerprints}
    phashes = np.array([f["phash"] for f in protected_fingerprints], dtype=np.uint64)
    popcount = np.array([i.bit_count() for i in range(256)], dtype=np.uint8)
    train_phashes = np.empty(len(base_train or old_train) + args.new_images, dtype=np.uint64)
    train_phash_count = 0
    rejected = Counter()

    def has_near_match(value, reference):
        distances = popcount[np.bitwise_xor(reference, np.uint64(value)).view(np.uint8)]
        return np.any(distances.reshape(-1, 8).sum(axis=1) <= 4)

    def accept(data, name, compare_train=False, info=None):
        nonlocal train_phash_count
        if identity(name) in protected_names:
            rejected["protected_name"] += 1
            return None
        if group_id(name) in protected_groups:
            rejected["protected_filename_prefix"] += 1
            return None
        f = info if info is not None else fingerprint(data)
        if f["sha256"] in exact_bytes or f["pixel_sha256"] in exact_pixels:
            rejected["duplicate_bytes_or_pixels"] += 1
            return None
        if has_near_match(f["phash"], phashes):
            rejected["perceptual_distance_at_most_4"] += 1
            return None
        if compare_train and has_near_match(f["phash"], train_phashes[:train_phash_count]):
            rejected["train_perceptual_distance_at_most_4"] += 1
            return None
        exact_bytes.add(f["sha256"])
        exact_pixels.add(f["pixel_sha256"])
        train_phashes[train_phash_count] = f["phash"]
        train_phash_count += 1
        return f

    print("Reading unused source-train annotations", flush=True)
    candidates = []
    seen = set()
    source_labels = root / "_archive/bdd_remaining_det/bdd100k_remaining_train.json"
    for item in records(source_labels):
        name = item["name"]
        if identity(name) in unavailable_names or group_id(name) in protected_groups:
            continue
        if name in seen:
            raise ValueError(f"Duplicate annotation name {name}")
        seen.add(name)
        try:
            boxes = yolo_labels(item)
        except (KeyError, TypeError, ValueError):
            rejected["invalid_source_box"] += 1
            continue
        if boxes:
            candidates.append({"name": name,
                               "attributes": item.get("attributes", {}),
                               "hardness": bdd_hardness_score(item)})
    hard = sorted(candidates, key=lambda item: (-item["hardness"], item["name"]))
    strata = defaultdict(list)
    for item in candidates:
        attr = item["attributes"]
        strata[(attr.get("scene"), attr.get("weather"), attr.get("timeofday"))].append(item)
    diverse = []
    keys = sorted(strata, key=str)
    for bucket in strata.values():
        rng.shuffle(bucket)
    while keys:
        remaining_keys = []
        for key in keys:
            diverse.append(strata[key].pop())
            if strata[key]:
                remaining_keys.append(key)
        keys = remaining_keys

    args.out.parent.mkdir(parents=True, exist_ok=True)
    manifest = []
    class_counts = Counter()
    attr_counts = Counter()
    with tempfile.TemporaryDirectory(prefix="train-expansion-", dir=args.out.parent) as temp:
        work = Path(temp)

        def export(item, partition, source, f, data=None):
            name = item["name"]
            if (f["width"], f["height"]) != (1280, 720):
                raise ValueError(f"Unexpected BDD image dimensions in {name}")
            image_dir = work / "images" / partition
            label_dir = work / "labels" / partition
            image_dir.mkdir(parents=True, exist_ok=True)
            label_dir.mkdir(parents=True, exist_ok=True)
            lines = yolo_labels(item)
            if not lines:
                raise ValueError(f"No supported boxes in {name}")
            if partition == "train":
                class_counts.update(BDD_CLASSES[int(line.split()[0])] for line in lines)
            if data is not None:
                (image_dir / name).write_bytes(data)
            (label_dir / (Path(name).stem + ".txt")).write_text("\n".join(lines) + "\n", encoding="utf-8")
            manifest.append({"name": name, "partition": partition, "source": source,
                             "filename_prefix": group_id(name), "boxes": len(lines),
                             "attributes": item.get("attributes", {}), **f})

        if base:
            print(f"Checking and retaining base dataset: {len(base_train)} train and {len(validation)} val", flush=True)
            validation_hashes = {p.name: f["sha256"] for p, f in zip(validation, protected_fingerprints)}
            for index, item in enumerate(base, start=1):
                name, partition = item["name"], item["partition"]
                image_path = Path("images") / partition / name
                label_path = Path("labels") / partition / (Path(name).stem + ".txt")
                data = (args.base_expanded / image_path).read_bytes()
                f = fingerprint(data)
                if any(item[key] != value for key, value in f.items()) or item["filename_prefix"] != group_id(name):
                    raise ValueError(f"Base image differs from its manifest: {name}")
                label_path_data = (args.base_expanded / label_path).read_bytes()
                lines = [line.split() for line in label_path_data.decode("utf-8").splitlines() if line.strip()]
                if (len(lines) != item["boxes"] or not lines
                        or any(len(parts) != 5 or not 0 <= int(parts[0]) < len(BDD_CLASSES)
                               or not all(0 <= float(v) <= 1 for v in parts[1:])
                               or not all(float(v) > 0 for v in parts[3:]) for parts in lines)):
                    raise ValueError(f"Invalid base labels for {name}")
                if partition == "val" and (f["sha256"] != validation_hashes[name]
                        or [line.split() for line in yolo_labels(validation_records[name])] != lines):
                    raise ValueError(f"Base validation differs from the frozen split: {name}")
                if partition == "train":
                    if accept(data, name, info=f) is None:
                        raise ValueError(f"Existing train image fails the leakage screen: {name}")
                    class_counts.update(BDD_CLASSES[int(parts[0])] for parts in lines)
                for path, content in ((image_path, data), (label_path, label_path_data)):
                    (work / path).parent.mkdir(parents=True, exist_ok=True)
                    (work / path).write_bytes(content)
                manifest.append(item)
                if index % 2000 == 0:
                    print(f"Base: {index}/{len(base)}", flush=True)
        else:
            for path in validation:
                data = path.read_bytes()
                export(validation_records[path.name], "val", "existing_validation", fingerprint(data), data)
            for item in old_train:
                path = item["path"]
                if group_id(path.name) in protected_groups:
                    rejected["replay_protected_filename_prefix"] += 1
                    continue
                data = path.read_bytes()
                f = accept(data, path.name)
                if f:
                    export(item["record"], "train", "existing_training_replay", f, data)
        print("Selecting and extracting new training images", flush=True)
        selected = {}
        train_dir = work / "images" / "train"
        train_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(root / "_archive/BDD100K.zip") as archive:
            members = {}
            for name in archive.namelist():
                if "/100k/train/" in name and name.endswith(".jpg"):
                    filename = Path(name).name
                    if filename in members:
                        raise ValueError(f"Duplicate source archive filename: {filename}")
                    members[filename] = name
            for selection, pool, target in (("hard", hard, args.new_images // 2),
                                             ("diverse", diverse, args.new_images - args.new_images // 2)):
                count = 0
                for item in pool:
                    if count == target:
                        break
                    name = item["name"]
                    if name in selected:
                        continue
                    if name not in members:
                        rejected["missing_archive_member"] += 1
                        continue
                    data = archive.read(members[name])
                    f = accept(data, name, compare_train=True)
                    if f:
                        (train_dir / name).write_bytes(data)
                        selected[name] = ("new_" + selection, f)
                        attr_counts.update([item["attributes"].get("timeofday", "unknown")])
                        count += 1
                        if count % 500 == 0:
                            print(f"Selected {selection}: {count}/{target}", flush=True)
                if count != target:
                    raise ValueError(f"Insufficient eligible images for {selection}: {count}/{target}")
        print("Exporting YOLO labels for the selected images", flush=True)
        pending_labels = dict(selected)
        for item in records(source_labels):
            pair = pending_labels.pop(item["name"], None)
            if pair:
                source, f = pair
                export(item, "train", source, f)
                if not pending_labels:
                    break
        if pending_labels:
            raise ValueError(f"Missing source annotations for {len(pending_labels)} selected images")
        train = [item for item in manifest if item["partition"] == "train"]
        assert not {identity(item["name"]) for item in train} & protected_names
        assert not {item["filename_prefix"] for item in train} & protected_groups
        assert len({item["pixel_sha256"] for item in train}) == len(train)
        assert len({item["name"] for item in train}) == len(train)
        assert len({item["sha256"] for item in train}) == len(train)
        if base and len(train) != len(base_train) + args.new_images:
            raise ValueError("The expansion did not preserve the expected base training count")
        report = {"seed": args.seed,
                  "new_images": sum(item["source"].startswith("new_") for item in train),
                  "new_images_this_run": args.new_images,
                  "base_expanded_train_images": len(base_train),
                  "partition_counts": dict(Counter(item["partition"] for item in manifest)),
                  "source_counts": dict(Counter(item["source"] for item in manifest)),
                  "protected_images": len(protected), "protected_bdd_images": len(protected_bdd),
                  "candidate_images_after_name_and_prefix_screen": len(candidates),
                  "name_overlap": 0, "filename_prefix_overlap": 0, "byte_or_pixel_duplicates": 0,
                  "protected_perceptual_matches_at_hamming_distance_le_4": 0,
                  "rejected": dict(rejected), "train_box_counts": dict(class_counts),
                  "new_image_timeofday": dict(Counter(
                      item["attributes"].get("timeofday", "unknown")
                      for item in train if item["source"].startswith("new_"))),
                  "new_image_timeofday_this_run": dict(attr_counts),
                  "limitations": ["Filename prefixes are a conservative family screen, not verified video IDs.",
                                  "Perceptual hashing is a heuristic and cannot prove the absence of every near duplicate.",
                                  "Existing detector weights were already trained on the original training set.",
                                  "EVAL and PILOT have already been inspected. Use a fresh holdout for a new unbiased final claim."]}
        for name, value in (("manifest.json", manifest), ("leakage_report.json", report)):
            (work / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        names = "\n".join(f"  {index}: {name}" for index, name in enumerate(BDD_CLASSES))
        (work / "data.yaml").write_text(f"train: images/train\nval: images/val\nnc: 10\nnames:\n{names}\n", encoding="utf-8")
        args.zip.parent.mkdir(parents=True, exist_ok=True)
        print("Packaging the verified dataset", flush=True)
        with zipfile.ZipFile(args.zip, "w", compression=zipfile.ZIP_STORED) as archive:
            for path in sorted(work.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(work).as_posix())
        shutil.move(str(work), args.out)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
