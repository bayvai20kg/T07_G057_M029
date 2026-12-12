"""Evaluate work saved and errors caught at the same review budget."""

import numpy as np
from scipy.optimize import lsq_linear

if "expected_error_count" not in globals():
    from scripts.review_policy import expected_error_count, match_predictions, platt_probabilities
if "partition_report" not in globals():
    from scripts.review_evaluation import partition_report, percent, totals


def density_features(score):
    boxes = max(score["box_count"], 1)
    return {name: value / boxes if name != "no_high_box" else value
            for name, value in score["risk_features"].items()}


def fit_error_density(scores, counts):
    """Fit errors per GT on CALIB, weighting by the number of GT objects."""
    rows = [(density_features(score), count) for score, count in zip(scores, counts, strict=True)
            if count["n_gt"]]
    if not rows:
        raise ValueError("CALIB has no ground-truth objects for density fitting.")
    keys = tuple(rows[0][0])
    design = np.array([[1.0, *(features[name] for name in keys)] for features, _ in rows])
    objects = np.array([count["n_gt"] for _, count in rows], dtype=float)
    density = np.array([count["total"] for _, count in rows], dtype=float) / objects
    scale = np.sqrt(objects)
    fit = lsq_linear(design * scale[:, None], density * scale, bounds=(0, np.inf), method="bvls")
    if not fit.success or not np.isfinite(fit.x).all():
        raise ValueError(f"Cannot fit review error density: {fit.message}")
    return {"fit_split": "calib", "fit_images": len(rows), "target": "errors_per_gt",
            "intercept": float(fit.x[0]), "weights": dict(zip(keys, map(float, fit.x[1:]), strict=True))}


def paired_error_recall_ci(errors, orders, iterations, seed):
    """Resample whole images jointly, recomputing the top-K for every policy."""
    pairs = ("A_raw_conf", "box_count", "C_fixed_weights")
    samples = {str(budget): {mode: [] for mode in pairs} for budget in (30, 40, 50)}
    n = len(errors)
    rng = np.random.default_rng(seed)
    probabilities = np.full(n, 1 / n)
    for start in range(0, iterations, 64):
        counts = rng.multinomial(n, probabilities, size=min(64, iterations-start))
        denominators = counts @ errors
        for budget, comparison in samples.items():
            rates = {}
            for mode in (*pairs, "C_platt_5flags"):
                order = orders[mode]
                ordered = counts[:, order]
                preceding = np.cumsum(ordered, axis=1) - ordered
                selected = np.clip(round(n * int(budget) / 100) - preceding, 0, ordered)
                rates[mode] = 100 * (selected @ errors[order])[denominators > 0] / denominators[denominators > 0]
            for mode, values in comparison.items():
                values.extend(rates["C_platt_5flags"] - rates[mode])
    return {budget: {mode: np.quantile(values, (0.025, 0.975)).tolist() if values else None
                     for mode, values in metrics.items()} for budget, metrics in samples.items()}


def compare_review_scores(rows, density_model, *, bootstrap_iterations=0, seed=42):
    observed = totals(rows)
    n = len(rows)
    errors = np.array([item[2]["total"] for item in rows], dtype=np.int64)
    objects = np.array([item[2]["n_gt"] for item in rows], dtype=np.int64)
    scores = [item[1] for item in rows]
    candidates = {key: [score[key] for score in scores] for key in
                  ("A_raw_conf", "B_platt_only", "C_platt_5flags", "C_fixed_weights", "box_count")}
    candidates["mean_platt_uncertainty"] = [
        score["risk_features"]["platt_uncertainty_sum"] / max(score["n_high"], 1) for score in scores]
    candidates["learned_error_density"] = [
        expected_error_count(density_features(score), density_model) for score in scores]
    candidates["oracle_gt_count"] = objects
    candidates["oracle_error_count"] = errors
    orders = {mode: np.argsort(-np.asarray(values), kind="stable") for mode, values in candidates.items()}
    image_budgets = {}
    object_budgets = {}
    leakage = {}
    for mode, order in orders.items():
        sorted_rows = [rows[i] for i in order]
        ordered_objects = np.cumsum(objects[order])
        ordered_errors = np.concatenate(([0], np.cumsum(errors[order])))
        for budget in (30, 40, 50):
            k = round(n * budget / 100)
            image_budgets.setdefault(str(budget), {})[mode] = partition_report(n, sorted_rows[k:], observed)
        for budget in (40, 50, 60):
            cap = observed["n_gt"] * budget / 100
            k = int(np.searchsorted(ordered_objects, cap, side="right"))
            object_budgets.setdefault(str(budget), {})[mode] = partition_report(n, sorted_rows[k:], observed)
        leakage[mode] = [
            {"review_image_pct": budget,
             "errors_left_per_100_gt": round(100 * (observed["total"] - int(ordered_errors[round(n*budget/100)]))
                                             / observed["n_gt"], 4) if observed["n_gt"] else None}
            for budget in range(0, 101, 5)
        ]
    result = {"equal_image_budget_pct": image_budgets, "gt_budget_caps_pct": object_budgets,
              "leakage_by_image_budget": leakage}
    if bootstrap_iterations:
        result["paired_bootstrap_ci95_error_recall_delta_pp"] = {
            "iterations": bootstrap_iterations, "seed": seed, "unit": "image", "reference": "C_platt_5flags",
            "against": paired_error_recall_ci(errors, orders, bootstrap_iterations, seed)}
    return result


