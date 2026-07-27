"""The leaf-skill boundary — the swap seam.

Each leaf skill (ADR-0001) is an opaque unit the graph calls behind a stable
contract. We model that boundary as a bag of injected callables (`Skills`) so:

  * the graph shape is testable with mocks (no real 40-minute Yocto build), and
  * a real skill body drops into one field without touching graph wiring
    (BUILD.md build order step 6 — "swap real skill bodies one node at a time").

Skill callables return *raw artifacts* (a ref string, a log path, a verdict).
Turning those into a `StepResult` (the result contract) is the node's job, in
nodes.py — the skill layer stays ignorant of graph state, and the node layer
stays ignorant of how a skill does its work.

Convention: a skill signals hard failure by raising; `build_distro` is the one
exception — its failure is an ordinary outcome the retry cycle is built around,
so it returns a verdict object instead of raising.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Protocol


# --- raw artifact shapes returned by skills (pre-contract) ---

@dataclass
class BuildOutcome:
    """Raw result of one build-distro attempt. `ok=False` is a normal outcome
    (drives the retry cycle), not an exception."""
    ok: bool
    log_path: str
    detail: str = ""


# --- skill signatures (what a real body must satisfy) ---

class GenSkill(Protocol):
    def __call__(self, machine: str, distro: str, image: str) -> str:
        """Generate + locally commit files; return a local commit ref."""


class PushSkill(Protocol):
    def __call__(self, machine: str, local_ref: str) -> str:
        """Push a local commit to a remote branch; return the fetchable ref."""


class BumpSkill(Protocol):
    def __call__(self, partition_ref: str) -> str:
        """Point meta-qcom qcom-ptool.inc SRCREV at the pushed partition ref;
        return the SRCREV value."""


class BuildSkill(Protocol):
    def __call__(self, machine: str, distro: str, image: str, srcrev: str,
                 attempt: int) -> BuildOutcome:
        """Run the kas build for one attempt."""


class FixSkill(Protocol):
    def __call__(self, machine: str, last_log_path: str) -> str:
        """Inspect the failed build and apply a fix; return a short note.
        Deterministic today; an LLM node tomorrow (ADR-0003 swap seam)."""


class PrSkill(Protocol):
    def __call__(self, machine: str, partition_ref: str, srcrev: str) -> str:
        """Open the qcom-ptool + meta-qcom PRs; return the primary PR url."""


@dataclass
class Skills:
    """The injected leaf-skill bag the graph is built against. Swap any field
    for a real implementation; the graph never changes."""
    gen_partition: GenSkill
    gen_machine: GenSkill
    push_ref: PushSkill
    bump_srcrev: BumpSkill
    build_distro: BuildSkill
    fix_build: FixSkill
    raise_prs: PrSkill
