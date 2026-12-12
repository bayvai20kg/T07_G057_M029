"""Package the PILOT timing sample for CVAT and estimate review and spot-check labor."""
import argparse
import csv
import json
import math
import random
import shutil
from pathlib import Path
from statistics import mean


def package_cvat_images(pilot_dir: Path, queue_path: Path, out_img_dir: Path, top_k: int = 100,
                        domain: str = "bdd100k") -> int:
    queue = json.loads(queue_path.read_text(encoding="utf-8"))
    pool = {row['rel_path']: row for row in queue if domain == 'all' or row['domain'] == domain}
    manifest = queue_path.with_name('cvat_pilot_timing_log.csv')
    if manifest.exists():
        with manifest.open(encoding='utf-8-sig', newline='') as f:
            paths = [row['rel_path'] for row in csv.DictReader(f)
                     if domain == 'all' or row.get('domain') == domain]
        if any(p not in pool for p in paths) or len(paths) != len(set(paths)):
            raise ValueError('The timing manifest contains duplicate images or paths outside the review queue.')
        paths = paths[:top_k]
    else:
        paths = random.Random(42).sample(sorted(pool), min(len(pool), top_k))
    if not paths:
        raise ValueError(f'No review images in the timing sample for domain {domain}.')
    images = [pilot_dir / p for p in paths]
    names = {p.name for p in images}
    if len(names) != len(paths):
        raise ValueError('Duplicate file names in the CVAT sample.')
    coco_path = queue_path.with_name('cvat_pilot_sample_100_coco.json')
    if coco_path.exists():
        coco = json.loads(coco_path.read_text(encoding='utf-8'))
        if names != {image['file_name'] for image in coco['images']}:
            raise ValueError('The sample and the COCO image list differ. Export the matching PILOT sample first.')
    missing = [p for p in images if not p.is_file()]
    if missing:
        raise FileNotFoundError(f'Missing {len(missing)}/{len(images)} source images. First missing file: {missing[0]}')
    if out_img_dir.exists() and any(p.name not in names for p in out_img_dir.iterdir()):
        raise ValueError(f'{out_img_dir} contains files from another sample. Select an empty --image-output.')
    out_img_dir.mkdir(parents=True, exist_ok=True)
    for src in images:
        shutil.copy2(src, out_img_dir / src.name)
    return len(images)


def read_timings(path: Path, domain: str, columns: tuple) -> dict:
    durations = {column: [] for column in columns}
    if path.exists():
        with path.open(encoding='utf-8-sig', newline='') as f:
            for row_number, row in enumerate(csv.DictReader(f), 2):
                if domain != 'all' and (row.get('domain') or 'bdd100k') != domain:
                    continue
                for column in columns:
                    value = (row.get(column) or '').strip()
                    if value:
                        seconds = float(value)
                        if seconds <= 0 or not math.isfinite(seconds):
                            raise ValueError(f'{path}:{row_number}: {column} must be positive and finite.')
                        durations[column].append(seconds)
    return durations


def holdout_mape(review_secs: list) -> float | None:
    if len(review_secs) < 20:
        return None
    half = len(review_secs) // 2
    prediction = mean(review_secs[:half])
    batches = [review_secs[i:i + 5] for i in range(half, len(review_secs), 5)]
    errors = [abs(sum(batch) - prediction * len(batch)) / sum(batch) for batch in batches if len(batch) >= 3]
    return round(100 * mean(errors), 2)


