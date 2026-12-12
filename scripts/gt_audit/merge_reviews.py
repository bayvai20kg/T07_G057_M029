"""Buoc 3a: gop ket qua 2 nguoi cham (A, B), do do dong thuan, tao task phan xu, ra quyet dinh cuoi.

  # vong 1: sau khi A va B export "CVAT for images 1.1"
  python -m scripts.gt_audit.merge_reviews --repo . --task-dir results/gt_audit/cvat/pilot \
         --a exports/A/*.xml --b exports/B/*.xml --out results/gt_audit/review/pilot
  # -> neu co bat dong: results/gt_audit/review/pilot/adjudication/annotations.xml (+ images.txt) cho nguoi phan xu
  # vong 2: sau khi nguoi phan xu export
  python -m scripts.gt_audit.merge_reviews ... --adj exports/ADJ/*.xml --out results/gt_audit/review/pilot

Dau ra: decisions_final.csv (moi box MODEL), extras_final.csv (sua tu do: them/xoa/doi lop/sua box GT),
agreement.json + agreement_report.md (ty le dong y, Cohen kappa, do chinh xac tren box doi chung, ty le bo sot).
"""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from .common import CLASSES, CLS_ID, DECISIONS, iou, load_cache, read_csv, read_cvat_xml, sha256_file, write_csv, write_cvat_xml

FINAL_FIELDS = ["sid", "split", "rel_path", "cvat_name", "type", "is_control", "pred_idx", "gt_idx",
                "model_cls", "gt_cls", "conf", "dec_A", "dec_B", "dec_adj", "final", "status", "fix_box", "fix_cls"]
EXTRA_FIELDS = ["split", "rel_path", "cvat_name", "action", "gt_idx", "box", "cls", "status", "who"]
LINK_IOU = 0.30


def load_exports(paths):
    out = {}
    for p in paths or []:
        out.update(read_cvat_xml(p))
    return out


def extract(img, orig_gt, man_rows, item):
    """One annotator's answers on one image."""
    dec, sua, xoa, edits = {}, [], set(), []
    sid_rows = {r["sid"]: r for r in man_rows}
    for s in img["shapes"]:
        a = s["attrs"]
        if s["label"] == "MODEL" and a.get("sid") in sid_rows:
            dec[a["sid"]] = a.get("quyet_dinh", "chua_cham") or "chua_cham"
        elif s["label"] == "SUA" and a.get("giu", "true").lower() == "true":
            origin = a.get("nguon", "")
            if origin.startswith("gt_box:"):
                gi = int(origin.split(":")[1])
                edits.append(("box", gi, s["box"], CLASSES[orig_gt[gi]["cls"]]))
            else:
                sua.append(dict(box=s["box"], cls=a.get("lop", "car")))
        elif s["label"] == "GT" and a.get("gt_idx", "") != "":
            gi = int(a["gt_idx"])
            if a.get("xoa_box", "false").lower() == "true":
                xoa.add(gi)
                continue
            g = orig_gt[gi]
            if a.get("lop") and a["lop"] != CLASSES[g["cls"]]:
                edits.append(("lop", gi, None, a["lop"]))
            if iou(s["box"], g["box"]) < 0.95:
                edits.append(("box", gi, s["box"], CLASSES[g["cls"]]))
    # link SUA boxes to suspects answered ca_hai_sai
    fixes, used = {}, set()
    for sid, d in dec.items():
        if d != "ca_hai_sai":
            continue
        r = sid_rows[sid]
        refs = [item["preds"][int(r["pred_idx"])]["box"]]
        if r["gt_idx"] != "":
            refs.append(orig_gt[int(r["gt_idx"])]["box"])
        best, bi = 0.0, -1
        for k, sb in enumerate(sua):
            if k in used:
                continue
            v = max(iou(sb["box"], rb) for rb in refs)
            if v > best:
                best, bi = v, k
        if bi >= 0 and best >= LINK_IOU:
            used.add(bi)
            fixes[sid] = sua[bi]
    adds = [sb for k, sb in enumerate(sua) if k not in used]
    tags = [t["attrs"].get("ghi_chu", "") for t in img["tags"] if t["label"] == "LOI_KHAC"]
    return dict(dec=dec, fixes=fixes, adds=adds, xoa=xoa, edits=edits, tags=tags)


