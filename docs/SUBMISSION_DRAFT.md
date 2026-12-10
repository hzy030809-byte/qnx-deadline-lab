# Devpost submission draft (English) — QNX Global Hackathon 2026

Category: **Developer Tooling & Host Tools**

## Project name
QNX Deadline Lab

## Tagline
Predict, generate, and verify QNX 8.0 thread deadlines before you flash the board.

## Inspiration
I design four-quadrant source meters and electronic loads. In power
electronics, a missed protection deadline damages hardware. QNX gives
us deterministic fixed-priority scheduling, but the proof that a thread
set meets its deadlines usually happens late — on the bench, with an
oscilloscope, after integration. I wanted that proof on the host, from
the same numbers that generate the target code, with a chain of
custody between the model and the measurement.

## What it does
QNX Deadline Lab is a zero-dependency Python host tool with three
steps, all driven by one JSON spec whose SHA-256 fingerprint is
stamped into the analysis, the generated code, the probe CSV, and the
report:

1. **Predict** — fixed-priority response-time analysis (Audsley
   recurrence) extended to arbitrary deadlines via Lehoczky
   busy-window analysis, with release jitter (including the task's
   own), blocking derived from declared shared resources under
   priority inheritance, and one equal-priority job charged (SCHED_FIFO
   equals do not preempt). QNX-specific checks: unprivileged priority
   ceiling, tick quantization vs ClockPeriod, per-CPU utilization,
   duplicate priorities. It reports a WCET headroom factor with the
   sensitivity curve behind it, and when an assignment misses, an
   Audsley optimal-priority-assignment search that finds a working
   ordering or proves none exists under the model.
2. **Generate** — a real QNX 8.0 target program from the same spec:
   SCHED_FIFO/RR pthreads released by timer pulses over
   ChannelCreate/MsgReceivePulse, ClockCycles timestamps, ThreadCtl
   runmask pinning, plus qcc Makefile, recursive-make common.mk, and
   an mkifs buildfile fragment. Strict spec validation (whole
   microseconds, known fields only) keeps model and code from drifting.
3. **Verify** — compare probe CSV measurements against prediction
   (mean/p99/max, release jitter, misses recomputed from the spec,
   corrupt rows counted, spec-hash mismatch flagged) in text or a
   standalone HTML report with deadline-normalized bars and the
   sensitivity chart.

Three worked examples ship in the repo: electronic-load controller,
robot joint servo, and automotive body-domain ECU (the last with an
OTA agent whose deadline exceeds its period).

## How we built it
Pure Python 3.10+ standard library for the host tool; generated target
code is C against QNX Neutrino APIs documented in SDP 8.0. The math
was hardened against the classic traps: first-job-only analysis
under arbitrary deadlines, optimistic equal-priority handling, own
release jitter dropped from the response, and silent rounding between
model and code — each has a regression test with hand-computed
expected values (24 tests total).

## Evidence of QNX use
- `qnx_deadline_lab/codegen.py` generates QNX-specific source:
  `ChannelCreate`, `ConnectAttach`, `SIGEV_PULSE_INIT`,
  `MsgReceivePulse`, `ClockCycles`, `ClockPeriod`,
  `ThreadCtl(_NTO_TCTL_RUNMASK)`, `pthread_setschedparam` with
  `SCHED_FIFO`.
- Generated build files target QNX 8.0: `qcc -Vgcc_ntoaarch64le` /
  `-Vgcc_ntox86_64` Makefile, recursive-make `common.mk`, and an
  `mkifs` buildfile embedding the probe with `procnto-smp-instr`
  (startup program is BSP-specific and emitted as an explicit
  placeholder on ARM rather than a wrong binary name).
- The analyzer encodes QNX scheduling semantics (higher number =
  higher priority, priority inheritance on message passing/mutexes,
  priority-ceiling abilities, tick period, runmask pinning).
- [TODO before submit: attach the actual SDP build log and target or
  QEMU run CSV + video footage. License is obtained and deployed;
  build/run in progress. Do not claim a target run that did not
  happen. Host stub-header syntax check is not a QNX build.]

## Challenges
Keeping the analysis honest: conservative SMP assumptions, explicit
blocking/jitter bounds with derivations printed per task, warnings
instead of silent optimism, and a report that refuses to let
measurements from a different spec pass as verification.

## Accomplishments
A closed predict-generate-verify loop from one spec, with the
sensitivity/headroom answer engineers actually ask for ("how much can
this code grow before it breaks?") and an optimal-assignment fallback
when the answer is "your priorities are wrong."

## What's next
Kernel-trace import (tracelogger output) to auto-extract WCETs, APS
partition budget checks, SCHED_SPORADIC budget modeling, and a
codelab tutorial (bonus-prize entry).

## Built with
Python, C, QNX SDP 8.0 APIs, POSIX timers/pthreads.

## Try it
`python3 -m qnx_deadline_lab demo` — no SDP needed for the host tool.