def plot_leakage(benchmarks, path):
    import matplotlib.pyplot as plt

    modes = {"C_platt_5flags": "Điểm C", "C_fixed_weights": "C trọng số cũ",
             "box_count": "Đếm box", "learned_error_density": "Mật độ lỗi học từ CALIB",
             "oracle_error_count": "Oracle số lỗi"}
    fig, axes = plt.subplots(1, len(benchmarks), figsize=(6 * len(benchmarks), 4), squeeze=False)
    for ax, (domain, benchmark) in zip(axes.flat, benchmarks.items(), strict=True):
        for key, label in modes.items():
            curve = benchmark["leakage_by_image_budget"][key]
            ax.plot([point["review_image_pct"] for point in curve],
                    [point["errors_left_per_100_gt"] for point in curve], label=label)
        ax.set(xlabel="Ảnh review (%)", ylabel="Lỗi còn lại / 100 GT",
               title="BDD100K" if domain == "bdd100k" else "KITTI · 5 lớp chung")
        ax.grid(alpha=0.25)
        ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def density_cutoffs(scores, density_model, budgets=(0.3, 0.4, 0.5)):
    """Lock learned_error_density thresholds on CALIB at exact image budgets."""
    values = sorted((expected_error_count(density_features(score), density_model) for score in scores), reverse=True)
    n = len(values)
    if not n:
        raise ValueError("Cannot compute density cutoffs without images.")
    return {str(budget): float(values[max(round(n * budget) - 1, 0)]) for budget in budgets}


def evaluate_box_review(items, domain, temperature, bias, locked_cutoffs=None, budgets=(20, 30, 40, 50)):
    """Evaluate box-level review by lowest Platt probability on box errors (FP + loc + wrong_cls)."""
    pairs = []
    for item in items:
        if item.get("domain", "bdd100k") == domain:
            _, labels = match_predictions(item["preds"], item["gt"], domain)
            pairs.extend(labels)
    if not pairs:
        return {"total_boxes": 0, "total_box_errors": 0, "box_error_rate_pct": None,
                "exact_box_budget_pct": {}, "cutoffs_box_pcal": {}}
    raw = np.array([conf for conf, _ in pairs], dtype=float)
    is_err = np.array([not tp for _, tp in pairs], dtype=np.int64)
    pcal = platt_probabilities(raw, temperature, bias)
    order = np.argsort(pcal, kind="stable")
    pcal_s, err_s = pcal[order], is_err[order]
    n = len(err_s)
    total_err = int(err_s.sum())

    def summarize(review_count, caught, cutoff):
        auto_count = n - review_count
        leaked = total_err - caught
        review_pct = percent(review_count, n)
        recall_pct = percent(caught, total_err)
        return {
            "pcal_cutoff": float(cutoff) if cutoff is not None else None,
            "review_boxes": int(review_count),
            "review_boxes_pct": review_pct,
            "auto_boxes": int(auto_count),
            "box_errors_caught": int(caught),
            "box_errors_leaked": int(leaked),
            "box_error_recall_pct": recall_pct,
            "lift_vs_random": round(recall_pct / review_pct, 4) if recall_pct is not None and review_pct else None,
            "auto_accept_precision_pct": percent(auto_count - leaked, auto_count),
            "auto_accept_box_error_rate_pct": percent(leaked, auto_count),
        }

    exact, cutoffs = {}, {}
    for pct in budgets:
        k = round(n * pct / 100)
        cutoff = float(pcal_s[k - 1]) if k else 0.0
        exact[str(pct)] = summarize(k, int(err_s[:k].sum()), cutoff)
        cutoffs[str(pct / 100)] = cutoff

    result = {
        "total_boxes": n,
        "total_box_errors": total_err,
        "box_error_rate_pct": percent(total_err, n),
        "exact_box_budget_pct": exact,
        "cutoffs_box_pcal": cutoffs,
    }
    if locked_cutoffs:
        locked = {}
        for key, tau in locked_cutoffs.items():
            mask = pcal <= float(tau)
            locked[str(key)] = summarize(int(mask.sum()), int(is_err[mask].sum()), tau)
        result["locked_from_calib"] = locked
    return result
