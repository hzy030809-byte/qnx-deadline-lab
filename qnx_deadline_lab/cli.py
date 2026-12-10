"""QNX Deadline Lab CLI: analyze / generate / report / optimize /
import-trace / demo."""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

from .codegen import generate_all
from .core import (Spec, analyze, format_analysis, format_sensitivity,
                   optimal_priorities, sensitivity)
from .report import (format_summary, load_measurements, render_html,
                     report_warnings, summarize)
from .traceimport import parse_name_map, parse_traceprinter, spec_fragment

EXAMPLE_SPEC = {
    "name": "electronic-load-controller",
    "description": (
        "Four-quadrant source / electronic load controller on QNX 8.0: "
        "fast over-current protection, PI control loop, SCPI command "
        "server, data logging and a status UI."
    ),
    "target": "aarch64le",
    "clock_period_us": 100,
    "tasks": [
        {"name": "protection", "priority": 60, "period_us": 200,
         "wcet_us": 25, "deadline_us": 200, "jitter_us": 5, "cpu": 0,
         "role": "over-current / over-voltage trip"},
        {"name": "control_loop", "priority": 50, "period_us": 1000,
         "wcet_us": 180, "deadline_us": 1000, "jitter_us": 10,
         "cpu": 0,
         "resources": [{"name": "instrument_bus",
                        "critical_section_us": 10}],
         "role": "ADC sampling + PI regulation"},
        {"name": "scpi_server", "priority": 30, "period_us": 10000,
         "wcet_us": 1200, "deadline_us": 10000, "blocking_us": 200,
         "cpu": 1,
         "resources": [{"name": "instrument_bus",
                        "critical_section_us": 40}], "role": "SCPI-over-TCP instrument commands"},
        {"name": "data_logger", "priority": 20, "period_us": 50000,
         "wcet_us": 4000, "deadline_us": 50000, "cpu": 1,
         "role": "waveform logging to flash"},
        {"name": "status_ui", "priority": 10, "period_us": 100000,
         "wcet_us": 8000, "deadline_us": 100000, "cpu": 1,
         "role": "front-panel display refresh"},
    ],
}


