# distro_orchestrator

The LangGraph graph that replaces the `distro-smith` skill for Qualcomm board
bring-up. It orchestrates the leaf skills (`qcom-partition-conf-new-board`,
`qcom-yocto-new-machine`, `build-distro`, later `flash-test`) as opaque nodes,
owns the SRCREV bump and the build-retry cycle, and keeps durable, resumable
state via a checkpointer.

Design is settled — see `../BUILD.md`, `../docs/state-schema.md`, and the four
ADRs in `../docs/adr/`. This README is the operational picture only.

## Layout

| File | Role |
|------|------|
| `state.py` | `OrchestratorState` + `StepResult` — the state schema, verbatim from `docs/state-schema.md`. |
| `skills.py` | The leaf-skill boundary (`Skills` bag of injected callables) — the **swap seam**. Skills return raw artifacts; they never touch graph state. |
| `nodes.py` | The nodes — each wraps one skill call and returns `{channel: StepResult(...)}`. Holds `route_after_build` and `MAX_ATTEMPTS`. |
| `graph.py` | Wires the topology, binds skills into nodes, `thread_id()` + `compile_graph()`. |
| `persistence.py` | `serde()` — registers `StepResult` so checkpoint round-trips are warning-free (and won't break when the msgpack fallback is removed). |
| `demo.py` | Runs the whole graph against fake skills (fail-twice-then-succeed). |
| `tests/test_graph.py` | Topology + ADR-guarantee tests (give-up raises no PR, crash-resume keeps history). |

## Topology

```
START ─┬▶ gen_partition ─▶ push_partition ─┐
       └▶ gen_machine   ─▶ push_machine   ─┤
                                           ▼
                                     bump_srcrev            (fan-in join)
                                           ▼
                 ┌▶ build_distro ─▶ route_after_build ─┬─ ok ────────▶ raise_prs ─▶ END
                 │                                     ├─ attempts>=3 ▶ give_up ──▶ END
                 │                                     └─ failed ─────▶ fix_build
                 └──────────── fix_build ─▶ build_distro ┘   (retry cycle)
```

## Run the demo

```bash
python3 -m venv .venv && .venv/bin/pip install -r distro_orchestrator/requirements.txt
.venv/bin/python -m distro_orchestrator.demo
.venv/bin/python -m distro_orchestrator.tests.test_graph      # or: pytest distro_orchestrator/tests -q
```

## Wiring real skills (BUILD.md step 6)

Replace fields of the `Skills` bag one at a time; the graph never changes.

```python
from distro_orchestrator.graph import compile_graph, thread_id
from distro_orchestrator.persistence import serde
from distro_orchestrator.skills import Skills

skills = Skills(gen_partition=..., gen_machine=..., push_ref=...,
                bump_srcrev=..., build_distro=..., fix_build=..., raise_prs=...)
```

## Dev vs. prod checkpointer (ADR-0004)

One-line swap. Always attach `serde()` so `StepResult` serializes cleanly.

```python
# --- local dev ---
from langgraph.checkpoint.sqlite import SqliteSaver
with SqliteSaver.from_conn_string("checkpoints.sqlite") as cp:
    cp.serde = serde()
    app = compile_graph(skills, cp)
    app.invoke(inputs, {"configurable": {"thread_id": thread_id(machine, distro, image, "run1")}})

# --- prod ---
from langgraph.checkpoint.postgres import PostgresSaver         # pip install langgraph-checkpoint-postgres
with PostgresSaver.from_conn_string(POSTGRES_URL) as cp:
    cp.serde = serde()
    cp.setup()                                                  # first run only: create tables
    app = compile_graph(skills, cp)
```

`thread_id = f"{machine}:{distro}:{image}:{tag}"`. Same id **resumes** (drive
pending work with `app.invoke(None, config)`); bump `tag` to start a fresh run
while preserving the prior timeline. Re-invoking a *completed* id with full
inputs appends a new run from START — not what you want; bump the tag instead.

## Adding the 4th skill (`flash-test`) later

The schema already reserves it: uncomment `flash: Optional[StepResult]` in
`state.py`, add a `flash_test` field to `Skills`, add one `flash_test` node, and
an edge `raise_prs → flash_test → END` (or gate it as the design later decides).
One field + one node, zero rework — the whole point of the named-channel schema.
