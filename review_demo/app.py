"""Local BDD100K review workspace. Run from the repository root with python -m review_demo.app."""
import base64
import csv
import hashlib
import io
import json
import math
import os
import random
import sqlite3
import threading
import uuid
import zipfile
from contextlib import asynccontextmanager, closing
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from PIL import Image

from scripts.review_policy import CLASSES, match_predictions, score_image
from review_demo import cvat_workflow, gt_cross, sample, timing_study
from review_demo.cvat import Client, CvatError, settings as cvat_settings

ROOT = Path(__file__).resolve().parents[1]
WEB = Path(__file__).parent / "web"
MAX_BATCH_IMAGES = 150
CAL = json.loads((ROOT / "results/calib/calibration_summary_platt.json").read_text(encoding="utf-8"))
PROVENANCE = CAL.get("prediction_provenance", {})
IS_SESSION4 = PROVENANCE.get("checkpoint") == "stage5-session.4"
if (CAL.get("policy_version") != "expected_error_nonnegative_ls_calib_v1"
        or not (IS_SESSION4 or PROVENANCE.get("epoch") == 11)):
    raise RuntimeError("Cần calibration_summary_platt.json của Stage 5 epoch 11 hoặc session.4.")
STATE_FOLDER = "stage5_session4" if IS_SESSION4 else "stage5_epoch11"
STATE = Path(os.environ.get("M29_DEMO_STATE", ROOT / "review_demo" / ".local" / STATE_FOLDER))
DEFAULT_WEIGHTS = ROOT / ("models/weights/best.pt" if IS_SESSION4 else "models/stage5_epoch11_best.pt")
TAU = CAL["cutoffs_final_from_calib"]["0.4"]["C_platt_5flags"]
LOCK = threading.Lock()


def poll_cvat(stop):
    while not stop.is_set():
        with closing(db()) as conn:
            batches = [row[0] for row in conn.execute("""
                SELECT DISTINCT g.batch FROM cvat_groups g JOIN cvat_batches b ON b.batch=g.batch
                WHERE b.url<>'' AND NOT EXISTS (
                    SELECT 1 FROM timing_sessions s WHERE s.batch=g.batch AND s.method='review'
                ) ORDER BY g.batch""")]
        for bid in batches:
            if stop.is_set():
                return
            sync_cvat(bid)
        stop.wait(30)


@asynccontextmanager
async def lifespan(_app):
    initialize()
    stop = threading.Event()
    worker = threading.Thread(target=poll_cvat, args=(stop,), daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()


app = FastAPI(title="M29 Review", docs_url=None, redoc_url=None, lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])


