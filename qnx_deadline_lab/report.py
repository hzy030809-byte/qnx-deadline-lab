"""Compare measured target timings (CSV from deadline_probe) with prediction.

Traceability rules: rows that fail validation are counted and reported,
never silently dropped; deadline misses are recomputed from the spec
deadline, not trusted from the CSV column; and if the CSV carries the
probe's spec-hash header line, it is checked against the analyzed spec
so measurements from a different model cannot pass as verification.
"""
from __future__ import annotations

import csv
import html
import io
import math
import re
import statistics
from collections import defaultdict
from pathlib import Path

from .core import Analysis, sensitivity

_HASH_RE = re.compile(r"spec_sha256=([0-9a-f]{64})")


class Measurements(dict):
    """task -> rows, plus provenance: skipped-row count and spec hash."""
    skipped: int = 0
    spec_sha256: str | None = None


def load_measurements(path: str | Path) -> Measurements:
    rows: dict[str, list[dict]] = defaultdict(list)
    skipped = 0
    spec_hash = None
    lines = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            m = _HASH_RE.search(line)
            if m:
                spec_hash = m.group(1)
            continue
        if line.strip():
            lines.append(line)
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    required = {"task", "release_ns", "start_ns", "finish_ns", "response_ns"}
    if reader.fieldnames is None or not required.issubset(set(reader.fieldnames)):
        raise ValueError(
            f"measurements CSV must have columns {sorted(required)}, "
            f"got {reader.fieldnames}")
    for row in reader:
        try:
            rec = {
                "release_ns": int(row["release_ns"]),
                "start_ns": int(row["start_ns"]),
                "finish_ns": int(row["finish_ns"]),
                "response_ns": int(row["response_ns"]),
                "deadline_miss": int(row.get("deadline_miss") or 0),
            }
        except (TypeError, ValueError):
            skipped += 1
            continue
        # A row the probe could not have produced is corrupt data, not
        # a measurement: timestamps must be ordered and consistent.
        if not (0 <= rec["release_ns"] <= rec["start_ns"] <= rec["finish_ns"]
                and rec["response_ns"] == rec["finish_ns"] - rec["release_ns"]
                and row["task"]):
            skipped += 1
            continue
        rows[row["task"]].append(rec)
    if not rows:
        raise ValueError(f"no valid measurement rows ({skipped} skipped)")
    out = Measurements(rows)
    out.skipped = skipped
    out.spec_sha256 = spec_hash
    return out


def _pct(values: list[float], q: float) -> float:
    """Nearest-rank percentile."""
    if not values:
        return math.nan
    s = sorted(values)
    idx = min(len(s) - 1, max(0, math.ceil(q / 100 * len(s)) - 1))
    return s[idx]


def summarize(analysis: Analysis, measurements: dict) -> list[dict]:
    out = []
    for r in analysis.results:
        rows = measurements.get(r.task.name, [])
        responses_us = [x["response_ns"] / 1000 for x in rows]
        release_jitter_us = [(x["start_ns"] - x["release_ns"]) / 1000
                             for x in rows]
        # Recompute misses from the spec; the CSV flag is cross-checked.
        misses = sum(1 for v in responses_us if v > r.task.deadline_us)
        flag_mismatch = sum(
            1 for x, v in zip(rows, responses_us)
            if bool(x["deadline_miss"]) != (v > r.task.deadline_us))
        out.append({
            "task": r.task.name,
            "samples": len(rows),
            "predicted_response_us": (
                None if math.isinf(r.response_us) else round(r.response_us, 1)),
            "deadline_us": r.task.deadline_us,
            "measured_mean_us": round(statistics.fmean(responses_us), 1) if rows else None,
            "measured_p99_us": round(_pct(responses_us, 99), 1) if rows else None,
            "measured_max_us": round(max(responses_us), 1) if rows else None,
            "release_jitter_max_us": (
                round(max(release_jitter_us), 1) if rows else None),
            "deadline_misses": misses,
            "miss_flag_mismatches": flag_mismatch,
            "prediction_covers_max": (
                bool(rows) and not math.isinf(r.response_us)
                and max(responses_us) <= r.response_us),
        })
    return out


def report_warnings(analysis: Analysis, measurements: Measurements,
                    summary: list[dict]) -> list[str]:
    warnings = []
    if getattr(measurements, "skipped", 0):
        warnings.append(f"{measurements.skipped} corrupt/invalid CSV rows "
                        "were skipped (counted, not silently dropped).")
    known = {r.task.name for r in analysis.results}
    unknown = sorted(set(measurements) - known)
    if unknown:
        warnings.append(f"CSV contains tasks not in the spec: {unknown} "
                        "(ignored in the comparison).")
    missing = [s["task"] for s in summary if s["samples"] == 0]
    if missing:
        warnings.append(f"no measurements for: {missing} - those deadlines "
                        "are unverified, not verified.")
    mismatched = [s["task"] for s in summary if s["miss_flag_mismatches"]]
    if mismatched:
        warnings.append(f"deadline_miss flag disagrees with recomputation "
                        f"for {mismatched}; recomputed values are shown.")
    csv_hash = getattr(measurements, "spec_sha256", None)
    if csv_hash is None:
        warnings.append("CSV has no spec-hash header line; cannot prove it "
                        "came from this spec's probe build.")
    elif csv_hash != analysis.spec.fingerprint():
        warnings.append(
            "SPEC MISMATCH: CSV was produced by a probe built from a "
            f"different spec (csv {csv_hash[:12]}... vs analyzed "
            f"{analysis.spec.fingerprint()[:12]}...). Comparison is "
            "not a verification of this model.")
    return warnings


