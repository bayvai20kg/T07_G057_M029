"""Buoc 2: xuat task CVAT co san dap an (box GT xanh + box MODEL do) cho nguoi cham.

  python -m scripts.gt_audit.export_cvat build --repo . --suspects results/gt_audit/suspects --split pilot \
         --top-pct 10 --control-frac 0.10 --out results/gt_audit/cvat/pilot [--images-dir /path/bdd/images]
  python -m scripts.gt_audit.export_cvat stage --task-dir results/gt_audit/cvat/pilot --images-dir /path/bdd/images

- Chon cac anh dau danh sach (--top-pct % so anh cua split, hoac --top-n, hoac --min-conf).
- Tron them --control-frac (mac dinh 10%) anh KHONG nghi van, chon ngau nhien (seed co dinh). Moi anh doi
  chung co toi da 2 box MODEL "moi" (model va GT dong y) de nguoi cham khong phan biet duoc anh doi chung.
- Tron ngau nhien toan bo hang doi, doi ten anh thanh <so thu tu>_<ten goc>.jpg, chia task --chunk anh.
- --annotators 2 --overlap 1.0: moi task tao 2 ban (A, B) de 2 nguoi cham doc lap. overlap < 1: chi phan
  overlap duoc cham doi, phan con lai chia deu.
Dau ra: labels_cvat.json (dan vao Raw labels), task_XX_<A|B>/annotations.xml, task_XX_<A|B>/images.txt,
manifest.csv (khoa map sid -> loai/doi chung; KHONG dua cho nguoi cham), images_map.csv.
"""
import argparse
import json
import random
import shutil
from collections import defaultdict
from pathlib import Path

from .common import (CLASSES, allowed, cvat_labels, load_cache, match_detailed, read_csv, stable_id,
                     write_csv, write_cvat_xml)

MANIFEST_FIELDS = ["sid", "split", "rel_path", "cvat_name", "task", "annotators", "is_control", "type",
                   "pred_idx", "gt_idx", "model_cls", "gt_cls", "conf", "iou", "image_rank"]


def image_sizes(repo, split):
    p = Path(repo) / f"dataset/{split}/annotations_bdd10.json"
    if not p.is_file():
        return {}
    return {a["rel_path"]: (a.get("width", 1280), a.get("height", 720)) for a in json.loads(p.read_text())}


def select(images, args, n_split):
    if args.min_conf is not None:
        return [im for im in images if float(im["max_conf"]) >= args.min_conf]
    k = args.top_n if args.top_n else int(round(args.top_pct / 100 * n_split))
    return images[:k]


