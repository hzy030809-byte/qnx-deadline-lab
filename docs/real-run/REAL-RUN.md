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
