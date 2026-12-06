"""Run the worker:  python -m sluice_worker   (needs SLUICE_DATABASE_URL; SLUICE_DATA_DATABASE_URL for view builds)."""
import os
import time
from datetime import UTC, datetime

from sluice_core.logs import get_logger
from sluice_core.logs import setup as setup_logging
from sluice_database import near_copy, settings
from sluice_database.engine import make_engine

from .actionstore import FakeActionStore
from .handlers import (
    handle_access_approved,
    handle_enforcement,
    handle_request_submitted,
    handle_session_closed,
    handle_view_changed,
    handle_view_requested,
)
from .runner import run_once
from .scheduler import due, run_jobs

log = get_logger("worker")


def build_intent_fn():
    """Session intents need a model. Without gateway settings the worker still writes facts and runs the rules."""
    url, key = os.environ.get("SLUICE_LLM_GATEWAY_URL"), os.environ.get("SLUICE_LLM_GATEWAY_KEY")
    if not (url and key):
        return None
    from sluice_agents import extract_intent  # noqa: PLC0415
    from sluice_ai_gateway import make_gateway  # noqa: PLC0415
    gw = make_gateway(url, key)
    return lambda questions, topics: extract_intent(gw, questions, topics)


def build_embed_fn():
    """Embeds an intent summary. The local hashing embedder is used when no gateway is configured; it finds near-copies, not paraphrases."""
    from sluice_ai_gateway import embedder_from_env  # noqa: PLC0415
    e = embedder_from_env(dict(os.environ))
    return lambda texts: (e.embed(texts), e.model)


def build_map_fn():
    """The map builder. With a gateway it reads the free-text answers; without one the draft gets only the domain picked on the form."""
    from sluice_agents import build_map_draft  # noqa: PLC0415
    from sluice_ai_gateway import embedder_from_env  # noqa: PLC0415
    url, key = os.environ.get("SLUICE_LLM_GATEWAY_URL"), os.environ.get("SLUICE_LLM_GATEWAY_KEY")
    gw = None
    if url and key:
        from sluice_ai_gateway import make_gateway  # noqa: PLC0415
        gw = make_gateway(url, key)
    emb = embedder_from_env(dict(os.environ))
    return lambda answers, onto, cells: build_map_draft(gw, emb, answers, onto, cells)


def build_necessity_fn():
    """The necessity judge. Without a gateway there is no verdict, so rule R2 can fire only on an activity the map does not allow."""
    url, key = os.environ.get("SLUICE_LLM_GATEWAY_URL"), os.environ.get("SLUICE_LLM_GATEWAY_KEY")
    if not (url and key):
        return None
    from sluice_agents import decide_necessity  # noqa: PLC0415
    from sluice_ai_gateway import make_gateway  # noqa: PLC0415
    gw = make_gateway(url, key)
    return lambda decl, summary, cells, second: decide_necessity(gw, decl, summary, cells, second)


def build_text_fn():
    """The profiler's text agent (interest to intent, text consistency, text specificity). None without a gateway: those checks stay not_checked."""
    url, key = os.environ.get("SLUICE_LLM_GATEWAY_URL"), os.environ.get("SLUICE_LLM_GATEWAY_KEY")
    if not (url and key):
        return None
    from sluice_agents import assess_request_text  # noqa: PLC0415
    from sluice_ai_gateway import make_gateway  # noqa: PLC0415
    gw = make_gateway(url, key)
    return lambda answers, datasets: assess_request_text(gw, answers, datasets)


def build_explain_fn():
    """The drift explainer: a short summary that cites evidence ids. None without a gateway."""
    url, key = os.environ.get("SLUICE_LLM_GATEWAY_URL"), os.environ.get("SLUICE_LLM_GATEWAY_KEY")
    if not (url and key):
        return None
    from sluice_agents import explain_drift  # noqa: PLC0415
    from sluice_ai_gateway import make_gateway  # noqa: PLC0415
    gw = make_gateway(url, key)
    return lambda evidence: explain_drift(gw, evidence).model_dump()


