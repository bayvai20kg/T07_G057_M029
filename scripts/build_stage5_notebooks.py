import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
KAGGLE = ROOT / "kaggle"
LEGACY = ROOT / "archive/m29-legacy/kaggle"
SPLITS = {
    "calib": ("3", "0b25eda1993ca170a1430b0daff2c8fadce91eaa8b2743d64f2f9b151f5fa101", 4000),
    "eval": ("4", "ccfe229d3421e549e196baa3e6f865471a29b17bdd5e36370fd2a9302e61eee1", 8000),
    "pilot": ("5", "f7801e751f4fdaa4b59845add0cca5750a0e4690e3b18c7a1778a3ace214bbf5", 8000),
}

SETUP = '''from pathlib import Path
from collections import Counter
import hashlib
import importlib.metadata
import json
import os
import random
import shutil
import subprocess
import sys
import zipfile

import numpy as np
import matplotlib.pyplot as plt
from PIL import Image
from scipy.optimize import lsq_linear, minimize, minimize_scalar

# Điền đường dẫn Kaggle nếu gắn nhiều bản. None sẽ tự tìm đúng phiên bản.
WEIGHT_INPUT = None  # stage5-session.3.zip, thư mục chứa weights/best.pt, hoặc best.pt
DATA_INPUT = None    # bdd-m29-posttrain.zip hoặc thư mục gốc chứa calib/, eval/, pilot/
CALIB_INPUT = None   # EVAL/PILOT: calibration_summary_platt.json, ZIP kết quả CALIB hoặc thư mục chứa summary
CACHE_INPUT = None   # ZIP kết quả cùng split và checkpoint để tính lại báo cáo bằng cache

INPUT = Path("/kaggle/input")
WORK = Path("/kaggle/working")
TEMP = Path("/kaggle/temp/m29-stage5-epoch11")
SPLIT = {split!r}
EXPECTED_IMAGES = {count}
ANNOTATIONS_SHA = {annotations_sha!r}
WEIGHTS_SHA = "0d003f8293d0d6e98a2993f29b8a7c3fe3052e6a10657eeb0d54ef7814f6c898"
ULTRALYTICS = "8.4.210"
POLICY_VERSION = "expected_error_nonnegative_ls_calib_v1"
BATCH_SIZE = 4
DEVICE = 0
PREDICT = dict(imgsz=1280, conf=0.10, iou=0.70, max_det=300, quantize=32, augment=False)
# Giữ cách ghi nhận FP32 để đọc được output CALIB từ phiên Kaggle đang chạy.
inference_provenance = dict(PREDICT)
inference_provenance["half"] = inference_provenance.pop("quantize") == 16
PROVENANCE = dict(model="yolo11l_stage5", epoch=11, weights_sha256=WEIGHTS_SHA,
                  ultralytics=ULTRALYTICS, inference=inference_provenance)
OUT_DIR = WORK / f"stage5_epoch11_{{SPLIT}}"
OUT_DIR.mkdir(parents=True, exist_ok=True)
TEMP.mkdir(parents=True, exist_ok=True)

SUMMARY_NAME = "calibration_summary_platt.json"
CALIB_ZIP_NAME = "stage5_epoch11_calib_results.zip"
ANNOTATIONS_NAME = "annotations_bdd10.json"


def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def input_files(names):
    paths = []
    for folder, dirs, files in os.walk(INPUT):
        dirs[:] = sorted(set(dirs) - {{"images", "labels", "train", "test", "val"}})
        paths.extend(Path(folder) / name for name in sorted(set(files) & names))
    return paths


def resolve_weights():
    cached = TEMP / "stage5-epoch11-best.pt"
    if WEIGHT_INPUT is None and cached.is_file() and sha256_file(cached) == WEIGHTS_SHA:
        return cached
    paths = [Path(WEIGHT_INPUT)] if WEIGHT_INPUT else input_files({{"stage5-session.3.zip", "stage5-session.zip", "best.pt"}})
    for path in paths:
        if path.is_dir():
            nested = path / "weights/best.pt"
            path = nested if nested.is_file() else path / "best.pt"
        if not path.is_file():
            continue
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as archive:
                if "weights/best.pt" not in archive.namelist():
                    continue
                pending = cached.with_suffix(".tmp")
                with archive.open("weights/best.pt") as source, pending.open("wb") as dest:
                    shutil.copyfileobj(source, dest)
                if sha256_file(pending) == WEIGHTS_SHA:
                    return pending.replace(cached)
        elif sha256_file(path) == WEIGHTS_SHA:
            return path
    raise ValueError("Không tìm thấy best.pt đúng Stage 5 epoch 11. Gắn stage5-session.3.zip và nhập WEIGHT_INPUT nếu cần.")


def resolve_dataset():
    member = f"{{SPLIT}}/{{ANNOTATIONS_NAME}}"
    if DATA_INPUT:
        candidates = [Path(DATA_INPUT)]
    else:
        files = input_files({{"bdd-m29-posttrain.zip", ANNOTATIONS_NAME}})
        ann_dirs = [p.parent for p in files if p.name == ANNOTATIONS_NAME]
        candidates = [d for d in ann_dirs if d.name == SPLIT] + [d for d in ann_dirs if d.name != SPLIT]
        candidates += [p for p in files if p.name == "bdd-m29-posttrain.zip"]
    for path in candidates:
        if path.is_dir():
            folder = path if (path / ANNOTATIONS_NAME).is_file() else path / SPLIT
            labels = folder / ANNOTATIONS_NAME
            if labels.is_file() and sha256_file(labels) == ANNOTATIONS_SHA:
                return folder, json.loads(labels.read_bytes())
        elif path.is_file() and path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as archive:
                if member not in archive.namelist():
                    continue
                raw = archive.read(member)
                if hashlib.sha256(raw).hexdigest() != ANNOTATIONS_SHA:
                    continue
                records = json.loads(raw)
                folder = TEMP / SPLIT
                marker = folder / ".extracted"
                if not marker.is_file() or marker.read_text() != ANNOTATIONS_SHA:
                    print(f"Giải nén tập {{SPLIT}} từ {{path.name}}", flush=True)
                    for row in records:
                        archive.extract(f"{{SPLIT}}/{{row['rel_path']}}", TEMP)
                    archive.extract(member, TEMP)
                    marker.write_text(ANNOTATIONS_SHA)
                return folder, records
    raise ValueError(f"Không tìm thấy tập {{SPLIT}} đúng phiên bản. Gắn bdd-m29-posttrain.zip và nhập DATA_INPUT nếu cần.")


def _has_calib_cache(path):
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            return "calib_cache.json" in archive.namelist()
    return (path.parent / "calib_cache.json").is_file()


def resolve_calibration():
    if CALIB_INPUT:
        path = Path(CALIB_INPUT)
        if path.is_dir():
            candidates = [p for p in (path / SUMMARY_NAME, path / CALIB_ZIP_NAME) if p.is_file()]
        else:
            candidates = [path]
    else:
        candidates = [WORK / "stage5_epoch11_calib" / SUMMARY_NAME]
        candidates += input_files({{SUMMARY_NAME, CALIB_ZIP_NAME}})
    full_matches, legacy_matches, rejected = {{}}, {{}}, []
    for path in candidates:
        if not path.is_file():
            continue
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as archive:
                if SUMMARY_NAME not in archive.namelist():
                    continue
                raw = archive.read(SUMMARY_NAME)
        else:
            raw = path.read_bytes()
        summary = json.loads(raw)
        reasons = []
        if summary.get("prediction_provenance") != PROVENANCE:
            reasons.append("prediction_provenance")
        if summary.get("matching_protocol") != "greedy_one_to_one_v1":
            reasons.append("matching_protocol")
        if summary.get("policy_version") != POLICY_VERSION:
            reasons.append("policy_version")
        if summary.get("annotations_sha256") != "{calib_sha}":
            reasons.append("annotations_sha256")
        if reasons:
            rejected.append(f"{{path}} (lệch: {{', '.join(reasons)}})")
            continue
        digest = hashlib.sha256(raw).hexdigest()
        if summary.get("risk_density_model", {{}}).get("fit_split") == "calib":
            full_matches[digest] = (summary, path)
        elif _has_calib_cache(path):
            legacy_matches[digest] = (summary, path)
        else:
            rejected.append(f"{{path}} (thiếu risk_density_model và không có calib_cache.json đi kèm)")
    matches = full_matches or legacy_matches
    if len(matches) != 1:
        detail = "; ".join(rejected) if not matches else ", ".join(str(p) for _, p in matches.values())
        raise ValueError(
            "Cần một kết quả CALIB Stage 5 epoch 11. Gắn output CALIB hoặc trỏ CALIB_INPUT đến đúng file."
            + (f" Chi tiết: {{detail}}" if detail else " Không tìm thấy file calibration_summary_platt.json nào.")
        )
    return next(iter(matches.values()))


def ensure_calib_density_model(calib, source):
    has_all = (calib.get("risk_density_model", {{}}).get("fit_split") == "calib"
               and "cutoffs_density_from_calib" in calib
               and "cutoffs_box_pcal_from_calib" in calib)
    if has_all:
        return calib["risk_density_model"]
    if source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as archive:
            cache = json.loads(archive.read("calib_cache.json"))
            meta = (json.loads(archive.read("calib_cache_metadata.json"))
                    if "calib_cache_metadata.json" in archive.namelist() else None)
    else:
        cache = json.loads((source.parent / "calib_cache.json").read_bytes())
        meta_path = source.parent / "calib_cache_metadata.json"
        meta = json.loads(meta_path.read_bytes()) if meta_path.is_file() else None
    if meta is not None and (meta.get("split") != "calib"
                             or meta.get("prediction_provenance") != calib["prediction_provenance"]
                             or meta.get("annotations_sha256") != calib["annotations_sha256"]):
        raise ValueError("calib_cache_metadata.json không khớp với calibration_summary_platt.json.")
    if len(cache) != 4000:
        raise ValueError(f"calib_cache.json có {{len(cache)}} ảnh, cần 4000 ảnh.")
    temperature, bias = calib["platt_T_star"], calib["platt_b_star"]
    scores = [score_image(row["preds"], "bdd100k", temperature, bias) for row in cache]
    if calib.get("risk_density_model", {{}}).get("fit_split") != "calib":
        counts = [match_predictions(row["preds"], row["gt"])[0] for row in cache]
        calib["risk_density_model"] = fit_error_density(scores, counts)
    if "cutoffs_density_from_calib" not in calib:
        calib["cutoffs_density_from_calib"] = density_cutoffs(scores, calib["risk_density_model"])
    if "cutoffs_box_pcal_from_calib" not in calib:
        box_calib = evaluate_box_review(cache, "bdd100k", temperature, bias)
        calib["cutoffs_box_pcal_from_calib"] = box_calib["cutoffs_box_pcal"]
        calib["box_level_review_calib"] = box_calib
    print("Đã bổ sung risk_density_model + ngưỡng density/box từ calib_cache.json (4,000 ảnh).", flush=True)
    return calib["risk_density_model"]


if SPLIT != "calib":
    calib, CALIB_SOURCE = resolve_calibration()
    risk_model = calib["risk_model"]
    PLATT_T = calib["platt_T_star"]
    PLATT_B = calib["platt_b_star"]
    TAU_BDD_STAR = calib["cutoffs_final_from_calib"]["0.4"]["C_platt_5flags"]
    REVIEW_BUDGET = 0.40

WEIGHTS_PATH = resolve_weights()
SPLIT_DIR, ITEMS = resolve_dataset()
if len(ITEMS) != EXPECTED_IMAGES:
    raise ValueError(f"{{SPLIT}} có {{len(ITEMS)}} ảnh, cần {{EXPECTED_IMAGES}} ảnh.")
SEED = 42
SAMPLE_RATE = 0.05
audit_policy = {{}}
print(f"Stage 5 epoch 11 | {{SPLIT}} | {{len(ITEMS):,}} ảnh | GPU {{DEVICE}} | {{WEIGHTS_PATH}}")
'''