def db():
    STATE.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(STATE / "review.sqlite", timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def schema(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, name TEXT, source TEXT, rate INTEGER);
    CREATE TABLE IF NOT EXISTS deleted_defaults (id TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, batch TEXT REFERENCES batches, name TEXT,
      image BLOB, mime TEXT, w INTEGER, h INTEGER, preds TEXT, gt TEXT, risk REAL, flags TEXT,
      route TEXT, errors TEXT, labels TEXT, reviewer TEXT, seconds INTEGER, saved TEXT, revision INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS events (task TEXT REFERENCES tasks, revision INTEGER, reviewer TEXT,
      saved TEXT, seconds INTEGER, changed INTEGER, counts TEXT, labels TEXT, PRIMARY KEY(task, revision));
    """)
    cvat_workflow.schema(conn)
    gt_cross.schema(conn)
    timing_study.schema(conn)


def insert_batch(conn, bid, name, source, rate, items):
    conn.execute("INSERT INTO batches VALUES(?,?,?,?)", (bid, name, source, rate))
    without_gt = []
    for index, (name, data, mime, w, h, preds, gt) in enumerate(items):
        policy = score_image(preds, "bdd100k", CAL["platt_T_star"], CAL["platt_b_star"], CAL["risk_model"])
        risk = policy["C_platt_5flags"]
        tid = f"{bid}-{index}"
        errors = match_predictions(preds, gt)[0] if gt is not None else None
        route = "auto"
        if risk >= TAU:
            route = "review"
        elif gt is None:
            without_gt.append(tid)
        elif errors["total"]:
            route = "gt_check"
        conn.execute("""INSERT INTO tasks(id,batch,name,image,mime,w,h,preds,gt,risk,flags,route,errors)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (tid, bid, name, data, mime, w, h, json.dumps(preds),
          json.dumps(gt), risk, json.dumps(policy["flags"]), route, json.dumps(errors)))
    if without_gt:
        count = math.ceil(len(without_gt) * rate / 100)
        sample = random.Random(bid).sample(without_gt, count)
        conn.executemany("UPDATE tasks SET route='spot' WHERE id=?", [(tid,) for tid in sample])


def initialize():
    with closing(db()) as conn, conn:
        conn.execute("PRAGMA journal_mode=WAL")
        schema(conn)
        if not conn.execute("""
            SELECT 1 FROM batches WHERE source='sample'
            UNION ALL SELECT 1 FROM deleted_defaults WHERE id='sample'
        """).fetchone():
            insert_batch(conn, "sample", "DEMO · 20 ảnh mẫu", "sample", 15, sample.items())
        if conn.execute("""
            SELECT 1 FROM batches WHERE id='pilot' OR id LIKE 'pilot-gt-715-%'
            UNION ALL SELECT 1 FROM deleted_defaults WHERE id='pilot'
        """).fetchone():
            return
        cache_path = ROOT / "results/pilot/pilot_cache.json"
        if not cache_path.is_file():
            return
        cache = json.loads(cache_path.read_bytes())
        items = []
        available = [r for r in cache if r["domain"] == "bdd100k"
                     and (ROOT / "dataset/pilot" / r["rel_path"]).is_file()]
        for r in random.Random(42).sample(available, min(48, len(available))):
            path = ROOT / "dataset/pilot" / r["rel_path"]
            with Image.open(path) as im:
                w, h = im.size
            items.append((path.name, path.read_bytes(), "image/jpeg", w, h, r["preds"], r["gt"]))
        if items:
            insert_batch(conn, "pilot", "PILOT · BDD100K", "pilot", 15, items)


@app.get("/api/batches")
def batches():
    with closing(db()) as conn:
        config = cvat_settings()
        return {"batches": [dict(r) for r in conn.execute("""
                    SELECT b.*, COALESCE(c.url<>'',0) AS cvat, COALESCE(c.url='',0) AS practice,
                           (g.parent IS NOT NULL) AS gt_cross,
                           EXISTS(SELECT 1 FROM timing_sessions m WHERE m.parent=b.id) AS timing
                    FROM batches b LEFT JOIN cvat_batches c ON c.batch=b.id
                    LEFT JOIN gt_cross_runs g ON g.parent=b.id
                    WHERE NOT EXISTS (SELECT 1 FROM gt_cross_runs x WHERE b.id IN (x.batch_a,x.batch_b))
                      AND NOT EXISTS (SELECT 1 FROM gt_cross_adjudications x WHERE x.batch=b.id)
                      AND NOT EXISTS (SELECT 1 FROM timing_sessions m WHERE m.batch=b.id)
                    ORDER BY b.rowid
                """)], "classes": CLASSES, "tau": TAU, "max_batch_images": MAX_BATCH_IMAGES,
                "cvat": {"enabled": config["enabled"], "users": config["users"],
                         "url": config["url"] if config["enabled"] else None, "org": config["org"],
                         "link_url": config["link_url"] if config["enabled"] else None, "lite": config["lite"],
                         "gt_cross_available": bool(config["enabled"] and config["org"]),
                         "timing_available": bool(config["enabled"] and config["org"] and not config["lite"])}}


@app.delete("/api/batches/{bid}")
def delete_batch(bid: str):
    # Serialize deletion with CVAT sync so an in-flight dispatch can finish before cleanup.
    with cvat_workflow.lock, closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM batches WHERE id=?", (bid,)).fetchone():
            raise HTTPException(404, "Không tìm thấy lô ảnh.")
        if conn.execute("""
            SELECT 1 FROM gt_cross_runs WHERE ? IN (batch_a, batch_b)
            UNION ALL SELECT 1 FROM gt_cross_adjudications WHERE batch=?
            UNION ALL SELECT 1 FROM timing_sessions WHERE batch=?
        """, (bid, bid, bid)).fetchone():
            raise HTTPException(409, "Chọn lô chính để xóa lượt được tạo từ lô đó.")

        children = conn.execute("""
            SELECT batch_a FROM gt_cross_runs WHERE parent=?
            UNION SELECT batch_b FROM gt_cross_runs WHERE parent=?
            UNION SELECT batch FROM gt_cross_adjudications WHERE parent=?
            UNION SELECT batch FROM timing_sessions WHERE parent=?
        """, (bid, bid, bid, bid))
        batch_ids = (bid, *(row[0] for row in children))
        slots = ",".join("?" for _ in batch_ids)
        image_ids = f"SELECT id FROM tasks WHERE batch IN ({slots})"

        conn.execute("DELETE FROM gt_cross_images WHERE original IN (SELECT id FROM tasks WHERE batch=?)", (bid,))
        conn.execute("DELETE FROM gt_cross_adjudications WHERE parent=?", (bid,))
        conn.execute("DELETE FROM gt_cross_runs WHERE parent=?", (bid,))
        conn.execute("DELETE FROM timing_sessions WHERE parent=?", (bid,))
        for table in ("events", "cvat_jobs", "cvat_gt_references"):
            conn.execute(f"DELETE FROM {table} WHERE task IN ({image_ids})", batch_ids)
        for table in ("cvat_groups", "cvat_batches", "tasks"):
            conn.execute(f"DELETE FROM {table} WHERE batch IN ({slots})", batch_ids)
        conn.execute(f"DELETE FROM batches WHERE id IN ({slots})", batch_ids)

        if bid == "sample":
            conn.execute("INSERT OR IGNORE INTO deleted_defaults VALUES ('sample')")
        elif bid == "pilot" or bid.startswith("pilot-gt-715-"):
            conn.execute("INSERT OR IGNORE INTO deleted_defaults VALUES ('pilot')")
    return {"id": bid}


def public_task(row):
    item = dict(row)
    for key in ("preds", "gt", "flags", "errors", "labels"):
        if item[key] is not None:
            item[key] = json.loads(item[key])
    return item


def timing_children(conn, bid):
    return [row["batch"] for row in conn.execute(
        "SELECT batch FROM timing_sessions WHERE parent=? AND method='manual' ORDER BY subset",
        (bid,),
    )]


def timing_cvat_snapshot(conn, bid, children):
    snapshots = [s for s in (cvat_workflow.status(conn, child) for child in children) if s]
    if not snapshots:
        return None
    routes_by_name = {
        row["name"]: row["route"]
        for row in conn.execute("SELECT name, route FROM tasks WHERE batch=?", (bid,))
    }
    return {
        "practice": all(s["practice"] for s in snapshots),
        "lite": any(s["lite"] for s in snapshots),
        "task_mode": any(s["task_mode"] for s in snapshots),
        "groups": [group for s in snapshots for group in s["groups"]],
        "jobs": [{**job, "route": routes_by_name.get(job["name"], job["route"])}
                 for s in snapshots for job in s["jobs"]],
    }


@app.get("/api/batches/{bid}/tasks")
def tasks(bid: str):
    with closing(db()) as conn:
        rows = conn.execute("""SELECT t.id,t.name,t.w,t.h,t.preds,t.gt,t.risk,t.flags,t.route,t.errors,
                            COALESCE(j.labels,t.labels) AS labels,COALESCE(j.assignee,t.reviewer) AS reviewer,
                            t.seconds,CASE WHEN j.labels IS NOT NULL THEN j.updated ELSE t.saved END AS saved,
                            t.revision,j.job_id,j.state AS cvat_state,j.member AS assigned_member
                            FROM tasks t LEFT JOIN cvat_jobs j ON j.task=t.id
                            WHERE t.batch=? ORDER BY t.rowid""", (bid,))
        result = {row["id"]: public_task(row) for row in rows}
        children = timing_children(conn, bid)
        if children:
            by_name = {r["name"]: r for r in result.values()}
            slots = ",".join("?" for _ in children)
            for child in conn.execute(f"""
                SELECT t.name, j.labels, j.assignee, j.updated, j.job_id, j.state, j.member
                FROM tasks t JOIN cvat_jobs j ON j.task=t.id
                WHERE t.batch IN ({slots})
            """, children):
                target = by_name.get(child["name"])
                if not target:
                    continue
                target["labels"] = json.loads(child["labels"]) if child["labels"] is not None else None
                target["reviewer"] = child["assignee"] or child["member"]
                target["saved"] = child["updated"] if child["labels"] is not None else None
                target["job_id"] = child["job_id"]
                target["cvat_state"] = child["state"]
                target["assigned_member"] = child["member"]
        for r in result.values():
            r["history"] = []
        for event in conn.execute("""SELECT e.* FROM events e JOIN tasks t ON t.id=e.task
                                      WHERE t.batch=? ORDER BY e.revision""", (bid,)):
            entry = dict(event)
            entry["counts"] = json.loads(entry["counts"])
            entry["labels"] = json.loads(entry["labels"])
            result[entry["task"]]["history"].append(entry)
        return list(result.values())


@app.get("/api/images/{tid}")
def get_image(tid: str):
    with closing(db()) as conn:
        row = conn.execute("SELECT mime,image FROM tasks WHERE id=?", (tid,)).fetchone()
    if not row:
        raise HTTPException(404, "Không tìm thấy ảnh")
    return Response(row["image"], media_type=row["mime"], headers={"Cache-Control": "private, max-age=86400"})


def validate_boxes(boxes, w, h, pred=False):
    if not isinstance(boxes, list) or len(boxes) > 3000:
        raise ValueError("Danh sách box không hợp lệ")
    result = []
    for b in boxes:
        cls, coords = b["cls"], b["box"]
        if type(cls) is not int or not 0 <= cls < len(CLASSES) or len(coords) != 4:
            raise ValueError("Sai lớp hoặc tọa độ box")
        x, y, X, Y = map(float, coords)
        if not (0 <= x < X <= w and 0 <= y < Y <= h):
            raise ValueError("Box nằm ngoài ảnh hoặc có kích thước bằng 0")
        box = {"cls": cls, "box": [x, y, X, Y]}
        if pred:
            confidence = float(b["conf"])
            if not 0 <= confidence <= 1:
                raise ValueError("Confidence phải nằm trong [0,1]")
            box["conf"] = confidence
        result.append(box)
    return result


@app.put("/api/tasks/{tid}")
def save(tid: str, body: dict):
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        if not row:
            raise HTTPException(404, "Không tìm thấy ảnh")
        assignment = conn.execute("SELECT url FROM cvat_batches WHERE batch=?", (row["batch"],)).fetchone()
        if conn.execute("SELECT 1 FROM gt_cross_runs WHERE parent=?", (row["batch"],)).fetchone():
            raise HTTPException(409, "Lô này đang kiểm tra GT chéo trên CVAT.")
        if conn.execute("SELECT 1 FROM timing_sessions WHERE parent=?", (row["batch"],)).fetchone():
            raise HTTPException(409, "Lô này đang được đo thời gian trên CVAT.")
        if assignment and assignment["url"]:
            raise HTTPException(409, "Lô này nhận kết quả review từ CVAT.")
        try:
            reviewer = body["reviewer"].strip()
            seconds, revision = int(body["seconds"]), int(body["revision"])
            if not reviewer or len(reviewer) > 80 or not 0 <= seconds <= 86400:
                raise ValueError("Kiểm tra tên người chấm và thời gian")
            labels = validate_boxes(body["labels"], row["w"], row["h"])
        except (KeyError, AttributeError, TypeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        saved = datetime.now(timezone.utc).isoformat()
        if assignment:
            operations = body.get("operations", {})
            if not isinstance(operations, dict):
                raise HTTPException(422, "Số thao tác phải là số nguyên không âm.")
            counts_ops = {k: operations.get(k, 0) for k in ("added", "updated", "deleted")}
            if any(type(v) is not int or not 0 <= v <= 10000 for v in counts_ops.values()):
                raise HTTPException(422, "Số thao tác phải là số nguyên không âm.")
            try:
                cvat_workflow.save_sample_review(conn, tid, reviewer, labels, seconds, counts_ops, saved)
            except CvatError as exc:
                raise HTTPException(409, str(exc)) from exc
        cur = conn.execute("""UPDATE tasks SET labels=?,reviewer=?,seconds=?,saved=?,revision=revision+1
            WHERE id=? AND revision=?""", (json.dumps(labels), reviewer, seconds,
            saved, tid, revision))
        if not cur.rowcount:
            raise HTTPException(409, "Ảnh đã được cập nhật ở cửa sổ khác. Hãy tải lại trang.")
        preds = json.loads(row["preds"])
        counts = match_predictions(preds, labels)[0]
        changed = original_labels({"preds": preds}) != labels
        conn.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?)",
                     (tid, revision+1, reviewer, saved, seconds, changed, json.dumps(counts), json.dumps(labels)))
    return {"ok": True}


