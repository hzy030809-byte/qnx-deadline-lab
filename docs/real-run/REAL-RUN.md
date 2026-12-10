# Real QNX 8.0 build & run evidence (2026-12-10)

Environment: QNX SDP 8.0 (QNX Everywhere non-commercial license),
QNX Software Center 2.0.4, QEMU 8.2.2. Both supported target
architectures were cross-compiled with the real SDP `qcc`:
**x86_64** (also booted and run in QEMU) and **aarch64le**
(compile-verified).

## Build — aarch64le (2026-12-10)

- Spec: `examples/electronic_load_spec.json` (aarch64le variant).
- Generated target files in `generated-aarch64/`.
- Command: `qcc -Vgcc_ntoaarch64le -O2 -Wall -Wextra -D_QNX_SOURCE
  -o deadline_probe deadline_probe.c` → exit 0 (only the benign
  `_QNX_SOURCE` redefinition warning).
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
  modeled WCET essentially exactly (protection median exec 25.07 us
  vs 25 us modeled). Tasks with periods well above the tick track the
  prediction: scpi_server mean 1408 us vs 1400 predicted,
  data_logger 5650 vs 5200, status_ui 13584 vs 14400, zero misses.
  protection (200 us period) and control_loop (1000 us) cannot
  release on time because this VM keeps the default 1 ms tick —
  `ClockPeriod` shrink returns "Not supported" in the guest — so
  their releases batch at tick boundaries (protection median response
  exactly 800 us). That is precisely the tick-quantization hazard the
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
virtual time. Remaining gap to true validation: a KVM host or real
board, where the tick can actually be shrunk and interrupt latency is
physical.