def write_summary(out_csv, summary):
    with out_csv.open('w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['Metric', 'Value', 'Description'])
        writer.writerows((key, value, '') for key, value in summary.items())
    return summary


def build_estimator(report_path: Path, timing_csv: Path, out_csv: Path, domain: str = 'bdd100k',
                    n_prod: int | None = None, shift_hours: float = 6.0, deadline_days: float = 3.0,
                    default_manual_sec: float | None = None, default_spot_sec: float | None = None,
                    spot_timing_csv: Path | None = None) -> dict:
    report = json.loads(report_path.read_text(encoding='utf-8'))
    domains = report.get('domains', {})
    if domain in domains:
        q_size = domains[domain]['review_imgs']
        total_pilot = domains[domain]['total_imgs']
        spot_info = domains[domain].get('spot_check_5pct', {})
    elif domain == 'all' or not domains:
        audit = report.get('production_5pct_audit', {})
        if domain == 'bdd100k':
            audit = audit.get('primary_in_domain_bdd100k', audit)
        spot_info = audit.get('combined_all_domains_ref', audit) if domain == 'all' else audit
        q_size = spot_info.get('review_queue_size', 0)
        total_pilot = q_size + spot_info.get('auto_accept_size', 0)
    else:
        raise ValueError(f'Domain absent from report: {domain}')
    if total_pilot <= 0 or not 0 <= q_size <= total_pilot:
        raise ValueError(f'Invalid sample size in PILOT report for {domain}.')
    for label, value in [('n_prod', n_prod), ('shift_hours', shift_hours), ('deadline_days', deadline_days),
                         ('default_manual_sec', default_manual_sec), ('default_spot_sec', default_spot_sec)]:
        if value is not None and (value <= 0 or not math.isfinite(value)):
            raise ValueError(f'{label} must be positive and finite.')
    production_size = total_pilot if n_prod is None else n_prod
    rate = q_size / total_pilot
    spot_path = spot_timing_csv or timing_csv.with_name('cvat_pilot_spot_timing_log.csv')
    by_column = read_timings(timing_csv, domain, ('review_sec', 'manual_sec'))
    review_secs, manual_secs = by_column['review_sec'], by_column['manual_sec']
    spot_secs = read_timings(spot_path, domain, ('spot_sec',))['spot_sec']
    summary = {'domain_scope': domain, 'review_rate_pct': round(rate * 100, 2),
               'n_prod_imgs': production_size, 'n_prod_source': 'pilot_domain_size' if n_prod is None else 'user_input'}
    if not review_secs and q_size:
        return write_summary(out_csv, {**summary, 'status': 'WAITING_FOR_CVAT_TIMING', 'spot_check_5pct': spot_info,
                                      'message': f'No measured review_sec for {domain} in {timing_csv}.'})
    mean_review = mean(review_secs) if review_secs else 0.0
    mean_manual = mean(manual_secs) if manual_secs else default_manual_sec
    mean_spot = mean(spot_secs) if spot_secs else default_spot_sec
    manual_source = 'measured' if manual_secs else ('user_assumption' if mean_manual else 'missing')
    spot_source = 'measured' if spot_secs else ('user_assumption' if default_spot_sec else 'assumed_equal_to_review')
    if mean_spot is None and not review_secs and rate < 1:
        return write_summary(out_csv, {**summary, 'status': 'WAITING_FOR_SPOT_TIMING',
                                      'message': f'No measured spot_sec or explicit spot time for {domain}.'})
    if mean_spot is None:
        mean_spot = mean_review
    if domain == 'all' and domains:
        # Each domain contributes in proportion to its production volume in this projection.
        review_seconds = spot_seconds = manual_seconds = 0.0
        manual_available = True
        for name, group in domains.items():
            times = read_timings(timing_csv, name, ('review_sec', 'manual_sec'))
            local_spot = read_timings(spot_path, name, ('spot_sec',))['spot_sec']
            if not times['review_sec'] and group['review_imgs']:
                return write_summary(out_csv, {**summary, 'status': 'WAITING_FOR_CVAT_TIMING',
                                               'message': f'No measured review_sec for {name}.'})
            local_review = mean(times['review_sec']) if times['review_sec'] else None
            local_manual = mean(times['manual_sec']) if times['manual_sec'] else default_manual_sec
            local_spot_time = mean(local_spot) if local_spot else (default_spot_sec or local_review)
            if group['auto_imgs'] and local_spot_time is None:
                return write_summary(out_csv, {**summary, 'status': 'WAITING_FOR_SPOT_TIMING',
                                               'message': f'No spot-check timing or assumption for {name}.'})
            review_seconds += group['review_imgs'] * (local_review or 0)
            spot_seconds += group['auto_imgs'] * (local_spot_time or 0)
            manual_available &= local_manual is not None
            manual_seconds += group['total_imgs'] * (local_manual or 0)
        mean_review = review_seconds / q_size if q_size else 0
        mean_spot = spot_seconds / (total_pilot - q_size) if total_pilot > q_size else 0
        mean_manual = manual_seconds / total_pilot if manual_available else None
        manual_source = 'per_domain_measured_or_explicit_assumption' if manual_available else 'missing'
        spot_source = 'per_domain_measured_or_assumed'
    # Estimated production volumes can be fractional because PILOT rates are projected.
    review_minutes = production_size * rate * mean_review / 60
    spot_rate = report.get('audit_sample_rate', 0.05)
    if not 0 < spot_rate <= 1:
        raise ValueError('PILOT audit_sample_rate must be in (0, 1].')
    spot_minutes = production_size * (1 - rate) * spot_rate * mean_spot / 60
    total_minutes = review_minutes + spot_minutes
    manual_minutes = None if mean_manual is None else production_size * mean_manual / 60
    summary.update({
        'status': 'OK' if mean_manual is not None else 'WAITING_FOR_MANUAL_BASELINE',
        'n_timed_review_imgs': len(review_secs), 'n_timed_manual_imgs': len(manual_secs),
        'n_timed_spot_imgs': len(spot_secs), 'mean_review_sec_per_img': round(mean_review, 2),
        'mean_manual_sec_per_img': None if mean_manual is None else round(mean_manual, 2),
        'manual_time_source': manual_source,
        'mean_spot_sec_per_img': round(mean_spot, 2), 'spot_check_rate': spot_rate,
        'spot_time_source': spot_source,
        't_manual_total_min': None if manual_minutes is None else round(manual_minutes, 1),
        't_review_min': round(review_minutes, 1), 't_spot_check_min': round(spot_minutes, 1),
        't_policy_total_min': round(total_minutes, 1),
        'time_saving_pct': None if manual_minutes is None else round(100 * (1 - total_minutes / manual_minutes), 2),
        'shift_hours_per_day': shift_hours, 'deadline_days': deadline_days,
        'n_reviewers_required': math.ceil(total_minutes / (shift_hours * 60 * deadline_days)),
        'mape_pct': holdout_mape(review_secs) if domain != 'all' else None,
        'mape_validation_method': 'sequential_holdout_first_half_fit_second_half_batches',
        'spot_check_5pct_p_hat_pct': spot_info.get('errors_per_100_gt', spot_info.get('p_hat_pct')),
        'spot_check_5pct_ci95_upper_pct': spot_info.get('ci95_upper_errors_per_100_gt', spot_info.get('ci95_upper_pct')),
    })
    return write_summary(out_csv, summary)


def main() -> None:
    ap = argparse.ArgumentParser(description='Package the PILOT CVAT sample and estimate labor from human timings.')
    ap.add_argument('--pilot-dir', type=Path, default=Path('dataset/pilot'))
    ap.add_argument('--results-dir', type=Path, default=Path('results/pilot'))
    ap.add_argument('--domain', default='bdd100k', choices=['bdd100k', 'kitti', 'all'])
    ap.add_argument('--n-prod', type=int, help='Production image count. Defaults to selected PILOT domain size.')
    ap.add_argument('--shift-hours', type=float, default=6.0)
    ap.add_argument('--deadline-days', type=float, default=3.0)
    ap.add_argument('--default-manual-sec', type=float, help='Explicit assumption if no manual times are available.')
    ap.add_argument('--default-spot-sec', type=float, help='Assumed spot-check time. Defaults to measured review time.')
    ap.add_argument('--image-output', type=Path, help='Destination directory for CVAT sample images.')
    args = ap.parse_args()
    report_path = args.results_dir / 'pilot_final_report.json'
    if not report_path.is_file():
        ap.error(f'Missing {report_path}. Export the PILOT results first.')
    image_dir = args.image_output or args.results_dir / 'cvat_upload_100_images'
    try:
        copied = package_cvat_images(args.pilot_dir, args.results_dir / 'review_queue_pilot.json', image_dir,
                                     domain=args.domain)
        print(f'[OK] Packaged {copied} sample images in {image_dir}')
    except (FileNotFoundError, ValueError) as exc:
        print(f'[WARNING] No CVAT image package generated: {exc}')
    summary = build_estimator(report_path, args.results_dir / 'cvat_pilot_timing_log.csv',
                              args.results_dir / 'pilot_estimator_summary.csv', args.domain, args.n_prod,
                              args.shift_hours, args.deadline_days, args.default_manual_sec, args.default_spot_sec)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
