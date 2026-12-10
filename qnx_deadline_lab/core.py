"""Response-time analysis for fixed-priority QNX 8.0 thread sets.

QNX priorities: larger number = higher priority. The analysis is the
classic fixed-priority preemptive response-time recurrence (Audsley et
al.) extended to arbitrary deadlines (Lehoczky busy-window analysis),
release jitter, and a priority-inheritance blocking term. For job q of
task i in a level-i busy window, the completion time w(q) is the least
fixed point of

    w(q) = (q+1)*C_i + B_i + sum_{j in hp(i)} ceil((w(q) + J_j)/T_j)*C_j

and that job's worst-case response time, measured from its release
event, is R_i(q) = w(q) - q*T_i + J_i. The reported response time is
max over q until the busy window closes (w(q) <= (q+1)*T_i). For
deadline <= period only q = 0 can matter, but the general form is used
uniformly so arbitrary deadlines are not silently under-analyzed.

Blocking B_i is the maximum of (a) a user-supplied bound, (b) a bound
computed from declared shared resources under priority inheritance
(longest critical section, among lower-priority holders, of any
resource used by task i or by a higher-priority task), and (c) one
equal-priority job: SCHED_FIFO threads at equal priority do not preempt
each other, so a job can wait behind one already-running equal-priority
job on a shared CPU. Ignoring (c) would be optimistic.

Tasks pinned to different CPUs do not interfere; if either side is
unpinned, interference is assumed (conservative for SMP global
scheduling). All times are microseconds and must be whole numbers, so
the analyzed model and the generated QNX program cannot drift apart
through rounding.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_TARGETS = ("aarch64le", "x86_64", "armle-v7")
_TASK_FIELDS = {
    "name", "priority", "period_us", "wcet_us", "deadline_us", "jitter_us",
    "blocking_us", "cpu", "policy", "role", "resources",
}
_SPEC_FIELDS = {"name", "tasks", "clock_period_us", "target", "description"}


def _whole_us(value, what: str, *, minimum: float = 0) -> float:
    """Validate a whole-microsecond quantity; reject bools/NaN/fractions."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what}: must be a number, got {value!r}")
    if not math.isfinite(value):
        raise ValueError(f"{what}: must be finite, got {value!r}")
    if value != int(value):
        raise ValueError(
            f"{what}: must be a whole number of microseconds, got {value}; "
            "fractional values would be rounded differently by the "
            "analyzer and the generated QNX program"
        )
    if value < minimum:
        raise ValueError(f"{what}: must be >= {minimum:g}, got {value:g}")
    return float(value)


@dataclass
class Resource:
    """A shared mutex/message channel a task holds for a bounded time."""
    name: str
    critical_section_us: float

    def __post_init__(self):
        if not isinstance(self.name, str) or not _NAME_RE.match(self.name):
            raise ValueError(f"resource name {self.name!r}: use letters, "
                             "digits, '_', '.', '-'")
        self.critical_section_us = _whole_us(
            self.critical_section_us,
            f"resource {self.name} critical_section_us", minimum=1)


