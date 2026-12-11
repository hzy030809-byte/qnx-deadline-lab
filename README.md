# QNX Deadline Lab

**Predict, generate, and verify real-time thread deadlines for QNX 8.0 —
before you flash the board.**

QNX Deadline Lab is a host-side developer tool (Linux/macOS/Windows,
Python 3.10+, zero dependencies) for engineers building fixed-priority
real-time systems on QNX Neutrino 8.0. One JSON spec drives all three
steps, and a SHA-256 fingerprint of that spec is stamped into the
analysis, the generated target code, the probe's CSV header, and the
report — so a measurement can always be traced to the exact model it
is supposed to verify.

```mermaid
flowchart LR
    SPEC[spec.json<br/>threads, priorities, WCETs,<br/>resources, CPU pinning]
    SPEC -->|analyze / optimize| PRED[Response-time proof<br/>+ headroom + sensitivity]
    SPEC -->|generate| PROBE[deadline_probe.c<br/>QNX pulses, ClockCycles,<br/>runmask pinning]
    PROBE -->|qcc + run on QNX 8.0 / QEMU| CSV[measurements.csv<br/>with spec hash]
    CSV -->|report| REP[Predicted vs measured<br/>text + HTML report]
    PRED --> REP
```

1. **Predict** — classic fixed-priority response-time analysis (Audsley
   recurrence) extended to arbitrary deadlines (Lehoczky busy-window
   analysis, so deadline > period is not under-analyzed), release
   jitter (including the task's own), and blocking derived from
   declared shared resources under priority inheritance, plus one
   equal-priority job (SCHED_FIFO equals do not preempt). QNX-specific
   checks: unprivileged priority ceiling (63 / `procnto -P` /
   `PROCMGR_AID_PRIORITY`), tick quantization vs. `ClockPeriod()`,
   per-CPU utilization, duplicate priorities. Outputs include a WCET
   headroom factor ("every WCET can grow x2.87 before a deadline
   breaks"), a sensitivity curve behind that number, and — when the
   current assignment misses — an Audsley optimal-priority-assignment
   check that either finds a schedulable ordering or proves none
   exists under the model.
2. **Generate** — emit a genuine QNX 8.0 target program from the same
   spec: `SCHED_FIFO`/`SCHED_RR` pthreads released by POSIX timers
   delivering QNX pulses (`ChannelCreate` / `ConnectAttach` /
   `SIGEV_PULSE_INIT` / `MsgReceivePulse`), runmask CPU pinning via
   `ThreadCtl`, timestamps from `ClockCycles()`, plus a `qcc`
   Makefile, recursive-make `common.mk`, and an `mkifs` buildfile
   fragment. Spec validation is strict (whole microseconds, known
   fields only, name charset) so the analyzed model and the generated
   program cannot silently drift apart.
3. **Verify** — run the probe on the target or QEMU, feed its CSV back,
   and get a predicted-vs-measured report (mean / p99 / max, release
   jitter, deadline misses recomputed from the spec rather than
   trusted from the CSV, corrupt rows counted, spec-hash mismatch
   flagged) as text or a standalone HTML page with per-task
   deadline-normalized bars and the sensitivity chart.

## Why

The flagship example is a four-quadrant source / electronic-load
controller: a 200 us over-current protection thread, a 1 kHz PI control
loop, an SCPI command server, data logging, and a status UI. In power
electronics a missed protection deadline is not a dropped frame — it is
damaged hardware. Two more worked examples ship in `examples/`:

| Example | Target | Utilization | WCET headroom | Highlights |
|---|---|---|---|---|
| `electronic_load_spec.json` | aarch64le | 58.5% | **x2.87** | protection thread, PI loop, SCPI; blocking derived from a shared instrument bus |
| `robot_joint_spec.json` | aarch64le | 72.0% | **x2.44** | torque safety, 1 kHz servo, fieldbus; shared joint-state mutex |
| `automotive_ecu_spec.json` | x86_64 (QEMU) | 72.0% | **x2.35** | actuation path, CAN gateway, OTA agent with deadline > period |

Headroom = the factor by which *every* WCET can grow before the first
deadline breaks (measured with `analyze` on the shipped specs,
2026-12-10). The electronic-load example has **five tasks; in the
default configuration all five meet their deadlines in the model**
(predicted responses 30 / 280 / 1400 / 5200 / 14400 us), with WCET
headroom **x2.87**. The host test suite is **29 tests, all passing**. Predicted responses for the electronic-load example:

![Predicted response vs deadline](docs/assets/timing.svg)

### How this differs from existing tooling

| | tracelogger / System Profiler | Generic RTA tools | **QNX Deadline Lab** |
|---|---|---|---|
| When | after the fact, on target | design time | design time **and** verify loop |
| QNX semantics (priority inheritance, runmask, tick, pulse release) | observes them | usually absent | modeled explicitly |
| Generates the instrumented target program | no | no | **yes, from the same spec** |
| Model ↔ measurement traceability | manual | manual | **spec SHA-256 in analysis, code, CSV, report** |
| Arbitrary deadlines (D > T), own jitter, equal-priority blocking | n/a | often first-job only | busy-window analysis, all charged |
| Headroom / sensitivity / optimal priority assignment | no | sometimes | **built in** |

Existing QNX tooling tells you what *did* happen on a running target;
Deadline Lab is the design-time complement: prove it on the host,
generate from the same numbers, then check the proof against the
silicon. A step-by-step walkthrough is in
[docs/TUTORIAL.md](docs/TUTORIAL.md).

## Quick start (host, no QNX SDP needed)

```sh
python3 -m qnx_deadline_lab demo -o demo-out
```

Writes the example spec, runs the analysis, generates the QNX target
files, and produces a report. (Demo measurements are synthetic and
labeled as such in the CSV header, the console, and the HTML report;
real ones come from the probe on QNX.)

```sh
python3 -m qnx_deadline_lab analyze examples/electronic_load_spec.json
python3 -m qnx_deadline_lab analyze examples/robot_joint_spec.json --sensitivity
python3 -m qnx_deadline_lab analyze examples/automotive_ecu_spec.json --json
python3 -m qnx_deadline_lab optimize examples/electronic_load_spec.json
python3 -m qnx_deadline_lab generate examples/electronic_load_spec.json -o generated
python3 -m qnx_deadline_lab report examples/electronic_load_spec.json measurements.csv --html report.html
python3 -m qnx_deadline_lab import-trace traceprinter.txt --map 100:1=protection -o fragment.json
```

### Bootstrapping WCETs from tracelogger

Already have a running system? Capture a kernel trace with
`tracelogger`, export it with `traceprinter`, and let `import-trace`
extract per-thread execution times into a spec fragment:

```sh
# on target (instrumented kernel): tracelogger -f /tmp/deadline.kev
traceprinter -f /tmp/deadline.kev > traceprinter.txt
python3 -m qnx_deadline_lab import-trace traceprinter.txt \
    --map 100:1=protection --map 100:2=control_loop -o fragment.json
```

A job is the execution between a thread's release and its next
blocking event (`THRECEIVE`, `THNANOSLEEP`, `THMUTEX`, ...); running
bursts are summed across preemptions, so the estimate is execution
time, not response time. The fragment reports the observed maximum
job time per thread, applies a safety margin (default x1.25,
`--margin`), and estimates the period from the minimum observed
inter-release interval. Observed maxima are lower bounds from one
trace, not proven WCETs — the fragment labels them as such; review
before feeding `analyze`. Try it on
`examples/traceprinter_sample.txt`.

Exit codes are CI-friendly: `0` schedulable / no misses, `1` predicted
or measured miss, `2` bad spec or unreadable input (clean error, no
traceback).

## Building the probe for QNX 8.0

Requires QNX SDP 8.0 (free non-commercial license through
[QNX Everywhere](https://qnx.software/en/developers/get-started/qnx-everywhere);
a myQNX account is required to obtain the license).

```sh
. ~/qnx800/qnxsdp-env.sh        # adjust to your install path
cd generated
make TARGET=aarch64le           # or TARGET=x86_64 for QEMU
./deadline_probe 10 > measurements.csv   # on target / in QEMU
```

The probe busy-works for each thread's modeled WCET. Replace the
`spin_us()` workload with your real control/IO code and keep the
instrumentation to measure your actual system.

## Evidence of QNX use

> **Verified on real QNX SDP 8.0 (2026-12-10):** probe cross-compiled
> for **both x86_64 and aarch64le** with `qcc`; `mkifs` IFS and
> `mkqnximage` QEMU image built; **QNX 8.0.0 booted in QEMU** and the
> five modeled threads ran, emitting 669 lines of real timing CSV.
> Full logs: [docs/real-run/REAL-RUN.md](docs/real-run/REAL-RUN.md).

- Generated source uses QNX-specific APIs throughout:
  `ChannelCreate`, `ConnectAttach`, `SIGEV_PULSE_INIT`,
  `MsgReceivePulse`, `ClockCycles`, `ClockPeriod`,
  `ThreadCtl(_NTO_TCTL_RUNMASK)`, `pthread_setschedparam`.
- Generated build files target QNX 8.0: `qcc -Vgcc_ntoaarch64le` /
  `-Vgcc_ntox86_64` Makefile, recursive-make `common.mk`, `mkifs`
  buildfile embedding the probe with `procnto-smp-instr`.
- The analyzer encodes QNX scheduling semantics (higher number =
  higher priority, priority inheritance on message passing/mutexes,
  priority-ceiling abilities, tick period, runmask pinning).
- **Real SDP build + QEMU run (2026-12-10):** with SDP 8.0
  (non-commercial license) installed, the generated probe was
  cross-compiled with `qcc -Vgcc_ntox86_64` (QNX x86-64 ELF,
  interpreter `/usr/lib/ldqnx-64.so.2`), an IFS was built with
  `mkifs`, and a bootable QEMU disk image was built with
  `mkqnximage --type=qemu --arch=x86_64` with the probe embedded.
  QNX 8.0.0 booted in QEMU and the probe ran all five modeled
  threads, emitting 669 lines of real timing CSV
  (`docs/real-run/measurements.csv`, serial log and build logs in
  `docs/real-run/`).
- **aarch64le build (2026-12-10):** the same generated probe from the
  aarch64le electronic-load spec was cross-compiled with
  `qcc -Vgcc_ntoaarch64le` — ARM aarch64 ELF, interpreter
  `/usr/lib/ldqnx-64.so.2`, 15,088 bytes
  (`docs/real-run/build-aarch64.log`, sources in
  `docs/real-run/generated-aarch64/`). Compile-verified for the
  ARM target class (Raspberry Pi 5 / typical SoCs); the QEMU run
  above is x86_64.
- **Timing caveat, stated plainly:** the run host had no KVM, so
  QEMU used TCG software emulation; measured responses are inflated
  roughly three orders of magnitude versus the predictions and most
  jobs miss their deadlines under emulation
  (`docs/real-run/report.txt`). This run proves the full
  generate → qcc → image → boot → measure → report loop on real
  QNX 8.0; it does **not** validate the predicted microsecond
  timings, which need KVM or real hardware.
- **Deterministic virtual-clock follow-up (2026-12-11):** the same
  images were re-run under QEMU `-icount shift=1` (2 ns of virtual
  time per instruction), so `ClockCycles()` measures deterministic
  virtual time. What this proves, stated precisely: **real QNX 8.0
  booted and ran the five modeled threads in x86_64 QEMU**;
  `icount` time is virtual time, **not hardware timing validation**;
  and the **aarch64le build is cross-compile-verified only** (never
  run). Per-job execution matches modeled WCET essentially exactly
  (protection median exec 25.08 us vs 25 modeled). The first icount
  capture contained **9422 invalid rows (~45%)** and one scpi_server
  outlier miss (max 16049.4 us vs its 10000 us deadline) — root
  cause: a probe bug attributing backlogged/coalesced timer pulses
  to future releases. That bug is fixed in the generator (with a
  regression test), the probe was rebuilt and the capture re-run:
  the shipped CSV now has **0 invalid rows** (20740 valid samples).
  In the clean capture scpi_server mean response is 1919.8 us vs
  1400 predicted, max 2451.1 us, **0 misses** in 1001 samples — a
  mean above prediction, reported as measured, not rounded into a
  pass; sub-tick protection/control_loop still miss under the
  guest's 1 ms tick (see REAL-RUN.md).
  Sub-tick tasks batch at tick boundaries because `ClockPeriod`
  shrink is unsupported in this VM — the exact tick-quantization
  hazard the analyzer flags. Details, CSVs and reports in
  [docs/real-run/REAL-RUN.md](docs/real-run/REAL-RUN.md).

## Spec format

```json
{
  "name": "electronic-load-controller",
  "target": "aarch64le",
  "clock_period_us": 100,
  "tasks": [
    {"name": "protection", "priority": 60, "period_us": 200,
     "wcet_us": 25, "deadline_us": 200, "jitter_us": 5, "cpu": 0,
     "role": "over-current / over-voltage trip"},
    {"name": "control_loop", "priority": 50, "period_us": 1000,
     "wcet_us": 180, "deadline_us": 1000, "jitter_us": 10, "cpu": 0,
     "resources": [{"name": "instrument_bus", "critical_section_us": 10}],
     "role": "ADC sampling + PI regulation"}
  ]
}
```

Priorities follow QNX convention (larger = higher). `cpu` pins a thread
(tasks on different CPUs do not interfere; a shared resource still
blocks across CPUs); omit it for conservative SMP assumptions.
`resources` declares mutex/message critical sections and the blocking
bound is derived under priority inheritance; `blocking_us` remains as
an explicit floor for bounds you know better than the model.
`jitter_us` models release jitter. All times are whole microseconds.
`SCHED_SPORADIC` is rejected with guidance (model budget/replenishment
as period/WCET) rather than silently mis-analyzed.

## The math, briefly

For job q of task i in a level-i busy window, completion w(q) is the
least fixed point of
`w(q) = (q+1)C_i + B_i + Σ_{j∈hp(i)} ceil((w(q)+J_j)/T_j)·C_j`, and
`R_i(q) = w(q) − q·T_i + J_i`; the reported response time is the max
over q until the window closes. B_i is the max of the user bound, the
priority-inheritance resource bound, and one equal-priority job. Every
result row carries its blocking derivation, and the JSON output is
self-describing enough to audit a verdict without rerunning the tool.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

29 tests, including hand-computed response times, an arbitrary-deadline
case where the second job is worst, equal-priority and
priority-inheritance blocking, spec-validation rejection cases,
optimal-assignment search, report corruption/hash-mismatch handling,
and all three examples staying schedulable.

## Honest limitations

- Analysis assumes fixed-priority preemptive scheduling, independent
  periodic/sporadic tasks, and the WCET/blocking/jitter bounds you
  supply. It is a design-time proof aid, not a certification artifact.
  Self-suspension, cache/DRAM contention, and interrupt overhead must
  be folded into WCET/blocking inputs.
- The generated probe measures its own modeled workload until you drop
  in real code; timer-pulse coalescing under overload is reported via
  release timestamps, not hidden.
- Cross-compiling the probe needs the QNX SDP; everything else runs
  anywhere Python does.

## License

MIT. See [LICENSE](LICENSE).
