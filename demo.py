"""Fake leaf skills — exercise the graph shape without a real 40-minute build.

Run: `.venv/bin/python -m distro_orchestrator.demo`
Proves fan-out, fan-in join, the retry cycle, and checkpointed resume.
"""

from __future__ import annotations

from langgraph.checkpoint.sqlite import SqliteSaver

from .graph import compile_graph, thread_id
from .persistence import serde
from .skills import BuildOutcome, Skills


def make_fake_skills(fail_first: int = 2) -> Skills:
    """Build fails `fail_first` times, then succeeds — exercises fix_build and
    the loop-back edge before landing on raise_prs."""

    def gen_partition(machine, distro, image):
        return f"refs/local/{machine}-partition"

    def gen_machine(machine, distro, image):
        return f"refs/local/{machine}-machine"

    def push_ref(machine, local_ref):
        return local_ref.replace("refs/local/", "refs/remote/") + "@abc123"

    def bump_srcrev(partition_ref):
        return "abc123def456"

    def build_distro(machine, distro, image, srcrev, attempt):
        ok = attempt > fail_first
        return BuildOutcome(
            ok=ok,
            log_path=f"/tmp/build-{machine}-attempt{attempt}.log",
            detail="build succeeded" if ok else f"error on attempt {attempt}",
        )

    def fix_build(machine, last_log_path):
        return f"applied deterministic fix based on {last_log_path}"

    def raise_prs(machine, partition_ref, srcrev):
        return f"https://review.example/c/{machine}/+/1001"

    return Skills(
        gen_partition=gen_partition,
        gen_machine=gen_machine,
        push_ref=push_ref,
        bump_srcrev=bump_srcrev,
        build_distro=build_distro,
        fix_build=fix_build,
        raise_prs=raise_prs,
    )


def main():
    inputs = {
        "machine": "sunfish", "distro": "qcom-wayland", "image": "qcom-console-image",
        "partition": None, "machine_files": None, "srcrev": None, "build": None,
        "build_attempts": 0, "build_log_paths": [],
    }
    tid = thread_id(inputs["machine"], inputs["distro"], inputs["image"], tag="demo1")
    config = {"configurable": {"thread_id": tid}}

    # SqliteSaver.from_conn_string is a context manager (verified against 3.1.0).
    # serde() registers StepResult so checkpoint round-trips are warning-free.
    with SqliteSaver.from_conn_string(":memory:") as checkpointer:
        checkpointer.serde = serde()
        app = compile_graph(make_fake_skills(fail_first=2), checkpointer)

        print(f"=== streaming thread {tid} ===")
        for chunk in app.stream(inputs, config, stream_mode="updates"):
            for node_name, update in chunk.items():
                print(f"  [{node_name}] -> {update}")

        final = app.get_state(config).values
        print("\n=== final state ===")
        for k in ("partition", "machine_files", "srcrev", "build",
                  "build_attempts", "build_log_paths"):
            print(f"  {k}: {final.get(k)}")


if __name__ == "__main__":
    main()