FIT_RISK = '''# Fit trên CALIB với tổng lỗi thực tế sau ghép 1–1 làm nhãn.
calib_scores = [score_image(item["preds"], "bdd100k", PLATT_T, PLATT_B) for item in calib_cache]
feature_names = tuple(calib_scores[0]["risk_features"])
design = np.array([
    [1.0, *(s["risk_features"][name] for name in feature_names)] for s in calib_scores
], dtype=float)
observed_errors = np.array([e["total"] for e in calib_errors], dtype=float)
fit = lsq_linear(design, observed_errors, bounds=(0, np.inf), method="bvls")
if not fit.success or not np.isfinite(fit.x).all():
    raise RuntimeError(f"Không fit được điểm C trên CALIB: {fit.message}")
coefficients = fit.x
risk_model = {
    "fit_split": "calib",
    "fit_images": len(calib_scores),
    "target": "wrong_cls + loc_err + fp_err + fn_err",
    "intercept": float(coefficients[0]),
    "weights": dict(zip(feature_names, map(float, coefficients[1:]), strict=True)),
}
for row in calib_scores:
    row["C_platt_5flags"] = expected_error_count(row["risk_features"], risk_model)
risk_density_model = fit_error_density(calib_scores, calib_errors)
cutoffs_density_from_calib = density_cutoffs(calib_scores, risk_density_model)
box_level_review_calib = evaluate_box_review(calib_cache, "bdd100k", PLATT_T, PLATT_B)
cutoffs_box_pcal_from_calib = box_level_review_calib["cutoffs_box_pcal"]
print("Điểm C đã fit trên CALIB:", risk_model)
print("Ngưỡng mật độ lỗi CALIB:", cutoffs_density_from_calib)
print("Review theo box trên CALIB (30%/40%):", {k: box_level_review_calib["exact_box_budget_pct"][k] for k in ("30", "40")})
'''

