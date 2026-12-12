"""Sampling by image for the PILOT spot check and the CVAT timing manifests."""

import csv
import math
import os
import random
import tempfile
from pathlib import Path
from statistics import mean, stdev


def spot_check(auto, fraction, rng):
    """Estimate errors / 100 GT by a ratio of totals in a simple random sample of images."""
    population = len(auto)
    size = min(population, max(1, int(fraction * population))) if population else 0
    sample = rng.sample(auto, size)
    errors = [row[2]["total"] for row in sample]
    objects = [row[2]["n_gt"] for row in sample]
    denominator = sum(objects)
    estimate = sum(errors) / denominator if denominator else None
    half = None
    if estimate is not None and size == population:
        half = 0.0
    elif estimate is not None and size >= 2:
        residuals = [e - estimate * g for e, g in zip(errors, objects)]
        half = 1.96 * math.sqrt((1 - size / population) / size) * stdev(residuals) / mean(objects)
    upper = 100 * (estimate + half) if half is not None else None
    result = {"audit_imgs": size, "audit_gt_objs": denominator, "audit_errors": sum(errors),
              "errors_per_100_gt": None if estimate is None else 100 * estimate,
              "ci95_lower_errors_per_100_gt": None if half is None else 100 * max(0, estimate - half),
              "ci95_upper_errors_per_100_gt": upper,
              "ci_method": "image_cluster_ratio_linearization_fpc"}
    result["p_hat_pct"] = None if estimate is None else round(100 * estimate, 2)
    result["ci95_half_pct"] = None if half is None else round(100 * half, 2)
    result["ci95_upper_pct"] = None if upper is None else round(upper, 2)
    return result, sample


def feedback_loop(rows, tau, first_check, ceiling, multiplier, fraction, seed):
    """Simulate re-audits on PILOT only. A live decision needs newly reviewed audit labels."""
    history = []
    result = {"approved_ceiling_errors_per_100_gt": ceiling, "initial_tau": tau, "history": history}
    if ceiling is None:
        return {**result, "status": "pending_mentor_ceiling", "final_tau": tau}
    if not math.isfinite(ceiling) or ceiling < 0 or not 0 < multiplier < 1 or not 0 < fraction <= 1:
        raise ValueError("Invalid spot-check ceiling, sampling fraction or tightening multiplier.")
    rng = random.Random(seed)
    current = first_check
    previous_auto = sum(row[1]["C_platt_5flags"] < tau for row in rows)
    if not previous_auto:
        return {**result, "status": "all_review", "final_tau": tau, "review_imgs_at_final_tau": len(rows)}
    for _ in range(64):
        upper = current["ci95_upper_errors_per_100_gt"]
        history.append({"tau": tau, "audit_imgs": current["audit_imgs"], "ci95_upper_errors_per_100_gt": upper})
        if upper is None:
            status = "insufficient_audit_data"
            break
        if upper <= ceiling:
            status = "within_ceiling"
            break
        if len(history) == 64:
            status = "iteration_limit"
            break
        # Only re-audit when the accepted population has actually changed.
        for step in range(64):
            tau *= multiplier
            auto = [row for row in rows if row[1]["C_platt_5flags"] < tau]
            if len(auto) < previous_auto:
                break
        else:
            status = "unchanged_queue"
            break
        if not auto:
            status = "all_review"
            break
        current, _ = spot_check(auto, fraction, rng)
        previous_auto = len(auto)
    return {**result, "status": status, "final_tau": tau,
            "review_imgs_at_final_tau": sum(row[1]["C_platt_5flags"] >= tau for row in rows)}


def merge_timing_entries(path, rows, timing_fields):
    """Check compatibility before regenerating any of the associated CVAT exports."""
    path = Path(path)
    saved = {}
    if path.is_file():
        with path.open(encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                measured = {name: row[name] for name in timing_fields if row.get(name)}
                if measured:
                    saved[(row["domain"], row["rel_path"])] = measured
    keys = {(row["domain"], row["rel_path"]) for row in rows}
    if saved.keys() - keys:
        raise ValueError(f"{path} has recorded times for a different sample. Export to a new directory.")
    return [{**row, **saved.get((row["domain"], row["rel_path"]), {})} for row in rows]


def write_timing_manifest(path, rows, fields, timing_fields):
    path = Path(path)
    merged = merge_timing_entries(path, rows, timing_fields)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", newline="",
                                     delete=False) as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        writer.writerows(merged)
    os.replace(out.name, path)
