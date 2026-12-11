import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qnx_deadline_lab.cli import EXAMPLE_SPEC, _synthetic_measurements, main
from qnx_deadline_lab.codegen import generate_all, generate_c
from qnx_deadline_lab.core import Spec, Task, analyze, response_time
from qnx_deadline_lab.report import load_measurements, summarize
from qnx_deadline_lab.traceimport import (parse_name_map,
                                          parse_traceprinter,
                                          spec_fragment)


def spec_of(tasks, **kw):
    return Spec.from_dict({"name": "t", "tasks": tasks, **kw})


class TestResponseTime(unittest.TestCase):
    def test_single_task(self):
        t = Task("a", 10, period_us=1000, wcet_us=200)
        self.assertEqual(response_time(t, [t]), 200)

    def test_interference(self):
        hi = Task("hi", 20, period_us=1000, wcet_us=200)
        lo = Task("lo", 10, period_us=5000, wcet_us=1000)
        # R = 1000 + ceil(R/1000)*200 -> 1400
        self.assertEqual(response_time(lo, [hi, lo]), 1400)

    def test_blocking_and_jitter(self):
        hi = Task("hi", 20, period_us=1000, wcet_us=100, jitter_us=50)
        lo = Task("lo", 10, period_us=5000, wcet_us=500, blocking_us=100)
        r = response_time(lo, [hi, lo])
        self.assertGreaterEqual(r, 700)

    def test_cpu_pinning_removes_interference(self):
        hi = Task("hi", 20, period_us=1000, wcet_us=900, cpu=0)
        lo = Task("lo", 10, period_us=5000, wcet_us=1000, cpu=1)
        self.assertEqual(response_time(lo, [hi, lo]), 1000)

    def test_deadline_miss_detected(self):
        spec = spec_of([
            {"name": "hi", "priority": 20, "period_us": 1000, "wcet_us": 900},
            {"name": "lo", "priority": 10, "period_us": 2000, "wcet_us": 1500},
        ])
        self.assertFalse(analyze(spec).schedulable)

    def test_example_spec_schedulable(self):
        analysis = analyze(Spec.from_dict(EXAMPLE_SPEC))
        self.assertTrue(analysis.schedulable, analysis.to_dict())
        self.assertGreater(analysis.wcet_headroom, 1.0)

    def test_priority_warning(self):
        spec = spec_of([
            {"name": "x", "priority": 80, "period_us": 1000, "wcet_us": 10},
        ])
        warnings = analyze(spec).warnings
        self.assertTrue(any("PROCMGR_AID_PRIORITY" in w for w in warnings))

    def test_duplicate_names_rejected(self):
        with self.assertRaises(ValueError):
            spec_of([
                {"name": "x", "priority": 1, "period_us": 100, "wcet_us": 1},
                {"name": "x", "priority": 2, "period_us": 100, "wcet_us": 1},
            ])


class TestCodegen(unittest.TestCase):
    def test_generated_c_uses_qnx_apis(self):
        code = generate_c(Spec.from_dict(EXAMPLE_SPEC))
        for token in ("ChannelCreate", "ConnectAttach", "SIGEV_PULSE_INIT",
                      "MsgReceivePulse", "ClockCycles", "ClockPeriod",
                      "pthread_setschedparam", "SCHED_FIFO", "_NTO_TCTL_RUNMASK",
                      "protection", "control_loop", "scpi_server"):
            self.assertIn(token, code)
        # _QNX_SOURCE must be guarded: the Makefile also passes
        # -D_QNX_SOURCE, and an unguarded #define warns on redefinition.
        self.assertIn("#ifndef _QNX_SOURCE", code)
        # Backlogged/coalesced pulses must not attribute a job to a
        # future release (unsigned response underflow -> invalid CSV).
        self.assertIn("if (release > start)", code)
        self.assertIn("while (expected_release <= finish)", code)

    def test_generate_all_writes_build_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            written = generate_all(Spec.from_dict(EXAMPLE_SPEC), tmp)
            names = {p.name for p in written}
            self.assertEqual(names, {"deadline_probe.c", "Makefile",
                                     "common.mk", "deadline.build",
                                     "BUILD_QNX.md"})
            makefile = (Path(tmp) / "Makefile").read_text()
            self.assertIn("qcc -Vgcc_nto", makefile)


class TestReport(unittest.TestCase):
    def test_synthetic_roundtrip(self):
        spec = Spec.from_dict(EXAMPLE_SPEC)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.csv"
            path.write_text(_synthetic_measurements(spec))
            summary = summarize(analyze(spec), load_measurements(path))
        self.assertTrue(all(s["samples"] > 0 for s in summary))
        self.assertTrue(all(s["deadline_misses"] == 0 for s in summary))
        self.assertTrue(all(s["prediction_covers_max"] for s in summary))

    def test_bad_csv_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.csv"
            path.write_text("a,b\n1,2\n")
            with self.assertRaises(ValueError):
                load_measurements(path)


