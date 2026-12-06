"""General chat for every tier: greetings, thanks and questions about the platform itself.

These never touch the data. A greeting gets a fixed reply with no model call. A question about the platform is answered by the model from
PLATFORM_FACTS only, so it cannot promise a feature the platform does not have. Anything else is not handled here: the caller goes on to
its data path, and a question that is not about the platform gets `OUT_OF_SCOPE`.
"""
import json
import re
import uuid

from sluice_ai_gateway import LLMGateway
from sluice_contracts.chat import GeneratorOutput
from sluice_core.logs import get_logger

log = get_logger("agents.general")

OUT_OF_SCOPE = ("Sorry, I can't help with that one. I can answer questions about this platform and the datasets it holds, "
                "so feel free to ask what it does or which data is available.")
GREETING_REPLY = {
    "visitor": "Hi! I'm the assistant for this biosecurity data access platform. I can explain what the platform does and describe the datasets it holds. What would you like to know?",
    "researcher": "Hi! I can help you explore your approved datasets, and I can also explain how the platform works. What would you like to do?",
    "admin": "Hi! I can help you look at requests, flags and tickets, and explain how the platform works. What would you like to know?",
}
CLOSER_REPLY = "No problem! I'm here whenever you have a question about the platform or the data."
THANKS_REPLY = "You're welcome! Let me know if there is anything else about the platform or the data."

PLATFORM_FACTS = """\
What it is: a governed data access platform for biosecurity research. Researchers get access to sensitive biosecurity data through an
AI-assisted, tier-based process, and every use of the data is audited, secured and governed.
Datasets: surveillance of pathogens (isolates, genomic records, outbreak cases), environmental monitoring, and laboratory biosafety
(incidents and a facility registry). The data is organised in databases, tables and columns, and each column has an access tier.
Visitors: anyone can browse descriptions of the datasets and chat with the assistant, without signing in. Visitors see descriptions and
metadata only; the underlying records are restricted. To work with the data, a person selects Request Access, signs in and submits a request.
Researchers: describe their work in a request. An admin reviews it and approves the tables and columns they need and for how long. The
platform then builds a knowledge map of what the work needs. Researchers can ask questions in plain language, build saved views of the columns
they were approved for, and get an API for each view. They only ever reach the data through those views.
Monitoring: access is watched continuously. If someone's use moves away from the work they described, the platform flags it for an admin to
review. Several accounts that together collect more than any one of them was approved for are flagged too.
Admins: review requests, decisions, flags and appeals, and can use an assistant to look at tickets. They change nothing automatically from a flag.
"""
ROLE_NOTE = {
    "visitor": "The person is a visitor and is not signed in. Never show or invent data values.",
    "researcher": "The person is a signed-in researcher.",
    "admin": "The person is an admin.",
}

_GREET = re.compile(r"^\s*(hi|hii+|hello|hey|heya|yo|howdy|good (morning|afternoon|evening)|greetings|sup|what'?s up)\b[\s!.,?]*(there|team|assistant|everyone|all)?[\s!.,?]*$", re.I)
_THANKS = re.compile(r"^\s*(thanks|thank you|thx|ty|cheers|great,? thanks|ok(ay)?,? thanks)\b[\s!.,]*(a lot|so much)?[\s!.,]*$", re.I)
_CLOSER = re.compile(r"^\s*(nothing( else)?|nope|no( thanks| thank you)?|nah|never ?mind|nvm|ok(ay)?|cool|got it|alright|bye|goodbye|see you|that'?s all|all good|i'?m good|fine)[\s!.,]*$", re.I)
_PLATFORM = [
    r"\bwhat (is|are|does) (this|the|your) (platform|tool|system|site|assistant|app|portal)\b",
    r"\bwhat (can|could) (you|this|the platform) (do|help)\b",
    r"\bwhat do you do\b|\bwho are you\b|\bwhat are you\b|\bhow (do|does) (you|this|it|the platform|the system) work\b",
    r"\b(tell|explain)\b.{0,25}\b(platform|yourself|this (tool|system|site))\b",
    r"\b(access|data) tiers?\b|\btiers?\b.{0,20}\b(work|mean|are)\b",
    r"\bhow (do|can|to) (i|we) (get|request|ask for|gain) (access|data)\b|\brequest access\b",
    r"\bwhat (can|do) (visitors?|researchers?|admins?)\b|\b(who|which)\b.{0,15}\bcan (see|access|use)\b",
    r"\b(help|about)\b\s*[?.!]*$|^\s*(help|about)\b",
    r"\b(how is|how are) (the )?(data|access|usage) (protected|secured|governed|audited|monitored)\b",
    r"\b(is|are) (my|the) (data|usage|activity|queries) (monitored|audited|logged|tracked)\b",
    r"\b(access request|request(ing)? access|sign ?up|sign ?in|log ?in|register|registration|approvals?|approved|approve|appeal|api key|views?|drift|flag(s|ged)?)\b.{0,40}\b(work|works|mean|means|do|does|happen|happens|process|steps?)\b",
    r"\b(how|what|why|when|who)\b.{0,60}\b(this platform|the platform|sluice|this portal|this site|this system|this tool|access tiers?|researchers?|visitors?|admins?)\b",
]


