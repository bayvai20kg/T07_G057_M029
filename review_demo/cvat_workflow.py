"""Persist CVAT assignments and the last review/analytics snapshot in SQLite."""

import json
import logging
import threading
from collections import defaultdict
from contextlib import closing

from review_demo.cvat import Client, CvatError, now, settings, summarize_events

lock = threading.Lock()
logger = logging.getLogger(__name__)


def schema(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS cvat_batches (
      batch TEXT PRIMARY KEY REFERENCES batches, url TEXT, org TEXT, error TEXT, synced TEXT,
      task_mode INTEGER NOT NULL DEFAULT 0,
      seed_gt INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS cvat_groups (
      batch TEXT REFERENCES cvat_batches, member TEXT, task_id INTEGER, upload_request TEXT,
      seeded_at TEXT, ready INTEGER DEFAULT 0, events_request TEXT, events_synced TEXT, events_error TEXT,
      PRIMARY KEY(batch, member)
    );
    CREATE TABLE IF NOT EXISTS cvat_jobs (
      task TEXT PRIMARY KEY REFERENCES tasks, member TEXT, frame INTEGER, job_id INTEGER,
      stage TEXT, state TEXT, assignee TEXT, updated TEXT, labels TEXT, activity TEXT
    );
    CREATE TABLE IF NOT EXISTS cvat_gt_references (
      task TEXT PRIMARY KEY REFERENCES tasks,
      original TEXT NOT NULL UNIQUE REFERENCES tasks,
      labels_a TEXT NOT NULL,
      labels_b TEXT NOT NULL
    );
    """)
    columns = {column[1] for column in conn.execute("PRAGMA table_info(cvat_batches)")}
    if "task_mode" not in columns:
        conn.execute("ALTER TABLE cvat_batches ADD COLUMN task_mode INTEGER NOT NULL DEFAULT 0")
    if "seed_gt" not in columns:
        conn.execute("ALTER TABLE cvat_batches ADD COLUMN seed_gt INTEGER NOT NULL DEFAULT 0")


def plan(conn, bid, config, *, seed_gt=False):
    conn.execute("INSERT INTO cvat_batches(batch,url,org,task_mode,seed_gt) VALUES(?,?,?,?,?)",
                 (bid, config["url"], config["org"], bool(config["url"]), seed_gt))
    rows = conn.execute("""SELECT id FROM tasks WHERE batch=? AND route IN ('review','gt_check','spot')
                           ORDER BY CASE route WHEN 'review' THEN 0 WHEN 'gt_check' THEN 1 ELSE 2 END,
                           risk DESC, id""", (bid,))
    for index, row in enumerate(rows):
        member = config["users"][index % len(config["users"])]
        conn.execute("INSERT OR IGNORE INTO cvat_groups(batch,member) VALUES(?,?)", (bid, member))
        conn.execute("INSERT INTO cvat_jobs(task,member) VALUES(?,?)", (row["id"], member))
    if not config["url"]:
        stamp = now()
        conn.execute("UPDATE cvat_batches SET synced=? WHERE batch=?", (stamp, bid))
        conn.execute("UPDATE cvat_groups SET ready=1,events_synced=? WHERE batch=?", (stamp, bid))
        conn.execute("""UPDATE cvat_jobs SET job_id=rowid,assignee=member,stage='annotation',state='new'
                        WHERE task IN (SELECT id FROM tasks WHERE batch=?)""", (bid,))


def save_sample_review(conn, task, member, labels, seconds, operations, stamp):
    row = conn.execute("SELECT member,activity FROM cvat_jobs WHERE task=?", (task,)).fetchone()
    if not row or row["member"] != member:
        raise CvatError("Hãy lưu bằng tên thành viên được giao ảnh mẫu.")
    activity = json.loads(row["activity"] or "{}")
    totals = activity.setdefault(member, dict(milliseconds=0, added=0, updated=0, deleted=0))
    totals["milliseconds"] += seconds * 1000
    for name in operations:
        totals[name] += operations[name]
    conn.execute("""UPDATE cvat_jobs SET labels=?,state='completed',updated=?,activity=? WHERE task=?""",
                 (json.dumps(labels), stamp, json.dumps(activity), task))


def status(conn, bid):
    batch = conn.execute("SELECT * FROM cvat_batches WHERE batch=?", (bid,)).fetchone()
    if batch is None:
        return None
    result = dict(batch)
    result["practice"] = not bool(result["url"])
    result["task_mode"] = bool(result["task_mode"])
    config = settings()
    current_server = (result["url"], result["org"]) == (config["url"], config["org"])
    result["lite"] = current_server and config["lite"]
    link_url = config["link_url"] if current_server else result["url"]
    result["groups"] = [dict(r) for r in conn.execute("""
        SELECT member,task_id,ready,events_synced,events_error,
               events_request IS NOT NULL AS events_pending
        FROM cvat_groups WHERE batch=? ORDER BY rowid
    """, (bid,))]
    result["jobs"] = [dict(r) for r in conn.execute("""
        SELECT j.task,t.name,t.route,j.member,j.job_id,j.frame,j.stage,j.state,j.assignee,j.updated,
               j.labels IS NOT NULL AS returned,j.activity
        FROM cvat_jobs j JOIN tasks t ON t.id=j.task WHERE t.batch=? ORDER BY t.rowid
    """, (bid,))]
    task_ids = {group["member"]: group["task_id"] for group in result["groups"]}
    for job in result["jobs"]:
        job["activity"] = json.loads(job["activity"]) if job["activity"] else {}
        jid = job["job_id"]
        task_id = task_ids[job["member"]]
        job["task_id"] = task_id
        job["task_url"] = f"{link_url}/tasks/{task_id}" if task_id and not result["practice"] else None
        job["url"] = f'{job["task_url"]}/jobs/{jid}' if jid and job["task_url"] else None
    return result


def update_group(conn, group, **values):
    assignments = ",".join(f"{name}=?" for name in values)
    conn.execute(f"UPDATE cvat_groups SET {assignments} WHERE batch=? AND member=?",
                 (*values.values(), group["batch"], group["member"]))
    conn.commit()
    group.update(values)


def dispatch(conn, client, group, users, classes, original_labels, *, task_mode=False, seed_gt=False,
             reference_classes=()):
    member, bid = group["member"], group["batch"]
    rows = [dict(r) for r in conn.execute("""
        SELECT t.id,t.mime,t.image,t.preds,t.gt,r.labels_a,r.labels_b
        FROM tasks t JOIN cvat_jobs j ON j.task=t.id
        LEFT JOIN cvat_gt_references r ON r.task=t.id
        WHERE t.batch=? AND j.member=? ORDER BY t.rowid
    """, (bid, member))]
    task_id = group["task_id"]
    if task_id is None:
        task_id = client.create_task(f"M29 {bid} {member}", (*classes, *reference_classes),
                                     segment_size=len(rows) if task_mode else 1,
                                     assignee_id=users[member] if task_mode else None)
        update_group(conn, group, task_id=task_id)
    request = group["upload_request"]
    if not request and not group["seeded_at"]:
        task = client.json("GET", f"api/tasks/{task_id}")
        # CVAT omits size until images are attached to a newly created task.
        if not task.get("size"):
            request = client.upload(task_id, rows)
            update_group(conn, group, upload_request=request)
    if request and not group["seeded_at"] and not client.result(request):
        return
    jobs = client.assignments(task_id, rows)
    if not group["seeded_at"]:
        if seed_gt:
            for row in rows:
                row["gt"] = json.loads(row["gt"])
                if reference_classes:
                    for side, field in enumerate(("labels_a", "labels_b"), start=1):
                        row["gt"].extend({**box, "cls": box["cls"] + side * len(classes)}
                                         for box in json.loads(row[field]))
            labels_for_seed = lambda row: row["gt"]
        else:
            for row in rows:
                row["preds"] = json.loads(row["preds"])
            labels_for_seed = original_labels
        client.seed(task_id, jobs, client.label_ids(task_id, (*classes, *reference_classes)), labels_for_seed)
        update_group(conn, group, seeded_at=now())
    remote = client.jobs(task_id)
    for job_id in {job_id for _, _, job_id in jobs}:
        if (remote[job_id].get("assignee") or {}).get("id") != users[member]:
            client.json("PATCH", f"api/jobs/{job_id}", json={"assignee": users[member]})
    for row, frame, job_id in jobs:
        conn.execute("UPDATE cvat_jobs SET frame=?,job_id=? WHERE task=?", (frame, job_id, row["id"]))
    update_group(conn, group, ready=1)


def pull_labels(conn, client, group, classes, validate_boxes, fresh, *, reference_classes=()):
    task_id = group["task_id"]
    remote = client.jobs(task_id)
    if client.json("GET", f"api/tasks/{task_id}/data/meta").get("deleted_frames"):
        raise CvatError("Task CVAT có frame bị xóa. Kiểm tra lại trên CVAT trước khi xuất nhãn.")
    rows = list(conn.execute("""
        SELECT j.*,t.w,t.h FROM cvat_jobs j JOIN tasks t ON j.task=t.id
        WHERE t.batch=? AND j.member=? ORDER BY j.frame
    """, (group["batch"], group["member"])))
    label_ids = None
    changes = []
    by_job = defaultdict(list)
    for row in rows:
        by_job[row["job_id"]].append(row)
    for job_id, job_rows in by_job.items():
        job = remote.get(job_id)
        frames = {row["frame"] for row in job_rows}
        if not job or set(range(job["start_frame"], job["stop_frame"] + 1)) != frames:
            raise CvatError(f"Job {job_id} đã đổi hoặc không còn trên CVAT.")
        stage, state, updated = job["stage"], job["state"], job.get("updated_date")
        raw = None
        if state == "completed" and (fresh or updated is None or
                                     any(row["labels"] is None or updated != row["updated"] for row in job_rows)):
            if label_ids is None:
                label_ids = client.label_ids(task_id, (*classes, *reference_classes))
            options = {"reference_label_ids": label_ids[len(classes):]} if reference_classes else {}
            raw = client.completed_labels(job_id, frames, label_ids[:len(classes)], **options)
        assignee = (job.get("assignee") or {}).get("username")
        for row in job_rows:
            labels = row["labels"] if state == "completed" else None
            if raw is not None:
                try:
                    labels = json.dumps(validate_boxes(raw[row["frame"]], row["w"], row["h"]))
                except (TypeError, ValueError, KeyError) as exc:
                    raise CvatError(f"Job {job_id} có tọa độ box không hợp lệ.") from exc
            changes.append((stage, state, assignee, updated, labels, row["task"]))
    conn.executemany("""UPDATE cvat_jobs SET stage=?,state=?,assignee=?,updated=?,labels=?
                        WHERE task=?""", changes)
    conn.commit()
    # Associate job totals with its first frame only to avoid counting them once per image.
    return {job_id: job_rows[0]["task"] for job_id, job_rows in by_job.items()}


def pull_events(conn, client, group, jobs):
    request = group["events_request"]
    try:
        if not request:
            request = client.start_events(group["task_id"], group["seeded_at"])
            update_group(conn, group, events_request=request, events_error=None)
            return
        by_job = request.startswith("job/")
        result = client.result(request.removeprefix("job/"))
        if not result:
            return
        if not result.get("result_url"):
            raise CvatError("CVAT không trả đường dẫn tới CSV sự kiện.")
        data = client.request("GET", result["result_url"]).content.decode("utf-8-sig")
        activity = summarize_events(data, jobs, group["seeded_at"],
                                    task_id=None if by_job else group["task_id"])
        fallback_job = None
        for jid, tid in jobs.items():
            entries = activity[jid]
            if len(jobs) == 1:
                previous = conn.execute("SELECT activity FROM cvat_jobs WHERE task=?", (tid,)).fetchone()[0]
                previous = json.loads(previous) if previous else {}
                if by_job:
                    for actor, stats in entries.items():
                        if stats["milliseconds"] is not None:
                            observed = previous.setdefault(actor, dict(milliseconds=None, added=0, updated=0, deleted=0))
                            if actor == group["member"] or observed["milliseconds"] is None:
                                observed["milliseconds"] = stats["milliseconds"]
                    entries = previous
                elif entries.get(group["member"], {}).get("milliseconds") is None:
                    fallback_job = jid
                    for actor, stats in previous.items():
                        if stats["milliseconds"] is not None:
                            observed = entries[actor]
                            if observed["milliseconds"] is None:
                                observed["milliseconds"] = stats["milliseconds"]
            conn.execute("UPDATE cvat_jobs SET activity=? WHERE task=?", (json.dumps(entries), tid))
        next_request = None
        if fallback_job is not None:
            next_request = "job/" + client.start_events(group["task_id"], group["seeded_at"], job_id=fallback_job)
        update_group(conn, group, events_request=next_request, events_synced=now(), events_error=None)
    except (CvatError, UnicodeError, ValueError) as exc:
        update_group(conn, group, events_request=None, events_error=f"Chưa đồng bộ analytics. {exc}")


def sync(db, bid, classes, original_labels, validate_boxes, *, fresh=False, wait=False):
    """Run one sync step. Fresh export checks completed state again without writing to CVAT."""
    if not lock.acquire(blocking=fresh or wait):
        return
    try:
        with closing(db()) as conn:
            batch = conn.execute("SELECT * FROM cvat_batches WHERE batch=?", (bid,)).fetchone()
            if not batch:
                return
            groups = [dict(row) for row in conn.execute("SELECT * FROM cvat_groups WHERE batch=?", (bid,))]
            if not groups:
                return
            config = settings()
            references = conn.execute("""
                SELECT 1 FROM cvat_gt_references r JOIN tasks t ON t.id=r.task
                WHERE t.batch=? LIMIT 1
            """, (bid,)).fetchone()
            reference_classes = tuple(f"{side} - {name}" for side in ("A", "B") for name in classes) if references else ()
            try:
                if not config["enabled"] or (config["url"], config["org"]) != (batch["url"], batch["org"]):
                    raise CvatError("Cần kết nối lại đúng địa chỉ và Organization CVAT của lô này.")
                with Client(config) as client:
                    errors = []
                    for group in groups:
                        try:
                            if not group["ready"] and not fresh:
                                users = client.users([group["member"]])
                                dispatch(conn, client, group, users, classes, original_labels,
                                         task_mode=bool(batch["task_mode"]), seed_gt=bool(batch["seed_gt"]),
                                         reference_classes=reference_classes)
                            if group["ready"]:
                                jobs = pull_labels(conn, client, group, classes, validate_boxes, fresh,
                                                   reference_classes=reference_classes)
                                if not fresh and not config["lite"]:
                                    pull_events(conn, client, group, jobs)
                        except CvatError as exc:
                            conn.rollback()
                            errors.append(f'{group["member"]}: {exc}')
                    if errors:
                        raise CvatError(" ".join(errors))
                    conn.execute("UPDATE cvat_batches SET error=NULL,synced=? WHERE batch=?", (now(), bid))
                    conn.commit()
            except (CvatError, KeyError, TypeError, ValueError) as exc:
                conn.rollback()
                if not isinstance(exc, CvatError):
                    logger.exception("Unexpected CVAT response for batch %s", bid)
                    exc = CvatError("Phản hồi CVAT thiếu dữ liệu cần thiết. Kiểm tra phiên bản CVAT.")
                conn.execute("UPDATE cvat_batches SET error=? WHERE batch=?", (str(exc), bid))
                conn.commit()
                if fresh:
                    raise exc
    finally:
        lock.release()
