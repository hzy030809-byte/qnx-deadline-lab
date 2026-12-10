# Codelab: Prove QNX 8.0 thread deadlines before you flash the board

A step-by-step tutorial for **QNX Deadline Lab**: model a fixed-priority
thread set in one JSON spec, prove (or refute) its deadlines on the host,
generate a real QNX 8.0 probe program from the same spec, cross-compile
it with the QNX SDP, run it in QEMU, and compare measurement against
prediction. Every command below was run as written on 2026-12-10;
outputs are abridged but real.

Time: ~20 minutes for the host-only part, ~1 hour including SDP install
and the QEMU run. Cost: free (QNX Everywhere non-commercial license).

## What you need

- Python 3.10+ on Linux/macOS/Windows (host tool, zero dependencies)
- For steps 5–7: QNX SDP 8.0 via
  [QNX Everywhere](https://qnx.software/en/developers/get-started/qnx-everywhere)
  (myQNX account + free non-commercial license, installed with QNX
  Software Center) and QEMU (`qemu-system-x86_64`)

## Step 0 — Get the code

```sh
git clone https://github.com/hzy030809-byte/qnx-deadline-lab
cd qnx-deadline-lab
python3 -m unittest discover -s tests   # 29 tests, all should pass
```

## Step 1 — Model your thread set

The flagship example is an electronic-load controller
(`examples/electronic_load_spec.json`): a 200 µs over-current protection
thread, a 1 kHz PI control loop, an SCPI server, a data logger, and a
status UI. The fields that matter:

```json
{"name": "protection", "priority": 60, "period_us": 200,
 "wcet_us": 25, "deadline_us": 200, "jitter_us": 5, "cpu": 0}
```

Priorities follow QNX convention (larger = higher). `resources`
declares shared mutex/message critical sections and the blocking bound
is derived under priority inheritance — you do not hand-compute it.
All times are whole microseconds; unknown fields are rejected, so the
model you analyze is exactly the program you generate.

## Step 2 — Predict: will it meet its deadlines?

```sh
python3 -m qnx_deadline_lab analyze examples/electronic_load_spec.json
```

```
Total utilization: 58.5% (cpu0 30.5%, cpu1 28.0%), WCET headroom factor: x2.87

task                   prio    period     wcet  blocking   response   deadline     slack  verdict
protection               60       200       25         0       30.0        200     170.0  OK
control_loop             50      1000      180        40      280.0       1000     720.0  OK
scpi_server              30      10000     1200       200     1400.0      10000     8600.0  OK
data_logger              20      50000     4000         0    5200.0      50000   44800.0  OK
status_ui                10      100000     8000         0   14400.0     100000   85600.0  OK

VERDICT: all deadlines met (predicted)
```

Read it as: worst-case response vs deadline per thread, plus the
**headroom factor** — every WCET can grow ×2.87 before the first
deadline breaks. Add `--sensitivity` for the curve behind that number,
`--json` for CI. Exit code 0 = schedulable, 1 = predicted miss,
2 = bad spec.

The analysis is not the textbook first-job approximation: arbitrary
deadlines (deadline > period) use Lehoczky busy-window analysis,
release jitter includes the task's own, equal-priority SCHED_FIFO jobs
are charged as blocking, and QNX specifics (priority ceiling 63,
tick quantization vs `ClockPeriod()`, runmask pinning) are checked.

## Step 3 — Break it, then let optimize rescue it

Swap the protection and UI priorities in a copy of the spec and
re-analyze. The protection thread now misses (response 210 µs >
deadline 200 µs, exit code 1) — and the tool tells you a schedulable
ordering exists:

```sh
python3 -m qnx_deadline_lab optimize broken_spec.json
```

```
OPTIMIZE: Audsley optimal assignment (rank 1 = lowest). ...
  status_ui              rank 5  (current priority 60)
  protection             rank 4  (current priority 10)
  ...
```

Audsley's algorithm either finds an ordering that works under the
model or proves none exists — no priority guessing.

## Step 4 — Generate the QNX target program

```sh
python3 -m qnx_deadline_lab generate examples/electronic_load_spec.json -o generated
```

You get `deadline_probe.c` (SCHED_FIFO pthreads released by timer
pulses over `ChannelCreate`/`MsgReceivePulse`, `ClockCycles`
timestamps, `ThreadCtl` runmask pinning), a `qcc` Makefile,
recursive-make `common.mk`, and an `mkifs` buildfile. The spec's
SHA-256 fingerprint is stamped into the source header.

## Step 5 — Cross-compile with the real SDP (both architectures)

```sh
. ~/qnx800/qnxsdp-env.sh        # your SDP install path
cd generated
make TARGET=aarch64le           # ARM boards (Raspberry Pi 5, SoCs)
make TARGET=x86_64              # QEMU
```

Verified 2026-12-10 with SDP 8.0: `qcc -Vgcc_ntoaarch64le` produced an
ARM aarch64 ELF (interpreter `/usr/lib/ldqnx-64.so.2`, 15,088 bytes)
and `qcc -Vgcc_ntox86_64` a QNX x86-64 ELF. Logs:
`docs/real-run/build-aarch64.log`, `docs/real-run/build.log`.

## Step 6 — Run it on QNX 8.0 in QEMU

Build an IFS / disk image and boot it (details and logs in
`docs/real-run/REAL-RUN.md`):

```sh
mkifs deadline.build deadline.ifs
mkqnximage --type=qemu --arch=x86_64   # probe embedded in the image
# boot the image in QEMU; the probe runs 10 s and prints CSV
./deadline_probe 10 > measurements.csv  # or run it on the target
```

Our run: QNX 8.0.0 booted, all five threads ran, 669 lines of timing
CSV captured from the serial console
(`docs/real-run/measurements.csv`).

**Honest caveat:** our host had no KVM, so QEMU used TCG software
emulation and measured responses inflated ~1000× versus prediction.
That proves the functional loop on real QNX 8.0; microsecond timing
validation needs KVM or real hardware. On your board, replace the
probe's `spin_us()` workload with your real control/IO code and keep
the instrumentation.

## Step 7 — Verify measurement against prediction

```sh
python3 -m qnx_deadline_lab report examples/electronic_load_spec.json \
    measurements.csv --html report.html
```

The report recomputes deadline misses from the spec (it does not trust
the CSV), counts corrupt rows instead of dropping them silently, and
flags a spec-hash mismatch if the CSV came from a different model —
chain of custody from spec to silicon.

## Step 8 — Bootstrap WCETs from an existing system (tracelogger)

If the system already runs, measure first and model second. Capture a
kernel trace on the instrumented kernel, export text, and import:

```sh
# on target: tracelogger -f /tmp/deadline.kev   (run your workload)
traceprinter -f /tmp/deadline.kev > traceprinter.txt
python3 -m qnx_deadline_lab import-trace traceprinter.txt \
    --map 100:1=protection --map 100:2=control_loop -o fragment.json
```

`import-trace` sums each thread's running bursts per job (release to
next blocking event, preemptions excluded), takes the observed
maximum, applies a safety margin (default x1.25), and estimates the
period from the minimum inter-release interval. The output is a spec
fragment: fill in any `null` period/deadline, review the numbers —
observed maxima are lower bounds, not proven WCETs — then run
`analyze` on the completed spec. A sample export ships in
`examples/traceprinter_sample.txt`.

## Where to go next

- Two more worked examples: `examples/robot_joint_spec.json`
  (headroom ×2.44) and `examples/automotive_ecu_spec.json` (×2.35,
  OTA agent with deadline > period).
- `python3 -m qnx_deadline_lab demo` runs the whole loop host-only
  with clearly labeled synthetic measurements.
- Limitations are stated in the README: design-time proof aid, not a
  certification artifact; fold cache/DRAM contention and interrupt
  overhead into WCET/blocking inputs.

MIT licensed. Issues and pull requests welcome.
