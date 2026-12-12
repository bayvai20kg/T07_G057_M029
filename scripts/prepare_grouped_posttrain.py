"""Build the grouped Kaggle input with the KITTI object-to-raw sequence mapping.

Download https://s3.eu-central-1.amazonaws.com/avg-kitti/devkit_object.zip, then run
python -m scripts.prepare_grouped_posttrain path/to/devkit_object.zip
"""

from collections import Counter, defaultdict
import csv
import hashlib
import io
import json
from pathlib import Path
import random
import sys
import tempfile
import zipfile

from scripts.prepare_posttrain_bdd import INPUT, ROOT, encode_labels


OUTPUT = ROOT / "kaggle_upload/posttrain-grouped-20k.zip"
FRACTIONS = {"train": 0.7, "val": 0.1, "fit_c": 0.1, "test": 0.1}


def kitti_drives(devkit):
    with zipfile.ZipFile(devkit) as z:
        order = list(map(int, z.read("mapping/train_rand.txt").strip().decode().split(",")))
        rows = z.read("mapping/train_mapping.txt").decode().splitlines()
    if sorted(order) != list(range(1, 7482)) or len(rows) != 7481:
        raise ValueError("KITTI object-to-raw mapping is incomplete")
    drives = [rows[index - 1].split()[1] for index in order]
    if drives[0] != "2011_09_28_drive_0106_sync":
        raise ValueError("KITTI frame 000000 does not match the devkit reference")
    return drives


def assign_groups(groups):
    assignment = {}
    for domain in ("bdd100k", "kitti"):
        keys = sorted(k for k in groups if k[0] == domain)
        random.Random(42).shuffle(keys)
        n = sum(len(groups[k]) for k in keys)
        remaining = {role: fraction * n for role, fraction in FRACTIONS.items()}
        for key in sorted(keys, key=lambda k: -len(groups[k])):
            role = max(remaining, key=remaining.get)
            assignment[key] = role
            remaining[role] -= len(groups[key])
    return assignment


def build(devkit):
    drives = kitti_drives(devkit)
    groups = defaultdict(list)
    names, hashes = set(), set()
    counts = Counter()
    manifest = io.StringIO(newline="")
    writer = csv.writer(manifest, lineterminator="\n")
    writer.writerow(("source", "name", "domain", "group", "role", "image_sha256", "label_sha256"))
    with zipfile.ZipFile(INPUT) as source, tempfile.TemporaryDirectory(dir=OUTPUT.parent) as tmp:
        for pool, expected in (("calib", 4000), ("eval", 8000), ("pilot", 8000)):
            annotations = json.loads(source.read(f"{pool}/annotations_bdd10.json"))
            if len(annotations) != expected:
                raise ValueError(f"Incomplete {pool}")
            for row in annotations:
                name = Path(row["rel_path"]).name
                domain = row["domain"]
                if name in names or domain not in ("bdd100k", "kitti"):
                    raise ValueError(f"Duplicate filename or unknown domain: {name}")
                names.add(name)
                group = name.split("-")[0] if domain == "bdd100k" else drives[int(Path(name).stem.split("_")[-1])]
                groups[domain, group].append((pool, name, row))
        roles = assign_groups(groups)
        pending = Path(tmp) / OUTPUT.name
        with zipfile.ZipFile(pending, "w") as dest:
            for (domain, group), rows in sorted(groups.items()):
                role = roles[domain, group]
                for pool, name, row in rows:
                    image = source.read(f"{pool}/{row['rel_path']}")
                    digest = hashlib.sha256(image).hexdigest()
                    if digest in hashes:
                        raise ValueError(f"Duplicate image bytes: {name}")
                    hashes.add(digest)
                    label = encode_labels(row).encode()
                    dest.writestr(f"images/{role}/{name}", image)
                    dest.writestr(f"labels/{role}/{Path(name).stem}.txt", label, zipfile.ZIP_DEFLATED)
                    writer.writerow((pool, name, domain, group, role, digest, hashlib.sha256(label).hexdigest()))
                    counts[role, domain] += 1
            dest.writestr("grouped_manifest.csv", manifest.getvalue(), zipfile.ZIP_DEFLATED)
        pending.replace(OUTPUT)
    print(OUTPUT, counts, hashlib.sha256(manifest.getvalue().encode()).hexdigest())


if __name__ == "__main__":
    build(Path(sys.argv[1]))
