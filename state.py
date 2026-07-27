"""OrchestratorState + StepResult — the settled state schema.

Copied verbatim from docs/state-schema.md. The design rules baked in here
(named channel per step, per-result status, deliberate overwrite-vs-accumulate,
references-not-payloads) are load-bearing — see that file before changing a field.
"""

from typing import Annotated, Optional, Literal
from typing_extensions import TypedDict
from operator import add
from dataclasses import dataclass


@dataclass
class StepResult:
    status: Literal["ok", "failed"]
    ref: Optional[str] = None          # pushed branch/SHA a later node needs (gen/push steps)
    detail: Optional[str] = None       # error tail or short success note
    pr_url: Optional[str] = None       # set ONLY by raise_prs, only on success


class OrchestratorState(TypedDict):
    # --- inputs, set once at START ---
    machine: str
    distro: str
    image: str

    # --- one named channel per step; parallel writers never collide, so NO reducers ---
    partition: Optional[StepResult]      # written by gen_partition
    machine_files: Optional[StepResult]  # written by gen_machine
    srcrev: Optional[str]                # written by bump_srcrev (the fan-in)
    build: Optional[StepResult]          # overwritten each attempt — overwrite is correct (latest verdict only)
    # flash: Optional[StepResult]        # 4th skill later: ONE new named field + one node, zero rework

    # --- cycle bookkeeping: one writer, many times → needs reducers ---
    build_attempts: Annotated[int, add]
    build_log_paths: Annotated[list[str], add]   # build-distro reports a distinct path per attempt; node appends it