INFERENCE = '''import time

cache_file = OUT_DIR / f"{SPLIT}_cache.json"
cache_meta = OUT_DIR / f"{SPLIT}_cache_metadata.json"
cache_identity = dict(prediction_provenance=PROVENANCE, annotations_sha256=ANNOTATIONS_SHA,
                      batch_size=BATCH_SIZE, split=SPLIT)
if CACHE_INPUT:
    with zipfile.ZipFile(CACHE_INPUT) as previous:
        if json.loads(previous.read(cache_meta.name)) != cache_identity:
            raise ValueError("Cache input khác checkpoint, tập dữ liệu hoặc cấu hình suy luận.")
        for path in (cache_file, cache_meta):
            pending = path.with_suffix(".tmp")
            pending.write_bytes(previous.read(path.name))
            pending.replace(path)
if (cache_file.is_file() and cache_meta.is_file()
        and json.loads(cache_meta.read_bytes()) == cache_identity):
    image_cache = json.loads(cache_file.read_bytes())
    if len(image_cache) != len(ITEMS):
        raise ValueError(f"Cache {cache_file} thiếu ảnh.")
    print(f"Đã nạp cache Stage 5 epoch 11 cho {len(image_cache):,} ảnh.")
else:
    import torch

    if not torch.cuda.is_available() or DEVICE >= torch.cuda.device_count():
        raise RuntimeError("Chọn GPU trong Settings → Accelerator rồi chạy lại notebook.")
    try:
        installed = importlib.metadata.version("ultralytics")
    except importlib.metadata.PackageNotFoundError:
        installed = None
    if installed != ULTRALYTICS:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", f"ultralytics=={ULTRALYTICS}"])
    from ultralytics import YOLO

    model = YOLO(str(WEIGHTS_PATH))
    if model.names != dict(enumerate(CLASSES)):
        raise ValueError("Danh sách lớp trong checkpoint không khớp BDD10.")
    image_cache = []
    start = time.perf_counter()
    for i in range(0, len(ITEMS), BATCH_SIZE):
        chunk = ITEMS[i:i + BATCH_SIZE]
        paths = [str(SPLIT_DIR / item["rel_path"]) for item in chunk]
        results = model.predict(paths, device=DEVICE, verbose=False, **PREDICT)
        for item, result in zip(chunk, results, strict=True):
            predictions = [
                {"cls": int(cls), "conf": float(score), "box": box}
                for box, cls, score in zip(result.boxes.xyxy.cpu().tolist(),
                                           result.boxes.cls.cpu().tolist(),
                                           result.boxes.conf.cpu().tolist(), strict=True)
            ]
            ground_truth = [
                {"cls": box["cls_id"], "box": [box["box2d"][k] for k in ("x1", "y1", "x2", "y2")]}
                for box in item["boxes"]
            ]
            image_cache.append(dict(rel_path=item["rel_path"], domain=item["domain"],
                                    width=item["width"], height=item["height"],
                                    preds=predictions, gt=ground_truth))
        if i % (50 * BATCH_SIZE) == 0 or len(image_cache) == len(ITEMS):
            print(f"{len(image_cache):,}/{len(ITEMS):,} ảnh · {(time.perf_counter()-start)/60:.1f} phút", flush=True)
    for path, payload in ((cache_file, image_cache), (cache_meta, cache_identity)):
        pending = path.with_suffix(".tmp")
        with pending.open("w", encoding="utf-8") as f:
            json.dump(payload, f)
        pending.replace(path)
'''


