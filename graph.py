"""Graph wiring — the topology from BUILD.md, compiled with a checkpointer.

    START ─┬▶ gen_partition ─▶ push_partition ─┐
           └▶ gen_machine   ─▶ push_machine   ─┤
                                               ▼
                                         bump_srcrev            (fan-in join)
                                               ▼
                     ┌▶ build_distro ─▶ route_after_build ─┬─ ok ────────▶ raise_prs ─▶ END
                     │                                     ├─ attempts>=3 ▶ give_up ──▶ END
                     │                                     └─ failed ─────▶ fix_build
                     └──────────── add_edge(fix_build, build_distro) ┘

Fan-out: START has two outgoing edges → both branches run in parallel supersteps.
Fan-in: bump_srcrev has two incoming edges → runs once, after BOTH lands.
Cycle: fix_build → build_distro closes the retry loop (ADR-0003).
"""

from __future__ import annotations

from functools import partial

from langgraph.graph import StateGraph, START, END

from . import nodes
from .skills import Skills
from .state import OrchestratorState


def build_graph(skills: Skills):
    """Build and return the *uncompiled* StateGraph, with `skills` bound into
    every skill-calling node. Kept separate from compilation so callers choose
    the checkpointer (ADR-0004: dev↔prod is a one-line compile-time swap)."""
    g = StateGraph(OrchestratorState)

    # Bind the injected skills into each node so LangGraph sees node(state).
    # route_after_build reads only state, so it takes no skills.
    def bind(fn):
        return partial(fn, skills=skills)

    g.add_node("gen_partition", bind(nodes.gen_partition))
    g.add_node("push_partition", bind(nodes.push_partition))
    g.add_node("gen_machine", bind(nodes.gen_machine))
    g.add_node("push_machine", bind(nodes.push_machine))
    g.add_node("bump_srcrev", bind(nodes.bump_srcrev))
    g.add_node("build_distro", bind(nodes.build_distro))
    g.add_node("fix_build", bind(nodes.fix_build))
    g.add_node("raise_prs", bind(nodes.raise_prs))
    g.add_node("give_up", bind(nodes.give_up))

    # Fan-out: two independent branches off START.
    g.add_edge(START, "gen_partition")
    g.add_edge(START, "gen_machine")
    g.add_edge("gen_partition", "push_partition")
    g.add_edge("gen_machine", "push_machine")

    # Fan-in join: bump_srcrev runs after BOTH pushes complete.
    g.add_edge("push_partition", "bump_srcrev")
    g.add_edge("push_machine", "bump_srcrev")

    # Build + retry cycle.
    g.add_edge("bump_srcrev", "build_distro")
    g.add_conditional_edges(
        "build_distro",
        nodes.route_after_build,
        {"raise_prs": "raise_prs", "give_up": "give_up", "fix_build": "fix_build"},
    )
    g.add_edge("fix_build", "build_distro")  # loop-back closes the cycle

    # Terminals.
    g.add_edge("raise_prs", END)
    g.add_edge("give_up", END)

    return g


def thread_id(machine: str, distro: str, image: str, tag: str) -> str:
    """Deterministic bring-up thread id (ADR-0004). Same id resumes; bump `tag`
    to start a fresh run while preserving the prior timeline."""
    return f"{machine}:{distro}:{image}:{tag}"


def compile_graph(skills: Skills, checkpointer):
    """Compile the graph against a checkpointer. Pass a SqliteSaver for local
    dev or a PostgresSaver in prod (ADR-0004) — this is the one-line swap."""
    return build_graph(skills).compile(checkpointer=checkpointer)
