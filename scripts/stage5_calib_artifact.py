"""Extend and package the completed Stage 5 CALIB without repeating YOLO inference."""

import json
from pathlib import Path
import zipfile

from scripts.review_policy import match_predictions, score_image
from scripts.stage5_review_metrics import density_cutoffs, evaluate_box_review, fit_error_density

ROOT = Path(__file__).resolve().parents[1]
CALIB = ROOT / "results/calib"
POLICY_VERSION = "expected_error_nonnegative_ls_calib_v1"


def main():
    summary_path = CALIB / "calibration_summary_platt.json"
    summary = json.loads(summary_path.read_bytes())
    metadata = json.loads((CALIB / "calib_cache_metadata.json").read_bytes())
    cache = json.loads((CALIB / "calib_cache.json").read_bytes())
    if (metadata["split"] != "calib" or summary["policy_version"] != POLICY_VERSION
            or metadata["prediction_provenance"] != summary["prediction_provenance"]
            or metadata["annotations_sha256"] != summary["annotations_sha256"]
            or summary["prediction_provenance"]["epoch"] != 11 or len(cache) != 4000):
        raise ValueError("CALIB result and cache do not match Stage 5 epoch 11.")

    temperature, bias = summary["platt_T_star"], summary["platt_b_star"]
    scores = [score_image(row["preds"], "bdd100k", temperature, bias) for row in cache]
    counts = [match_predictions(row["preds"], row["gt"])[0] for row in cache]
    summary["risk_density_model"] = fit_error_density(scores, counts)
    summary["cutoffs_density_from_calib"] = density_cutoffs(scores, summary["risk_density_model"])
    box_report = evaluate_box_review(cache, "bdd100k", temperature, bias)
    summary["cutoffs_box_pcal_from_calib"] = box_report["cutoffs_box_pcal"]
    summary["box_level_review_calib"] = box_report
    pending = summary_path.with_suffix(".tmp")
    pending.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    pending.replace(summary_path)

    bundle = ROOT / "kaggle_upload/stage5_epoch11_calib_results.zip"
    pending_bundle = bundle.with_suffix(".tmp")
    files = ("calib_cache_metadata.json", "calib_cache.json", "calibration_summary_platt.json",
             "calib_cutoffs_final.json", "reliability_diagram_platt.png")
    with zipfile.ZipFile(pending_bundle, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in files:
            archive.write(CALIB / name, name)
    with zipfile.ZipFile(pending_bundle) as archive:
        if archive.testzip() is not None:
            raise OSError("Invalid CALIB bundle.")
    pending_bundle.replace(bundle)
    print(bundle)


if __name__ == "__main__":
    main()
