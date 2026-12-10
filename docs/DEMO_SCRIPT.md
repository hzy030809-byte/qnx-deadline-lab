# Demo video script (< 3 minutes, English)

Record the terminal at 1080p, large font, dark theme. No copyrighted
music. Spoken lines total ~330 words ≈ 2:30 at a calm pace; leave the
rest for commands to run. Pre-type nothing off-camera that you claim
to run live.

**0:00-0:18 — Hook.** "I design electronic loads. If my over-current
protection thread misses its 200-microsecond deadline, hardware
burns — not a dropped frame, damaged silicon. This is QNX Deadline
Lab: prove the schedule before you flash the board."
*(Show the spec file: protection, control loop, SCPI, logger, UI.)*

**0:18-0:55 — Predict.** Run:
`python3 -m qnx_deadline_lab analyze examples/electronic_load_spec.json --sensitivity`
"One JSON spec. Response-time analysis with jitter, priority-
inheritance blocking derived from the shared instrument bus — see the
40-microsecond blocking on the control loop — per-CPU utilization,
and a headroom factor: every WCET can grow 2.87 times before a
deadline breaks. The sensitivity table is the curve behind that
number."

**0:55-1:20 — Optimize (the save).** "And when an assignment does
miss, it doesn't just say no." Show a deliberately mis-prioritized
spec (or the optimize output): "Audsley's optimal assignment either
finds an ordering that works, or proves none exists — so you stop
guessing priorities." Run:
`python3 -m qnx_deadline_lab optimize examples/electronic_load_spec.json`

**1:20-1:55 — Generate.** Run:
`python3 -m qnx_deadline_lab generate examples/electronic_load_spec.json -o generated`
Open `generated/deadline_probe.c`. "Same spec, now real QNX 8.0 code:
timer pulses over ChannelCreate and MsgReceivePulse, ClockCycles
timestamps, ThreadCtl runmask pinning — and the spec's SHA-256 stamped
in the header, so measurements trace back to this exact model." Flash
the Makefile (`qcc -Vgcc_ntoaarch64le`) and `deadline.build` (mkifs).

**1:55-2:35 — Verify.** Build with SDP and run the probe in QEMU /
on target for 10 seconds; show CSV rows streaming, including the
spec-hash header line. Then:
`python3 -m qnx_deadline_lab report examples/electronic_load_spec.json measurements.csv --html report.html`
Open the HTML: "Predicted versus measured max versus deadline, per
task, plus the sensitivity chart. Misses are recomputed, corrupt rows
counted, and if the CSV came from a different spec, it says so."
*(If no target run is available by recording time, say exactly that
on camera and use the labeled synthetic demo data — never present
synthetic data as measured.)*

**2:35-2:55 — Close.** "Three more worked examples ship in the repo —
robot joint, automotive ECU. Zero dependencies, MIT licensed, 24
tests. QNX Deadline Lab: catch the missed deadline on your desk, not
in the field."