@lru_cache(maxsize=1)
def detector():
    weights = Path(os.environ.get("M29_MODEL_WEIGHTS", DEFAULT_WEIGHTS))
    if not weights.is_file():
        raise HTTPException(422, "Không có checkpoint YOLO. Hãy nạp manifest có preds cho từng ảnh.")
    with weights.open("rb") as model_file:
        digest = hashlib.file_digest(model_file, "sha256").hexdigest()
    if digest != PROVENANCE["weights_sha256"]:
        raise HTTPException(422, "Checkpoint YOLO không khớp với bản CALIB đang dùng.")
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise HTTPException(422, "Cần cài ultralytics để sinh prelabel từ checkpoint YOLO.") from exc
    return YOLO(str(weights))


def sync_cvat(bid, *, fresh=False, wait=False):
    cvat_workflow.sync(db, bid, CLASSES, original_labels, validate_boxes, fresh=fresh, wait=wait)


@app.get("/api/batches/{bid}/cvat")
def cvat_status(bid: str):
    with closing(db()) as conn:
        return cvat_workflow.status(conn, bid)


@app.post("/api/batches/{bid}/cvat/sync", status_code=202)
def cvat_sync(bid: str, background: BackgroundTasks, wait: bool = False):
    status = cvat_status(bid)
    if not status or status["practice"]:
        raise HTTPException(404, "Lô này chưa giao lên CVAT.")
    if wait:
        sync_cvat(bid, wait=True)
        return JSONResponse(cvat_status(bid))
    background.add_task(sync_cvat, bid)
    return {"queued": True}


