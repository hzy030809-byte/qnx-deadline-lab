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
expected values (29 tests total).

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
- **Real SDP build + run (2026-12-10):** SDP 8.0 installed under the
  QNX Everywhere non-commercial license. The generated probe was
  cross-compiled for **both architectures**: `qcc -Vgcc_ntox86_64`
  (QNX x86-64 ELF) and `qcc -Vgcc_ntoaarch64le` (ARM aarch64 ELF,
  15,088 bytes). An IFS was built with `mkifs`, a bootable image with
  `mkqnximage --type=qemu --arch=x86_64`, QNX 8.0.0 booted in QEMU,
  and the probe ran all five modeled threads emitting 669 lines of
  real timing CSV. Logs and CSV: `docs/real-run/` in the repo.
  Honest caveat: no KVM on the run host, so QEMU TCG emulation
  inflated measured responses ~1000×; this proves the functional
  loop on real QNX 8.0, not microsecond timing (needs KVM/hardware).
- **Deterministic virtual-clock follow-up:** QEMU `-icount shift=1`
  (2 ns virtual time/instruction); protection exec median 25.08 us
  vs 25 modeled. Stated precisely: real QNX 8.0 booted and ran the
  five modeled threads in x86_64 QEMU; icount is virtual time, not
  hardware timing validation; aarch64le is cross-compile-verified
  only. Disclosure: the first capture had 9422 of 20818 invalid
  rows (~45%) and one scpi_server outlier miss (max 16049.4 us vs
  10000 us deadline) from a probe backlog-attribution bug. Fixed in
  the generator with a regression test, probe rebuilt, capture
  re-run: shipped CSV has 0 invalid rows; scpi_server mean
  1919.8 us vs 1400 predicted, max 2451.1 us, 0 misses in 1001
  samples (mean above prediction, reported as measured). Sub-tick tasks batch at the 1 ms guest
  tick (ClockPeriod shrink unsupported in this VM) — the
  tick-quantization hazard the analyzer flags.
- **tracelogger import shipped:** `import-trace` parses traceprinter
  exports, sums job bursts across preemptions, emits spec fragment
  with observed-max x1.25, labeled observed lower bound.
- Public repo: https://github.com/hzy030809-byte/qnx-deadline-lab
  (MIT). Tutorial: https://github.com/hzy030809-byte/qnx-deadline-lab/blob/main/docs/TUTORIAL.md
- Demo video v2 (2:34): https://youtu.be/TJ3PJKyzyu4
- Canonical numbers (same in README / REAL-RUN / Devpost): five
  tasks, default configuration meets all deadlines in the model,
  WCET headroom x2.87, 29 tests all passing, both architectures
  compile warning-free after the `_QNX_SOURCE` guard fix
  (2026-12-11 rebuilds; the first build had that one redefinition
  warning).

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
APS partition budget checks, SCHED_SPORADIC budget modeling, and
microsecond timing validation on KVM/real hardware. A step-by-step
codelab tutorial ships in the repo (`docs/TUTORIAL.md`, entered for
the Best Codelab/Tutorial bonus).

## Built with
Python, C, QNX SDP 8.0 APIs, POSIX timers/pthreads.

## Try it
`python3 -m qnx_deadline_lab demo` — no SDP needed for the host tool.