@dataclass
class Task:
    name: str
    priority: int
    period_us: float
    wcet_us: float
    deadline_us: float | None = None
    jitter_us: float = 0.0
    blocking_us: float = 0.0
    cpu: int | None = None
    policy: str = "SCHED_FIFO"
    role: str = ""
    resources: list[Resource] = field(default_factory=list)

    def __post_init__(self):
        if not isinstance(self.name, str) or not _NAME_RE.match(self.name):
            raise ValueError(
                f"task name {self.name!r}: must start alphanumeric and use "
                "only letters, digits, '_', '.', '-' (it is emitted into "
                "C source and CSV rows verbatim)")
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise ValueError(f"task {self.name}: priority must be an integer")
        if not 1 <= self.priority <= 255:
            raise ValueError(
                f"task {self.name}: QNX priority {self.priority} outside 1..255")
        self.period_us = _whole_us(self.period_us, f"task {self.name} period_us",
                                   minimum=1)
        self.wcet_us = _whole_us(self.wcet_us, f"task {self.name} wcet_us",
                                 minimum=1)
        if self.deadline_us is None:
            self.deadline_us = self.period_us
        self.deadline_us = _whole_us(self.deadline_us,
                                     f"task {self.name} deadline_us", minimum=1)
        self.jitter_us = _whole_us(self.jitter_us, f"task {self.name} jitter_us")
        self.blocking_us = _whole_us(self.blocking_us,
                                     f"task {self.name} blocking_us")
        if self.jitter_us >= self.period_us:
            raise ValueError(
                f"task {self.name}: jitter {self.jitter_us:g} us must be "
                f"smaller than period {self.period_us:g} us")
        if self.cpu is not None:
            if isinstance(self.cpu, bool) or not isinstance(self.cpu, int) \
                    or not 0 <= self.cpu <= 30:
                raise ValueError(
                    f"task {self.name}: cpu must be an integer in 0..30 "
                    "(runmask bit), or omitted for unpinned")
        if self.policy == "SCHED_SPORADIC":
            raise ValueError(
                f"task {self.name}: SCHED_SPORADIC needs a budget and "
                "replenishment period, which this model does not carry; "
                "model it as SCHED_FIFO with period = replenishment "
                "period and wcet = budget, or use SCHED_FIFO/RR")
        if self.policy not in ("SCHED_FIFO", "SCHED_RR"):
            raise ValueError(f"task {self.name}: unsupported policy {self.policy!r}")
        if not isinstance(self.role, str):
            raise ValueError(f"task {self.name}: role must be a string")
        self.resources = [
            r if isinstance(r, Resource) else Resource(**r)
            for r in self.resources
        ]
        rnames = [r.name for r in self.resources]
        if len(set(rnames)) != len(rnames):
            raise ValueError(f"task {self.name}: duplicate resource names")

    @property
    def utilization(self) -> float:
        return self.wcet_us / self.period_us


@dataclass
class Spec:
    name: str
    tasks: list[Task]
    clock_period_us: float = 1000.0
    target: str = "aarch64le"
    description: str = ""

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("spec name must be a non-empty string")
        if not self.tasks:
            raise ValueError("spec must contain at least one task")
        names = [t.name for t in self.tasks]
        if len(set(names)) != len(names):
            raise ValueError("duplicate task names")
        self.clock_period_us = _whole_us(self.clock_period_us, "clock_period_us",
                                         minimum=1)
        if self.target not in _TARGETS:
            raise ValueError(f"target {self.target!r}: expected one of {_TARGETS}")

    @classmethod
    def from_dict(cls, data: dict) -> "Spec":
        if not isinstance(data, dict):
            raise ValueError("spec must be a JSON object")
        unknown = set(data) - _SPEC_FIELDS
        if unknown:
            raise ValueError(f"unknown spec fields {sorted(unknown)} "
                             f"(expected {sorted(_SPEC_FIELDS)})")
        if "tasks" not in data or not isinstance(data["tasks"], list):
            raise ValueError("spec.tasks must be a list of task objects")
        tasks = []
        for i, t in enumerate(data["tasks"]):
            if not isinstance(t, dict):
                raise ValueError(f"tasks[{i}] must be an object")
            unknown = set(t) - _TASK_FIELDS
            if unknown:
                raise ValueError(
                    f"tasks[{i}] ({t.get('name', '?')}): unknown fields "
                    f"{sorted(unknown)} (expected {sorted(_TASK_FIELDS)}); "
                    "a typo here would silently change the analysis")
            for req in ("name", "priority", "period_us", "wcet_us"):
                if req not in t:
                    raise ValueError(f"tasks[{i}]: missing required field {req!r}")
            tasks.append(Task(**t))
        return cls(
            name=data.get("name", "unnamed"),
            tasks=tasks,
            clock_period_us=data.get("clock_period_us", 1000),
            target=data.get("target", "aarch64le"),
            description=data.get("description", ""),
        )

    @classmethod
    def load(cls, path: str | Path) -> "Spec":
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ValueError(f"{path}: invalid JSON: {e}") from e
        return cls.from_dict(data)

    def canonical(self) -> dict:
        """Normalized spec dict: the single source both sides derive from."""
        return {
            "name": self.name,
            "target": self.target,
            "clock_period_us": int(self.clock_period_us),
            "description": self.description,
            "tasks": [
                {
                    "name": t.name, "priority": t.priority,
                    "period_us": int(t.period_us), "wcet_us": int(t.wcet_us),
                    "deadline_us": int(t.deadline_us),
                    "jitter_us": int(t.jitter_us),
                    "blocking_us": int(t.blocking_us), "cpu": t.cpu,
                    "policy": t.policy, "role": t.role,
                    "resources": [
                        {"name": r.name,
                         "critical_section_us": int(r.critical_section_us)}
                        for r in t.resources
                    ],
                }
                for t in self.tasks
            ],
        }

    def fingerprint(self) -> str:
        """SHA-256 of the canonical spec; stamped into generated code and
        reports so a measurement CSV can be traced to the exact model."""
        blob = json.dumps(self.canonical(), sort_keys=True,
                          separators=(",", ":")).encode()
        return hashlib.sha256(blob).hexdigest()


