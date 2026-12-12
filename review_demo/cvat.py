"""CVAT transport and frame mapping for the local demo."""

import csv
import io
import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import quote, urljoin, urlsplit

import requests


class CvatError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def now():
    return datetime.now(timezone.utc).isoformat()


def web_url(value):
    parsed = urlsplit(value)
    return (parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username
            and not parsed.password and not parsed.query and not parsed.fragment)


def settings():
    url = os.getenv("M29_CVAT_URL", "").strip().rstrip("/")
    if url in ("cvat.ai", "https://cvat.ai", "https://www.cvat.ai", "app.cvat.ai"):
        url = "https://app.cvat.ai"
    parsed = urlsplit(url)
    org = os.getenv("M29_CVAT_ORG", "").strip()
    token = os.getenv("M29_CVAT_TOKEN", "").strip()
    users = list(dict.fromkeys(u.strip() for u in os.getenv("M29_CVAT_USERS", "").split(",") if u.strip()))
    lite = os.getenv("M29_CVAT_MODE", "").strip().lower() == "local-lite"
    link_url = os.getenv("M29_CVAT_LINK_URL", "").strip().rstrip("/") or url
    enabled = (web_url(url) and web_url(link_url) and bool(token)
               and (bool(org) if lite else len(users) == 3)
               and (parsed.hostname != "app.cvat.ai" or (parsed.scheme == "https" and bool(org))))
    return {"url": url, "link_url": link_url, "org": org, "token": token, "users": users,
            "enabled": bool(enabled), "lite": lite}


class Client:
    def __init__(self, config):
        self.url = config["url"]
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": "Bearer " + config["token"], "X-Organization": config["org"],
        })

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.session.close()

    def request(self, method, path, *, timeout=(7, 75), **kwargs):
        url = urljoin(self.url + "/", path)
        if urlsplit(url)[:2] != urlsplit(self.url)[:2]:
            raise CvatError("CVAT trả về đường dẫn khác máy chủ.")
        try:
            response = self.session.request(method, url, timeout=timeout, allow_redirects=False, **kwargs)
        except requests.RequestException as exc:
            raise CvatError("Không kết nối được CVAT. Kiểm tra địa chỉ, mạng và server.") from exc
        if not 200 <= response.status_code < 300:
            action = urlsplit(url).path
            raise CvatError(f"CVAT trả HTTP {response.status_code} khi {method} {action}.",
                            response.status_code)
        return response

    def json(self, method, path, **kwargs):
        try:
            return self.request(method, path, **kwargs).json()
        except ValueError as exc:
            raise CvatError("CVAT trả phản hồi không phải JSON.") from exc

    def listing(self, path, **params):
        while path:
            page = self.json("GET", path, params=params)
            yield from page["results"]
            path, params = page.get("next"), {}

    def users(self, names):
        resolved = {}
        for name in names:
            matches = [u["id"] for u in self.listing("api/users", search=name)
                       if u["username"] == name and u.get("is_active", True)]
            if len(matches) != 1:
                raise CvatError(f"Không tìm thấy username CVAT “{name}” trong phạm vi kết nối.")
            resolved[name] = matches[0]
        return resolved

    def reviewers(self):
        return sorted({m["user"]["username"] for m in self.listing("api/memberships")
                       if m["is_active"] and m["role"] == "worker"}, key=str.casefold)

    def upload(self, task_id, rows):
        files = []
        for i, row in enumerate(rows):
            ext = ".jpg" if row["mime"] == "image/jpeg" else ".png"
            files.append((f"client_files[{i}]", (row["id"] + ext, row["image"], row["mime"])))
        # Requests applies the connect timeout while sending the multipart body.
        data = self.json("POST", f"api/tasks/{task_id}/data/", timeout=(120, 120),
                         files=files, data={"image_quality": 95, "sorting_method": "lexicographical"})
        return data["rq_id"]

    def result(self, request_id):
        result = self.json("GET", "api/requests/" + quote(request_id, safe=""))
        status = result["status"]
        if status == "failed" or status == "canceled":
            raise CvatError("Tác vụ nền CVAT thất bại. Xem Requests trên CVAT.", 422)
        return result if status == "finished" else None

    def label_ids(self, task_id, classes):
        labels = {r["name"]: r["id"] for r in self.listing("api/labels", task_id=task_id)}
        if any(c not in labels for c in classes):
            raise CvatError("Các lớp trong task CVAT không khớp với mô hình.")
        return [labels[c] for c in classes]

    def create_task(self, name, classes, *, segment_size, assignee_id=None):
        tasks = [t["id"] for t in self.listing("api/tasks", search=name) if t["name"] == name]
        if len(tasks) > 1:
            raise CvatError("Có nhiều task CVAT cùng mã lô. Kiểm tra danh sách task trên CVAT.")
        if tasks:
            return tasks[0]
        result = self.json("POST", "api/tasks", json={
            "name": name, "segment_size": segment_size, "overlap": 0, "assignee_id": assignee_id,
            "labels": [{"name": c, "type": "rectangle"} for c in classes],
        })
        return result["id"]

    def seed(self, task_id, jobs, label_ids, original_labels):
        shapes = [
            {"type": "rectangle", "frame": frame, "label_id": label_ids[b["cls"]],
             "points": b["box"], "source": "auto"}
            for row, frame, _ in jobs for b in original_labels(row)
        ]
        if shapes:
            self.json("PUT", f"api/tasks/{task_id}/annotations/",
                      json={"shapes": shapes, "tracks": [], "tags": []})

    def jobs(self, task_id):
        return {j["id"]: j for j in self.listing("api/jobs", task_id=task_id)
                if j.get("type", "annotation") == "annotation"}

    def assignments(self, task_id, rows):
        meta = self.json("GET", f"api/tasks/{task_id}/data/meta")
        if meta.get("deleted_frames"):
            raise CvatError("Task CVAT có frame bị xóa.")
        frames = {f["name"].rsplit(".", 1)[0]: i for i, f in
                  enumerate(meta["frames"], meta.get("start_frame", 0))}
        jobs = {}
        for job in self.jobs(task_id).values():
            for frame in range(job["start_frame"], job["stop_frame"] + 1):
                if frame in jobs:
                    raise CvatError("Một frame xuất hiện trong nhiều job CVAT.")
                jobs[frame] = job["id"]
        if (len(frames) != len(meta["frames"]) or frames.keys() != {r["id"] for r in rows}
                or set(frames.values()) != jobs.keys()):
            raise CvatError("Danh sách ảnh hoặc phạm vi frame của job CVAT không khớp.")
        return [(row, frames[row["id"]], jobs[frames[row["id"]]]) for row in rows]

    def completed_labels(self, job_id, frames, label_ids, *, reference_label_ids=()):
        data = self.json("GET", f"api/jobs/{job_id}/annotations/")
        if data.get("tracks") or data.get("tags"):
            raise CvatError(f"Job {job_id} có track hoặc tag. Demo chỉ nhận box chữ nhật.")
        result = {frame: [] for frame in frames}
        for shape in data["shapes"]:
            if shape["label_id"] in reference_label_ids:
                continue
            if (shape["type"] != "rectangle" or shape["frame"] not in result
                    or shape["label_id"] not in label_ids or shape.get("outside")):
                raise CvatError(f"Job {job_id} có nhãn ngoài phạm vi frame hoặc lớp đã giao.")
            result[shape["frame"]].append({"cls": label_ids.index(shape["label_id"]), "box": shape["points"]})
        return result

    def start_events(self, task_id, since, *, job_id=None):
        scope = {"task_id": task_id} if job_id is None else {"job_id": job_id}
        data = self.json("POST", "api/events/export",
                         params={**scope, "from": since, "location": "local"})
        return data["rq_id"]