def same_fix(f1, f2):
    if f1 is None or f2 is None:
        return f1 is None and f2 is None
    return f1["cls"] == f2["cls"] and iou(f1["box"], f2["box"]) >= 0.5


def freeform_keys(x):
    keys = {}
    for gi in x["xoa"]:
        keys[("xoa", gi)] = None
    for kind, gi, box, cls in x["edits"]:
        keys[(kind, gi, cls if kind == "lop" else None)] = dict(box=box, cls=cls)
    return keys


def match_adds(a_adds, b_adds):
    agreed, ua, ub = [], list(a_adds), list(b_adds)
    for x in list(ua):
        for y in ub:
            if x["cls"] == y["cls"] and iou(x["box"], y["box"]) >= 0.5:
                agreed.append(x)
                ua.remove(x)
                ub.remove(y)
                break
    return agreed, ua, ub


def kappa(pairs):
    if not pairs:
        return None
    n = len(pairs)
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / n / n
    return round((po - pe) / (1 - pe), 4) if pe < 1 else 1.0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=".", help="repo root (results/*_cache.json, scripts/)")
    ap.add_argument("--task-dir", required=True, help="thu muc build cua export_cvat (co manifest.csv)")
    ap.add_argument("--a", nargs="+", required=True)
    ap.add_argument("--b", nargs="*")
    ap.add_argument("--adj", nargs="*")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = read_csv(Path(args.task_dir) / "manifest.csv")
    split = manifest[0]["split"]
    cache = {it["rel_path"]: it for it in load_cache(args.repo, split)}
    by_name = defaultdict(list)
    for r in manifest:
        by_name[r["cvat_name"]].append(r)
    EA, EB = load_exports(args.a), load_exports(args.b)
    adjudications = defaultdict(list)
    for path in args.adj or []:
        for name, image in read_cvat_xml(path).items():
            adjudications[name].append(image)

    final, extras, adj_images, pairs = [], [], [], []
    missing = Counter()
    for name, rows in sorted(by_name.items()):
        rp = rows[0]["rel_path"]
        item = cache[rp]
        gt = item["gt"]
        real = [r for r in rows if not r["type"].endswith("_trong")]
        need = rows[0]["annotators"]
        xa = extract(EA[name], gt, real, item) if "A" in need and name in EA else None
        xb = extract(EB[name], gt, real, item) if "B" in need and name in EB else None
        adjudicated = {}
        freeform = None
        for image in adjudications[name]:
            result = extract(image, gt, real, item)
            for sid, decision in result["dec"].items():
                if decision in DECISIONS[1:]:
                    adjudicated[sid] = decision, result["fixes"].get(sid)
            if any(t["label"] == "LOI_KHAC" and t["attrs"].get("da_phan_xu", "").lower() == "true"
                   for t in image["tags"]):
                freeform = result
        for who, x in (("A", xa), ("B", xb)):
            if who in need and x is None:
                missing[who] += 1
        disputes, notes = [], []
        for r in real:
            sid = r["sid"]
            da = xa["dec"].get(sid, "chua_cham") if xa else ""
            db = xb["dec"].get(sid, "chua_cham") if xb else ""
            fa = xa["fixes"].get(sid) if xa else None
            fb = xb["fixes"].get(sid) if xb else None
            row = {k: r.get(k, "") for k in FINAL_FIELDS}
            row.update(dec_A=da, dec_B=db, dec_adj="")
            if len(need) == 2:
                if da in DECISIONS[1:] and db in DECISIONS[1:]:
                    pairs.append((da, db, r["is_control"]))
                ok = da == db and da in DECISIONS[1:] and (da != "ca_hai_sai" or same_fix(fa, fb))
                if ok:
                    row.update(final=da, status="dong_y", fix=fa)
                else:
                    dj, chosen_fix = adjudicated.get(sid, ("chua_cham", None))
                    if dj in DECISIONS[1:]:
                        row.update(final=dj, status="phan_xu", dec_adj=dj, fix=chosen_fix)
                    else:
                        row.update(final="", status="cho_phan_xu", fix=None)
                        disputes.append((r, da, db, fa, fb))
            else:
                x, d = (xa, da) if xa else (xb, db)
                if x is None or d == "chua_cham":
                    row.update(final="", status="chua_cham", fix=None)
                else:
                    row.update(final=d, status="mot_nguoi", fix=x["fixes"].get(sid))
            fix = row.pop("fix")
            row["fix_box"] = json.dumps([round(v, 2) for v in fix["box"]]) if fix else ""
            row["fix_cls"] = fix["cls"] if fix else ""
            final.append(row)
        # free-form edits (them / xoa / doi lop / sua box)
        cand = []
        if len(need) == 2 and xa and xb:
            ka, kb = freeform_keys(xa), freeform_keys(xb)
            for k in set(ka) & set(kb):
                v = ka[k]
                if k[0] == "box" and iou(ka[k]["box"], kb[k]["box"]) < 0.7:
                    cand.append((k, ka[k], "A"), )
                    cand.append((k, kb[k], "B"))
                    continue
                extras.append(dict(split=split, rel_path=rp, cvat_name=name, action=k[0], gt_idx=k[1],
                                   box=json.dumps(v["box"]) if v and v.get("box") else "",
                                   cls=v["cls"] if v else "", status="dong_y", who="AB"))
            cand += [(k, ka[k], "A") for k in set(ka) - set(kb)] + [(k, kb[k], "B") for k in set(kb) - set(ka)]
            agreed, ua, ub = match_adds(xa["adds"], xb["adds"])
            for x in agreed:
                extras.append(dict(split=split, rel_path=rp, cvat_name=name, action="them", gt_idx="",
                                   box=json.dumps(x["box"]), cls=x["cls"], status="dong_y", who="AB"))
            cand += [(("them",), x, "A") for x in ua] + [(("them",), x, "B") for x in ub]
            if cand and freeform is not None:
                for k, v in freeform_keys(freeform).items():
                    extras.append(dict(split=split, rel_path=rp, cvat_name=name, action=k[0], gt_idx=k[1],
                                       box=json.dumps(v["box"]) if v and v.get("box") else "",
                                       cls=v["cls"] if v else "", status="phan_xu", who="ADJ"))
                for x in freeform["adds"]:
                    extras.append(dict(split=split, rel_path=rp, cvat_name=name, action="them", gt_idx="",
                                       box=json.dumps(x["box"]), cls=x["cls"], status="phan_xu", who="ADJ"))
                cand = []
        elif len(need) == 1:
            x = xa or xb
            if x:
                for k, v in freeform_keys(x).items():
                    extras.append(dict(split=split, rel_path=rp, cvat_name=name, action=k[0], gt_idx=k[1],
                                       box=json.dumps(v["box"]) if v and v.get("box") else "",
                                       cls=v["cls"] if v else "", status="mot_nguoi", who="A" if xa else "B"))
                for s in x["adds"]:
                    extras.append(dict(split=split, rel_path=rp, cvat_name=name, action="them", gt_idx="",
                                       box=json.dumps(s["box"]), cls=s["cls"], status="mot_nguoi", who="A" if xa else "B"))
        if disputes or cand:
            shapes = [dict(label="GT", box=g["box"], attrs=dict(lop=CLASSES[g["cls"]], gt_idx=gi, xoa_box="false"))
                      for gi, g in enumerate(gt)]
            for r, da, db, fa, fb in disputes:
                p = item["preds"][int(r["pred_idx"])]
                shapes.append(dict(label="MODEL", box=p["box"], attrs=dict(
                    lop=CLASSES[p["cls"]], sid=r["sid"], conf=f'{p["conf"]:.2f}', quyet_dinh="chua_cham",
                    y_kien_A=da, y_kien_B=db)))
                for who, f in (("A", fa), ("B", fb)):
                    if f:
                        shapes.append(dict(label="SUA", box=f["box"], attrs=dict(lop=f["cls"], nguon=who, giu="false")))
            for k, v, who in cand:
                if k[0] == "them" or k[0] == "box":
                    shapes.append(dict(label="SUA", box=v["box"], attrs=dict(lop=v["cls"], nguon=f"gt_box:{k[1]}:{who}" if k[0] == "box" else who, giu="false")))
                else:
                    notes.append(f"{who} de nghi {k[0]} GT#{k[1]}" + (f" -> {v['cls']}" if k[0] == "lop" else ""))
            tags = [dict(label="LOI_KHAC", attrs=dict(ghi_chu="; ".join(notes), da_phan_xu="false"))] if cand else []
            adj_images.append(dict(name=name, width=1280, height=720, shapes=shapes, tags=tags))

    write_csv(out / "decisions_final.csv", final, FINAL_FIELDS)
    write_csv(out / "extras_final.csv", extras, EXTRA_FIELDS)
    if adj_images:
        write_cvat_xml(out / "adjudication" / "annotations.xml", adj_images, task_name=f"gt_audit_{split}_phan_xu")
        (out / "adjudication" / "images.txt").write_text("\n".join(i["name"] for i in adj_images) + "\n")

    else:
        for filename in ("annotations.xml", "images.txt"):
            (out / "adjudication" / filename).unlink(missing_ok=True)

    # ---- agreement / quality report
    st = Counter(r["status"] for r in final)
    fin = Counter(r["final"] for r in final if r["final"])
    by_type = defaultdict(Counter)
    for r in final:
        if r["final"]:
            by_type[r["type"]][r["final"]] += 1
    decoy = [r for r in final if r["type"] == "doi_chung"]
    decoy_err = lambda who: sum(r[f"dec_{who}"] not in ("gt_dung", "", "chua_cham") for r in decoy)
    ctrl_names = {r["cvat_name"] for r in manifest if r["is_control"] == "1"}
    sus_names = {r["cvat_name"] for r in manifest if r["is_control"] == "0"}
    accepted = [e for e in extras if e["status"] != "cho_phan_xu"]
    ctrl_changes = sum(e["cvat_name"] in ctrl_names for e in accepted) + \
        sum(1 for r in decoy if r["final"] in ("model_dung", "ca_hai_sai"))
    rep = dict(
        split=split, n_images=len(by_name), n_model_boxes=len(final), missing_exports=dict(missing),
        status=dict(st), final_decisions=dict(fin), final_by_type={k: dict(v) for k, v in by_type.items()},
        double_scored_pairs=len(pairs),
        raw_agreement_pct=round(100 * sum(a == b for a, b, _ in pairs) / len(pairs), 2) if pairs else None,
        cohen_kappa=kappa([(a, b) for a, b, _ in pairs]),
        decoy_boxes=len(decoy), decoy_not_gt_dung=dict(A=decoy_err("A"), B=decoy_err("B")),
        control_images=len(ctrl_names), control_images_gt_changes=ctrl_changes,
        control_gt_errors_per_image=round(ctrl_changes / len(ctrl_names), 3) if ctrl_names else None,
        suspect_images_extra_changes_per_image=round(sum(e["cvat_name"] in sus_names for e in accepted) / max(1, len(sus_names)), 3),
        pending_adjudication_images=len(adj_images),
        review_complete=not (missing or adj_images or st["cho_phan_xu"] or st["chua_cham"]),
        export_sha256={name: sha256_file(out / name) for name in ("decisions_final.csv", "extras_final.csv")},
    )
    (out / "agreement.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    md = [f"# Dong thuan va chat luong cham GT: {split.upper()}", "",
          f"- Anh: {rep['n_images']}, box MODEL can quyet dinh: {rep['n_model_boxes']}",
          f"- Trang thai: {rep['status']}",
          f"- Quyet dinh cuoi: {rep['final_decisions']}",
          f"- Theo loai nghi van: {rep['final_by_type']}",
          f"- Cham doi: {rep['double_scored_pairs']} box, dong y tho {rep['raw_agreement_pct']}%, Cohen kappa {rep['cohen_kappa']}",
          f"- Box doi chung (model va GT dong y): {rep['decoy_boxes']}; so lan nguoi cham KHONG chon gt_dung: {rep['decoy_not_gt_dung']}",
          f"- Anh doi chung: {rep['control_images']}; loi GT tim thay o anh doi chung: {rep['control_images_gt_changes']} "
          f"({rep['control_gt_errors_per_image']} / anh) = uoc luong loi GT ma bo loc bo sot",
          f"- Sua them ngoai nghi van tren anh nghi van: {rep['suspect_images_extra_changes_per_image']} / anh",
          f"- Anh con cho phan xu: {rep['pending_adjudication_images']}"
          + (" -> giao file adjudication/annotations.xml cho nguoi phan xu" if rep['pending_adjudication_images'] else ""),
          f"- Thieu file export: {rep['missing_exports'] or 'khong'}"]
    (out / "agreement_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
