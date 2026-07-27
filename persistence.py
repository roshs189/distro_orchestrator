"""Persistence helpers (ADR-0004).

`serde()` returns a serializer that explicitly allows our `StepResult` dataclass
through the checkpointer. Without it, LangGraph round-trips the dataclass on a
permissive msgpack fallback that emits a deprecation warning and is slated to be
BLOCKED in a future version — a latent prod-checkpoint failure the allowlist
closes now. Pass the returned serde to any saver's `serde=` argument.
"""

from __future__ import annotations

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

# State types the checkpointer must (de)serialize. Extend when a new dataclass
# enters state (e.g. a future flash StepResult subtype).
_ALLOWED_STATE_TYPES = [
    ("distro_orchestrator.state", "StepResult"),
]


def serde() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=_ALLOWED_STATE_TYPES)