@app.post("/api/demo/sample")
def new_sample(body: dict):
    rate = body.get("rate", 15)
    if type(rate) is not int or not 10 <= rate <= 20:
        raise HTTPException(422, "Chọn tỷ lệ từ 10 đến 20%.")
    bid = uuid.uuid4().hex
    with closing(db()) as conn, conn:
        insert_batch(conn, bid, "DEMO · " + bid[:6] + f" · {rate}%", "sample", rate, sample.items())
    return {"id": bid}


@app.post("/api/cvat/check")
def check_cvat():
    config = cvat_settings()
    if not config["enabled"]:
        raise HTTPException(409, "Thiếu cấu hình hoặc Personal Access Token của CVAT.")
    try:
        with Client(config) as client:
            if config["lite"]:
                return {"users": client.reviewers()}
            client.users(config["users"])
    except (CvatError, KeyError, TypeError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"users": config["users"]}


def dispatch_settings(reviewers):
    config = cvat_settings()
    if not config["enabled"]:
        raise HTTPException(409, "Thiếu cấu hình hoặc Personal Access Token của CVAT.")
    if not config["lite"]:
        return config
    if reviewers is not None and (not isinstance(reviewers, list)
                                  or not all(isinstance(name, str) for name in reviewers)):
        raise HTTPException(422, "Danh sách người review không hợp lệ.")
    available = check_cvat()["users"]
    selected = available if reviewers is None else list(dict.fromkeys(reviewers))
    if not selected or not set(selected).issubset(available):
        raise HTTPException(422, "Chọn ít nhất một Worker đang hoạt động trong Organization CVAT.")
    return {**config, "users": selected}


def gt_worker_names(config):
    if not config["enabled"] or not config["org"]:
        raise HTTPException(409, "Cấu hình CVAT và Organization trước khi giao việc.")
    try:
        with Client(config) as client:
            return client.reviewers()
    except (CvatError, KeyError, TypeError) as exc:
        raise HTTPException(409, "Không tải được danh sách Worker của Organization CVAT.") from exc


@app.get("/api/cvat/gt-reviewers")
def gt_reviewers():
    return {"reviewers": gt_worker_names(cvat_settings())}


@app.post("/api/batches/{bid}/timing", status_code=202)
@app.post("/api/batches/{bid}/timing/manual", status_code=202)
def create_timing(bid: str, body: dict, background: BackgroundTasks):
    config = cvat_settings()
    if config["lite"]:
        raise HTTPException(409, "Đo thời gian cần CVAT Analytics. Chạy demo kết nối máy host có Analytics.")
    reviewers = body.get("reviewers")
    if (not isinstance(reviewers, list) or len(reviewers) not in (2, 3)
            or not all(isinstance(name, str) and name for name in reviewers)
            or len(set(reviewers)) != len(reviewers)):
        raise HTTPException(422, "Chọn hai hoặc ba Worker khác nhau để đo thời gian.")
    if not set(reviewers).issubset(gt_worker_names(config)):
        raise HTTPException(422, "Người được chọn phải là Worker đang hoạt động trong Organization.")
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        batch = conn.execute("SELECT * FROM batches WHERE id=?", (bid,)).fetchone()
        if not batch:
            raise HTTPException(404, "Không tìm thấy lô ảnh.")
        if (conn.execute("SELECT 1 FROM timing_sessions WHERE parent=? OR batch=?", (bid, bid)).fetchone()
                or conn.execute("SELECT 1 FROM cvat_batches WHERE batch=?", (bid,)).fetchone()
                or conn.execute("SELECT 1 FROM gt_cross_runs WHERE parent=?", (bid,)).fetchone()
                or conn.execute("SELECT 1 FROM tasks WHERE batch=? AND labels IS NOT NULL", (bid,)).fetchone()):
            raise HTTPException(409, "Dùng lô chưa giao và chưa review để bắt đầu đo thời gian.")
        try:
            children = timing_study.plan(conn, bid, batch, config, reviewers)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    for child in children:
        background.add_task(sync_cvat, child)
    return {"id": bid}