def _same_cpu(a: Task, b: Task) -> bool:
    return a.cpu is None or b.cpu is None or a.cpu == b.cpu


def _interferes(higher: Task, task: Task) -> bool:
    return higher.priority > task.priority and _same_cpu(higher, task)


def blocking_bound(task: Task, tasks: list[Task],
                   wcet_scale: float = 1.0) -> tuple[float, str]:
    """Effective blocking term and a human-readable derivation.

    Priority inheritance: task i can be blocked by a lower-priority
    holder of any resource used by i or by a higher-priority task.
    Equal priority: one already-running equal-priority job (SCHED_FIFO
    does not preempt equals). User-supplied blocking_us is a floor.
    Critical sections and equal-priority jobs are execution time, so
    they scale with wcet_scale; a user bound is taken as fixed.
    """
    best, why = task.blocking_us, (
        f"user-supplied bound {task.blocking_us:g} us" if task.blocking_us
        else "no blocking")
    relevant = {r.name for t in tasks
                if t.priority >= task.priority for r in t.resources}
    for holder in tasks:
        if holder.priority >= task.priority:
            # A shared resource blocks across CPUs too: the holder's
            # CPU does not matter, only that it holds the lock.
            continue
        for r in holder.resources:
            if r.name in relevant:
                cand = r.critical_section_us * wcet_scale
                if cand > best:
                    best = cand
                    why = (f"priority inheritance: {holder.name} holds "
                           f"{r.name} for {r.critical_section_us:g} us")
    for peer in tasks:
        if peer is task or peer.priority != task.priority \
                or not _same_cpu(peer, task):
            continue
        cand = peer.wcet_us * wcet_scale
        if cand > best:
            best = cand
            why = (f"equal-priority job: {peer.name} (SCHED_FIFO equals "
                   "do not preempt)")
    return best, why


def response_time(task: Task, tasks: list[Task], wcet_scale: float = 1.0,
                  limit_us: float = 1e9) -> float:
    """Worst-case response time in us (release event to completion);
    math.inf if the busy window does not close below limit_us."""
    if wcet_scale <= 0:
        raise ValueError("wcet_scale must be positive")
    hp = [t for t in tasks if _interferes(t, task)]
    own = task.wcet_us * wcet_scale
    blocking, _ = blocking_bound(task, tasks, wcet_scale)
    worst = 0.0
    q = 0
    while q <= 100000:
        w = (q + 1) * own + blocking
        for _ in range(10000):
            interference = sum(
                math.ceil((w + t.jitter_us) / t.period_us)
                * t.wcet_us * wcet_scale
                for t in hp
            )
            new_w = (q + 1) * own + blocking + interference
            if new_w > limit_us:
                return math.inf
            if abs(new_w - w) < 1e-9:
                w = new_w
                break
            w = new_w
        else:
            return math.inf
        worst = max(worst, w - q * task.period_us + task.jitter_us)
        if worst > limit_us:
            return math.inf
        if w <= (q + 1) * task.period_us:
            return worst
        q += 1
    return math.inf