EVAL_COUNT_DIAGNOSTICS = '''def diagnose_risk_count(rows):
    """Compare the frozen expected error count with matched errors per image."""
    predicted = np.array([score["C_platt_5flags"] for _, score, _ in rows])
    actual = np.array([counts["total"] for _, _, counts in rows])
    residual = predicted - actual
    # Equal-size groups in ascending C order; stable ties follow cache order.
    groups = np.array_split(np.argsort(predicted, kind="stable"), min(5, len(rows)))
    return {
        "images": len(rows),
        "predicted_errors_per_image": float(predicted.mean()),
        "observed_errors_per_image": float(actual.mean()),
        "bias_predicted_minus_observed": float(residual.mean()),
        "mae_errors_per_image": float(np.abs(residual).mean()),
        "groups_by_increasing_score": [
            {"images": len(group), "score_min": float(predicted[group].min()),
             "score_max": float(predicted[group].max()),
             "predicted_errors_per_image": float(predicted[group].mean()),
             "observed_errors_per_image": float(actual[group].mean())}
            for group in groups
        ],
    }
'''


def source(cell):
    return "".join(cell["source"])


def make_cell(kind, code):
    cell = dict(cell_type=kind, metadata={}, source=code.splitlines(keepends=True))
    if kind == "code":
        cell.update(execution_count=None, outputs=[])
    return cell


