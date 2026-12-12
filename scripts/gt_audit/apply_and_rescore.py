"""Buoc 3b (MOT LENH): ap quyet dinh thanh GT ban sua co version + log, roi chay lai toan bo metric
tren GT goc va GT sua, xuat bang so sanh.

  python -m scripts.gt_audit.apply_and_rescore --repo . --rules docs/gt_audit/correction_rules_v1.md --version v1 \
         --review results/gt_audit/review/pilot results/gt_audit/review/eval --out results/gt_audit/corrected_gt_v1

  # Mo phong do nhay (KHONG phai ket qua that): coi moi nghi van top X% la GT sai, model dung
  python -m scripts.gt_audit.apply_and_rescore --repo . --rules docs/gt_audit/correction_rules_v1.md --version sim_top10 \
         --simulate-from results/gt_audit/suspects --simulate-top-pct 10 --out results/gt_audit/sensitivity

Quy tac ap (khop docs/gt_audit/correction_rules_v1.md):
  R1 model_dung, co GT ghep   -> thay box + lop GT bang box + lop model
  R2 model_dung, khong co GT  -> them box model vao GT
  R3 ca_hai_sai + co box SUA  -> thay GT ghep (hoac them) bang box SUA
  R4 ca_hai_sai khong co SUA, gt_dung, khong_ro, chua_cham, cho_phan_xu -> khong doi
  R5 sua tu do da dong y / phan xu: xoa, doi lop, sua box, them
  R6 mot GT bi 2 thay doi: giu thay doi uu tien cao hon (phan_xu > dong_y > mot_nguoi), ghi xung dot
  R7 box them trung (IoU >= 0.7 cung lop) voi box GT/box vua them: bo qua
CALIB khong bao gio bi dung toi; diem C, tau* va Platt T/b duoc khoa tu ket qua CALIB.
"""
import argparse
import datetime as dt
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from .common import (ALLOWED_SPLITS, CLASSES, CLS_ID, import_repo, iou, load_cache, load_policy, read_csv,
                     sha256_file, write_csv)

PRIORITY = {"phan_xu": 3, "dong_y": 2, "mot_nguoi": 1, "mo_phong": 1}
LOG_FIELDS = ["split", "rel_path", "rule", "action", "gt_idx", "old_cls", "old_box", "new_cls", "new_box",
              "source", "sid", "status", "note"]


def reviewed_split(review_dir):
    report = json.loads((Path(review_dir) / "agreement.json").read_text(encoding="utf-8"))
    if report.get("review_complete") is not True:
        raise ValueError("Incomplete or legacy review. Run merge_reviews with all required exports before applying GT.")
    for name in ("decisions_final.csv", "extras_final.csv"):
        if sha256_file(Path(review_dir) / name) != report["export_sha256"][name]:
            raise ValueError("Review CSV differs from completed merge. Regenerate the review.")
    return report["split"]


def changes_from_review(review_dir, cache):
    split = reviewed_split(review_dir)
    dec = read_csv(Path(review_dir) / "decisions_final.csv")
    ext_path = Path(review_dir) / "extras_final.csv"
    ext = read_csv(ext_path) if ext_path.is_file() else []
    for row in dec + ext:
        if row["split"] != split or row["status"] not in {"dong_y", "phan_xu", "mot_nguoi"}:
            raise ValueError("Unresolved or inconsistent review row")
    if any(row["final"] not in {"gt_dung", "model_dung", "ca_hai_sai", "khong_ro"} for row in dec):
        raise ValueError("Missing or invalid final decision")
    ch = []
    for r in dec:
        item = cache[r["rel_path"]]
        gi = int(r["gt_idx"]) if r["gt_idx"] != "" else None
        base = dict(rel_path=r["rel_path"], gt_idx=gi, sid=r["sid"], status=r["status"], source="decision")
        if r["final"] == "model_dung":
            p = item["preds"][int(r["pred_idx"])]
            ch.append(dict(base, rule="R1" if gi is not None else "R2", action="thay" if gi is not None else "them",
                           box=p["box"], cls=p["cls"]))
        elif r["final"] == "ca_hai_sai" and r["fix_box"]:
            ch.append(dict(base, rule="R3", action="thay" if gi is not None else "them",
                           box=json.loads(r["fix_box"]), cls=CLS_ID[r["fix_cls"]]))
        elif r["final"]:
            ch.append(dict(base, rule="R4", action="giu", box=None, cls=None, note=r["final"]))
    for e in ext:
        gi = int(e["gt_idx"]) if e["gt_idx"] != "" else None
        box = json.loads(e["box"]) if e["box"] else None
        cls = CLS_ID[e["cls"]] if e["cls"] else None
        act = {"xoa": "xoa", "lop": "doi_lop", "box": "sua_box", "them": "them"}[e["action"]]
        ch.append(dict(rel_path=e["rel_path"], gt_idx=gi, sid="", status=e["status"], source="free_form",
                       rule="R5", action=act, box=box, cls=cls))
    return split, ch


