"""Compare count C with Platt box errors plus predicted FN at 40% review.

Run from the project root: python -m scripts.calib_split_risk_cv
"""

import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.optimize import lsq_linear, minimize

from scripts.review_policy import match_predictions, platt_probabilities, score_image


CALIB = Path(__file__).resolve().parents[1] / "results" / "calib"
SEED = 42
FOLDS = 5
BUDGET = 0.4
ERRORS = ("wrong_cls", "loc_err", "fp_err", "fn_err")
POLICIES = ("current", "split")


def fit_platt(training_pairs):
    confidence, truth = np.asarray(training_pairs, dtype=float).T

    def nll(params):
        p = np.clip(platt_probabilities(confidence, *params), 1e-7, 1 - 1e-7)
        return -np.mean(truth * np.log(p) + (1 - truth) * np.log1p(-p))

    fit = minimize(nll, [1.0, 0.0], bounds=[(0.2, 5.0), (-5.0, 5.0)], method="L-BFGS-B")
    if not fit.success:
        raise RuntimeError(fit.message)
    return fit.x


def fit_count(design, target):
    fit = lsq_linear(design, target, bounds=(0, np.inf), method="bvls")
    if not fit.success:
        raise RuntimeError(fit.message)
    return fit.x


def review_metrics(errors, selected):
    all_counts = errors.sum(axis=0)
    caught = errors[selected].sum(axis=0)
    box_errors = int(caught[:3].sum())
    return {
        "review_images": len(selected),
        "errors_caught": int(caught.sum()),
        "box_errors_caught": box_errors,
        "fn_caught": int(caught[-1]),
        "error_recall_pct": float(100 * caught.sum() / all_counts.sum()),
        "box_error_recall_pct": float(100 * box_errors / all_counts[:3].sum()),
        "fn_recall_pct": float(100 * caught[-1] / all_counts[-1]),
    }


def bootstrap_delta(folds, scores, total_errors, iterations=2000):
    """Paired image bootstrap within held-out folds, conditional on their fitted models."""
    rng = np.random.default_rng(SEED + 1)
    delta = np.zeros(iterations)
    denominator = np.zeros(iterations)
    for valid in folds:
        n = len(valid)
        k = round(n * BUDGET)
        orders = [np.argsort(-scores[name][valid], kind="stable") for name in POLICIES]
        for start in range(0, iterations, 64):
            chunk = slice(start, min(start + 64, iterations))
            freq = rng.multinomial(n, np.full(n, 1 / n), size=chunk.stop - start)
            denominator[chunk] += freq @ total_errors[valid]
            for sign, order in zip((-1, 1), orders, strict=True):
                copies = freq[:, order]
                before = copies.cumsum(axis=1) - copies
                selected = np.clip(k - before, 0, copies)
                delta[chunk] += sign * (selected @ total_errors[valid[order]])
    return np.quantile(100 * delta / denominator, [0.025, 0.975]).tolist()


def main():
    raw = (CALIB / "calib_cache.json").read_bytes()
    images = json.loads(raw)
    metadata = json.loads((CALIB / "calib_cache_metadata.json").read_bytes())
    summary = json.loads((CALIB / "calibration_summary_platt.json").read_bytes())
    if (metadata["split"] != "calib" or len(images) != 4000
            or metadata["prediction_provenance"] != summary["prediction_provenance"]
            or metadata["annotations_sha256"] != summary["annotations_sha256"]
            or len({row["rel_path"] for row in images}) != len(images)
            or any(row["domain"] != "bdd100k" for row in images)):
        raise ValueError("Expected the 4,000 unique BDD CALIB images for the fitted checkpoint.")

    matched = [match_predictions(row["preds"], row["gt"]) for row in images]
    errors = np.array([[counts[key] for key in ERRORS] for counts, _ in matched])
    total = errors.sum(axis=1)
    all_indices = np.arange(len(images))
    permutation = np.random.default_rng(SEED).permutation(all_indices)
    folds = [np.sort(part) for part in np.array_split(permutation, FOLDS)]
    scores = {name: np.empty(len(images)) for name in POLICIES}
    selections = {name: [] for name in POLICIES}
    fold_reports = []
    for fold, valid in enumerate(folds, start=1):
        train = np.setdiff1d(all_indices, valid, assume_unique=True)
        platt = fit_platt([pair for i in train for pair in matched[i][1]])
        features = [score_image(row["preds"], "bdd100k", *platt)["risk_features"] for row in images]
        names = list(features[0])
        design = np.array([[1.0, *(row[key] for key in names)] for row in features])
        current = fit_count(design[train], total[train])
        fn = fit_count(design[train], errors[train, -1])
        scores["current"][valid] = design[valid] @ current
        box_estimate = design[valid, 1 + names.index("platt_uncertainty_sum")]
        scores["split"][valid] = box_estimate + design[valid] @ fn
        result = {"fold": fold, "train_images": len(train), "validation_images": len(valid),
                  "platt_T_b": platt.tolist(), "feature_names": ["intercept", *names],
                  "current_coefficients": current.tolist(), "fn_coefficients": fn.tolist(),
                  "total_errors": int(total[valid].sum())}
        for name in POLICIES:
            order = np.argsort(-scores[name][valid], kind="stable")
            chosen = order[:round(len(valid) * BUDGET)]
            result[name] = review_metrics(errors[valid], chosen)
            selections[name].extend(valid[chosen])
        fold_reports.append(result)

    pooled = {name: review_metrics(errors, indices) for name, indices in selections.items()}
    report = {
        "cache_sha256": hashlib.sha256(raw).hexdigest(), "metadata": metadata,
        "seed": SEED, "budget_fraction_per_fold": BUDGET, "folds": fold_reports,
        "box_target": "wrong_cls + loc_err + fp_err", "fn_target": "unmatched GT",
        "current": "nonnegative least squares fit to total matched errors",
        "split": "sum(1 - p_TP) for high boxes + nonnegative least squares fit to fn_err",
        "all_error_counts": dict(zip(ERRORS, map(int, errors.sum(axis=0)), strict=True)),
        "pooled_out_of_fold": pooled,
        "split_minus_current_pp": pooled["split"]["error_recall_pct"] - pooled["current"]["error_recall_pct"],
        "paired_ci95_delta_pp": bootstrap_delta(folds, scores, total),
        "ci_method": "2000 paired within-fold image bootstrap draws, top 40% reselected, models held fixed",
    }
    path = CALIB / "split_risk_cv_40.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("pooled_out_of_fold", "split_minus_current_pp",
                                                   "paired_ci95_delta_pp")}, indent=2))


if __name__ == "__main__":
    main()
