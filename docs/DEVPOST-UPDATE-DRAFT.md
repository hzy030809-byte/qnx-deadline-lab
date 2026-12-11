# Devpost 页面修正文本（2026-12-11，Codex 交叉审核后，待父级浏览器同步）

背景：交叉审核发现 Devpost 正文留有旧数字（24 项测试、6 个任务、
默认配置 2 个超期、4.6x 余量、零编译警告），与仓库当前状态冲突。
统一口径：**5 个任务、默认配置模型中全部通过、WCET 余量 x2.87、
29 项测试全过**。时序证据删去 "zero misses"，如实披露 icount
采集的 1 次超期与 ~45% 无效行。截止 2026-12-16 03:00 前可编辑。

## 必改 1：全文旧数字替换

- "24 tests" → "29 tests, all passing"
- "6 tasks/threads" → "five tasks"（电子负载模型）
- "default configuration misses 2 deadlines" → 删除；改为
  "in the default configuration all five tasks meet their deadlines
  in the model (predicted responses 30 / 280 / 1400 / 5200 /
  14400 us)"
- "4.6x headroom" → "WCET headroom x2.87"
- "zero compiler warnings" → 删除或改为下面 Evidence 段的说法
  （首编有 `_QNX_SOURCE` 重定义警告，已修，2026-12-11 双架构
  重编零警告）

## 必改 2：Evidence 章节替换为以下文本（整段替换旧 Evidence）

Evidence of QNX use

- Generated source uses QNX-specific APIs throughout: ChannelCreate,
  ConnectAttach, SIGEV_PULSE_INIT, MsgReceivePulse, ClockCycles,
  ClockPeriod, ThreadCtl(_NTO_TCTL_RUNMASK), pthread_setschedparam
  with SCHED_FIFO. Generated build files target QNX 8.0:
  qcc -Vgcc_ntoaarch64le / -Vgcc_ntox86_64 Makefile, recursive-make
  common.mk, and an mkifs buildfile embedding the probe with
  procnto-smp-instr.
- Real SDP build + run (2026-12-10): SDP 8.0 installed under the
  QNX Everywhere non-commercial license. The generated probe was
  cross-compiled for both architectures: qcc -Vgcc_ntox86_64 (QNX
  x86-64 ELF) and qcc -Vgcc_ntoaarch64le (ARM aarch64 ELF, 15,088
  bytes). An IFS was built with mkifs, a bootable image with
  mkqnximage --type=qemu --arch=x86_64, QNX 8.0.0 booted in QEMU,
  and the probe ran all five modeled threads emitting 669 lines of
  real timing CSV. Logs and CSV: docs/real-run/ in the repo.
  Scope, stated precisely: real QNX 8.0 booted and ran in x86_64
  QEMU; the aarch64le build is cross-compile-verified only and was
  never run. The first build had one _QNX_SOURCE redefinition
  warning; the generator now guards the define, and the 2026-12-11
  rebuilds of both architectures are warning-free.
- Timing caveat: no KVM on the run host, so wall-clock QEMU TCG
  emulation inflated measured responses ~1000x. That run proves the
  functional loop on real QNX 8.0, not microsecond timing.
- Deterministic virtual-clock follow-up (2026-12-11): QEMU
  -icount shift=1 (2 ns of virtual time per instruction), so
  ClockCycles() measures deterministic virtual time. This is
  virtual time, not hardware timing validation. Per-job execution
  matches modeled WCET essentially exactly (protection median
  25.08 us vs 25 us modeled). Disclosure: the first capture
  contained 9422 of 20818 invalid rows (~45%) and one scpi_server
  outlier miss (max 16049.4 us vs its 10000 us deadline), counted
  and reported by the report tool rather than silently dropped.
  Root cause: the probe attributed backlogged/coalesced timer
  pulses to future release times. The generator now resynchronizes
  on backlog (regression test added), the probe was rebuilt, and
  the capture re-run: the shipped CSV has 0 invalid rows (20740
  valid samples); scpi_server mean response is 1919.8 us vs
  1400 us predicted, max 2451.1 us, 0 misses in 1001 samples — a
  mean above prediction, reported as measured, not rounded into a
  pass. Sub-tick tasks batch at the guest's 1 ms tick
  because ClockPeriod shrink is unsupported in this VM — exactly
  the tick-quantization hazard the analyzer flags.
- tracelogger import shipped: import-trace parses traceprinter
  exports, sums job bursts across preemptions, emits a spec
  fragment with observed-max x1.25, labeled an observed lower
  bound, not a proven WCET.
- Canonical numbers: five tasks; default configuration meets all
  deadlines in the model; WCET headroom x2.87; 29 tests, all
  passing. Public repo (MIT):
  https://github.com/hzy030809-byte/qnx-deadline-lab
  Tutorial:
  https://github.com/hzy030809-byte/qnx-deadline-lab/blob/main/docs/TUTORIAL.md
  Demo video (2:34): https://youtu.be/TJ3PJKyzyu4

## Challenges 追加一句

The same honesty rule applies to timing evidence: we report the
icount capture's 1 miss and ~45% invalid rows instead of quoting a
mean, and label virtual-clock results as simulation, not hardware
proof.

## What's next（替换原文）

APS partition budget checks, SCHED_SPORADIC budget modeling, and
microsecond timing validation on a KVM host or real board (where the
tick can actually shrink and interrupt latency is physical). A
step-by-step codelab tutorial ships in the repo (docs/TUTORIAL.md,
entered for the Best Codelab/Tutorial bonus).