def summarize_events(data, jobs, since, *, task_id=None):
    """Aggregate CVAT working time and saved shape edits once per job and actor."""
    reader = csv.DictReader(io.StringIO(data.lstrip("\ufeff")))
    columns = set(reader.fieldnames or [])
    required = {"scope", "job_id", "user_name", "count", "timestamp"}
    if not required.issubset(columns) or not columns.intersection({"duration", "payload"}):
        raise CvatError("CSV sự kiện CVAT thiếu cột cần thiết.")
    output = defaultdict(lambda: defaultdict(lambda: dict(milliseconds=None, added=0, updated=0, deleted=0)))
    edit_scopes = {"create:shapes": "added", "update:shapes": "updated", "delete:shapes": "deleted"}
    cutoff = datetime.fromisoformat(since)
    for row in reader:
        who, scope = row["user_name"], row["scope"]
        job_value = (row["job_id"] or "").strip()
        try:
            timestamp = datetime.fromisoformat((row["timestamp"] or "").replace("Z", "+00:00"))
            if job_value:
                job = int(job_value)
            elif (scope == "send:working_time" and len(jobs) == 1 and task_id is not None
                  and row.get("task_id") == str(task_id)):
                job = next(iter(jobs))
            else:
                continue
        except (TypeError, ValueError):
            continue
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        if job not in jobs or not who or timestamp < cutoff:
            continue
        if scope == "send:working_time":
            milliseconds = int(row.get("duration") or 0)
            if milliseconds <= 0 and row.get("payload"):
                try:
                    payload = json.loads(row["payload"])
                    milliseconds = int(payload.get("working_time") or 0) if isinstance(payload, dict) else 0
                except (TypeError, ValueError):
                    continue
            if milliseconds > 0:
                entry = output[job][who]
                entry["milliseconds"] = (entry["milliseconds"] or 0) + milliseconds
        elif scope in edit_scopes:
            output[job][who][edit_scopes[scope]] += int(row["count"] or 0)
    return output