@app.get("/api/batches/{bid}/timing")
def timing_status(bid: str):
    with closing(db()) as conn:
        result = timing_study.status(conn, bid)
    if not result:
        raise HTTPException(404, "Lô chưa được giao để đo thời gian.")
    return result


@app.post("/api/batches/{bid}/timing/sync", status_code=202)
def sync_timing(bid: str, background: BackgroundTasks, wait: bool = False):
    with closing(db()) as conn:
        children = conn.execute("SELECT batch FROM timing_sessions WHERE parent=? AND method='manual'", (bid,)).fetchall()
    if not children:
        raise HTTPException(404, "Lô chưa được giao để đo thời gian.")
    if wait:
        for child in children:
            sync_cvat(child["batch"], wait=True)
        return JSONResponse(timing_status(bid))
    for child in children:
        background.add_task(sync_cvat, child["batch"])
    return {"queued": True}


def _cvat_timing_entry(snapshot, member, method, subset):
    jobs = [job for job in snapshot["jobs"] if job["member"] == member]
    if not jobs:
        return None
    completed = sum(job["returned"] for job in jobs)
    assignee = next((job["assignee"] for job in jobs if job["assignee"]), None)
    actor = member
    if all(member not in job["activity"] for job in jobs) and assignee:
        actor = assignee
    milliseconds = None
    operations = None
    for job in jobs:
        activity = job["activity"].get(actor)
        if not activity:
            continue
        ms = activity.get("milliseconds")
        if ms is not None:
            milliseconds = (milliseconds or 0) + ms
        if operations is None:
            operations = dict.fromkeys(timing_study.OPERATION_FIELDS, 0)
        for field in timing_study.OPERATION_FIELDS:
            operations[field] += activity.get(field, 0)
    seconds = milliseconds / 1000 if milliseconds is not None else None
    return {
        "reviewer": actor,
        "method": method,
        "subset": subset,
        "images": len(jobs),
        "completed": completed,
        "seconds": seconds,
        "seconds_per_image": seconds / completed if seconds is not None and completed else None,
        "job_url": next((job["url"] for job in jobs if job["url"]), None),
        "operations": operations,
    }


def batch_timing_sessions(conn, bid):
    if not conn.execute("SELECT 1 FROM batches WHERE id=?", (bid,)).fetchone():
        raise HTTPException(404, "Không tìm thấy dữ liệu")
    manual = timing_study.status(conn, bid)
    if manual:
        return manual["sessions"], "timing-manual.csv"
    snapshot = cvat_workflow.status(conn, bid)
    if snapshot:
        method = "sample" if snapshot["practice"] else "review"
        entries = [
            entry for index, group in enumerate(snapshot["groups"], start=1)
            if (entry := _cvat_timing_entry(snapshot, group["member"], method, str(index)))
        ]
        return entries, "timing-review.csv"
    run = conn.execute("SELECT batch_a, batch_b FROM gt_cross_runs WHERE parent=?", (bid,)).fetchone()
    if run:
        adj = conn.execute("SELECT batch FROM gt_cross_adjudications WHERE parent=?", (bid,)).fetchone()
        sides = [("A", run["batch_a"]), ("B", run["batch_b"])]
        if adj:
            sides.append(("C", adj["batch"]))
        entries = []
        for side, child in sides:
            child_snapshot = cvat_workflow.status(conn, child)
            if child_snapshot and child_snapshot["groups"]:
                entry = _cvat_timing_entry(child_snapshot, child_snapshot["groups"][0]["member"], "gt_cross", side)
                if entry:
                    entries.append(entry)
        return entries, "timing-gt-cross.csv"
    total_images = conn.execute("SELECT COUNT(*) FROM tasks WHERE batch=?", (bid,)).fetchone()[0]
    entries = []
    for row in conn.execute("""
        SELECT e.reviewer, COUNT(DISTINCT e.task) AS completed, SUM(e.seconds) AS seconds
        FROM events e JOIN tasks t ON t.id=e.task
        WHERE t.batch=?
        GROUP BY e.reviewer
        ORDER BY MIN(e.rowid)
    """, (bid,)):
        completed = row["completed"]
        seconds = float(row["seconds"]) if row["seconds"] is not None else None
        entries.append({
            "reviewer": row["reviewer"],
            "method": "local",
            "subset": "",
            "images": total_images,
            "completed": completed,
            "seconds": seconds,
            "seconds_per_image": seconds / completed if seconds is not None and completed else None,
            "job_url": None,
            "operations": None,
        })
    return entries, "timing-local.csv"


@app.get("/api/batches/{bid}/timing/export")
@app.get("/api/batches/{bid}/export/timing")
def export_timing(bid: str):
    with closing(db()) as conn:
        sessions, filename = batch_timing_sessions(conn, bid)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    fields = ("reviewer", "method", "subset", "images", "completed", "seconds", "seconds_per_image", "job_url")
    writer.writerow([*fields, *(f"boxes_{key}" for key in timing_study.OPERATION_FIELDS)])
    for session in sessions:
        operations = session["operations"] or {}
        writer.writerow(csv_cells([*(session[key] for key in fields),
                                   *(operations.get(key) for key in timing_study.OPERATION_FIELDS)]))
    return csv_response(output, filename=filename)


