"""Tests for the graph shape — no real builds, just the topology + design guarantees.

Run: `.venv/bin/python -m pytest distro_orchestrator/tests/ -q`
     (or `.venv/bin/python -m distro_orchestrator.tests.test_graph` for a no-pytest run)
"""

from __future__ import annotations

from langgraph.checkpoint.sqlite import SqliteSaver

from ..graph import compile_graph, thread_id
from ..persistence import serde
from ..skills import BuildOutcome, Skills


def _skills(build_fn, raise_prs_spy=None):
    def gen(machine, distro, image): return f"refs/local/{machine}"
    def push(machine, ref): return ref.replace("local", "remote") + "@sha"
    def bump(partition_ref): return "deadbeef"
    def fix(machine, log): return "fixed"
    def prs(machine, partition_ref, srcrev):
        if raise_prs_spy is not None:
            raise_prs_spy.append((machine, srcrev))
        return f"https://review/{machine}/+/1"
    return Skills(gen_partition=gen, gen_machine=gen, push_ref=push,
                  bump_srcrev=bump, build_distro=build_fn, fix_build=fix, raise_prs=prs)


def _inputs(machine="board-a"):
    return {"machine": machine, "distro": "d", "image": "i",
            "partition": None, "machine_files": None, "srcrev": None, "build": None,
            "build_attempts": 0, "build_log_paths": []}


def _run(skills, machine, tag):
    with SqliteSaver.from_conn_string(":memory:") as cp:
        cp.serde = serde()
        app = compile_graph(skills, cp)
        config = {"configurable": {"thread_id": thread_id(machine, "d", "i", tag)}}
        app.invoke(_inputs(machine), config)
        return app.get_state(config).values


def test_happy_path_raises_pr():
    """A first-try success reaches raise_prs and sets pr_url exactly once."""
    def always_ok(m, d, i, s, a): return BuildOutcome(ok=True, log_path=f"/tmp/{a}.log")
    final = _run(_skills(always_ok), "board-ok", "t")
    assert final["build"].status == "ok"
    assert final["build_attempts"] == 1
    assert final["partition"].pr_url == "https://review/board-ok/+/1"


def test_give_up_after_three_failures_raises_no_pr():
    """ADR-0002: never PR a failed build. Three failures → give_up, pr_url stays None."""
    spy = []
    def always_fail(m, d, i, s, a): return BuildOutcome(ok=False, log_path=f"/tmp/{a}.log", detail=f"fail {a}")
    final = _run(_skills(always_fail, raise_prs_spy=spy), "board-bad", "t")
    assert final["build"].status == "failed"
    assert final["build_attempts"] == 3                       # bounded stop (ADR-0003)
    assert final["build_log_paths"] == ["/tmp/1.log", "/tmp/2.log", "/tmp/3.log"]
    assert final["partition"].pr_url is None                  # no PR on failure
    assert spy == []                                          # raise_prs never called


def test_retry_then_succeed():
    """Fails twice, fix_build runs, third attempt succeeds → PR raised."""
    def fail_twice(m, d, i, s, a): return BuildOutcome(ok=a > 2, log_path=f"/tmp/{a}.log")
    final = _run(_skills(fail_twice), "board-retry", "t")
    assert final["build"].status == "ok"
    assert final["build_attempts"] == 3
    assert final["partition"].pr_url is not None


def test_resume_completed_thread_is_noop():
    """ADR-0004: resuming a thread that already reached END is a no-op.
    The resume mechanism is invoke(None, config) — it drives pending work from
    the last checkpoint. A completed thread has none, so attempts stay put.
    (invoke(inputs, config) is a DIFFERENT act: it appends a fresh run from
    START to the same thread — that's the anti-pattern the run-tag suffix
    exists to replace; bump the tag for a real re-run.)"""
    def always_ok(m, d, i, s, a): return BuildOutcome(ok=True, log_path=f"/tmp/{a}.log")
    with SqliteSaver.from_conn_string(":memory:") as cp:
        cp.serde = serde()
        app = compile_graph(_skills(always_ok), cp)
        config = {"configurable": {"thread_id": thread_id("board-r", "d", "i", "t")}}
        app.invoke(_inputs("board-r"), config)
        first = app.get_state(config).values["build_attempts"]
        assert app.get_state(config).next == ()               # run reached END
        app.invoke(None, config)                              # resume → no pending work
        second = app.get_state(config).values["build_attempts"]
    assert first == 1 and second == 1                         # completed run doesn't re-run


def test_crash_mid_build_resumes_without_losing_history():
    """ADR-0003's core payoff: a crash on a later attempt does NOT re-run the
    earlier ones. We fail attempts 1-2 (checkpointed), then raise inside
    attempt 3's build to simulate a process crash, then repair the skill and
    resume with invoke(None). Attempts 1-2's history must survive, and the run
    must finish at attempt 3 — not restart from attempt 1."""
    calls = {"n": 0}

    def crash_on_third(m, d, i, s, a):
        calls["n"] += 1
        if a <= 2:
            return BuildOutcome(ok=False, log_path=f"/tmp/{a}.log", detail=f"fail {a}")
        raise RuntimeError("simulated crash during attempt 3 build")

    with SqliteSaver.from_conn_string(":memory:") as cp:
        cp.serde = serde()
        config = {"configurable": {"thread_id": thread_id("board-c", "d", "i", "t")}}

        app = compile_graph(_skills(crash_on_third), cp)
        try:
            app.invoke(_inputs("board-c"), config)
        except RuntimeError:
            pass
        mid = app.get_state(config).values
        assert mid["build_attempts"] == 2                     # two attempts durably checkpointed
        assert mid["build_log_paths"] == ["/tmp/1.log", "/tmp/2.log"]

        # "Restart the process" with a repaired build skill, same thread_id.
        def now_ok(m, d, i, s, a): return BuildOutcome(ok=True, log_path=f"/tmp/{a}.log")
        app2 = compile_graph(_skills(now_ok), cp)
        app2.invoke(None, config)                             # resume from last checkpoint
        final = app2.get_state(config).values

    assert final["build"].status == "ok"
    assert final["build_attempts"] == 3                       # resumed AT attempt 3, didn't restart
    assert final["build_log_paths"] == ["/tmp/1.log", "/tmp/2.log", "/tmp/3.log"]


def _all():
    tests = [v for k, v in globals().items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"  ok  {t.__name__}")
    print(f"\n{len(tests)} passed")


if __name__ == "__main__":
    _all()
