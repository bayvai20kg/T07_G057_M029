"""Buoc 1: loc va xep hang nghi van GT sai tren EVAL va PILOT (BDD100K).

Nghi van (moi dong = 1 box model bat dong voi GT):
  thieu_nhan : model tu tin (conf >= --conf-missing, mac dinh 0.70) nhung khong ghep duoc GT nao
               (IoU < 0.10 voi GT con trong) va khong phai box trung lap (IoU < 0.50 voi moi GT).
  sai_lop    : ghep voi GT o IoU >= 0.50 nhung khac lop, conf >= --conf-class (0.50).
  box_lech   : ghep voi GT o 0.30 <= IoU < 0.50, conf >= --conf-shift (0.50).
Anh duoc xep theo: (co model thu 2 dong y truoc neu co) -> conf lon nhat -> so nghi van.

Dau ra (--out): suspects_<split>.csv, images_<split>.csv, stats_<split>.json, suspect_summary.md
Chay: python -m scripts.gt_audit.find_suspects --repo . --out results/gt_audit/suspects
"""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from .common import (CLASSES, area, iou, load_cache, load_policy, match_detailed, platt,
                     stable_id, write_csv, import_repo)

SUSPECT_FIELDS = ["sid", "split", "rel_path", "image_rank", "type", "pred_idx", "gt_idx",
                  "model_cls", "gt_cls", "conf", "p_cal", "iou", "max_iou_any_gt", "area_px2",
                  "vote2", "x1", "y1", "x2", "y2", "gx1", "gy1", "gx2", "gy2"]
IMAGE_FIELDS = ["image_rank", "split", "rel_path", "n_suspects", "n_thieu_nhan", "n_sai_lop",
                "n_box_lech", "max_conf", "any_vote2", "n_gt", "n_pred_025", "policy_score",
                "partition", "cum_images", "cum_pct_images"]


def second_votes(second_preds, rel_path, pred, typ, gt_box):
    """Model 2 dong y voi model 1 (khac GT)?  second_preds: {rel_path: [pred,...]}."""
    if second_preds is None:
        return ""
    for q in second_preds.get(rel_path, []):
        if q["conf"] < 0.5 or iou(q["box"], pred["box"]) < 0.5:
            continue
        if typ == "box_lech" and gt_box is not None and iou(q["box"], gt_box) >= 0.5:
            continue
        if typ == "sai_lop" and q["cls"] != pred["cls"]:
            continue
        return 1
    return 0