@dataclass
class TaskResult:
    task: Task
    response_us: float
    schedulable: bool
    slack_us: float
    interferers: list[str] = field(default_factory=list)
    blocking_us: float = 0.0
    blocking_why: str = ""


@dataclass
class Analysis:
    spec: Spec
    results: list[TaskResult]
    warnings: list[str]
    total_utilization: float
    wcet_headroom: float  # max uniform WCET scale that stays schedulable
    per_cpu_utilization: dict[str, float] = field(default_factory=dict)

    @property
    def schedulable(self) -> bool:
        return all(r.schedulable for r in self.results)

    def to_dict(self) -> dict:
        return {
            "spec": self.spec.name,
            "spec_sha256": self.spec.fingerprint(),
            "target": f"QNX 8.0 {self.spec.target}",
            "schedulable": self.schedulable,
            "total_utilization": round(self.total_utilization, 4),
            "per_cpu_utilization": {
                k: round(v, 4) for k, v in self.per_cpu_utilization.items()
            },
            "wcet_headroom_factor": round(self.wcet_headroom, 3),
            "warnings": self.warnings,
            "tasks": [
                {
                    "name": r.task.name,
                    "priority": r.task.priority,
                    "policy": r.task.policy,
                    "cpu": r.task.cpu,
                    "period_us": r.task.period_us,
                    "wcet_us": r.task.wcet_us,
                    "deadline_us": r.task.deadline_us,
                    "jitter_us": r.task.jitter_us,
                    "blocking_us": r.blocking_us,
                    "blocking_derivation": r.blocking_why,
                    "predicted_response_us": (
                        None if math.isinf(r.response_us) else round(r.response_us, 2)
                    ),
                    "slack_us": (
                        None if math.isinf(r.response_us) else round(r.slack_us, 2)
                    ),
                    "schedulable": r.schedulable,
                    "interferers": r.interferers,
                }
                for r in self.results
            ],
        }


def _schedulable_at(spec: Spec, scale: float) -> bool:
    return all(response_time(t, spec.tasks, scale, limit_us=t.deadline_us)
               <= t.deadline_us for t in spec.tasks)


def _headroom(spec: Spec) -> float:
    """Largest uniform WCET scale keeping every deadline. Response times
    are monotone in the scale, so bisection is sound. Returns 0 when
    even vanishing WCETs miss (blocking/jitter alone bust a deadline),
    and caps the search at x64."""
    if not _schedulable_at(spec, 1e-9):
        return 0.0
    if not _schedulable_at(spec, 1.0):
        lo, hi = 0.0, 1.0
    else:
        lo, hi = 1.0, 2.0
        while _schedulable_at(spec, hi) and hi < 64:
            lo, hi = hi, hi * 2
        if hi >= 64 and _schedulable_at(spec, hi):
            return hi
    for _ in range(60):
        mid = (lo + hi) / 2
        if _schedulable_at(spec, mid):
            lo = mid
        else:
            hi = mid
    return lo


def sensitivity(spec: Spec, scales: list[float] | None = None) -> list[dict]:
    """Slack of the tightest task vs uniform WCET growth: the curve
    behind the single headroom number."""
    if scales is None:
        scales = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0]
    out = []
    for s in scales:
        slacks = {}
        for t in spec.tasks:
            r = response_time(t, spec.tasks, s, limit_us=t.deadline_us)
            slacks[t.name] = None if math.isinf(r) else round(t.deadline_us - r, 1)
        finite = [v for v in slacks.values() if v is not None]
        out.append({
            "wcet_scale": s,
            "schedulable": len(finite) == len(slacks) and all(v >= 0 for v in finite),
            "min_slack_us": (min(finite) if len(finite) == len(slacks)
                             else None),
            "slack_us": slacks,
        })
    return out