def kind(question: str) -> str | None:
    """'greeting', 'thanks', 'closer' or 'platform' when the message is general chat, None when it should go on to the data path."""
    if _GREET.match(question):
        return "greeting"
    if _THANKS.match(question):
        return "thanks"
    if _CLOSER.match(question):
        return "closer"
    if any(re.search(p, question, re.I) for p in _PLATFORM):
        return "platform"
    return None


SCOPE = {"visitor": "catalog", "researcher": "view", "admin": "admin"}


def _out(role: str, user_id: str | None, message: str, follow_up: str | None = None) -> GeneratorOutput:
    return GeneratorOutput(schema_version="v1", user_id=user_id, query_id=uuid.uuid4().hex, role=role, scope=SCOPE[role],
                           view_id=None, message=message, follow_up_question=follow_up, needs_confirmation=False, source_query_ids=[], sources=[])


def out_of_scope(role: str, user_id: str | None = None) -> GeneratorOutput:
    return _out(role, user_id, OUT_OF_SCOPE)


DECLINE_MARK = "OUT_OF_SCOPE"


def answer_or_decline(gateway: LLMGateway, role: str, question: str, user_id: str | None = None) -> GeneratorOutput:
    """For a question the patterns did not recognise and the catalog could not match: the model decides whether it is about the platform. If it is, it
    answers from PLATFORM_FACTS; if not, it says so with DECLINE_MARK and the caller gives the polite no."""
    qid = uuid.uuid4().hex
    base = dict(schema_version="v1", user_id=user_id, query_id=qid, role=role, scope=SCOPE[role], view_id=None)
    messages = [
        {"role": "system", "content": "You are the assistant of a biosecurity data access platform. If the question is about this platform (what it is, how access, requests, "
                                      "approval, tiers, views, monitoring or the datasets work), answer in at most five short sentences using only the facts below. If it is not "
                                      f"about this platform, set message to exactly {DECLINE_MARK}. Never invent features, numbers or data values. " + ROLE_NOTE[role] +
                                      " Reply with JSON matching the GeneratorOutput schema, with empty sources and source_query_ids.\n\nFACTS:\n" + PLATFORM_FACTS},
        {"role": "user", "content": json.dumps({"question": question, **base})},
    ]

    def check(o: GeneratorOutput) -> None:
        if o.sources:
            raise ValueError("a platform answer has no sources")

    out = gateway.generate("answer", messages, GeneratorOutput, validate=check).parsed
    assert isinstance(out, GeneratorOutput)
    if DECLINE_MARK in out.message:
        log.decision("question is not about the platform: polite no", role=role)
        return out_of_scope(role, user_id)
    log.decision("question was about the platform: answered from the platform facts", role=role)
    return out


def reply(gateway: LLMGateway, role: str, question: str, user_id: str | None = None) -> GeneratorOutput | None:
    """The answer to a general message, or None when the message is not general chat."""
    k = kind(question)
    if k is None:
        return None
    log.decision("general chat message, answered without the data path", role=role, kind=k)
    if k == "greeting":
        return _out(role, user_id, GREETING_REPLY[role])
    if k == "thanks":
        return _out(role, user_id, THANKS_REPLY)
    if k == "closer":
        return _out(role, user_id, CLOSER_REPLY)
    qid = uuid.uuid4().hex
    base = dict(schema_version="v1", user_id=user_id, query_id=qid, role=role, scope=SCOPE[role], view_id=None)
    messages = [
        {"role": "system", "content": "You are the assistant of a biosecurity data access platform. Answer the question about the platform in at most "
                                      "five short sentences, using only the facts below. If the facts do not say, say you do not know. Never invent features, "
                                      "numbers or data values. " + ROLE_NOTE[role] + " Reply with JSON matching the GeneratorOutput schema, with empty "
                                      "sources and source_query_ids.\n\nFACTS:\n" + PLATFORM_FACTS},
        {"role": "user", "content": json.dumps({"question": question, **base})},
    ]

    def no_sources(o: GeneratorOutput) -> None:
        if o.sources:
            raise ValueError("a platform answer has no sources")

    out = gateway.generate("answer", messages, GeneratorOutput, validate=no_sources).parsed
    assert isinstance(out, GeneratorOutput)
    return out