def _synthetic_measurements(spec: Spec, seconds: float = 2.0,
                            seed: int = 42) -> str:
    """Deterministic synthetic CSV, clearly labeled; for demo/tests only.

    Real measurements come from running deadline_probe on QNX 8.0.
    """
    rng = random.Random(seed)
    lines = [f"# qnx-deadline-lab spec_sha256={spec.fingerprint()} "
             "SYNTHETIC demo data - not measured on QNX",
             "task,release_ns,start_ns,finish_ns,response_ns,deadline_miss"]
    analysis = analyze(spec)
    predicted = {r.task.name: r.response_us for r in analysis.results}
    for task in spec.tasks:
        period_ns = int(task.period_us * 1000)
        count = int(seconds * 1_000_000 / task.period_us)
        pred = predicted[task.name]
        cap_us = min((pred if pred == pred and pred != float('inf')
                      else task.deadline_us) * 0.92,
                     task.deadline_us * 0.95)
        for i in range(count):
            release = (i + 1) * period_ns
            jitter_us = rng.uniform(0, max(1.0, task.jitter_us + 8))
            response_us = min(
                cap_us,
                task.wcet_us * rng.uniform(0.75, 1.0) + jitter_us
                + max(0.0, (pred if pred != float('inf')
                            else task.deadline_us) - task.wcet_us)
                * rng.uniform(0, 0.7),
            )
            start = release + int(jitter_us * 1000)
            finish = release + int(response_us * 1000)
            lines.append(
                f"{task.name},{release},{start},{finish},"
                f"{finish - release},"
                f"{1 if response_us > task.deadline_us else 0}"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="qnx-deadline-lab",
        description="Predict, generate, and verify QNX 8.0 thread deadlines.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="response-time analysis of a spec JSON")
    p.add_argument("spec")
    p.add_argument("--json", action="store_true")
    p.add_argument("--sensitivity", action="store_true",
                   help="also print the WCET-growth sensitivity curve")

    p = sub.add_parser("generate", help="generate QNX 8.0 target code + build files")
    p.add_argument("spec")
    p.add_argument("-o", "--outdir", default="generated")

    p = sub.add_parser("report", help="compare measured CSV against prediction")
    p.add_argument("spec")
    p.add_argument("measurements")
    p.add_argument("--html", default=None, help="also write an HTML report")

    p = sub.add_parser("optimize",
                       help="Audsley optimal priority assignment check")
    p.add_argument("spec")

    p = sub.add_parser(
        "import-trace",
        help="extract observed per-thread WCETs from a tracelogger / "
             "traceprinter text export into a spec fragment")
    p.add_argument("trace", help="traceprinter text output file")
    p.add_argument("--map", action="append", default=[],
                   metavar="PID:TID=NAME",
                   help="name a thread, e.g. --map 100:1=protection")
    p.add_argument("--margin", type=float, default=1.25,
                   help="safety margin over observed max job time "
                        "(default 1.25; observed max is a lower bound)")
    p.add_argument("-o", "--out", default=None,
                   help="write fragment JSON here instead of stdout")

    p = sub.add_parser("demo", help="write example spec + synthetic measurements and run all steps")
    p.add_argument("-o", "--outdir", default="demo-out")

    args = parser.parse_args(argv)

    if args.cmd == "demo":
        out = Path(args.outdir)
        out.mkdir(parents=True, exist_ok=True)
        spec_path = out / "electronic_load_spec.json"
        spec_path.write_text(json.dumps(EXAMPLE_SPEC, indent=2) + "\n",
                             encoding="utf-8")
        spec = Spec.from_dict(EXAMPLE_SPEC)
        meas_path = out / "measurements_synthetic.csv"
        meas_path.write_text(_synthetic_measurements(spec), encoding="utf-8")
        print(f"Wrote {spec_path} and {meas_path} "
              "(synthetic measurements, for demo only)\n")
        analysis = analyze(spec)
        print(format_analysis(analysis))
        written = generate_all(spec, out / "generated")
        print("\nGenerated QNX 8.0 target files:")
        for path in written:
            print(f"  {path}")
        measurements = load_measurements(meas_path)
        summary = summarize(analysis, measurements)
        print("\nMeasured (synthetic) vs predicted, microseconds:")
        print(format_summary(summary))
        for w in report_warnings(analysis, measurements, summary):
            print(f"  warning: {w}")
        html_path = out / "report.html"
        html_path.write_text(render_html(
            analysis, summary,
            report_warnings(analysis, measurements, summary),
            provenance="Demo measurements are SYNTHETIC (generated on the "
                       "host); real verification uses deadline_probe CSV "
                       "from QNX 8.0."), encoding="utf-8")
        print(f"\nHTML report: {html_path}")
        return 0 if analysis.schedulable else 1

    if args.cmd == "import-trace":
        text = Path(args.trace).read_text(encoding="utf-8",
                                          errors="replace")
        stats, _cps = parse_traceprinter(text)
        if not stats:
            print("error: no complete thread jobs found in trace",
                  file=sys.stderr)
            return 2
        fragment = spec_fragment(stats, parse_name_map(args.map),
                                 margin=args.margin)
        out = json.dumps(fragment, indent=2) + "\n"
        if args.out:
            Path(args.out).write_text(out, encoding="utf-8")
            print(f"Wrote {args.out}: {len(fragment['tasks'])} threads, "
                  "observed WCET lower bounds with margin; fill in any "
                  "null period/deadline before analyze.")
        else:
            print(out, end="")
        return 0

    spec = Spec.load(args.spec)
    analysis = analyze(spec)

    if args.cmd == "analyze":
        if args.json:
            print(json.dumps(analysis.to_dict(), indent=2))
        else:
            print(format_analysis(analysis))
            if args.sensitivity:
                print()
                print(format_sensitivity(sensitivity(spec)))
        return 0 if analysis.schedulable else 1

    if args.cmd == "optimize":
        print(format_analysis(analysis))
        suggestion = optimal_priorities(spec)
        print()
        if suggestion is None:
            print("OPTIMIZE: no fixed-priority ordering of this task set "
                  "is predicted schedulable. Cut WCET, relax deadlines, "
                  "or spread tasks across CPUs.")
            return 1
        print("OPTIMIZE: Audsley optimal assignment (rank 1 = lowest). "
              "Map ranks onto distinct QNX priorities preserving order:")
        current = {t.name: t.priority for t in spec.tasks}
        for name, rank in sorted(suggestion.items(), key=lambda kv: -kv[1]):
            print(f"  {name:<22} rank {rank}  (current priority "
                  f"{current[name]})")
        if analysis.schedulable:
            print("Current assignment already meets every deadline; "
                  "reordering is optional.")
        return 0

    if args.cmd == "generate":
        for path in generate_all(spec, args.outdir):
            print(path)
        return 0

    if args.cmd == "report":
        measurements = load_measurements(args.measurements)
        summary = summarize(analysis, measurements)
        print(format_summary(summary))
        warnings = report_warnings(analysis, measurements, summary)
        for w in warnings:
            print(f"  warning: {w}")
        if args.html:
            Path(args.html).write_text(
                render_html(analysis, summary, warnings), encoding="utf-8")
            print(f"HTML report: {args.html}")
        return 0 if all(s["deadline_misses"] == 0 for s in summary) else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