def optimal_priorities(spec: Spec) -> dict | None:
    """Audsley's optimal priority assignment: if any fixed-priority
    ordering of these tasks is schedulable (under this analysis), this
    finds one. Priorities are assigned lowest-first; a task can take
    the lowest remaining level if it meets its deadline assuming every
    other unassigned task interferes. Returns {name: suggested rank}
    with rank 1 = lowest, or None if no ordering works. CPU pinning is
    honored through the interference relation."""
    remaining = list(spec.tasks)
    assigned: dict[str, int] = {}
    rank = 1
    while remaining:
        placed = None
        # Try currently-lowest tasks first, so a feasible current
        # ordering is preserved rather than replaced by an arbitrary
        # feasible one.
        for cand in sorted(remaining, key=lambda t: t.priority):
            # Trial: cand lowest; everyone else higher priority.
            trial = [replace(cand, priority=2)] + [
                replace(t, priority=3) for t in remaining if t is not cand
            ] + [replace(t, priority=1) for t in spec.tasks
                 if t.name in assigned]
            # Already-assigned tasks sit below cand: they contribute
            # only priority-inheritance resource blocking, never
            # interference or equal-priority blocking.
            if response_time(trial[0], trial,
                             limit_us=cand.deadline_us) <= cand.deadline_us:
                placed = cand
                break
        if placed is None:
            return None
        assigned[placed.name] = rank
        rank += 1
        remaining.remove(placed)
    return assigned


def analyze(spec: Spec) -> Analysis:
    warnings: list[str] = []
    results: list[TaskResult] = []
    for task in sorted(spec.tasks, key=lambda t: -t.priority):
        r = response_time(task, spec.tasks,
                          limit_us=max(10 * task.deadline_us,
                                       task.deadline_us + task.period_us))
        blocking, why = blocking_bound(task, spec.tasks)
        results.append(TaskResult(
            task=task,
            response_us=r,
            schedulable=r <= task.deadline_us,
            slack_us=task.deadline_us - r,
            interferers=[t.name for t in spec.tasks if _interferes(t, task)],
            blocking_us=blocking,
            blocking_why=why,
        ))
        if task.priority > 63:
            warnings.append(
                f"{task.name}: priority {task.priority} exceeds the usual "
                "unprivileged maximum (63, governed by procnto -P); the "
                "process needs PROCMGR_AID_PRIORITY or root.")
        if task.period_us < spec.clock_period_us:
            warnings.append(
                f"{task.name}: period {task.period_us:g} us is below the "
                f"configured clock period {spec.clock_period_us:g} us; "
                "timer releases will be quantized unless ClockPeriod() is "
                "reduced (which raises tick overhead system-wide).")
        if task.deadline_us < task.wcet_us + blocking + task.jitter_us:
            warnings.append(
                f"{task.name}: deadline is smaller than WCET + blocking + "
                "jitter; it cannot ever meet its deadline.")
        if task.policy == "SCHED_RR":
            warnings.append(
                f"{task.name}: SCHED_RR analyzed as fixed-priority; the "
                "round-robin quantum only matters against equal-priority "
                "peers, modeled here as one full equal-priority job.")
    prios = [t.priority for t in spec.tasks]
    if len(set(prios)) != len(prios):
        warnings.append(
            "Duplicate priorities: SCHED_FIFO threads at equal priority do "
            "not preempt each other. Analysis charges each task one "
            "equal-priority job of blocking; distinct priorities are "
            "still easier to reason about (see the optimize command).")
    total_u = sum(t.utilization for t in spec.tasks)
    per_cpu: dict[str, float] = {}
    for t in spec.tasks:
        key = "unpinned" if t.cpu is None else f"cpu{t.cpu}"
        per_cpu[key] = per_cpu.get(key, 0.0) + t.utilization
    for key, u in sorted(per_cpu.items()):
        if key != "unpinned" and u > 1.0:
            warnings.append(
                f"{key} utilization {u:.2f} > 1: infeasible on that CPU "
                "regardless of priorities.")
    if set(per_cpu) == {"unpinned"} and total_u > 1.0:
        warnings.append(
            f"Total utilization {total_u:.2f} > 1: infeasible on one CPU; "
            "pin tasks to CPUs or cut WCETs.")
    analysis = Analysis(
        spec=spec, results=results, warnings=warnings,
        total_utilization=total_u, wcet_headroom=_headroom(spec),
        per_cpu_utilization=per_cpu)
    if not analysis.schedulable:
        suggestion = optimal_priorities(spec)
        if suggestion is not None:
            order = ", ".join(
                f"{name} (rank {rank})"
                for name, rank in sorted(suggestion.items(),
                                         key=lambda kv: -kv[1]))
            warnings.append(
                "A different priority ordering is predicted schedulable "
                f"(Audsley optimal assignment, high to low: {order}). "
                "Run the optimize command for details.")
        else:
            warnings.append(
                "No fixed-priority ordering of this task set is predicted "
                "schedulable (Audsley optimal assignment found none); "
                "cut WCET, relax deadlines, or spread across CPUs.")
    return analysis


