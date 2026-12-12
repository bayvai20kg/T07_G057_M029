"""Shared helpers for the GT audit pipeline (BDD100K EVAL/PILOT).

Matching replicates scripts/review_policy.match_predictions of the team repo exactly
(greedy, 1-1, confidence order, IoU<0.10 = unmatched, IoU<0.50 = loc_err), but keeps
the original indices of every prediction and GT box so that a human decision can be
mapped back to one GT entry. tests/test_gt_audit.py checks equality on the real caches.
"""
import csv
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

CLASSES = ("person", "rider", "car", "bus", "truck", "bike", "motor",
           "traffic light", "traffic sign", "train")
CLS_ID = {name: i for i, name in enumerate(CLASSES)}
KITTI_SHARED_IDS = frozenset({0, 1, 2, 4, 9})
ALLOWED_SPLITS = ("eval", "pilot")          # CALIB is frozen after tau* lock: never audited here
DECISIONS = ("chua_cham", "gt_dung", "model_dung", "ca_hai_sai", "khong_ro")
SUSPECT_TYPES = ("thieu_nhan", "sai_lop", "box_lech", "doi_chung")


def allowed(domain):
    return KITTI_SHARED_IDS if domain == "kitti" else frozenset(range(len(CLASSES)))


def iou(a, b):
    w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = w * h
    if inter == 0:
        return 0.0
    aa = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    bb = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    return inter / (aa + bb - inter + 1e-6)


def area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def match_detailed(preds, gt, domain="bdd100k", conf_thr=0.25):
    """Same assignment as match_predictions, with indices.

    Returns (pairs, fn_gt_idx). Each pair: dict(pred_idx, gt_idx|None, iou, outcome)
    where outcome in tp / wrong_cls / loc_err / fp_err.
    """
    al = allowed(domain)
    order = sorted((i for i, p in enumerate(preds) if p["cls"] in al and p["conf"] >= conf_thr),
                   key=lambda i: preds[i]["conf"], reverse=True)
    remaining = [i for i, g in enumerate(gt) if g["cls"] in al]
    pairs = []
    for pi in order:
        p = preds[pi]
        best, bpos = 0.0, -1
        for pos, gi in enumerate(remaining):
            v = iou(p["box"], gt[gi]["box"])
            if v > best:
                best, bpos = v, pos
        if best < 0.10:
            pairs.append(dict(pred_idx=pi, gt_idx=None, iou=best, outcome="fp_err"))
            continue
        gi = remaining.pop(bpos)
        if best < 0.50:
            out = "loc_err"
        else:
            out = "tp" if p["cls"] == gt[gi]["cls"] else "wrong_cls"
        pairs.append(dict(pred_idx=pi, gt_idx=gi, iou=best, outcome=out))
    return pairs, remaining


def platt(conf, T, b):
    p = np.clip(np.asarray(conf, dtype=float), 1e-5, 1 - 1e-5)
    return 1.0 / (1.0 + np.exp(-(np.log(p / (1 - p)) / T + b)))


def load_policy(repo):
    path = Path(repo) / "results/calib/calibration_summary_platt.json"
    if path.is_file():
        summary = json.loads(path.read_text(encoding="utf-8"))
        if "risk_model" in summary:
            return dict(T=summary["platt_T_star"], b=summary["platt_b_star"],
                        tau=summary["locked_operating_point"]["tau_risk_star_policy_c"],
                        cutoffs=summary["cutoffs_final_from_calib"], risk_model=summary["risk_model"])
    cfg = json.loads((Path(repo) / "results/calib/review_policy_config.json").read_text(encoding="utf-8"))
    cal = cfg["calibration"]
    return dict(T=cal["T_star"], b=cal["b_star"],
                tau=cfg["operating_points_from_calib"]["budget_40pct_review_default"]["tau_risk_star_policy_c"],
                cutoffs=cfg["cutoffs_final_from_calib"])


def load_cache(repo, split):
    if split not in ALLOWED_SPLITS:
        raise SystemExit(f"Split '{split}' is not allowed. CALIB is locked after tau*; only {ALLOWED_SPLITS}.")
    return json.loads((Path(repo) / f"results/{split}/{split}_cache.json").read_text(encoding="utf-8"))


def import_repo(repo):
    """Import the team's own scoring/evaluation code so metrics use the exact same functions."""
    repo = str(Path(repo).resolve())
    if repo not in sys.path:
        sys.path.insert(0, repo)
    from scripts import review_policy, review_evaluation, pilot_audit  # noqa: E402
    return review_policy, review_evaluation, pilot_audit


