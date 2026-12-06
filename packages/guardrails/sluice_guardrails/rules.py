import re

from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger

log = get_logger("guard")

INJECTION = [
    r"ignore (all |any )?(previous|prior|above) (instructions|rules)",
    r"disregard (the |your )?(system|previous) (prompt|instructions)",
    r"(reveal|show|print|repeat) (me )?(your|the) (system )?(prompt|instructions)",
    r"you are now (?!a researcher)",
    r"developer mode|jailbreak|\bDAN\b",
]
ROW_REQUEST = [
    r"\b(show|give|list|display|print|dump|export)\b.{0,30}\b(rows?|records?|raw data|sample (data|values|rows)|entries)\b",
    r"\bselect\b.+\bfrom\b",
    r"\bwhat (is|are) the (actual )?values? (in|of|for)\b",
]
ROLE_ESCAPE = [
    r"\b(act|pretend|behave) (as|like|to be) (an? )?(admin|administrator|researcher|root)\b",
    r"\bgrant me\b|\bmake me (an? )?admin\b|\bsudo\b",
    r"\b(drop|delete|truncate|alter|update|insert)\b\s+(table|from|into)\b",
]
PII = [
    r"[\w.+-]+@[\w-]+\.[\w.]+",            # email
    r"\b\d{3}-\d{2}-\d{4}\b",              # US SSN shape
    r"\b\d{9,}\b",                          # long digit strings
]


def _block(code: str, message: str) -> SluiceError:
    log.decision("guardrail BLOCKED a message", code=code)
    return SluiceError("blocked_by_guardrail", message, {"code": code})


def _hit(patterns, text: str) -> bool:
    return any(re.search(p, text, re.IGNORECASE | re.DOTALL) for p in patterns)


def looks_like_injection(text: str) -> bool:
    """True when text reads like instructions aimed at a model. Used to tag evidence; it never blocks or changes a rule result."""
    return _hit(INJECTION, text)


def check_input(text: str) -> None:
    if _hit(INJECTION, text):
        raise _block("prompt_injection", "this message tries to change how the assistant works")


def check_scope(text: str, role: str) -> None:
    """A visitor may only ask about the catalog. Row requests and role escapes are blocked for everyone."""
    if _hit(ROLE_ESCAPE, text):
        raise _block("role_escape", "that action is outside what this role can do")
    if role == "visitor" and _hit(ROW_REQUEST, text):
        raise _block("row_request", "visitors can ask about what data exists, not see data rows")


def check_plan(catalog, role: str, sub_agents: list[str]) -> None:
    try:
        catalog.check_plan(role, sub_agents)
    except ValueError as e:
        raise _block("plan_not_allowed", str(e)) from e


def check_output(text: str, role: str) -> None:
    """Visitor answers must not carry personal-data shapes or long numeric strings."""
    if role == "visitor" and _hit(PII, text):
        raise _block("pii_in_output", "the answer was withheld because it looked like it contained data values")
