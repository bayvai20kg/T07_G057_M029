"""Build a portable archive from the demo and the policy files it imports."""

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO_FILES = (
    ".gitignore", "README.md", "app.py", "cvat.py", "cvat_workflow.py", "gt_cross.py", "sample.py",
    "timing_study.py",
    "requirements.txt", "run.ps1", "run.sh", "web/app.js", "web/index.html",
    "web/style.css", "web/manifest-example.json",
)
CALIBRATION = "results/calib/calibration_summary_platt.json"


def main():
    output = ROOT / "review_demo/.local/M29-Review-Stage5-Epoch11.zip"
    output.parent.mkdir(exist_ok=True)
    original_calibration = json.loads((ROOT / CALIBRATION).read_bytes())
    calibration = {key: original_calibration[key] for key in
                   ("prediction_provenance", "policy_version", "risk_model",
                    "platt_T_star", "platt_b_star", "cutoffs_final_from_calib")}
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in ("scripts/review_policy.py", *(f"review_demo/{p}" for p in DEMO_FILES)):
            archive.write(ROOT / name, name)
        archive.writestr(CALIBRATION, json.dumps(calibration, indent=2))
    print(output)


if __name__ == "__main__":
    main()