def build(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    cache = {it["rel_path"]: it for it in load_cache(args.repo, args.split) if it["domain"] == args.domain}
    sizes = image_sizes(args.repo, args.split)
    sus_dir = Path(args.suspects)
    flagged = read_csv(sus_dir / f"images_{args.split}.csv")
    suspects = read_csv(sus_dir / f"suspects_{args.split}.csv")
    chosen = select(flagged, args, len(cache))
    chosen_paths = {im["rel_path"] for im in chosen}
    flagged_paths = {im["rel_path"] for im in flagged}
    by_img = defaultdict(list)
    for s in suspects:
        if s["rel_path"] in chosen_paths:
            by_img[s["rel_path"]].append(s)
    # controls: random non-suspect images, with up to 2 decoy pairs (model agrees with GT)
    pool = sorted(rp for rp in cache if rp not in flagged_paths)
    n_ctrl = int(round(args.control_frac * len(chosen)))
    controls = rng.sample(pool, min(n_ctrl, len(pool)))
    for rp in controls:
        it = cache[rp]
        pairs, _ = match_detailed(it["preds"], it["gt"], args.domain)
        tps = [p for p in pairs if p["outcome"] == "tp" and it["preds"][p["pred_idx"]]["conf"] >= 0.5]
        for pr in rng.sample(tps, min(2, len(tps))):
            p, g = it["preds"][pr["pred_idx"]], it["gt"][pr["gt_idx"]]
            by_img[rp].append(dict(sid=stable_id(args.split, rp, "doi_chung", pr["pred_idx"], pr["gt_idx"]),
                                   split=args.split, rel_path=rp, type="doi_chung", pred_idx=pr["pred_idx"],
                                   gt_idx=pr["gt_idx"], model_cls=CLASSES[p["cls"]], gt_cls=CLASSES[g["cls"]],
                                   conf=round(p["conf"], 4), iou=round(pr["iou"], 4), image_rank=""))
        by_img.setdefault(rp, [])
    queue = [im["rel_path"] for im in chosen] + controls
    rng.shuffle(queue)
    ctrl_set = set(controls)
    # annotator assignment
    n_over = int(round(args.overlap * len(queue)))
    assign = {}
    for i, rp in enumerate(queue):
        if args.annotators == 1:
            assign[rp] = "A"
        elif i < n_over:
            assign[rp] = "AB"
        else:
            assign[rp] = "A" if (i - n_over) % 2 == 0 else "B"
    names = {rp: f"{i + 1:05d}_{Path(rp).name}" for i, rp in enumerate(queue)}
    tasks = {rp: f"task_{i // args.chunk + 1:02d}" for i, rp in enumerate(queue)}
    al = allowed(args.domain)
    task_imgs = defaultdict(list)
    manifest, imap = [], []
    for rp in queue:
        it = cache[rp]
        w, h = sizes.get(rp, (1280, 720))
        shapes = [dict(label="GT", box=g["box"], attrs=dict(lop=CLASSES[g["cls"]], gt_idx=gi, xoa_box="false"))
                  for gi, g in enumerate(it["gt"]) if g["cls"] in al]
        for s in by_img[rp]:
            p = it["preds"][int(s["pred_idx"])]
            shapes.append(dict(label="MODEL", box=p["box"], attrs=dict(
                lop=CLASSES[p["cls"]], sid=s["sid"], conf=f'{p["conf"]:.2f}', quyet_dinh="chua_cham",
                y_kien_A="", y_kien_B="")))
            manifest.append({**s, "cvat_name": names[rp], "task": tasks[rp], "annotators": assign[rp],
                             "is_control": int(rp in ctrl_set)})
        if not by_img[rp]:
            manifest.append(dict(sid=stable_id(args.split, rp, "doi_chung_trong"), split=args.split, rel_path=rp,
                                 cvat_name=names[rp], task=tasks[rp], annotators=assign[rp], is_control=1,
                                 type="doi_chung_trong"))
        im = dict(name=names[rp], width=w, height=h, shapes=shapes)
        for a in assign[rp]:
            task_imgs[f"{tasks[rp]}_{a}"].append(im)
        imap.append(dict(cvat_name=names[rp], rel_path=rp, task=tasks[rp], annotators=assign[rp]))
    for t, ims in sorted(task_imgs.items()):
        ims = sorted(ims, key=lambda x: x["name"])
        write_cvat_xml(out / t / "annotations.xml", ims, task_name=f"gt_audit_{args.split}_{t}")
        (out / t / "images.txt").write_text("\n".join(x["name"] for x in ims) + "\n", encoding="utf-8")
    (out / "labels_cvat.json").write_text(json.dumps(cvat_labels(), indent=1, ensure_ascii=False), encoding="utf-8")
    write_csv(out / "manifest.csv", manifest, MANIFEST_FIELDS)
    write_csv(out / "images_map.csv", imap, ["cvat_name", "rel_path", "task", "annotators"])
    info = dict(split=args.split, n_split_images=len(cache), n_suspect_images=len(chosen), n_controls=len(controls),
                n_queue=len(queue), n_model_boxes_to_judge=sum(len(by_img[rp]) for rp in queue),
                tasks=sorted(task_imgs), selection=dict(top_pct=args.top_pct, top_n=args.top_n, min_conf=args.min_conf),
                min_max_conf_selected=min((float(im["max_conf"]) for im in chosen), default=None),
                seed=args.seed, annotators=args.annotators, overlap=args.overlap)
    (out / "export_info.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    print(json.dumps(info))
    if args.images_dir:
        stage(argparse.Namespace(task_dir=str(out), images_dir=args.images_dir))


def stage(args):
    """Copy images from a local BDD folder into task_XX_*/images/ with the queue names."""
    src = {p.name: p for p in Path(args.images_dir).rglob("*.jpg")}
    out = Path(args.task_dir)
    rows = read_csv(out / "images_map.csv")
    missing = 0
    for r in rows:
        p = src.get(Path(r["rel_path"]).name)
        if p is None:
            missing += 1
            continue
        for a in r["annotators"]:
            d = out / f'{r["task"]}_{a}' / "images"
            d.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, d / r["cvat_name"])
    print(f"staged {len(rows) - missing}/{len(rows)} images, missing {missing}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--repo", default=".", help="repo root (results/*_cache.json, scripts/)")
    b.add_argument("--suspects", required=True)
    b.add_argument("--split", required=True, choices=["eval", "pilot"])
    b.add_argument("--out", required=True)
    b.add_argument("--domain", default="bdd100k")
    b.add_argument("--top-pct", type=float, default=10.0)
    b.add_argument("--top-n", type=int)
    b.add_argument("--min-conf", type=float)
    b.add_argument("--control-frac", type=float, default=0.10)
    b.add_argument("--annotators", type=int, default=2, choices=[1, 2])
    b.add_argument("--overlap", type=float, default=1.0)
    b.add_argument("--chunk", type=int, default=250)
    b.add_argument("--seed", type=int, default=2026)
    b.add_argument("--images-dir")
    s = sub.add_parser("stage")
    s.add_argument("--task-dir", required=True)
    s.add_argument("--images-dir", required=True)
    args = ap.parse_args(argv)
    build(args) if args.cmd == "build" else stage(args)


if __name__ == "__main__":
    main()
