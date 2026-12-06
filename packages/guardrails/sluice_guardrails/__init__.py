"""Rule-based guardrails (input, scope, planner, output). Each check raises SluiceError("blocked_by_guardrail")
with detail.code set to a platform.guardrail_codes value. LLM-based checks are added on top in packages/agents."""
from .rules import check_input, check_output, check_plan, check_scope, looks_like_injection

__all__ = ["check_input", "check_output", "check_plan", "check_scope", "looks_like_injection"]