for split, (ordinal, digest, count) in SPLITS.items():
    original = json.loads((LEGACY / f"{ordinal}_{split}.ipynb").read_bytes())
    cells = original["cells"]
    prep_end = {"calib": 3, "eval": 4, "pilot": 5}[split]
    intro = f"""# YOLO11l Stage 5 epoch 11 · {split.upper()}

Gắn `stage5-session.3.zip` và `bdd-m29-posttrain.zip` làm input Kaggle. Chọn một GPU.
Chạy theo thứ tự CALIB → EVAL/PILOT. Hai notebook EVAL và PILOT dùng cùng output CALIB mới.
Khi tách thành nhiều notebook, gắn output của CALIB ở phần Add Input hoặc đưa `calibration_summary_platt.json` vào một input Kaggle.
Cell cấu hình cho phép chỉ định đường dẫn khi cần. Nếu runtime thiếu Ultralytics 8.4.210, bật Internet để cài đúng phiên bản.
Inference toàn ảnh ở 1280, ngưỡng lấy box 0,10. Chính sách review cân nhắc box confidence từ 0,25 với ngưỡng rủi ro khóa từ CALIB.
Điểm C ước lượng số lỗi trên ảnh bằng hồi quy bình phương tối thiểu với hệ số không âm, fit trên CALIB.
Đặc trưng gồm tổng bất định sau Platt, bốn số đếm và tín hiệu ảnh không có box từ 0,25.
EVAL và PILOT nhận hệ số và ngưỡng từ cùng kết quả CALIB.
CALIB cũng fit mô hình mật độ lỗi để đối chiếu O4. Báo cáo so theo ngân sách ảnh và vật thể,
kèm baseline đếm box, công thức C cũ, hai oracle có GT và đường cong lỗi lọt.

""" + source(cells[0]).split("\n",1)[1]
    helper_names = ["review_policy.py", "review_evaluation.py", "stage5_review_metrics.py"]
    if split == "pilot":
        helper_names.append("pilot_audit.py")
    helpers = [(ROOT / "scripts" / name).read_text(encoding="utf-8") for name in helper_names]
    setup = SETUP.format(split=split, count=count, annotations_sha=digest, calib_sha=SPLITS["calib"][1])
    tail = [source(cell) for cell in cells[prep_end+2:]]
    if split == "calib":
        tail[-1] = tail[-1].replace(
            "calib_scores = [score_image(item['preds'], 'bdd100k', PLATT_T, PLATT_B) for item in calib_cache]\n",
            FIT_RISK,
        )
        tail[-1] = tail[-1].replace(
            "    'weights':",
            "    'prediction_provenance': PROVENANCE,\n    'annotations_sha256': ANNOTATIONS_SHA,\n"
            "    'policy_version': POLICY_VERSION,\n    'risk_model': risk_model,\n"
            "    'risk_density_model': risk_density_model,\n"
            "    'cutoffs_density_from_calib': cutoffs_density_from_calib,\n"
            "    'cutoffs_box_pcal_from_calib': cutoffs_box_pcal_from_calib,\n"
            "    'box_level_review_calib': box_level_review_calib,\n    'weights':",
            1,
        )
    else:
        tail[0] = "ensure_calib_density_model(calib, CALIB_SOURCE)\n" + tail[0].replace(
            "report = {'policy_version': 'final_expected_error_sum_5flags',",
            "report = {'policy_version': POLICY_VERSION, 'risk_model': risk_model,\n"
            "          'prediction_provenance': PROVENANCE, 'annotations_sha256': ANNOTATIONS_SHA,",
            1,
        ).replace("dom, PLATT_T, PLATT_B)", "dom, PLATT_T, PLATT_B, risk_model)")
        analysis_lines = (
            "    report.setdefault('risk_benchmark', {})[dom] = compare_review_scores(\n"
            "        rows, calib['risk_density_model']"
            + (", bootstrap_iterations=2000 if dom == 'bdd100k' else 0" if split == "pilot" else ", bootstrap_iterations=2000")
            + ")\n"
            "    report.setdefault('box_level_review', {})[dom] = evaluate_box_review(\n"
            "        image_cache, dom, PLATT_T, PLATT_B,\n"
            "        calib['cutoffs_box_pcal_from_calib'] if dom == 'bdd100k' else None)\n"
        )
        if split == "eval":
            analysis_lines += (
                "    diagnostics = diagnose_risk_count(rows)\n"
                "    report.setdefault('risk_count_diagnostics', {})[dom] = diagnostics\n"
                "    print(f\"{dom}: C dự báo {diagnostics['predicted_errors_per_image']:.2f} lỗi/ảnh, \"\n"
                "          f\"thực tế {diagnostics['observed_errors_per_image']:.2f}, MAE {diagnostics['mae_errors_per_image']:.2f}\")\n"
                "    ci40 = report['risk_benchmark'][dom]['paired_bootstrap_ci95_error_recall_delta_pp']['against']['40']\n"
                "    print(f'{dom}: CI 95% chênh lệch error recall của C tại 40% ảnh (điểm phần trăm):', ci40)\n"
            )
        anchor = "    total = totals(rows)\n"
        density_locked = (
            "    if dom == 'bdd100k':\n"
            "        tau_density = calib['cutoffs_density_from_calib']['0.4']\n"
            "        auto_density = [r for r in rows if expected_error_count(\n"
            "            density_features(r[1]), calib['risk_density_model']) < tau_density]\n"
            "        report.setdefault('locked_density_operating_point_domains', {})[dom] = {\n"
            "            'tau_density_star': tau_density, **partition_report(len(rows), auto_density, total)}\n"
        )
        tail[0] = tail[0].replace(anchor, analysis_lines + anchor + density_locked, 1)
        tail[0] += (
            "\nprint('Mật độ lỗi BDD tại ngưỡng khóa CALIB (O4):', report['locked_density_operating_point_domains']['bdd100k'])\n"
            "print('Review theo box BDD (ngưỡng khóa 30%/40%):', "
            "{k: report['box_level_review']['bdd100k']['locked_from_calib'][k] for k in ('0.3', '0.4')})\n"
        )
        zip_anchor = "zip_path = shutil.make_archive("
        tail[-1] = tail[-1].replace(zip_anchor,
            "plot_leakage(report['risk_benchmark'], OUT_DIR / 'leakage_curve.png')\n" + zip_anchor, 1)
    if split == "pilot":
        tail[-1] = tail[-1].replace("PILOT_DIR", "SPLIT_DIR")
    tail[-1] = tail[-1].replace(f"OUT_DIR.parent / '{split}_results'", f"OUT_DIR.parent / 'stage5_epoch11_{split}_results'")
    notebook = dict(original)
    notebook["cells"] = [
        make_cell("markdown", intro),
        make_cell("code", setup),
        *(dict(make_cell("code", s), metadata={"tags": [Path(name).stem]})
          for name, s in zip(helper_names, helpers, strict=True)),
        make_cell("code", INFERENCE + f"\n{split}_cache = image_cache\n"),
        *([make_cell("code", EVAL_COUNT_DIAGNOSTICS)] if split == "eval" else []),
        *(make_cell("code", s) for s in tail),
    ]
    if notebook["nbformat_minor"] >= 5:
        for i, cell in enumerate(notebook["cells"]):
            cell["id"] = f"stage5-{split}-{i}"
    output = KAGGLE / f"{ordinal}_{split}_stage5_epoch11.ipynb"
    output.write_text(json.dumps(notebook, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(output)