def format_analysis(analysis: Analysis) -> str:
    lines = [
        f"QNX Deadline Lab - response-time analysis: {analysis.spec.name}",
        f"Target: QNX 8.0 ({analysis.spec.target}), "
        f"clock period {analysis.spec.clock_period_us:g} us, "
        f"spec sha256 {analysis.spec.fingerprint()[:12]}...",
        f"Total utilization: {analysis.total_utilization:.1%}"
        + (" (" + ", ".join(f"{k} {v:.1%}" for k, v in
                            sorted(analysis.per_cpu_utilization.items())) + ")"
           if len(analysis.per_cpu_utilization) > 1 else "")
        + f", WCET headroom factor: x{analysis.wcet_headroom:.2f}",
        "",
        f"{'task':<22}{'prio':>5}{'period':>10}{'wcet':>9}"
        f"{'blocking':>10}{'response':>11}{'deadline':>11}{'slack':>10}  verdict",
    ]
    for r in analysis.results:
        t = r.task
        resp = "inf" if math.isinf(r.response_us) else f"{r.response_us:.1f}"
        slack = "-inf" if math.isinf(r.response_us) else f"{r.slack_us:.1f}"
        lines.append(
            f"{t.name:<22}{t.priority:>5}{t.period_us:>10g}{t.wcet_us:>9g}"
            f"{r.blocking_us:>10g}{resp:>11}{t.deadline_us:>11g}{slack:>10}  "
            f"{'OK' if r.schedulable else 'MISS'}")
    lines.append("")
    lines.append(
        "VERDICT: " + ("all deadlines met (predicted)"
                       if analysis.schedulable else "DEADLINE MISS predicted"))
    if analysis.warnings:
        lines.append("")
        lines.append("Warnings:")
        lines.extend(f"  - {w}" for w in analysis.warnings)
    return "\n".join(lines)


def format_sensitivity(rows: list[dict]) -> str:
    lines = ["WCET sensitivity (uniform growth of every WCET):",
             f"{'scale':>7}{'min slack us':>14}  verdict"]
    for row in rows:
        slack = row["min_slack_us"]
        lines.append(
            f"{row['wcet_scale']:>6g}x"
            f"{('-' if slack is None else format(slack, 'g')):>14}  "
            f"{'OK' if row['schedulable'] else 'MISS'}")
    return "\n".join(lines)