def format_summary(summary: list[dict]) -> str:
    lines = [
        f"{'task':<22}{'n':>6}{'predicted':>11}{'mean':>9}{'p99':>9}"
        f"{'max':>9}{'deadline':>10}{'misses':>8}  prediction covers max?",
    ]
    for s in summary:
        def f(v):
            return "-" if v is None else f"{v:g}"
        covers = ("yes" if s["prediction_covers_max"]
                  else "NO DATA" if s["samples"] == 0
                  else "NO - investigate")
        lines.append(
            f"{s['task']:<22}{s['samples']:>6}{f(s['predicted_response_us']):>11}"
            f"{f(s['measured_mean_us']):>9}{f(s['measured_p99_us']):>9}"
            f"{f(s['measured_max_us']):>9}{s['deadline_us']:>10g}"
            f"{s['deadline_misses']:>8}  {covers}")
    return "\n".join(lines)


def _sensitivity_svg(analysis: Analysis) -> str:
    rows = sensitivity(analysis.spec)
    pts = [(r["wcet_scale"], r["min_slack_us"]) for r in rows
           if r["min_slack_us"] is not None]
    if len(pts) < 2:
        return ""
    w, h, pad = 560, 180, 36
    xmax = max(p[0] for p in pts)
    ymax = max(max(p[1] for p in pts), 1)
    ymin = min(min(p[1] for p in pts), 0)
    def xy(x, y):
        return (pad + (w - 2 * pad) * x / xmax,
                h - pad - (h - 2 * pad) * (y - ymin) / (ymax - ymin or 1))
    poly = " ".join(f"{xy(x, y)[0]:.0f},{xy(x, y)[1]:.0f}" for x, y in pts)
    zero_y = xy(0, 0)[1]
    dots = "".join(
        f'<circle cx="{xy(x, y)[0]:.0f}" cy="{xy(x, y)[1]:.0f}" r="3" '
        f'fill="{"#54a24b" if y >= 0 else "#e45756"}">'
        f"<title>x{x:g}: min slack {y:g} us</title></circle>"
        for x, y in pts)
    return f"""<h2>WCET sensitivity</h2>
<p>Tightest deadline slack as every WCET grows uniformly; the curve
crosses zero at the headroom factor x{analysis.wcet_headroom:.2f}.</p>
<svg width="{w}" height="{h}" role="img" aria-label="sensitivity chart">
<line x1="{pad}" y1="{zero_y:.0f}" x2="{w - pad}" y2="{zero_y:.0f}"
 stroke="#999" stroke-dasharray="4"/>
<polyline points="{poly}" fill="none" stroke="#4c78a8" stroke-width="2"/>
{dots}
<text x="{pad}" y="{h - 8}" font-size="11">WCET scale x0</text>
<text x="{w - pad - 30}" y="{h - 8}" font-size="11">x{xmax:g}</text>
<text x="4" y="{zero_y - 4:.0f}" font-size="11">slack 0</text></svg>"""


def render_html(analysis: Analysis, summary: list[dict],
                warnings: list[str] | None = None,
                provenance: str = "") -> str:
    rows = []
    for s in summary:
        # Bars normalized per task to its own deadline (100% = deadline),
        # so a 200 us protection thread is readable next to a 100 ms UI.
        def bar(value, color):
            if value is None:
                return ""
            width = min(100.0, max(0.5, 100 * value / s["deadline_us"]))
            return (f'<div style="background:{color};height:10px;'
                    f'width:{width:.1f}%"></div>')
        rows.append(
            "<tr>"
            f"<td>{html.escape(s['task'])}</td>"
            f"<td>{s['samples']}</td>"
            f"<td>{s['predicted_response_us']}</td>"
            f"<td>{s['measured_mean_us']}</td>"
            f"<td>{s['measured_p99_us']}</td>"
            f"<td>{s['measured_max_us']}</td>"
            f"<td>{s['deadline_us']:g}</td>"
            f"<td>{s['deadline_misses']}</td>"
            f"<td style='min-width:220px'>"
            f"{bar(s['predicted_response_us'], '#4c78a8')}"
            f"{bar(s['measured_max_us'], '#e45756')}"
            f"{bar(s['deadline_us'], '#54a24b')}</td></tr>")
    verdict = "ALL DEADLINES MET (predicted)" if analysis.schedulable \
        else "DEADLINE MISS PREDICTED"
    all_warnings = list(analysis.warnings) + list(warnings or [])
    warn_html = "".join(f"<li>{html.escape(w)}</li>" for w in all_warnings)
    prov = f"<p><i>{html.escape(provenance)}</i></p>" if provenance else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>QNX Deadline Lab report - {html.escape(analysis.spec.name)}</title>
<style>body{{font-family:system-ui,sans-serif;margin:2rem;color:#222}}
table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:4px 8px}}
</style></head><body>
<h1>QNX Deadline Lab: {html.escape(analysis.spec.name)}</h1>
<p>Target QNX 8.0 ({html.escape(analysis.spec.target)}).
Spec SHA-256 <code>{analysis.spec.fingerprint()}</code>.<br>
Utilization {analysis.total_utilization:.1%},
WCET headroom x{analysis.wcet_headroom:.2f}. <b>{verdict}</b></p>
{prov}
<p>Bars are per-task, normalized so 100% = that task's deadline:
blue = predicted worst-case response, red = measured max,
green = deadline.</p>
<table><tr><th>task</th><th>n</th><th>predicted</th><th>mean</th><th>p99</th>
<th>max</th><th>deadline</th><th>misses</th><th>comparison (us)</th></tr>
{''.join(rows)}</table>
{_sensitivity_svg(analysis)}
<h2>Warnings</h2><ul>{warn_html or '<li>none</li>'}</ul>
</body></html>
"""
