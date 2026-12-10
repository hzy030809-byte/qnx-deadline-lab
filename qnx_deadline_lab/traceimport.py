"""Import QNX tracelogger / traceprinter text exports.

Parses the documented traceprinter text format, e.g.::

    TRACE_CYCLES_PER_SEC:: 1000000000
     -- KERNEL EVENTS --
    t:0x00000000 CPU:00 THREAD  :THREADY       pid:100 tid:1 priority:60 policy:2
    t:0x00000064 CPU:00 THREAD  :THRUNNING     pid:100 tid:1 priority:60 policy:2
    t:0x00004e20 CPU:00 THREAD  :THRECEIVE     pid:100 tid:1 priority:60 policy:2

A *job* is the execution between a thread becoming ready after a
blocking state and its next blocking event (THRECEIVE, THNANOSLEEP,
THMUTEX, ...).  Running time inside a job is summed across preemptions
(THREADY while another thread runs), so the observed WCET estimate is
the maximum per-job *execution* time, not wall-clock response time.
This is an observed lower bound from one trace, never a proven WCET;
the generated fragment says so and applies a configurable margin.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

_EVENT_RE = re.compile(
    r"t:0x(?P<cycles>[0-9a-fA-F]+)\s+CPU:(?P<cpu>\d+)\s+"
    r"(?P<cls>[A-Z_]+)\s*:\s*(?P<event>[A-Z_]+)\s*(?P<rest>.*)$")
_CPS_RE = re.compile(r"TRACE_CYCLES_PER_SEC::\s*(\d+)")
_PROCNAME_RE = re.compile(r"name:(\S+)")

BLOCKING_EVENTS = {
    "THRECEIVE", "THNANOSLEEP", "THMUTEX", "THCONDVAR", "THSEM",
    "THJOIN", "THSIGWAITINFO", "THSIGSUSPEND", "THWAITPAGE",
    "THSEND", "THREPLY", "THNET_SEND", "THNET_REPLY", "THDEAD",
    "THDESTROY", "THSTOPPED",
}


@dataclass
class ThreadStats:
    pid: int
    tid: int
    priority: int | None = None
    cpu: int | None = None
    jobs_us: list[float] = field(default_factory=list)
    job_starts_us: list[float] = field(default_factory=list)
    bursts: int = 0


def _param(rest: str, key: str) -> int | None:
    m = re.search(rf"\b{key}:(-?\d+)", rest)
    return int(m.group(1)) if m else None


def parse_traceprinter(text: str) -> tuple[dict[tuple[int, int], ThreadStats], int]:
    """Return per-thread stats and cycles-per-second from trace text."""
    m = _CPS_RE.search(text)
    if not m:
        raise ValueError(
            "TRACE_CYCLES_PER_SEC header not found; export with "
            "traceprinter so cycle counts can be converted to time")
    cps = int(m.group(1))
    if cps <= 0:
        raise ValueError("TRACE_CYCLES_PER_SEC must be positive")

    stats: dict[tuple[int, int], ThreadStats] = {}
    # Per-thread open job: accumulated execution cycles + job start time.
    open_job: dict[tuple[int, int], dict] = {}
    # Currently running thread per CPU: (key, start_cycles).
    running: dict[int, tuple[tuple[int, int], int]] = {}
    last_cycles: int | None = None
    wrap_offset = 0

    def close_burst(cpu: int, cycles: int) -> None:
        cur = running.pop(cpu, None)
        if cur is None:
            return
        key, start = cur
        job = open_job.setdefault(key, {"exec": 0, "start": start})
        job["exec"] += max(0, cycles - start)
        stats[key].bursts += 1

    def close_job(key: tuple[int, int]) -> None:
        job = open_job.pop(key, None)
        if job is None or job["exec"] <= 0:
            return
        st = stats[key]
        st.jobs_us.append(job["exec"] * 1e6 / cps)
        st.job_starts_us.append(job["start"] * 1e6 / cps)

    for line in text.splitlines():
        em = _EVENT_RE.search(line)
        if not em or em.group("cls") != "THREAD":
            continue
        raw = int(em.group("cycles"), 16)
        # 32-bit cycle counter wraparound in traceprinter output.
        if last_cycles is not None and raw + wrap_offset < last_cycles - (1 << 31):
            wrap_offset += 1 << 32
        cycles = raw + wrap_offset
        last_cycles = cycles
        cpu = int(em.group("cpu"))
        event = em.group("event")
        pid = _param(em.group("rest"), "pid")
        tid = _param(em.group("rest"), "tid")
        if pid is None or tid is None:
            continue
        key = (pid, tid)
        st = stats.setdefault(key, ThreadStats(pid=pid, tid=tid))
        prio = _param(em.group("rest"), "priority")
        if prio is not None:
            st.priority = prio
        st.cpu = cpu

        if event == "THRUNNING":
            # Another thread starting on this CPU preempts the current one.
            if cpu in running and running[cpu][0] != key:
                close_burst(cpu, cycles)
            if key not in open_job:
                open_job[key] = {"exec": 0, "start": cycles}
            running[cpu] = (key, cycles)
        elif event in BLOCKING_EVENTS:
            if cpu in running and running[cpu][0] == key:
                close_burst(cpu, cycles)
            close_job(key)
        elif event == "THREADY":
            # Preemption of the running thread on this CPU, or a release.
            if cpu in running and running[cpu][0] != key:
                close_burst(cpu, cycles)
    # Flush anything still open at end of trace.
    end = last_cycles or 0
    for cpu in list(running):
        close_burst(cpu, end)
    for key in list(open_job):
        close_job(key)
    return {k: v for k, v in stats.items() if v.jobs_us}, cps


def spec_fragment(stats: dict[tuple[int, int], ThreadStats],
                  names: dict[tuple[int, int], str] | None = None,
                  margin: float = 1.25) -> dict:
    """Build a spec fragment (tasks list) from observed thread stats.

    wcet_us = ceil(max observed job execution * margin).  period_us is
    the minimum observed inter-release interval when at least two jobs
    were seen, else null (fill in by hand).  deadline defaults to the
    period when known.
    """
    if margin < 1.0:
        raise ValueError("margin must be >= 1.0 (observed max is a lower bound)")
    names = names or {}
    tasks = []
    for (pid, tid), st in sorted(stats.items()):
        observed = max(st.jobs_us)
        period = None
        if len(st.job_starts_us) >= 2:
            gaps = [b - a for a, b in zip(st.job_starts_us,
                                          st.job_starts_us[1:]) if b > a]
            if gaps:
                period = int(round(min(gaps)))
        tasks.append({
            "name": names.get((pid, tid), f"pid{pid}_tid{tid}"),
            "priority": st.priority,
            "period_us": period,
            "wcet_us": int(math.ceil(observed * margin)),
            "deadline_us": period,
            "cpu": st.cpu,
            "_observed": {
                "jobs": len(st.jobs_us),
                "max_job_exec_us": round(observed, 3),
                "mean_job_exec_us": round(
                    sum(st.jobs_us) / len(st.jobs_us), 3),
                "margin": margin,
                "note": "observed lower bound from one trace, "
                        "not a proven WCET",
            },
        })
    return {"tasks": tasks,
            "_source": "qnx-deadline-lab import-trace "
                       "(tracelogger/traceprinter text export)"}


def parse_name_map(items: list[str]) -> dict[tuple[int, int], str]:
    """Parse --map pid:tid=name entries."""
    out = {}
    for item in items:
        m = re.fullmatch(r"(\d+):(\d+)=([A-Za-z_][A-Za-z0-9_]*)", item)
        if not m:
            raise ValueError(f"bad --map {item!r}, expected pid:tid=name")
        out[(int(m.group(1)), int(m.group(2)))] = m.group(3)
    return out
