"""Scoring and ground-truth matching used by the three standalone Kaggle notebooks."""

import numpy as np


CLASSES = ("person", "rider", "car", "bus", "truck", "bike", "motor",
           "traffic light", "traffic sign", "train")
KITTI_SHARED_IDS = frozenset({0, 1, 2, 4, 9})
BDD_IDS = frozenset(range(len(CLASSES)))
RARE_IDS = frozenset({1, 3, 5, 6, 9})


def _allowed_classes(domain):
    if domain not in ("bdd100k", "kitti"):
        raise ValueError(f"Unknown evaluation domain: {domain}")
    return KITTI_SHARED_IDS if domain == "kitti" else BDD_IDS


def compute_box_iou(left, right):
    width = max(0.0, min(left[2], right[2]) - max(left[0], right[0]))
    height = max(0.0, min(left[3], right[3]) - max(left[1], right[1]))
    intersection = width * height
    if intersection == 0:
        return 0.0
    left_area = max(0.0, left[2] - left[0]) * max(0.0, left[3] - left[1])
    right_area = max(0.0, right[2] - right[0]) * max(0.0, right[3] - right[1])
    return intersection / (left_area + right_area - intersection + 1e-6)


def match_predictions(preds, gt_boxes, domain="bdd100k", conf_thr=0.25):
    """Return error counts and calibration labels from the same greedy assignment."""
    allowed = _allowed_classes(domain)
    high = sorted((p for p in preds if p["cls"] in allowed and p["conf"] >= conf_thr),
                  key=lambda p: p["conf"], reverse=True)
    remaining = [g for g in gt_boxes if g["cls"] in allowed]
    counts = dict(tp=0, wrong_cls=0, loc_err=0, fp_err=0, n_gt=len(remaining), n_pred=len(high))
    labels = []
    for pred in high:
        best_iou, best_index = 0.0, -1
        for index, target in enumerate(remaining):
            iou = compute_box_iou(pred["box"], target["box"])
            if iou > best_iou:
                best_iou, best_index = iou, index
        if best_iou < 0.10:
            outcome = "fp_err"
        else:
            target = remaining.pop(best_index)
            if best_iou < 0.50:
                outcome = "loc_err"
            else:
                outcome = "tp" if pred["cls"] == target["cls"] else "wrong_cls"
        counts[outcome] += 1
        labels.append((pred["conf"], outcome == "tp"))
    counts["fn_err"] = len(remaining)
    counts["total"] = sum(counts[k] for k in ("wrong_cls", "loc_err", "fp_err", "fn_err"))
    return counts, labels


def platt_probabilities(confs, T, b):
    probs = np.clip(np.asarray(confs, dtype=float), 1e-5, 1.0 - 1e-5)
    logits = np.log(probs / (1.0 - probs))
    return 1.0 / (1.0 + np.exp(-(logits / T + b)))


def expected_error_count(features, model):
    return model["intercept"] + sum(model["weights"][key] * value for key, value in features.items())


def score_image(preds, domain, T, b, risk_model=None):
    allowed = _allowed_classes(domain)
    boxes = [p for p in preds if p["cls"] in allowed and p["conf"] >= 0.10]
    high = [p for p in boxes if p["conf"] >= 0.25]
    n_low = len(boxes) - len(high)
    raw = [p["conf"] for p in high]
    calibrated = platt_probabilities(raw, T, b)
    raw_score = sum(1.0 - p for p in raw) if high else 2.0
    calibrated_score = float(sum(1.0 - p for p in calibrated)) if high else 2.0
    n_tiny = sum((p["box"][2] - p["box"][0]) * (p["box"][3] - p["box"][1]) < 225 for p in high)
    n_rare = sum(p["cls"] in RARE_IDS for p in high)
    n_overlap = 0
    for index, left in enumerate(high):
        for right in high[index + 1:]:
            threshold = 0.55 if left["cls"] == right["cls"] else 0.70
            n_overlap += compute_box_iou(left["box"], right["box"]) > threshold
    flags = []
    if not high or np.any(calibrated < 0.55):
        flags.append("low_confidence")
    if n_tiny:
        flags.append("abnormal_size")
    if n_overlap:
        flags.append("spatial_overlap")
    if n_rare:
        flags.append("rare_class")
    if n_low >= 8:
        flags.append("false_negative_risk")
    features = {
        "platt_uncertainty_sum": float(sum(1.0 - p for p in calibrated)),
        "n_low": n_low,
        "n_tiny": n_tiny,
        "n_overlap": n_overlap,
        "n_rare": n_rare,
        "no_high_box": int(not high),
    }
    fixed_score = calibrated_score + 0.35*n_low + 0.30*n_tiny + 0.50*n_overlap + 0.40*n_rare
    score = fixed_score if risk_model is None else expected_error_count(features, risk_model)
    return {"A_raw_conf": raw_score, "B_platt_only": calibrated_score, "C_platt_5flags": score,
            "C_fixed_weights": fixed_score, "risk_features": features,
            "box_count": len(boxes), "flags": flags or ["high_risk_density"],
            "n_high": len(high), "n_low_candidates": n_low,
            "n_high_calibrated_below_055": int(np.count_nonzero(calibrated < 0.55))}
