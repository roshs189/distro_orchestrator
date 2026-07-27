"""Nodes — the result-contract layer.

Each node wraps exactly one leaf-skill call (or one graph-owned action) and
returns a partial state update keyed by that step's named channel (state.py).
Nodes translate raw skill artifacts into `StepResult`s; skills stay ignorant of
graph state (skills.py).

Signature convention: every node is `node(state, skills) -> dict`. graph.py
binds `skills` with functools.partial so LangGraph sees a plain `node(state)`.

Topology note: the two generate→push branches are independent (distinct
channels, no reducer) and converge at `bump_srcrev`, which the design names as
THE fan-in join. Hence two push nodes, one per branch — not one shared node.
"""

from __future__ import annotations

from .skills import Skills
from .state import OrchestratorState, StepResult

MAX_ATTEMPTS = 3  # ADR-0003: the cycle's bounded stop condition lives with the author.


# --- parallel branch: partition ---

def gen_partition(state: OrchestratorState, skills: Skills) -> dict:
    ref = skills.gen_partition(state["machine"], state["distro"], state["image"])
    return {"partition": StepResult(status="ok", ref=ref, detail="generated")}


def push_partition(state: OrchestratorState, skills: Skills) -> dict:
    local_ref = state["partition"].ref
    pushed = skills.push_ref(state["machine"], local_ref)
    return {"partition": StepResult(status="ok", ref=pushed, detail="pushed")}


# --- parallel branch: machine files ---

def gen_machine(state: OrchestratorState, skills: Skills) -> dict:
    ref = skills.gen_machine(state["machine"], state["distro"], state["image"])
    return {"machine_files": StepResult(status="ok", ref=ref, detail="generated")}


def push_machine(state: OrchestratorState, skills: Skills) -> dict:
    local_ref = state["machine_files"].ref
    pushed = skills.push_ref(state["machine"], local_ref)
    return {"machine_files": StepResult(status="ok", ref=pushed, detail="pushed")}


# --- fan-in join: SRCREV bump (graph-owned action, ADR-0001) ---

def bump_srcrev(state: OrchestratorState, skills: Skills) -> dict:
    """Runs only after BOTH branches land. Acts on the partition ref (SRCREV
    points at the partition commit); reading machine_files is the sync barrier
    that guarantees the machine files are pushed before we build."""
    partition = state["partition"]
    machine_files = state["machine_files"]
    assert machine_files is not None and machine_files.ref, "machine files not pushed before bump"
    srcrev = skills.bump_srcrev(partition.ref)
    return {"srcrev": srcrev}


# --- build + retry cycle (ADR-0003) ---

def build_distro(state: OrchestratorState, skills: Skills) -> dict:
    """One build attempt = one superstep = one checkpoint. `build` overwrites
    (latest verdict only); attempts/log paths accumulate via their `add`
    reducers so the retry history survives for debugging a stuck loop."""
    attempt = state["build_attempts"] + 1  # state holds the count BEFORE this update
    outcome = skills.build_distro(
        state["machine"], state["distro"], state["image"], state["srcrev"], attempt,
    )
    result = StepResult(
        status="ok" if outcome.ok else "failed",
        ref=state["srcrev"],
        detail=outcome.detail,
    )
    return {
        "build": result,
        "build_attempts": 1,               # `add` reducer accumulates → running count
        "build_log_paths": [outcome.log_path],
    }


def fix_build(state: OrchestratorState, skills: Skills) -> dict:
    """Swap seam (ADR-0003): deterministic patch today, an LLM node tomorrow —
    one-node change, no restructuring. Side-effects the workspace; the loop-back
    edge re-enters build_distro for the next attempt."""
    last_log = state["build_log_paths"][-1]
    skills.fix_build(state["machine"], last_log)
    return {}  # no state channel to update; the fix lands in the workspace


# --- terminal nodes ---

def raise_prs(state: OrchestratorState, skills: Skills) -> dict:
    """The ONLY place PRs are created, and only behind the build-success gate
    (ADR-0002). Attaches the PR url to the partition result — the primary
    reviewable artifact — completing its generated→pushed→validated→PR'd
    lifecycle. pr_url is set nowhere else in the graph."""
    partition = state["partition"]
    url = skills.raise_prs(state["machine"], partition.ref, state["srcrev"])
    return {"partition": StepResult(status="ok", ref=partition.ref, detail="PR raised", pr_url=url)}


def give_up(state: OrchestratorState, skills: Skills) -> dict:
    """Reached when the build fails MAX_ATTEMPTS times. Opens no PRs (ADR-0002:
    never PR a failed build); the accumulated build_log_paths are the forensic
    trail an operator inspects."""
    return {}


# --- the retry router (conditional edge) ---

def route_after_build(state: OrchestratorState) -> str:
    """ok → raise_prs; else exhausted attempts → give_up; else → fix_build.
    The `>= MAX_ATTEMPTS` bound is the correctness requirement that keeps the
    cycle finite (ADR-0003)."""
    if state["build"].status == "ok":
        return "raise_prs"
    if state["build_attempts"] >= MAX_ATTEMPTS:
        return "give_up"
    return "fix_build"