@app.post("/api/batches/{bid}/gt-cross", status_code=202)
def create_gt_cross(bid: str, body: dict, background: BackgroundTasks):
    reviewers = body.get("reviewers")
    if (not isinstance(reviewers, list) or len(reviewers) != 2
            or not all(isinstance(name, str) and name for name in reviewers)
            or reviewers[0] == reviewers[1]):
        raise HTTPException(422, "Chọn hai Worker khác nhau cho lượt A và B.")
    config = cvat_settings()
    if not set(reviewers).issubset(gt_worker_names(config)):
        raise HTTPException(422, "A và B phải là Worker đang hoạt động trong cùng Organization.")
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        batch = conn.execute("SELECT * FROM batches WHERE id=?", (bid,)).fetchone()
        if not batch:
            raise HTTPException(404, "Không tìm thấy lô ảnh.")
        if (conn.execute("SELECT 1 FROM gt_cross_runs WHERE parent=?", (bid,)).fetchone()
                or conn.execute("SELECT 1 FROM timing_sessions WHERE parent=?", (bid,)).fetchone()
                or conn.execute("SELECT 1 FROM cvat_batches WHERE batch=?", (bid,)).fetchone()
                or conn.execute("SELECT 1 FROM tasks WHERE batch=? AND labels IS NOT NULL", (bid,)).fetchone()):
            raise HTTPException(409, "Lô đã được giao hoặc có nhãn review. Dùng một lô mới để kiểm tra độc lập.")
        try:
            children = gt_cross.plan(conn, bid, batch, config, reviewers)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    for child in children:
        background.add_task(sync_cvat, child)
    return {"id": bid}


@app.get("/api/batches/{bid}/gt-cross")
def gt_cross_status(bid: str):
    with closing(db()) as conn:
        result = gt_cross.status(conn, bid)
    if not result:
        raise HTTPException(404, "Lô chưa được chia GT chéo.")
    return result


@app.post("/api/batches/{bid}/gt-cross/sync", status_code=202)
def sync_gt_cross(bid: str, background: BackgroundTasks):
    with closing(db()) as conn:
        run = conn.execute("""
            SELECT r.batch_a,r.batch_b,c.batch
            FROM gt_cross_runs r LEFT JOIN gt_cross_adjudications c ON c.parent=r.parent
            WHERE r.parent=?
        """, (bid,)).fetchone()
    if not run:
        raise HTTPException(404, "Lô chưa được chia GT chéo.")
    for child in filter(None, run):
        background.add_task(sync_cvat, child)
    return {"queued": True}


@app.post("/api/batches/{bid}/gt-cross/adjudicate", status_code=202)
def adjudicate_gt_cross(bid: str, body: dict, background: BackgroundTasks):
    config = cvat_settings()
    reviewer = body.get("reviewer")
    if not isinstance(reviewer, str) or reviewer not in gt_worker_names(config):
        raise HTTPException(422, "Chọn một Worker đang hoạt động để phân xử.")
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            child = gt_cross.plan_adjudication(conn, bid, config, reviewer)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    background.add_task(sync_cvat, child)
    return {"id": bid}


@app.get("/api/batches/{bid}/gt-cross/export")
def export_gt_cross(bid: str):
    with closing(db()) as conn:
        result = gt_cross.status(conn, bid, include_labels=True)
    if not result:
        raise HTTPException(404, "Lô chưa được chia GT chéo.")
    return Response(json.dumps(result, ensure_ascii=False), media_type="application/json",
                    headers={"Content-Disposition": "attachment; filename=gt-cross-review.json"})


@app.post("/api/batches/{bid}/dispatch", status_code=202)
def dispatch_batch(bid: str, body: dict, background: BackgroundTasks):
    mode = body.get("mode")
    if mode not in ("practice", "cvat"):
        raise HTTPException(422, "Chọn chia thử hoặc giao qua CVAT.")
    config = ({"url": "", "org": "", "users": sample.MEMBERS} if mode == "practice"
              else dispatch_settings(body.get("reviewers")))
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        batch = conn.execute("SELECT source FROM batches WHERE id=?", (bid,)).fetchone()
        if not batch:
            raise HTTPException(404, "Không tìm thấy lô ảnh.")
        if mode == "practice" and batch["source"] != "sample":
            raise HTTPException(422, "Chia thử chỉ áp dụng cho lô dữ liệu mẫu.")
        if (conn.execute("SELECT 1 FROM cvat_batches WHERE batch=?", (bid,)).fetchone()
                or conn.execute("SELECT 1 FROM gt_cross_runs WHERE parent=?", (bid,)).fetchone()
                or conn.execute("SELECT 1 FROM timing_sessions WHERE parent=?", (bid,)).fetchone()):
            raise HTTPException(409, "Lô này đã được chia.")
        if conn.execute("SELECT 1 FROM tasks WHERE batch=? AND labels IS NOT NULL", (bid,)).fetchone():
            raise HTTPException(409, "Lô đã có nhãn lưu cục bộ. Tạo lô mới để chia task.")
        if not conn.execute("SELECT 1 FROM tasks WHERE batch=? AND route<>'auto'", (bid,)).fetchone():
            raise HTTPException(422, "Lô này không có ảnh trong hàng đợi review.")
        cvat_workflow.plan(conn, bid, config)
    if mode == "cvat":
        background.add_task(sync_cvat, bid)
    return {"id": bid}