def build_judge_fn():
    """The shared-purpose judge for collusion flags. None without a gateway."""
    url, key = os.environ.get("SLUICE_LLM_GATEWAY_URL"), os.environ.get("SLUICE_LLM_GATEWAY_KEY")
    if not (url and key):
        return None
    from sluice_agents import judge_shared_purpose  # noqa: PLC0415
    from sluice_ai_gateway import make_gateway  # noqa: PLC0415
    gw = make_gateway(url, key)
    return lambda members, ties, families: judge_shared_purpose(gw, members, ties, families).model_dump()


def build_collusion_explain_fn():
    url, key = os.environ.get("SLUICE_LLM_GATEWAY_URL"), os.environ.get("SLUICE_LLM_GATEWAY_KEY")
    if not (url and key):
        return None
    from sluice_agents import explain_collusion  # noqa: PLC0415
    from sluice_ai_gateway import make_gateway  # noqa: PLC0415
    gw = make_gateway(url, key)
    return lambda evidence: explain_collusion(gw, evidence).model_dump()


def build_handlers(data_engine, store, intent_fn=None, embed_fn=None, map_fn=None, necessity_fn=None, explain_fn=None, text_fn=None):
    max_rows = lambda conn: int(settings.get_setting(conn, "view_max_rows"))  # noqa: E731
    return {
        "access": {"request.submitted": lambda conn, p: handle_request_submitted(conn, p, text_fn),
                   "access.approved": lambda conn, p: handle_access_approved(conn, p, map_fn or build_map_fn())},
        "drift": {"session.closed": lambda conn, p: handle_session_closed(conn, p, intent_fn=intent_fn, embed_fn=embed_fn, necessity_fn=necessity_fn, explain_fn=explain_fn),
                  "view.changed": handle_view_changed},
        "collusion": {"session.processed": lambda conn, p: None},   # the batch job does the work; this drains the event
        "views": {"view.requested": lambda conn, p: handle_view_requested(conn, p, data_engine, max_rows)},
        "enforce": {"enforcement.requested": lambda conn, p: handle_enforcement(conn, p, store)},
    }


def main() -> None:
    setup_logging("worker")
    near_copy.configure_from_env(dict(os.environ))
    engine = make_engine(guarded=True)
    data_url = os.environ.get("SLUICE_DATA_DATABASE_URL")
    intent_fn, necessity_fn, explain_fn, text_fn = build_intent_fn(), build_necessity_fn(), build_explain_fn(), build_text_fn()
    handlers = build_handlers(make_engine(data_url, guarded=True) if data_url else None, FakeActionStore(), intent_fn, build_embed_fn(), build_map_fn(), necessity_fn, explain_fn, text_fn)
    judge_fn, collusion_explain_fn = build_judge_fn(), build_collusion_explain_fn()
    log.step("worker started", intent_model=intent_fn is not None, necessity_model=necessity_fn is not None,
             drift_explainer=explain_fn is not None, profiler_text_agent=text_fn is not None, collusion_judge=judge_fn is not None,
             collusion_explainer=collusion_explain_fn is not None, data_plane=bool(data_url))
    if not data_url:
        log.warn("SLUICE_DATA_DATABASE_URL is not set, so saved views cannot be built and every new view will fail. Set it to the data database and restart the worker")
    for name, fn in (("intent", intent_fn), ("necessity", necessity_fn), ("drift explainer", explain_fn), ("profiler text agent", text_fn), ("collusion judge", judge_fn)):
        if fn is None:
            log.warn(f"{name} model is off: no SLUICE_LLM_GATEWAY_URL/KEY, so that step is skipped")
    # ASSUMPTION: the real action store is an open decision (Part 8); the fake one only records calls.
    last: dict[str, datetime] = {}
    while True:
        for queue, hs in handlers.items():   # requests first: a slow scheduled job must never hold a new request back
            run_once(engine, queue, f"worker-{os.getpid()}", hs)
        now = datetime.now(UTC)
        todo = due(last, now)
        if todo:
            log.step("running scheduled jobs", jobs=todo)
            log.step("jobs finished", result=run_jobs(engine, todo, now, judge_fn, collusion_explain_fn))
            last.update({j: now for j in todo})
        time.sleep(1)


if __name__ == "__main__":
    main()