def find(items, split, pol, args, second_preds, score_fn):
    suspects, images = [], []
    for it in items:
        if it["domain"] != args.domain:
            continue
        preds, gt, rp = it["preds"], it["gt"], it["rel_path"]
        pairs, _ = match_detailed(preds, gt, args.domain)
        found = []
        for pr in pairs:
            p = preds[pr["pred_idx"]]
            g = gt[pr["gt_idx"]] if pr["gt_idx"] is not None else None
            max_any = max((iou(p["box"], x["box"]) for x in gt), default=0.0)
            typ = None
            if pr["outcome"] == "fp_err" and p["conf"] >= args.conf_missing and max_any < 0.5 \
                    and area(p["box"]) >= args.min_area:
                typ = "thieu_nhan"
            elif pr["outcome"] == "wrong_cls" and p["conf"] >= args.conf_class:
                typ = "sai_lop"
            elif pr["outcome"] == "loc_err" and pr["iou"] >= 0.30 and p["conf"] >= args.conf_shift:
                typ = "box_lech"
            if typ is None:
                continue
            gb = g["box"] if g else None
            found.append(dict(
                sid=stable_id(split, rp, typ, pr["pred_idx"], pr["gt_idx"]), split=split, rel_path=rp,
                type=typ, pred_idx=pr["pred_idx"], gt_idx="" if g is None else pr["gt_idx"],
                model_cls=CLASSES[p["cls"]], gt_cls=CLASSES[g["cls"]] if g else "",
                conf=round(p["conf"], 4), p_cal=round(float(platt([p["conf"]], pol["T"], pol["b"])[0]), 4),
                iou=round(pr["iou"], 4), max_iou_any_gt=round(max_any, 4), area_px2=round(area(p["box"]), 1),
                vote2=second_votes(second_preds, rp, p, typ, gb),
                x1=p["box"][0], y1=p["box"][1], x2=p["box"][2], y2=p["box"][3],
                gx1=gb[0] if gb else "", gy1=gb[1] if gb else "", gx2=gb[2] if gb else "", gy2=gb[3] if gb else ""))
        sc = score_fn(preds, args.domain, pol["T"], pol["b"], pol.get("risk_model"))["C_platt_5flags"]
        img = dict(split=split, rel_path=rp, n_gt=len(gt),
                   n_pred_025=sum(p["conf"] >= 0.25 for p in preds), policy_score=round(sc, 4),
                   partition="auto" if sc < pol["tau"] else "review", n_suspects=len(found))
        c = Counter(s["type"] for s in found)
        img.update(n_thieu_nhan=c["thieu_nhan"], n_sai_lop=c["sai_lop"], n_box_lech=c["box_lech"],
                   max_conf=max((s["conf"] for s in found), default=0.0),
                   any_vote2=max((s["vote2"] for s in found if s["vote2"] != ""), default=""))
        images.append(img)
        suspects.extend(found)
    # rank: images with suspects first; model-2 agreement first; then max conf; then count
    flagged = [im for im in images if im["n_suspects"]]
    flagged.sort(key=lambda im: (-(im["any_vote2"] or 0), -im["max_conf"], -im["n_suspects"], im["rel_path"]))
    rank = {im["rel_path"]: i + 1 for i, im in enumerate(flagged)}
    n = len(images)
    for i, im in enumerate(flagged):
        im.update(image_rank=i + 1, cum_images=i + 1, cum_pct_images=round(100 * (i + 1) / n, 2))
    for s in suspects:
        s["image_rank"] = rank[s["rel_path"]]
    suspects.sort(key=lambda s: (s["image_rank"], -s["conf"]))
    return suspects, flagged, images


def summarize(split, suspects, flagged, images, args):
    n = len(images)
    by_type = Counter(s["type"] for s in suspects)
    img_by_type = {t: len({s["rel_path"] for s in suspects if s["type"] == t}) for t in by_type}
    conf_bins = defaultdict(lambda: [0, 0])
    for im in flagged:
        b = "0.9+" if im["max_conf"] >= .9 else "0.8-0.9" if im["max_conf"] >= .8 else "0.7-0.8" if im["max_conf"] >= .7 else "0.5-0.7"
        conf_bins[b][0] += 1
    area_bins = Counter("<225" if s["area_px2"] < 225 else "225-1024" if s["area_px2"] < 1024 else
                        "1024-9216" if s["area_px2"] < 9216 else ">=9216" for s in suspects)
    cls = Counter(s["model_cls"] for s in suspects)
    pairs = Counter(f'{s["gt_cls"]}->{s["model_cls"]}' for s in suspects if s["type"] == "sai_lop")
    part = Counter(im["partition"] for im in flagged)
    tot_part = Counter(im["partition"] for im in images)
    return dict(
        split=split, domain=args.domain, n_images=n, n_gt=sum(im["n_gt"] for im in images),
        thresholds=dict(conf_missing=args.conf_missing, conf_class=args.conf_class,
                        conf_shift=args.conf_shift, min_area=args.min_area, shift_iou=[0.30, 0.50]),
        n_suspect_boxes=len(suspects), n_suspect_images=len(flagged),
        pct_suspect_images=round(100 * len(flagged) / n, 2),
        suspect_boxes_by_type=dict(by_type), suspect_images_by_type=img_by_type,
        images_by_max_conf=dict(sorted({k: v[0] for k, v in conf_bins.items()}.items(), reverse=True)),
        suspect_boxes_by_area=dict(area_bins), suspect_boxes_by_model_class=dict(cls.most_common()),
        top_class_confusions=dict(pairs.most_common(10)),
        suspect_images_by_partition={k: dict(n=part[k], pct_of_partition=round(100 * part[k] / tot_part[k], 2))
                                     for k in tot_part},
        suspect_boxes_per_100_gt=round(100 * len(suspects) / max(1, sum(im["n_gt"] for im in images)), 2),
        images_for_top_k={k: dict(n_images=k, pct=round(100 * k / n, 2),
                                  min_max_conf=flagged[k - 1]["max_conf"] if len(flagged) >= k else None)
                          for k in (100, 300, 500, 1000) if len(flagged) >= k},
    )