def changes_from_simulation(sus_dir, split, top_pct, cache, partition="all"):
    imgs = read_csv(Path(sus_dir) / f"images_{split}.csv")
    n_bdd = sum(v["domain"] == "bdd100k" for v in cache.values())
    ranked = imgs[:round(top_pct / 100 * n_bdd)]
    keep = {r["rel_path"] for r in ranked if partition == "all" or r["partition"] == partition}
    ch = []
    for s in read_csv(Path(sus_dir) / f"suspects_{split}.csv"):
        if s["rel_path"] not in keep:
            continue
        p = cache[s["rel_path"]]["preds"][int(s["pred_idx"])]
        gi = int(s["gt_idx"]) if s["gt_idx"] != "" else None
        ch.append(dict(rel_path=s["rel_path"], gt_idx=gi, sid=s["sid"], status="mo_phong", source="simulation",
                       rule="R1" if gi is not None else "R2", action="thay" if gi is not None else "them",
                       box=p["box"], cls=p["cls"]))
    return ch


def apply(cache, changes, split):
    """Return ({rel_path: new_gt_list} for changed images, log rows)."""
    log, new = [], {}
    per_img = defaultdict(list)
    for c in changes:
        per_img[c["rel_path"]].append(c)
    for rp, chs in per_img.items():
        gt = [dict(g) for g in cache[rp]["gt"]]
        orig = cache[rp]["gt"]
        chs.sort(key=lambda c: -PRIORITY.get(c["status"], 0))
        touched, deleted, added, changed = {}, set(), [], False
        for c in chs:
            gi = c["gt_idx"]
            row = dict(split=split, rel_path=rp, rule=c["rule"], action=c["action"], gt_idx="" if gi is None else gi,
                       source=c["source"], sid=c["sid"], status=c["status"], note=c.get("note", ""),
                       old_cls=CLASSES[orig[gi]["cls"]] if gi is not None else "",
                       old_box=json.dumps([round(v, 2) for v in orig[gi]["box"]]) if gi is not None else "",
                       new_cls=CLASSES[c["cls"]] if c.get("cls") is not None else "",
                       new_box=json.dumps([round(v, 2) for v in c["box"]]) if c.get("box") else "")
            if c["action"] == "giu":
                log.append(row)
                continue
            if gi is not None and c["action"] != "them":
                fields = {"doi_lop": {"cls"}, "sua_box": {"box"}}.get(c["action"], {"cls", "box"})
                used = touched.setdefault(gi, set())
                if used & fields:
                    row.update(rule="R6", note=f"xung dot: GT#{gi} da doi boi thay doi uu tien cao hon; bo qua")
                    log.append(row)
                    continue
                used.update(fields)
                if c["action"] == "xoa":
                    deleted.add(gi)
                elif c["action"] == "doi_lop":
                    gt[gi]["cls"] = c["cls"]
                elif c["action"] == "sua_box":
                    gt[gi]["box"] = list(c["box"])
                else:  # thay
                    gt[gi] = dict(cls=c["cls"], box=list(c["box"]))
                changed = True
                log.append(row)
            else:
                dup = any(g["cls"] == c["cls"] and iou(g["box"], c["box"]) >= 0.7
                          for k, g in enumerate(gt) if k not in deleted) or \
                      any(a["cls"] == c["cls"] and iou(a["box"], c["box"]) >= 0.7 for a in added)
                if dup:
                    row.update(rule="R7", note="trung voi box da co; bo qua")
                    log.append(row)
                    continue
                added.append(dict(cls=c["cls"], box=list(c["box"])))
                changed = True
                log.append(row)
        if changed:
            new[rp] = [g for k, g in enumerate(gt) if k not in deleted] + added
    return new, log


