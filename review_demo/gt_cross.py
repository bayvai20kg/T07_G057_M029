"""Independent CVAT reviews of an existing GT, with image-level comparison."""

import json
import uuid
from collections import Counter

from review_demo import cvat_workflow
from scripts.review_policy import compute_box_iou

AGREEMENT_IOU = 0.50


def schema(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS gt_cross_runs (
      parent TEXT PRIMARY KEY REFERENCES batches,
      batch_a TEXT NOT NULL UNIQUE REFERENCES batches,
      batch_b TEXT NOT NULL UNIQUE REFERENCES batches
    );
    CREATE TABLE IF NOT EXISTS gt_cross_images (
      original TEXT PRIMARY KEY REFERENCES tasks,
      image_a TEXT NOT NULL UNIQUE REFERENCES tasks,
      image_b TEXT NOT NULL UNIQUE REFERENCES tasks
    );
    CREATE TABLE IF NOT EXISTS gt_cross_adjudications (
      parent TEXT PRIMARY KEY REFERENCES gt_cross_runs,
      batch TEXT NOT NULL UNIQUE REFERENCES batches
    );
    """)


def copy_batch(conn, batch, child, suffix, image_pairs, config, reviewer):
    conn.execute("INSERT INTO batches VALUES(?,?,?,?)",
                 (child, f'{batch["name"]} · {suffix}', batch["source"], batch["rate"]))
    conn.executemany("""
        INSERT INTO tasks(id,batch,name,image,mime,w,h,preds,gt,risk,flags,route,errors)
        SELECT ?,?,name,image,mime,w,h,preds,gt,risk,flags,'gt_check',errors
        FROM tasks WHERE id=?
    """, [(image, child, original) for original, image in image_pairs])
    cvat_workflow.plan(conn, child, {**config, "users": [reviewer]}, seed_gt=True)


def plan(conn, parent, batch, config, reviewers):
    originals = conn.execute("""
        SELECT id FROM tasks
        WHERE batch=? AND gt IS NOT NULL AND gt<>'null'
        ORDER BY rowid
    """, (parent,)).fetchall()
    if not originals:
        raise ValueError("Lô này không có ảnh có GT để kiểm tra chéo.")
    children = tuple(uuid.uuid4().hex for _ in reviewers)
    pairs = [(row["id"], f"{children[0]}-{index:04d}", f"{children[1]}-{index:04d}")
             for index, row in enumerate(originals)]
    for index, (child, reviewer) in enumerate(zip(children, reviewers), start=1):
        side = "A" if index == 1 else "B"
        copy_batch(conn, batch, child, f"GT {side}", [(pair[0], pair[index]) for pair in pairs],
                   config, reviewer)
    conn.execute("INSERT INTO gt_cross_runs VALUES(?,?,?)", (parent, *children))
    conn.executemany("INSERT INTO gt_cross_images VALUES(?,?,?)", pairs)
    return children


def plan_adjudication(conn, parent, config, reviewer):
    run = conn.execute("SELECT * FROM gt_cross_runs WHERE parent=?", (parent,)).fetchone()
    if not run:
        raise ValueError("Lô chưa được chia GT chéo.")
    if conn.execute("SELECT 1 FROM gt_cross_adjudications WHERE parent=?", (parent,)).fetchone():
        raise ValueError("Lô này đã giao phân xử.")
    target = conn.execute("SELECT url,org FROM cvat_batches WHERE batch=?", (run["batch_a"],)).fetchone()
    if not target or tuple(target) != (config["url"], config["org"]):
        raise ValueError("Kết nối lại đúng CVAT và Organization đã giao A/B.")
    review = status(conn, parent, include_labels=True)
    if reviewer in {side["reviewer"] for side in review["reviewers"]}:
        raise ValueError("Người phân xử phải khác cả A và B.")
    if review["counts"]["pending"]:
        raise ValueError("Cần nhận đủ kết quả A và B trước khi giao phân xử.")
    conflicts = [image for image in review["images"] if image["status"] == "disagree"]
    if not conflicts:
        raise ValueError("Không có ảnh bất đồng cần phân xử.")
    batch = conn.execute("SELECT * FROM batches WHERE id=?", (parent,)).fetchone()
    child = uuid.uuid4().hex
    pairs = [(image["id"], f"{child}-{index:04d}") for index, image in enumerate(conflicts)]
    copy_batch(conn, batch, child, "Phân xử GT", pairs, config, reviewer)
    conn.executemany("INSERT INTO cvat_gt_references VALUES(?,?,?,?)",
                     [(pair[1], pair[0], json.dumps(image["labels_a"]), json.dumps(image["labels_b"]))
                      for pair, image in zip(pairs, conflicts)])
    conn.execute("INSERT INTO gt_cross_adjudications VALUES(?,?)", (parent, child))
    return child


def agree(left, right):
    """Compare class multiplicity and find a one-to-one overlap match."""
    if Counter(box["cls"] for box in left) != Counter(box["cls"] for box in right):
        return False
    edges = [
        [i for i, b in enumerate(right)
         if a["cls"] == b["cls"] and compute_box_iou(a["box"], b["box"]) >= AGREEMENT_IOU]
        for a in left
    ]
    # Augment existing matches, so an ambiguous box cannot steal the only match
    # for another box. An iterative search also handles densely labeled images.
    owners = {}
    for start in range(len(left)):
        queue = [start]
        via_right = {}
        via_left = {}
        unmatched = None
        for a in queue:
            for b in edges[a]:
                if b in via_right:
                    continue
                via_right[b] = a
                if b not in owners:
                    unmatched = b
                    break
                owner = owners[b]
                if owner not in via_left:
                    via_left[owner] = b
                    queue.append(owner)
            if unmatched is not None:
                break
        if unmatched is None:
            return False
        while unmatched is not None:
            a = via_right[unmatched]
            owners[unmatched] = a
            unmatched = via_left.get(a)
    return True


def review_job(conn, batch, side):
    snapshot = cvat_workflow.status(conn, batch)
    group = snapshot["groups"][0]
    return {
        "side": side, "reviewer": group["member"], "error": snapshot["error"],
        "job_url": next((j["url"] for j in snapshot["jobs"] if j["url"]), None),
        "state": next((j["state"] for j in snapshot["jobs"] if j["state"]), None),
        "returned": sum(j["returned"] for j in snapshot["jobs"]),
        "images": len(snapshot["jobs"]),
    }


def exact_boxes(boxes):
    return Counter((box["cls"], tuple(box["box"])) for box in boxes)


def status(conn, parent, *, include_labels=False):
    run = conn.execute("SELECT * FROM gt_cross_runs WHERE parent=?", (parent,)).fetchone()
    if not run:
        return None
    reviewers = [review_job(conn, run[f"batch_{side.lower()}"], side) for side in ("A", "B")]
    adjudication = conn.execute("SELECT batch FROM gt_cross_adjudications WHERE parent=?",
                                (parent,)).fetchone()
    images = []
    for row in conn.execute("""
        SELECT src.id,src.name,a.frame,b.frame,a.labels,b.labels,r.labels_a,r.labels_b,c.labels,c.frame
        FROM gt_cross_images p JOIN tasks src ON src.id=p.original
        LEFT JOIN cvat_jobs a ON a.task=p.image_a
        LEFT JOIN cvat_jobs b ON b.task=p.image_b
        LEFT JOIN cvat_gt_references r ON r.original=src.id
        LEFT JOIN cvat_jobs c ON c.task=r.task
        WHERE src.batch=? ORDER BY src.rowid
    """, (parent,)):
        image_id, name, frame_a, frame_b, labels_a, labels_b, ref_a, ref_b, final, frame_c = row
        image = {"id": image_id, "name": name, "frame_a": frame_a, "frame_b": frame_b,
                 "frame_c": frame_c, "status": "pending", "boxes_a": None, "boxes_b": None,
                 "adjudication": "review_changed" if ref_a is not None else None}
        if labels_a is not None and labels_b is not None:
            left, right = json.loads(labels_a), json.loads(labels_b)
            image.update(status="agree" if agree(left, right) else "disagree",
                         boxes_a=len(left), boxes_b=len(right))
            if include_labels:
                image.update(labels_a=left, labels_b=right)
            if (ref_a is not None and exact_boxes(left) == exact_boxes(json.loads(ref_a))
                    and exact_boxes(right) == exact_boxes(json.loads(ref_b))):
                image["adjudication"] = "completed" if final is not None else "pending"
                if include_labels and final is not None:
                    image["adjudicated_labels"] = json.loads(final)
        images.append(image)
    counts = Counter(row["status"] for row in images)
    return {"reviewers": reviewers, "images": images, "iou": AGREEMENT_IOU,
            "adjudicator": review_job(conn, adjudication["batch"], "C") if adjudication else None,
            "counts": {state: counts[state] for state in ("pending", "agree", "disagree")}}