def to_md(stats_list):
    L = ["# Thong ke nghi van GT sai (tu dong, CHUA co nguoi xac nhan)", "",
         "Nghi van = noi model bat dong voi GT. Chua phai loi GT: nguoi cham moi quyet dinh.", ""]
    for s in stats_list:
        t = s["thresholds"]
        L += [f"## {s['split'].upper()} ({s['domain']}): {s['n_images']} anh, {s['n_gt']} box GT", "",
              f"- Nguong: thieu_nhan conf>={t['conf_missing']}, sai_lop conf>={t['conf_class']}, "
              f"box_lech conf>={t['conf_shift']} va IoU 0.30-0.50, dien tich toi thieu {t['min_area']} px2",
              f"- **{s['n_suspect_images']} anh nghi van ({s['pct_suspect_images']}%)**, "
              f"{s['n_suspect_boxes']} box ({s['suspect_boxes_per_100_gt']} / 100 box GT)",
              "- Theo loai (box / anh): " + ", ".join(
                  f"{k} {v} / {s['suspect_images_by_type'][k]}" for k, v in s["suspect_boxes_by_type"].items()),
              "- Anh theo conf lon nhat: " + ", ".join(f"{k}: {v}" for k, v in s["images_by_max_conf"].items()),
              "- Box theo dien tich (px2): " + ", ".join(f"{k}: {v}" for k, v in s["suspect_boxes_by_area"].items()),
              "- Theo phan vung policy tai tau*: " + ", ".join(
                  f"{k} {v['n']} anh ({v['pct_of_partition']}% cua vung)" for k, v in s["suspect_images_by_partition"].items()),
              "- Lop model hay bi nghi nhat: " + ", ".join(f"{k} {v}" for k, v in list(s["suspect_boxes_by_model_class"].items())[:6]),
              "- Cap nham lop GT->model: " + ", ".join(f"{k} {v}" for k, v in s["top_class_confusions"].items()),
              ""]
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=".", help="repo root (results/*_cache.json, scripts/)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--splits", nargs="+", default=["eval", "pilot"])
    ap.add_argument("--domain", default="bdd100k", choices=["bdd100k", "kitti"])
    ap.add_argument("--conf-missing", type=float, default=0.70)
    ap.add_argument("--conf-class", type=float, default=0.50)
    ap.add_argument("--conf-shift", type=float, default=0.50)
    ap.add_argument("--min-area", type=float, default=0.0, help="bo box thieu_nhan nho hon (px2)")
    ap.add_argument("--second-preds", help="JSON {rel_path: [{cls,conf,box}]} cua model thu 2 (tuy chon)")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rp, _, _ = import_repo(args.repo)
    pol = load_policy(args.repo)
    second = json.loads(Path(args.second_preds).read_text()) if args.second_preds else None
    stats = []
    for split in args.splits:
        sus, flagged, images = find(load_cache(args.repo, split), split, pol, args, second, rp.score_image)
        write_csv(out / f"suspects_{split}.csv", sus, SUSPECT_FIELDS)
        write_csv(out / f"images_{split}.csv", flagged, IMAGE_FIELDS)
        s = summarize(split, sus, flagged, images, args)
        (out / f"stats_{split}.json").write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")
        stats.append(s)
        print(f"{split}: {s['n_suspect_images']}/{s['n_images']} anh ({s['pct_suspect_images']}%), "
              f"{s['n_suspect_boxes']} box, {s['suspect_boxes_by_type']}")
    (out / "suspect_summary.md").write_text(to_md(stats), encoding="utf-8")


if __name__ == "__main__":
    main()