class TestCli(unittest.TestCase):
    def test_demo_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(main(["demo", "-o", tmp]), 0)
            self.assertTrue((Path(tmp) / "report.html").exists())
            self.assertTrue(
                (Path(tmp) / "generated" / "deadline_probe.c").exists())


if __name__ == "__main__":
    unittest.main()


class TestLogicRigor(unittest.TestCase):
    def test_own_jitter_counts_toward_response(self):
        # Response is measured from the release event, so the task's
        # own release jitter adds to its completion window.
        t = Task("a", 10, period_us=1000, wcet_us=200, jitter_us=50)
        self.assertEqual(response_time(t, [t]), 250)

    def test_arbitrary_deadline_busy_window(self):
        # Deadline > period: the second job is the worst (1350 us),
        # not the first (1200 us). First-job-only analysis would
        # wrongly pass a 1300 us deadline.
        hi = Task("hi", 20, period_us=600, wcet_us=525)
        lo = Task("lo", 10, period_us=1000, wcet_us=100,
                  deadline_us=1300, blocking_us=50)
        self.assertEqual(response_time(lo, [hi, lo]), 1350)
        spec = spec_of([
            {"name": "hi", "priority": 20, "period_us": 600, "wcet_us": 525},
            {"name": "lo", "priority": 10, "period_us": 1000, "wcet_us": 100,
             "deadline_us": 1300, "blocking_us": 50},
        ])
        self.assertFalse(analyze(spec).schedulable)

    def test_equal_priority_blocking_charged(self):
        a = Task("a", 10, period_us=5000, wcet_us=300)
        b = Task("b", 10, period_us=5000, wcet_us=700)
        # SCHED_FIFO equals do not preempt: a can wait behind b's job.
        self.assertEqual(response_time(a, [a, b]), 1000)

    def test_resource_blocking_priority_inheritance(self):
        spec = spec_of([
            {"name": "hi", "priority": 30, "period_us": 1000, "wcet_us": 100,
             "resources": [{"name": "bus", "critical_section_us": 10}]},
            {"name": "lo", "priority": 10, "period_us": 10000, "wcet_us": 500,
             "resources": [{"name": "bus", "critical_section_us": 250}]},
        ])
        result = {r.task.name: r for r in analyze(spec).results}
        self.assertEqual(result["hi"].blocking_us, 250)
        self.assertIn("priority inheritance", result["hi"].blocking_why)
        self.assertEqual(result["hi"].response_us, 350)

    def test_validation_rejects_drift_and_typos(self):
        bad_specs = [
            [{"name": "x", "priority": 1, "period_us": 1000, "wcet_us": 25.5}],
            [{"name": "x", "priority": 1, "period_us": 1000, "wcet": 25}],
            [{"name": "x y", "priority": 1, "period_us": 1000, "wcet_us": 25}],
            [{"name": "x", "priority": 1, "period_us": 1000, "wcet_us": 25,
              "jitter_us": 1000}],
            [{"name": "x", "priority": 1, "period_us": 1000, "wcet_us": 25,
              "cpu": 31}],
            [{"name": "x", "priority": 1, "period_us": 1000, "wcet_us": 25,
              "policy": "SCHED_SPORADIC"}],
            [{"name": "x", "priority": 0, "period_us": 1000, "wcet_us": 25}],
            [{"name": "x", "priority": 1, "period_us": 1000,
              "wcet_us": float("nan")}],
        ]
        for tasks in bad_specs:
            with self.assertRaises(ValueError, msg=str(tasks)):
                spec_of(tasks)
        with self.assertRaises(ValueError):
            Spec.from_dict({"name": "t", "tasks": [], "bogus": 1})

    def test_optimal_assignment_finds_better_ordering(self):
        from qnx_deadline_lab.core import optimal_priorities
        # Rate-monotonic ordering (a above b) misses b's deadline;
        # deadline-monotonic (b above a) meets both.
        spec = spec_of([
            {"name": "a", "priority": 20, "period_us": 10000, "wcet_us": 4000,
             "deadline_us": 10000},
            {"name": "b", "priority": 10, "period_us": 15000, "wcet_us": 6000,
             "deadline_us": 9000},
        ])
        self.assertFalse(analyze(spec).schedulable)
        suggestion = optimal_priorities(spec)
        self.assertIsNotNone(suggestion)
        self.assertGreater(suggestion["b"], suggestion["a"])

    def test_sensitivity_monotone_and_headroom_consistent(self):
        from qnx_deadline_lab.core import sensitivity
        spec = Spec.from_dict(EXAMPLE_SPEC)
        rows = sensitivity(spec)
        verdicts = [r["schedulable"] for r in rows]
        self.assertEqual(verdicts, sorted(verdicts, reverse=True))
        headroom = analyze(spec).wcet_headroom
        self.assertTrue(all(r["schedulable"] for r in rows
                            if r["wcet_scale"] < headroom))

    def test_all_examples_schedulable(self):
        examples = Path(__file__).resolve().parents[1] / "examples"
        for path in sorted(examples.glob("*.json")):
            with self.subTest(path=path.name):
                self.assertTrue(analyze(Spec.load(path)).schedulable)

    def test_codegen_traceability_and_target_consistency(self):
        from qnx_deadline_lab.codegen import generate_buildfile
        spec = Spec.from_dict(EXAMPLE_SPEC)
        code = generate_c(spec)
        self.assertIn(spec.fingerprint(), code)
        self.assertNotIn("startup-x86", generate_buildfile(spec))
        x86 = Spec.from_dict({**EXAMPLE_SPEC, "target": "x86_64"})
        self.assertIn("startup-x86", generate_buildfile(x86))
        evil = spec_of([{"name": "x", "priority": 1, "period_us": 1000,
                         "wcet_us": 10, "role": "*/ evil(); /*"}])
        self.assertNotIn("*/ evil", generate_c(evil))

    def test_report_counts_corrupt_rows_and_recomputes_misses(self):
        from qnx_deadline_lab.report import report_warnings
        spec = Spec.from_dict(EXAMPLE_SPEC)
        analysis = analyze(spec)
        csv_text = (
            "# qnx-deadline-lab spec_sha256=" + "0" * 64 + "\n"
            "task,release_ns,start_ns,finish_ns,response_ns,deadline_miss\n"
            # protection deadline is 200 us; 250 us response but flag says 0
            "protection,0,0,250000,250000,0\n"
            "protection,not,a,valid,row,0\n"
            "ghost_task,0,0,1000,1000,0\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.csv"
            path.write_text(csv_text)
            measurements = load_measurements(path)
        self.assertEqual(measurements.skipped, 1)
        summary = summarize(analysis, measurements)
        protection = summary[0]
        self.assertEqual(protection["deadline_misses"], 1)
        self.assertEqual(protection["miss_flag_mismatches"], 1)
        warnings = " ".join(report_warnings(analysis, measurements, summary))
        self.assertIn("SPEC MISMATCH", warnings)
        self.assertIn("ghost_task", warnings)
        self.assertIn("unverified", warnings)

    def test_cli_bad_spec_is_clean_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text('{"tasks": [{"name": "x"}]}')
            self.assertEqual(main(["analyze", str(path)]), 2)


class TestTraceImport(unittest.TestCase):
    SAMPLE = (Path(__file__).resolve().parents[1] / "examples"
              / "traceprinter_sample.txt")

    def test_sample_wcet_period_priority(self):
        stats, cps = parse_traceprinter(self.SAMPLE.read_text())
        self.assertEqual(cps, 1_000_000_000)
        frag = spec_fragment(stats, parse_name_map(
            ["100:1=protection", "100:2=control_loop"]))
        by_name = {t["name"]: t for t in frag["tasks"]}
        # protection: max job 19.9us, x1.25 margin -> 25; period 200.
        self.assertEqual(by_name["protection"]["wcet_us"], 25)
        self.assertEqual(by_name["protection"]["period_us"], 200)
        self.assertEqual(by_name["protection"]["priority"], 60)
        # control_loop preempted once: bursts sum to 159.6us -> 200.
        self.assertEqual(by_name["control_loop"]["wcet_us"], 200)
        self.assertIsNone(by_name["control_loop"]["period_us"])

    def test_missing_cycles_header_rejected(self):
        with self.assertRaises(ValueError):
            parse_traceprinter("t:0x0 CPU:00 THREAD :THRUNNING pid:1 tid:1")

    def test_margin_below_one_rejected(self):
        stats, _ = parse_traceprinter(self.SAMPLE.read_text())
        with self.assertRaises(ValueError):
            spec_fragment(stats, margin=0.9)

    def test_bad_map_rejected(self):
        with self.assertRaises(ValueError):
            parse_name_map(["protection"])

    def test_cli_import_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "fragment.json"
            rc = main(["import-trace", str(self.SAMPLE),
                       "--map", "100:1=protection", "-o", str(out)])
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text())
            self.assertEqual(len(data["tasks"]), 3)
