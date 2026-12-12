"""Assign blank CVAT jobs and report manual annotation time."""

import random
import uuid
from datetime import datetime

from review_demo import cvat_workflow


OPERATION_FIELDS = ("added", "updated", "deleted")


TIMING_SESSIONS_DDL = """
CREATE TABLE IF NOT EXISTS timing_sessions (
  parent TEXT NOT NULL REFERENCES batches,
  batch TEXT NOT NULL UNIQUE REFERENCES batches,
  reviewer TEXT NOT NULL,
  method TEXT NOT NULL CHECK(method IN ('manual','review')),
  subset TEXT NOT NULL CHECK(subset IN ('1','2','3')),
  PRIMARY KEY(parent,reviewer,method)
);
"""


def schema(conn):
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        definition = conn.execute("SELECT sql FROM sqlite_master WHERE name='timing_sessions'").fetchone()
        if definition is None:
            conn.execute(TIMING_SESSIONS_DDL)
        elif "'3'" not in definition[0]:
            conn.execute("ALTER TABLE timing_sessions RENAME TO timing_sessions_legacy")
            conn.execute(TIMING_SESSIONS_DDL)
            conn.execute("INSERT INTO timing_sessions SELECT * FROM timing_sessions_legacy")
            conn.execute("DROP TABLE timing_sessions_legacy")


def plan(conn, parent, batch, config, reviewers):
    images = [r[0] for r in conn.execute("SELECT id FROM tasks WHERE batch=? ORDER BY rowid", (parent,))]
    group_count = len(reviewers)
    if len(images) < group_count:
        raise ValueError(f"Cần ít nhất {group_count} ảnh để chia {group_count} nhóm.")
    random.Random(f"timing:{parent}").shuffle(images)
    children = []
    for index, reviewer in enumerate(reviewers):
        subset = images[index::group_count]
        child = uuid.uuid4().hex
        conn.execute("INSERT INTO batches VALUES(?,?,?,?)",
                     (child, f'{batch["name"]} · Gán từ đầu · nhóm {index + 1}', batch["source"], batch["rate"]))
        conn.executemany("""
            INSERT INTO tasks(id,batch,name,image,mime,w,h,preds,gt,risk,flags,route,errors)
            SELECT ?,?,name,image,mime,w,h,'[]','null',risk,flags,'review','null'
            FROM tasks WHERE id=?
        """, [(f"{child}-{i:04d}", child, original) for i, original in enumerate(subset)])
        cvat_workflow.plan(conn, child, {**config, "users": [reviewer]})
        conn.execute("INSERT INTO timing_sessions VALUES(?,?,?,'manual',?)",
                     (parent, child, reviewer, str(index + 1)))
        children.append(child)
    return children


def _analytics_after_completion(job_updated, events_synced):
    if not job_updated or not events_synced:
        return False
    try:
        return datetime.fromisoformat(events_synced) >= datetime.fromisoformat(job_updated)
    except (TypeError, ValueError):
        return False


def status(conn, parent):
    sessions = conn.execute("""
        SELECT batch, reviewer, method, subset FROM timing_sessions
        WHERE parent=? AND method='manual' ORDER BY subset
    """, (parent,)).fetchall()
    if not sessions:
        return None
    entries = []
    for row in sessions:
        snapshot = cvat_workflow.status(conn, row["batch"])
        group = snapshot["groups"][0]
        jobs = snapshot["jobs"]
        first = jobs[0]
        completed = sum(j["returned"] for j in jobs)
        timed = {}
        edited = set()
        operations = None
        for job in jobs:
            for name, activity in job["activity"].items():
                if activity.get("milliseconds", 0):
                    timed[name] = timed.get(name, 0) + activity["milliseconds"]
                if any(activity.get(field, 0) for field in OPERATION_FIELDS):
                    edited.add(name)
                if name == row["reviewer"]:
                    if operations is None:
                        operations = dict.fromkeys(OPERATION_FIELDS, 0)
                    for field in OPERATION_FIELDS:
                        operations[field] += activity.get(field, 0)
        other_editors = edited - {row["reviewer"]}
        valid = (completed == len(jobs) and all(j["assignee"] == row["reviewer"] for j in jobs)
                 and _analytics_after_completion(first["updated"], group["events_synced"]))
        seconds = (timed[row["reviewer"]] / 1000
                   if valid and row["reviewer"] in timed and not other_editors else None)
        entries.append({
            "reviewer": row["reviewer"], "method": row["method"], "subset": row["subset"],
            "images": len(jobs), "completed": completed, "state": first["state"],
            "job_url": first["url"], "seconds": seconds,
            "synced": snapshot["synced"], "events_pending": bool(group["events_pending"]),
            "seconds_per_image": seconds / len(jobs) if seconds is not None else None,
            "operations": operations if valid else None,
            "error": snapshot["error"] or group["events_error"] or (
                "Analytics ghi nhận nhiều người làm trên job này." if other_editors else None),
        })
    images = sum(e["images"] for e in entries)
    seconds = sum(e["seconds"] for e in entries) if all(e["seconds"] is not None for e in entries) else None
    total = {"images": images, "completed": sum(e["completed"] for e in entries), "seconds": seconds,
             "seconds_per_image": seconds / images if seconds is not None else None}
    return {"sessions": entries, "totals": {"manual": total}}