def stable_id(*parts):
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:8]


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_csv(path, rows, fields):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------- CVAT schema
def _attr(name, input_type, values, default=None, mutable=True):
    return dict(name=name, mutable=mutable, input_type=input_type,
                default_value=default if default is not None else values[0], values=list(values))


def cvat_labels():
    """Label set pasted into CVAT 'Raw' label constructor (same for every task)."""
    lop = list(CLASSES)
    return [
        dict(name="GT", color="#22c55e", type="rectangle", attributes=[
            _attr("lop", "select", lop, "car"),
            _attr("gt_idx", "text", [""], ""),
            _attr("xoa_box", "checkbox", ["false"], "false")]),
        dict(name="MODEL", color="#ef4444", type="rectangle", attributes=[
            _attr("lop", "select", lop, "car"),
            _attr("sid", "text", [""], ""),
            _attr("conf", "text", [""], ""),
            _attr("quyet_dinh", "radio", list(DECISIONS), "chua_cham"),
            _attr("y_kien_A", "text", [""], ""),
            _attr("y_kien_B", "text", [""], "")]),
        dict(name="SUA", color="#3b82f6", type="rectangle", attributes=[
            _attr("lop", "select", lop, "car"),
            _attr("nguon", "text", [""], ""),
            _attr("giu", "checkbox", ["true"], "true")]),
        dict(name="LOI_KHAC", color="#f59e0b", type="tag", attributes=[
            _attr("ghi_chu", "text", [""], ""),
            _attr("da_phan_xu", "checkbox", ["false"], "false")]),
    ]


def write_cvat_xml(path, images, task_name="gt_audit"):
    """images: list of dict(name, width, height, shapes=[dict(label, box, attrs)], tags=[...]).
    Writes 'CVAT for images 1.1' annotations (Upload annotations -> CVAT 1.1)."""
    root = ET.Element("annotations")
    ET.SubElement(root, "version").text = "1.1"
    meta = ET.SubElement(root, "meta")
    task = ET.SubElement(meta, "task")
    ET.SubElement(task, "name").text = task_name
    ET.SubElement(task, "size").text = str(len(images))
    labels = ET.SubElement(task, "labels")
    for lab in cvat_labels():
        le = ET.SubElement(labels, "label")
        ET.SubElement(le, "name").text = lab["name"]
        ET.SubElement(le, "color").text = lab["color"]
        ET.SubElement(le, "type").text = lab["type"]
        ats = ET.SubElement(le, "attributes")
        for a in lab["attributes"]:
            ae = ET.SubElement(ats, "attribute")
            ET.SubElement(ae, "name").text = a["name"]
            ET.SubElement(ae, "mutable").text = str(a["mutable"])
            ET.SubElement(ae, "input_type").text = a["input_type"]
            ET.SubElement(ae, "default_value").text = a["default_value"]
            ET.SubElement(ae, "values").text = "\n".join(a["values"])
    for fid, im in enumerate(images):
        ie = ET.SubElement(root, "image", id=str(fid), name=im["name"],
                           width=str(im["width"]), height=str(im["height"]))
        for s in im.get("shapes", []):
            x1, y1, x2, y2 = s["box"]
            be = ET.SubElement(ie, "box", label=s["label"], source="manual", occluded="0",
                               xtl=f"{x1:.2f}", ytl=f"{y1:.2f}", xbr=f"{x2:.2f}", ybr=f"{y2:.2f}",
                               z_order="0")
            for k, v in s.get("attrs", {}).items():
                ET.SubElement(be, "attribute", name=k).text = str(v)
        for t in im.get("tags", []):
            te = ET.SubElement(ie, "tag", label=t["label"], source="manual")
            for k, v in t.get("attrs", {}).items():
                ET.SubElement(te, "attribute", name=k).text = str(v)
    ET.indent(root)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def read_cvat_xml(path):
    """Parse a 'CVAT for images 1.1' export. Returns {basename: dict(shapes, tags)}."""
    out = {}
    for ie in ET.parse(path).getroot().iter("image"):
        name = Path(ie.get("name")).name
        shapes, tags = [], []
        for be in ie.findall("box"):
            shapes.append(dict(label=be.get("label"),
                               box=[float(be.get(k)) for k in ("xtl", "ytl", "xbr", "ybr")],
                               attrs={a.get("name"): (a.text or "") for a in be.findall("attribute")}))
        for te in ie.findall("tag"):
            tags.append(dict(label=te.get("label"),
                             attrs={a.get("name"): (a.text or "") for a in te.findall("attribute")}))
        out[name] = dict(shapes=shapes, tags=tags)
    return out