# ------------------------------------------------------------------ metrics
def metrics(items, pol, mods, domain="bdd100k"):
    rp_mod, ev, pa = mods
    rows, ece = ev.domain_rows(items, domain, pol["T"], pol["b"], pol.get("risk_model"))
    total = ev.totals(rows)
    auto = [r for r in rows if r[1]["C_platt_5flags"] < pol["tau"]]
    part = ev.partition_report(len(rows), auto, total)
    base = ev.baseline_report(rows, total)
    spot, _ = pa.spot_check(auto, 0.05, random.Random(42))
    sc = {}
    n = len(rows)
    for b in (0.3, 0.4, 0.5):
        k = int(round(b * n))
        res = {}
        for key in ("C_platt_5flags", "B_platt_only", "A_raw_conf", "box_count"):
            order = sorted(rows, key=lambda r: r[1][key], reverse=True)
            caught = sum(r[2]["total"] for r in order[:k])
            res[key] = round(100 * caught / total["total"], 2)
        res["random"] = round(100 * b, 2)
        sc[f"{int(b * 100)}pct"] = res
    return dict(ece=ece, baseline_no_review=base, locked_tau=part, spot_check_5pct=spot, error_recall_equal_budget=sc)


def flat(m):
    L, P, B, S = m["locked_tau"], m["baseline_no_review"], m["ece"], m["spot_check_5pct"]
    out = {
        "O1 workload reduction % (tai tau*)": L["workload_reduction_pct"],
        "O2 error recall % (tai tau*)": L["error_recall_pct"],
        "O3 ECE tho": B["ece_raw"], "O3 ECE Platt": B["ece_platt"],
        "O4 loi / 100 GT phan auto-accept": L["auto_accept_errors_per_100_gt"],
        "Loi lot / toan bo GT %": L["final_dataset_leakage_pct"],
        "Khong review: loi / 100 GT": P["final_leakage_pct"],
        "Detector precision %": P["precision_pct"], "Detector recall %": P["recall_pct"],
        "So box GT": P["total_gt"], "Tong loi": P["total_errors"],
        "Spot-check 5%: loi / 100 GT": round(S["errors_per_100_gt"], 2),
        "Spot-check 5%: CI95 tren": round(S["ci95_upper_errors_per_100_gt"], 2),
    }
    for k, v in P["error_breakdown"].items():
        out[f"Loi {k} (khong review)"] = v
    for b, r in m["error_recall_equal_budget"].items():
        out[f"SC @{b} review: C"] = r["C_platt_5flags"]
        out[f"SC @{b} review: dem box"] = r["box_count"]
        out[f"SC @{b} review: C - dem box"] = round(r["C_platt_5flags"] - r["box_count"], 2)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=".", help="repo root (results/*_cache.json, scripts/)")
    ap.add_argument("--rules", required=True, help="file quy tac da chot (sha256 duoc ghi vao log)")
    ap.add_argument("--version", required=True)
    ap.add_argument("--review", nargs="*", default=[], help="thu muc ket qua merge_reviews, moi split 1 thu muc")
    ap.add_argument("--simulate-from")
    ap.add_argument("--simulate-partition", choices=("all", "review", "auto"), default="all",
                    help="Filter the selected top-ranked images by frozen review-policy partition.")
    ap.add_argument("--simulate-top-pct", type=float, default=10.0)
    ap.add_argument("--splits", nargs="+", default=list(ALLOWED_SPLITS))
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    if args.review and args.simulate_from:
        ap.error("Run human review and simulation separately.")
    if not 0 <= args.simulate_top_pct <= 100:
        ap.error("--simulate-top-pct must be between 0 and 100")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    mods = import_repo(args.repo)
    pol = load_policy(args.repo)
    rules_sha = sha256_file(args.rules)
    caches = {s: load_cache(args.repo, s) for s in args.splits}
    by_rp = {s: {it["rel_path"]: it for it in c} for s, c in caches.items()}
    changes = defaultdict(list)
    sources = {}
    for d in args.review:
        review_split = json.loads((Path(d) / "agreement.json").read_text(encoding="utf-8"))["split"]
        split, ch = changes_from_review(d, by_rp[review_split])
        changes[split] += ch
        sources[split] = {"review_dir": str(d), "decisions_sha256": sha256_file(Path(d) / "decisions_final.csv")}
    if args.simulate_from:
        for s in args.splits:
            changes[s] += changes_from_simulation(args.simulate_from, s, args.simulate_top_pct, by_rp[s], args.simulate_partition)
            sources[s] = {"simulation": f"top {args.simulate_top_pct}% anh nghi van, coi model dung",
                          "partition": args.simulate_partition}
    report, all_log = {}, []
    for s in args.splits:
        if s not in changes:
            continue
        new, log = apply(by_rp[s], changes[s], s)
        all_log += log
        meta = dict(version=args.version, split=s, created_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                    base=f"results/{s}/{s}_cache.json", base_sha256=sha256_file(Path(args.repo) / f"results/{s}/{s}_cache.json"),
                    rules_file=Path(args.rules).name, rules_sha256=rules_sha, source=sources.get(s),
                    n_images_changed=len(new), note="Chi chua anh bi doi; anh khac giu GT goc. GT goc khong bi ghi de.")
        if not args.simulate_from:  # a simulation is not a GT version: write the report only
            (out / f"{s}_gt_{args.version}.json").write_text(
                json.dumps(dict(meta=meta, images=new), ensure_ascii=False), encoding="utf-8")
        corrected = [dict(it, gt=new[it["rel_path"]]) if it["rel_path"] in new else it for it in caches[s]]
        m0, m1 = metrics(caches[s], pol, mods), metrics(corrected, pol, mods)
        f0, f1 = flat(m0), flat(m1)
        report[s] = dict(meta=meta, actions=dict(Counter(f'{r["rule"]}/{r["action"]}' for r in log if r["split"] == s).most_common()),
                         goc=m0, sua=m1,
                         table=[dict(metric=k, goc=f0[k], sua=f1[k], chenh=round(f1[k] - f0[k], 4)) for k in f0])
    write_csv(out / f"gt_change_log_{args.version}.csv", all_log, LOG_FIELDS)
    (out / f"rescore_report_{args.version}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    md = [f"# So sanh metric: GT goc vs GT sua ({args.version})", "",
          f"Quy tac: `{Path(args.rules).name}` sha256 `{rules_sha[:16]}…`. tau* = {pol['tau']:.4f}, Platt T = {pol['T']:.4f}, "
          f"b = {pol['b']:.4f} (khoa tu CALIB, khong doi). Domain: BDD100K.", ""]
    if args.simulate_from:
        md += ["> **MO PHONG, KHONG PHAI KET QUA THAT.** Coi moi nghi van trong top "
               f"{args.simulate_top_pct}% anh thuoc phan vung {args.simulate_partition} la GT sai va model dung.", ""]
    for s, r in report.items():
        md += [f"## {s.upper()}: {r['meta']['n_images_changed']} anh doi GT", "",
               "Hanh dong: " + ", ".join(f"{k}: {v}" for k, v in r["actions"].items()), "",
               "| Metric | GT goc | GT sua | Chenh |", "| --- | ---: | ---: | ---: |"]
        md += [f"| {t['metric']} | {t['goc']} | {t['sua']} | {t['chenh']:+g} |" for t in r["table"]]
        md += [""]
    md += ["Ghi chu: diem rui ro cua policy khong phu thuoc GT, nen phan vung review/auto (O1) khong doi; GT sua chi "
           "doi so loi (O2, O4, spot-check), ECE va baseline. Bao cao song song ca 2 cot."]
    (out / f"rescore_report_{args.version}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
