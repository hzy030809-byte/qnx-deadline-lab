# Real QNX 8.0 build & run evidence (2026-12-10)

Environment: QNX SDP 8.0 (QNX Everywhere non-commercial license),
QNX Software Center 2.0.4, QEMU 8.2.2. Both supported target
architectures were cross-compiled with the real SDP `qcc`:
**x86_64** (also booted and run in QEMU) and **aarch64le**
(cross-compile-verified only, never run).

Canonical numbers for the shipped electronic-load example (same in
README, Devpost text, and here): **five tasks; default configuration
meets all deadlines in the model** (predicted responses
30 / 280 / 1400 / 5200 / 14400 us); **WCET headroom x2.87**;
**29 host tests, all passing**.

## Build — aarch64le (2026-12-10)

- Spec: `examples/electronic_load_spec.json` (aarch64le variant).
- Generated target files in `generated-aarch64/`.
- Command: `qcc -Vgcc_ntoaarch64le -O2 -Wall -Wextra -D_QNX_SOURCE
  -o deadline_probe deadline_probe.c` → exit 0. (The first build
  warned that `_QNX_SOURCE` was redefined — the source defined it
  unguarded while the command line also passed `-D_QNX_SOURCE`. The
  generator now emits an `#ifndef _QNX_SOURCE` guard, and the
  2026-12-11 rebuilds of both architectures are warning-free; see
  `build.log` / `build-aarch64.log`.)
- Result: `ELF 64-bit LSB pie executable, ARM aarch64, dynamically
  linked, interpreter /usr/lib/ldqnx-64.so.2`, 15,088 bytes —
  see `build-aarch64.log`. Binary not committed.

## Build — x86_64

- Spec: `electronic_load_x86_64_spec.json` (electronic-load 5-thread model,
  x86_64 variant of `examples/electronic_load_spec.json`).
- Generated target files in `generated/` (deadline_probe.c, Makefile,
  common.mk, deadline.build, BUILD_QNX.md).
- `qcc -Vgcc_ntox86_64` compiled `deadline_probe` successfully
  (QNX x86-64 ELF, ldqnx-64 interpreter) — see `build.log`.
- `mkifs` built `deadline.ifs` (1.2 MB, not committed) — see `mkifs.log`.
  Note: SDP 8.0 mkifs rejects `[data=c]`; the buildfile uses
  `/proc/boot/deadline_probe=./deadline_probe`.

## Run

- `mkqnximage --type=qemu --arch=x86_64` disk image with the probe embedded
  at `/system/usr/bin/deadline_probe` (image not committed).
- QEMU booted QNX 8.0.0; the probe ran 10 s; a 669-line measurement CSV was
  captured from the serial console: `measurements.csv`, `qemu-serial.log`,
  `qemu-run.log`.
- Predicted-vs-measured comparison: `report.txt`.

## Timing caveat (honest)

The host had no /dev/kvm, so QEMU ran under TCG emulation, which inflates
response times by roughly three orders of magnitude versus the predictions;
most deadlines were missed under emulation. This proves the functional loop
on real QNX 8.0 (threads, priorities, pulses, ClockCycles timestamps, CSV
with spec hash). Microsecond-level timing validation requires KVM or real
hardware. 12 corrupt CSV rows from serial interleaving were counted and
reported by the report tool, not silently dropped.

## Deterministic virtual-clock run (QEMU icount, 2026-12-11)

The host has no /dev/kvm and no vmx/svm, so instead of wall-clock TCG
we re-ran the same images under QEMU's deterministic instruction-count
virtual clock:

```
qemu-system-x86_64 -m 512 -smp 2 -cpu max \
  -accel tcg,thread=single,tb-size=512 \
  -icount shift=1,sleep=off -rtc clock=vm \
  -drive file=disk-qemu,format=raw,if=ide -snapshot -nographic
```

Virtual time advances 2 ns per executed instruction, so
`ClockCycles()` in the probe measures deterministic virtual time.
This is **deterministic simulation, not real hardware**: it validates
that the timing model holds under deterministic execution, it does not
replace KVM/real-board microsecond validation. Probe output was
redirected to a file during measurement and dumped afterwards, so
serial-console baud throttling does not distort the run.

Results (full CSV + report tool output in this directory):

- Electronic load (`measurements-icount-electronic.csv`,
  `report-icount-electronic.txt`): execution time per job matches the
  modeled WCET essentially exactly (protection median exec 25.08 us
  vs 25 us modeled). Tasks with periods well above the tick track the
  prediction on average. Disclosure on the first capture: it
  contained **9422 of 20818 invalid rows (~45%)** and a scpi_server
  max of 16049.4 us against its 10000 us deadline (**1 miss** in 604
  valid samples) — counted and reported by the report tool, not
  silently dropped. Root cause, found on review: when timer pulses
  queue up (sub-tick periods under the 1 ms guest tick), the probe
  attributed backlogged jobs to release times still in the future,
  underflowing the unsigned response. The generator now
  resynchronizes on backlog/early pulses (regression test added),
  the probe was rebuilt warning-free, the image rebuilt, and the
  icount capture re-run. **Clean capture (shipped CSV): 0 invalid
  rows, 20740 valid samples.** scpi_server mean 1919.8 us vs 1400
  predicted, max 2451.1 us, 0 misses in 1001 samples;
  data_logger mean 5860.6 vs 5200, status_ui 13820.4 vs 14400,
  both 0 misses. Means above prediction are reported as measured;
  a mean is not a deadline proof either way.
  protection (200 us period) and control_loop (1000 us) cannot
  release on time because this VM keeps the default 1 ms tick —
  `ClockPeriod` shrink returns "Not supported" in the guest — so
  their releases batch at tick boundaries (protection median
  response 825.8 us, 9713 of 9720 samples over its 200 us deadline;
  control_loop 1149 of 9719 over 1000 us — in the clean capture).
  That is precisely the tick-quantization hazard the
  analyzer warns about; on hardware with a 100 us tick (the spec's
  assumption) this term disappears.
- Automotive ECU (`measurements-icount-automotive.csv`,
  `report-icount-automotive.txt`, probe generated from
  `examples/automotive_ecu_spec.json`, qcc-compiled, embedded the same
  way): exec medians equal modeled WCET (700/1800/6000/5000 us);
  mean responses 2478/3927/6211/6447 us vs predicted
  870/2600/11000/5300 — same order, all inside deadlines except
  actuation (31/187 valid rows over its 5000 us deadline), again
  dominated by the 1 ms guest tick versus the spec's 250 us
  clock-period assumption. Corrupt/overflow rows are counted by the
  report tool, not dropped silently.

Compared with the wall-clock TCG run above (responses inflated
~1000x, nearly every job missing), the icount run brings measured
responses to the predicted microsecond order under deterministic
virtual time. Scope, stated precisely: **real QNX 8.0 booted and ran
in x86_64 QEMU**; `icount` is **virtual time, not hardware timing
validation**; the **aarch64le probe is cross-compile-verified only**
and was never run. Remaining gap to true validation: a KVM host or
real board, where the tick can actually be shrunk and interrupt
latency is physical.
