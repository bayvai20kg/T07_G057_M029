"""Post-calibration evaluation helpers for EVAL and PILOT."""

import json
import os
from pathlib import Path

import numpy as np

# Standalone notebooks run the shared policy cell before this cell.
if "match_predictions" not in globals():
    from scripts.review_policy import match_predictions, platt_probabilities, score_image


ERROR_TYPES = ("wrong_cls", "loc_err", "fp_err", "fn_err")


def read_artifact(filename, override, candidates, required=True):
    explicit = os.environ.get(override)
    if explicit:
        return json.loads(Path(explicit).read_text(encoding="utf-8"))
    for folder in candidates:
        path = Path(folder) / filename
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    matches = sorted(Path("/kaggle/input").rglob(filename)) if Path("/kaggle/input").is_dir() else []
    if len(matches) == 1:
        return json.loads(matches[0].read_text(encoding="utf-8"))
    if matches or required:
        raise ValueError(f"Expected one {filename}, found {len(matches)}. Set {override} to the intended file.")


def frozen_calibration():
    summary = read_artifact("calibration_summary_platt.json", "M29_CALIB_SUMMARY",
                            ["/kaggle/working/calib_results", "calib_results", "results/calib", "../results/calib"])
    if summary.get("matching_protocol") != "greedy_one_to_one_v1":
        raise ValueError("Run 3_calib.ipynb with one-to-one labels before EVAL or PILOT.")
    return summary


def domain_rows(items, domain, temperature, bias, risk_model=None):
    rows, labels = [], []
    for item in items:
        if item["domain"] == domain:
            counts, pairs = match_predictions(item["preds"], item["gt"], domain)
            scores = score_image(item["preds"], domain, temperature, bias, risk_model)
            rows.append((item, scores, counts))
            labels.extend(pairs)
    if not labels:
        return rows, dict(n_boxes=0, tp_rate_pct=None, ece_raw=None, ece_platt=None)
    raw, truth = np.asarray(labels, dtype=float).T
    calibrated = platt_probabilities(raw, temperature, bias)

    def ece(probs):
        bins = np.searchsorted(np.linspace(0, 1, 11)[1:], probs, side="left")
        residuals = np.bincount(bins, weights=truth - probs, minlength=10)
        return round(float(np.abs(residuals).sum() / len(probs)), 4)

    return rows, dict(n_boxes=len(raw), tp_rate_pct=round(float(truth.mean()) * 100, 2),
                      ece_raw=ece(raw), ece_platt=ece(calibrated))


def percent(value, denominator):
    return round(100 * value / denominator, 2) if denominator else None


def totals(rows):
    return {key: sum(counts[key] for _, _, counts in rows)
            for key in (*ERROR_TYPES, "tp", "total", "n_gt", "n_pred")}


def baseline_report(rows, total):
    return {"total_imgs": len(rows), "total_gt": total["n_gt"], "total_errors": total["total"],
            "precision_pct": percent(total["tp"], total["n_pred"]),
            "recall_pct": percent(total["tp"], total["n_gt"]),
            "final_leakage_pct": percent(total["total"], total["n_gt"]),
            "error_breakdown": {key: total[key] for key in ERROR_TYPES}}


def partition_report(n_images, auto, total):
    leaked = totals(auto)
    density = percent(leaked["total"], leaked["n_gt"])
    reviewed_gt = total["n_gt"] - leaked["n_gt"]
    captured = total["total"] - leaked["total"]
    return {"total_imgs": n_images, "review_imgs": n_images - len(auto), "auto_imgs": len(auto),
            "workload_reduction_pct": percent(len(auto), n_images),
            "review_gt": reviewed_gt, "review_gt_pct": percent(reviewed_gt, total["n_gt"]),
            "auto_gt": leaked["n_gt"], "workload_reduction_gt_pct": percent(leaked["n_gt"], total["n_gt"]),
            "error_recall_pct": percent(captured, total["total"]),
            "lift_per_gt": round(captured * total["n_gt"] / (total["total"] * reviewed_gt), 4)
            if total["total"] and reviewed_gt else None,
            "error_recall_by_type_pct": {key: percent(total[key] - leaked[key], total[key])
                                         for key in ERROR_TYPES},
            "auto_accept_errors_per_100_gt": density, "auto_accept_error_rate_pct": density,
            "final_dataset_leakage_pct": percent(leaked["total"], total["n_gt"]),
            "auto_accept_precision_pct": percent(leaked["tp"], leaked["n_pred"]),
            "auto_accept_recall_pct": percent(leaked["tp"], leaked["n_gt"]),
            "leaked_breakdown": {key: leaked[key] for key in ERROR_TYPES}}
