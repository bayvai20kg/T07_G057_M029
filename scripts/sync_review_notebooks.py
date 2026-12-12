"""Update or check the embedded modules in the standalone Kaggle notebooks."""

import argparse
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMMON = ("review_policy", "review_evaluation", "stage5_review_metrics")
NOTEBOOKS = {"3_calib_stage5_epoch11": COMMON, "4_eval_stage5_epoch11": COMMON,
             "5_pilot_stage5_epoch11": (*COMMON, "pilot_audit")}


def sync(check):
    stale = []
    for name, tags in NOTEBOOKS.items():
        path = ROOT / "kaggle" / (name + ".ipynb")
        nb = json.loads(path.read_text(encoding="utf-8"))
        changed = False
        for tag in tags:
            cells = [cell for cell in nb["cells"] if tag in cell["metadata"].get("tags", [])]
            if len(cells) != 1:
                raise ValueError(f"{path.name}: expected exactly one cell tagged {tag}")
            source = (ROOT / "scripts" / f"{tag}.py").read_text(encoding="utf-8").splitlines(True)
            if cells[0]["source"] != source:
                changed = True
                cells[0]["source"] = source
        if changed:
            stale.append(path.name)
            if not check:
                newline = "\r\n" if b"\r\n" in path.read_bytes() else "\n"
                path.write_text(json.dumps(nb, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline=newline)
    if check and stale:
        raise SystemExit("Update embedded modules: " + ", ".join(stale))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    sync(parser.parse_args().check)