@app.post("/api/batches")
def upload(body: dict, background: BackgroundTasks):
    try:
        rows = body["items"]
        name, source, rate = body["name"].strip(), body["source"], int(body["rate"])
        send_to_cvat = body.get("review_in") == "cvat"
        config = dispatch_settings(body.get("reviewers")) if send_to_cvat else None
        if not name or len(name) > 80 or source not in ("production","eval","pilot","val","calib") or not 10 <= rate <= 20:
            raise ValueError("Kiểm tra tên lô, nguồn và tỷ lệ lấy mẫu (10–20%)")
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_BATCH_IMAGES:
            raise ValueError(f"Mỗi lô nhận 1–{MAX_BATCH_IMAGES} ảnh")
        items, names, total_bytes = [], set(), 0
        for r in rows:
            fname = r["name"]
            if not fname or Path(fname).name != fname or fname in names or any(c in fname for c in '/\\:'):
                raise ValueError("Tên ảnh trùng hoặc không hợp lệ")
            names.add(fname)
            data = base64.b64decode(r["data"], validate=True)
            total_bytes += len(data)
            if len(data) > 12_000_000:
                raise ValueError("Ảnh vượt 12 MB")
            if total_bytes > 100_000_000:
                raise ValueError("Tổng ảnh mỗi lô vượt 100 MB")
            with Image.open(io.BytesIO(data)) as im:
                w,h = im.size
                if im.format not in ("JPEG","PNG") or w*h > 16_000_000 or im.getexif().get(274,1) != 1:
                    raise ValueError("Dùng JPEG/PNG dưới 16 MP, đã chuẩn hóa chiều ảnh")
                mime = Image.MIME[im.format]
                im.load()
                pred = r.get("preds")
                if pred is None:
                    with LOCK:
                        result = detector().predict(im.convert("RGB"), imgsz=1280, conf=0.10, iou=0.70,
                                                    max_det=300, quantize=32, verbose=False)[0].boxes
                    pred = [dict(cls=int(c), conf=float(p), box=b) for c,p,b in
                            zip(result.cls.tolist(), result.conf.tolist(), result.xyxy.tolist())]
            gt = r.get("gt")
            items.append((fname,data,mime,w,h,validate_boxes(pred,w,h,True),
                          None if gt is None else validate_boxes(gt,w,h)))
        bid = uuid.uuid4().hex
        with closing(db()) as conn, conn:
            insert_batch(conn,bid,name,source,rate,items)
            if send_to_cvat:
                cvat_workflow.plan(conn, bid, config)
        if send_to_cvat:
            background.add_task(sync_cvat, bid)
        return {"id":bid}
    except (KeyError, TypeError, ValueError, OSError, AttributeError) as exc:
        raise HTTPException(422, str(exc)) from exc


def original_labels(row):
    return [{"cls":b["cls"], "box":b["box"]} for b in row["preds"] if b["conf"] >= .25]


@app.get("/api/batches/{bid}/export/{kind}")
def export(bid: str, kind: str):
    if kind not in ("csv", "json", "reviewed", "candidates"):
        raise HTTPException(404, "Không tìm thấy dữ liệu")
    with closing(db()) as conn:
        children = timing_children(conn, bid)
        if kind in ("reviewed", "candidates"):
            tracked = conn.execute("""
                SELECT 1 FROM gt_cross_runs WHERE ? IN (parent,batch_a,batch_b)
                UNION ALL SELECT 1 FROM gt_cross_adjudications WHERE batch=?
                UNION ALL SELECT 1 FROM timing_sessions WHERE batch=?
            """, (bid, bid, bid)).fetchone()
            if tracked or (children and kind == "candidates"):
                raise HTTPException(422, "Lô GT chéo và lô đo thời gian dùng báo cáo riêng.")
        cvat = timing_cvat_snapshot(conn, bid, children) if children else cvat_workflow.status(conn, bid)
    if cvat and not cvat["practice"] and kind != "csv":
        try:
            for target_bid in (children or [bid]):
                sync_cvat(target_bid, fresh=True)
        except CvatError as exc:
            raise HTTPException(409, str(exc)) from exc
    rows = tasks(bid)
    if not rows:
        raise HTTPException(404, "Không tìm thấy dữ liệu")
    if kind == "csv":
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        if cvat:
            writer.writerow(["image", "route", "job_id", "assignee", "stage", "state", "labels_returned",
                             "actor", "working_seconds", "boxes_added", "boxes_updated", "boxes_deleted",
                             "analytics_synced_utc", "job_updated_utc", "job_url", "activity_source",
                             "task_id", "task_url", "frame", "activity_scope"])
            synced = {g["member"]: g["events_synced"] for g in cvat["groups"]}
            for job in cvat["jobs"]:
                for actor, activity in sorted(job["activity"].items()) or [("", {})]:
                    ms = activity.get("milliseconds")
                    writer.writerow(csv_cells([job["name"], job["route"], job["job_id"], job["assignee"],
                       job["stage"], job["state"], job["returned"], actor, None if ms is None else ms / 1000,
                       activity.get("added"), activity.get("updated"), activity.get("deleted"), synced[job["member"]],
                       job["updated"], job["url"], "sample" if cvat["practice"] else
                       "cvat_lite" if cvat["lite"] else "cvat_analytics",
                       job["task_id"], job["task_url"], job["frame"],
                       ("task" if cvat["task_mode"] else "image") if activity else None]))
            return csv_response(output)
        writer.writerow(["image","route","risk","flags","reviewer","seconds","saved_utc","revision","prelabel_boxes","reviewed_boxes","label_changed","wrong_cls","loc_err","fp_err","fn_err"])
        for r in rows:
            for event in r["history"]:
                cells = [r["name"],r["route"],r["risk"],"|".join(r["flags"]),event["reviewer"],
                         event["seconds"],event["saved"],event["revision"],len(original_labels(r)),
                         len(event["labels"]),event["changed"]]
                cells.extend(event["counts"][key] for key in ("wrong_cls","loc_err","fp_err","fn_err"))
                writer.writerow(csv_cells(cells))
        return csv_response(output)
    if kind == "json":
        return Response(json.dumps(rows,ensure_ascii=False),media_type="application/json",
                        headers={"Content-Disposition":"attachment; filename=review-results.json"})
    with closing(db()) as conn:
        source = conn.execute("SELECT source FROM batches WHERE id=?", (bid,)).fetchone()[0]
        if kind == "candidates" and source not in ("production", "sample"):
            raise HTTPException(422,"Chỉ xuất ứng viên fine-tune từ lô production.")
        approved = [r for r in rows if r["labels"] is not None]
        if not approved:
            raise HTTPException(422,"Cần lưu ít nhất một kết quả review.")
        protected_names, protected_hashes = set(), set()
        if kind == "candidates":
            if source == "sample":
                protected_hashes.add(visual_hash(sample.scene(0)[0]))
            else:
                protected_names, protected_hashes = protected_images()
        pack = io.BytesIO()
        included, skipped = [], []
        selected_hashes = set()
        with zipfile.ZipFile(pack,"w") as archive:
            for r in approved:
                item = conn.execute("SELECT image,mime FROM tasks WHERE id=?", (r["id"],)).fetchone()
                data = item["image"]
                if kind == "candidates" and family(r["name"]) in protected_names:
                    skipped.append(r["name"])
                    continue
                if kind == "candidates":
                    fingerprint = visual_hash(data)
                    if (any((fingerprint ^ old).bit_count() <= 4 for old in protected_hashes)
                            or any((fingerprint ^ old).bit_count() <= 4 for old in selected_hashes)):
                        skipped.append(r["name"])
                        continue
                    selected_hashes.add(fingerprint)
                key = r["id"]
                extension = ".jpg" if item["mime"] == "image/jpeg" else ".png"
                archive.writestr("images/"+key+extension,data)
                lines = []
                for b in r["labels"]:
                    x,y,X,Y=b["box"]
                    lines.append(f"{b['cls']} {(x+X)/(2*r['w']):.8f} {(y+Y)/(2*r['h']):.8f} {(X-x)/r['w']:.8f} {(Y-y)/r['h']:.8f}")
                archive.writestr("labels/"+key+".txt","\n".join(lines))
                archive.writestr("original/"+key+".json",json.dumps({"preds":r["preds"], "gt":r["gt"]}))
                included.append({"id":key,"name":r["name"],"image":"images/"+key+extension,
                                 "reviewer":r["reviewer"],"job_id":r["job_id"],"revision":r["revision"]})
            archive.writestr("manifest.json",json.dumps({"source":source,"classes":CLASSES,"purpose":kind,
                "scoring_policy": {"version": CAL["policy_version"], "tau": TAU,
                                   "calibration_checkpoint": CAL["prediction_provenance"]},
                "synthetic":source=="sample", "eligible_for_real_training":source=="production" and kind=="candidates",
                "included":included,"excluded_by_duplicate_screen":skipped},ensure_ascii=False,indent=2))
        if kind == "candidates":
            filename = "sample-finetune-preview.zip" if source == "sample" else "finetune-candidates.zip"
        else:
            filename = "reviewed-dataset.zip"
        return Response(pack.getvalue(),media_type="application/zip",
                        headers={"Content-Disposition":f"attachment; filename={filename}"})


