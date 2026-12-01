"""Unit-test patch coverage for operations gated by LLM availability."""

KEYLESS_GATE_PATCH_TARGETS = (
    "cognee.infrastructure.session.agent_context_extraction.llm_available",
    "cognee.infrastructure.session.coding_unit_extraction.llm_available",
    "cognee.infrastructure.session.feedback_detection.llm_available",
    "cognee.infrastructure.session.session_agent_trace.llm_available",
    "cognee.modules.improve.stages.llm_available",
    "cognee.modules.session_distillation.first_lessons.llm_available",
)

# Product code that imports a gate inside a function reads it from the
# ``cognee.modules.preflight`` package when it runs, so the package attribute is
# patched too: the recall query router and the loaders' LLM check. The keyless
# rerouting (``keyless_local_defaults_apply``) is not patched: it also picks the
# local embedding model, which tests that really embed rely on. The unit
# conftest pins the extractor through GRAPH_EXTRACTOR instead.
KEYLESS_GATE_PACKAGE_TARGETS = {
    "cognee.modules.preflight.llm_available": True,
}

# The telemetry settings payload must observe the real keyless configuration: it
# only reports whether the LLM is usable (``llm.configured``) and gates nothing.
# Every other module-level import is a gated operation whose existing unit tests
# mock the downstream LLM call.
KEYLESS_GATE_IMPORT_EXCLUSIONS = {
    "cognee.modules.settings.get_current_settings",
}