def csv_cells(cells):
    return ["'"+c if isinstance(c,str) and c.lstrip()[:1] in ("=","+","-","@") else c for c in cells]


def csv_response(output, filename="review-log.csv"):
    return Response(output.getvalue().encode("utf-8-sig"),media_type="text/csv",
                    headers={"Content-Disposition":f"attachment; filename={filename}"})


def family(name):
    return Path(name).stem.lower().split("-")[0]


def visual_hash(data):
    import numpy as np
    import cv2
    with Image.open(io.BytesIO(data)) as im:
        gray = np.array(im.convert("L").resize((32,32),Image.Resampling.LANCZOS),dtype=np.float32)
    coeff = cv2.dct(gray)[:8,:8].ravel()
    return int.from_bytes(np.packbits(coeff > np.median(coeff[1:])).tobytes(),"big")


@lru_cache(maxsize=1)
def protected_images():
    dataset = Path(os.environ.get("M29_DATASET_DIR", ROOT/"dataset"))
    paths = list((dataset/"train/val").glob("*.jpg"))
    if len(paths) != 200:
        raise HTTPException(409,"Thiếu ảnh validation để kiểm tra trùng.")
    for split in ("calib","eval","pilot"):
        folder = dataset/split
        annotation_path = folder/"annotations_bdd10.json"
        if not annotation_path.is_file():
            raise HTTPException(409, f"Thiếu manifest của tập {split} để kiểm tra trùng.")
        annotations = json.loads(annotation_path.read_bytes())
        paths.extend(folder/item["rel_path"] for item in annotations)
    if not all(p.is_file() for p in paths) or len(paths) != 20200:
        raise HTTPException(409,"Thiếu dữ liệu giữ riêng để kiểm tra trùng.")
    return {family(p.name) for p in paths}, {visual_hash(p.read_bytes()) for p in paths}


@app.get("/")
def index():
    return FileResponse(WEB/"index.html", headers={"Cache-Control": "no-cache"})


@app.get("/guide")
def guide():
    return FileResponse(Path(__file__).with_name("README.md"), media_type="text/plain; charset=utf-8")


app.mount("/assets",StaticFiles(directory=WEB),name="assets")

if __name__ == "__main__":
    import argparse
    import errno
    import socket
    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, help="Use a specific port. By default, try 8765 first.")
    args = parser.parse_args()
    host = "127.0.0.1"
    port = args.port if args.port is not None else 8765
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind((host, port))
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, 10048):
                raise
            if args.port is not None:
                parser.exit(3, f"Cổng {port} đang được sử dụng. Chọn cổng khác hoặc bỏ -Port.\n")
            listener.bind((host, 0))
            print(f"Cổng {port} đang được sử dụng. Mini web đã chọn cổng trống.", flush=True)
        actual_port = listener.getsockname()[1]
        print(f"Mở mini web: http://{host}:{actual_port}/", flush=True)
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=actual_port))
        server.run(sockets=[listener])
        if not server.started:
            raise SystemExit(3)
