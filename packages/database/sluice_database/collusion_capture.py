"""Event capture for collusion detection (collusion design section 6): hashed identifiers, reply and question terms, the relay check,
the near-copy index and declared ties. Nothing here stores a raw identifier, raw reply text or raw question text.

Hashes use HMAC-SHA-256 under keys held outside the database (identifiers and terms use separate keys, section 6.2 and 6.3).
Relay terms appear as plain text in exactly one place, `pair_evidence.detail`, until the retention job hashes them.
"""
import hashlib
import hmac
import json
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sluice_core.logs import get_logger
from sqlalchemy import Connection, text

from . import near_copy
from .facts import session_cells

log = get_logger("collusion")

STOP = frozenset((
    "the a an and or but if then else of to in on at by for with from as is are was were be been being it its this that these those there here "
    "i you he she we they me my your our their them his her what which who whom whose when where why how can could would should will shall may might "
    "do does did done have has had not no yes so than too very just also into out up down over under about after before between through during "
    "such some any all each other more most less least many much one two three first second please show give list tell find get make see use using used "
    "data table tables column columns row rows value values result results count number total average mean").split())
MAX_TERMS = 200
PRIORITY = ["P4", "P3", "P5", "P6", "P2", "P1", "P7"]


def hmac_hex(key: bytes, value: str) -> str:
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def extract_terms(content: str, names: frozenset[str] = frozenset()) -> list[str]:
    """Single tokens and phrases of up to three words that are not stop words and not ontology or catalog names. Code-like tokens
    (letters mixed with digits) always count. At most 200 terms, in order of first appearance."""
    norm = unicodedata.normalize("NFKC", content).lower()
    words = re.sub(r"[^\w\s\-]", " ", norm).split()
    out: dict[str, None] = {}
    for n in (1, 2, 3):
        for i in range(len(words) - n + 1):
            gram = words[i:i + n]
            phrase = " ".join(gram)
            code_like = n == 1 and bool(re.search(r"[a-z]", phrase)) and bool(re.search(r"\d", phrase))
            if not code_like:
                if phrase in names or any(w in names for w in gram) and n == 1:
                    continue
                if gram[0] in STOP or gram[-1] in STOP or (n == 1 and len(phrase) < 4) or phrase.isdigit():
                    continue
            out.setdefault(phrase, None)
            if len(out) >= MAX_TERMS:
                return list(out)
    return list(out)


def vocabulary(conn: Connection) -> frozenset[str]:
    """Ontology topic names and catalog table and column names: words the platform itself uses are never relay terms."""
    names: set[str] = set()
    for (n,) in conn.execute(text("SELECT lower(name) FROM catalog.topics UNION SELECT lower(name) FROM catalog.catalog_tables UNION SELECT lower(name) FROM catalog.catalog_columns")):
        names.add(n)
        names.update(n.replace("_", " ").split())
        names.add(n.replace("_", " "))
    return frozenset(names)


# ---- identifiers (section 4.3 and 6.2) -------------------------------------------------------------------------------------

def record_identifiers(conn: Connection, user_id: UUID, values: dict[str, str | None], key: bytes, key_version: int = 1, now: datetime | None = None) -> int:
    """values maps client_key, device and ip to raw values (any may be None). Only the hash is stored."""
    now = now or datetime.now(UTC)
    n = 0
    for kind in ("client_key", "device", "ip"):
        raw = values.get(kind)
        if not raw:
            continue
        conn.execute(text("INSERT INTO monitor.identifiers (user_id, kind, id_hash, hash_key_version, first_seen, last_seen) VALUES (:u, :k, :h, :v, :n, :n) "
                          "ON CONFLICT (user_id, kind, id_hash) DO UPDATE SET last_seen = EXCLUDED.last_seen"),
                     {"u": user_id, "k": kind, "h": hmac_hex(key, f"{kind}:{raw}"), "v": key_version, "n": now})
        n += 1
    log.step("identifiers recorded (hashed only)", user=str(user_id)[:8], kinds=n)
    return n


# ---- terms and the relay check (sections 4.1, 6.3 and 6.4) -------------------------------------------------------------------

def record_reply(conn: Connection, user_id: UUID, session_id: UUID, reply: str, term_key: bytes, now: datetime | None = None) -> int:
    """Run on a redacted assistant reply. Each term is stored once per user, with the session that carried it."""
    now = now or datetime.now(UTC)
    n = 0
    for term in extract_terms(reply, vocabulary(conn)):
        r = conn.execute(text("INSERT INTO monitor.reply_terms (user_id, term_hash, first_at, session_id) VALUES (:u, :h, :n, :s) ON CONFLICT DO NOTHING"),
                         {"u": user_id, "h": hmac_hex(term_key, term), "n": now, "s": session_id})
        n += r.rowcount
    log.step("reply terms stored (hashed only)", user=str(user_id)[:8], session=str(session_id)[:8], new_terms=n)
    return n


def _approved_column_ids(conn: Connection, user_id: UUID) -> set[UUID]:
    return {r[0] for r in conn.execute(text("SELECT mc.column_id FROM monitor.map_cells mc JOIN monitor.user_maps m USING (map_id) WHERE m.user_id = :u AND m.status = 'live'"), {"u": user_id})}


def pair_of(a: UUID, b: UUID) -> tuple[UUID, UUID]:
    return (a, b) if str(a) < str(b) else (b, a)


def ensure_candidate(conn: Connection, a: UUID, b: UUID, rule: str) -> None:
    """The pair keeps the highest-priority rule (P4 is highest)."""
    x, y = pair_of(a, b)
    old = conn.execute(text("SELECT reason FROM monitor.candidate_pairs WHERE user_a = :a AND user_b = :b"), {"a": x, "b": y}).scalar()
    if old is None:
        conn.execute(text("INSERT INTO monitor.candidate_pairs (user_a, user_b, reason) VALUES (:a, :b, :r)"), {"a": x, "b": y, "r": rule})
    elif old not in PRIORITY or PRIORITY.index(rule) < PRIORITY.index(old):   # an unknown stored reason ranks lowest, so it is corrected, never a crash
        conn.execute(text("UPDATE monitor.candidate_pairs SET reason = :r WHERE user_a = :a AND user_b = :b"), {"a": x, "b": y, "r": rule})


def add_evidence(conn: Connection, a: UUID, b: UUID, family: str, strength: str, detail: dict, config_version: int, now: datetime, rule: str | None = None) -> UUID:
    x, y = pair_of(a, b)
    if rule:
        ensure_candidate(conn, x, y, rule)
    return conn.execute(text("INSERT INTO monitor.pair_evidence (user_a, user_b, family, strength, detail, config_version, created_at) "
                             "VALUES (:a, :b, :f, :s, CAST(:d AS jsonb), :c, :n) RETURNING evidence_id"),
                        {"a": x, "b": y, "f": family, "s": strength, "d": json.dumps(detail, default=str), "c": config_version, "n": now}).scalar()


def check_question(conn: Connection, user_id: UUID, question: str, term_key: bytes, config_version: int = 1, cfg: dict | None = None, now: datetime | None = None) -> list[dict]:
    """Relay check on one question. A hit needs: a rare term that another account received in a reply within the last 72 hours,
    before this question; this user never received or typed it earlier; and the sender's session touched a cell outside this
    user's approved cells. Hits are written as pair evidence (and the pair becomes candidate P4). Returns the hits."""
    from sluice_monitoring.collusion import DEFAULT_CONFIG  # noqa: PLC0415
    c = {**DEFAULT_CONFIG, **(cfg or {})}
    now = now or datetime.now(UTC)
    terms = {hmac_hex(term_key, t): t for t in extract_terms(question, vocabulary(conn))}
    hits: dict[UUID, dict] = {}
    if terms:
        approved = _approved_column_ids(conn, user_id)
        rows = conn.execute(text(
            "SELECT r.user_id, r.term_hash, r.first_at, r.session_id FROM monitor.reply_terms r "
            "WHERE r.term_hash = ANY(:h) AND r.user_id <> :u AND r.first_at <= :t AND r.first_at > :cut "
            "AND (SELECT count(DISTINCT x.user_id) FROM monitor.reply_terms x WHERE x.term_hash = r.term_hash AND x.first_at > :rar) <= :rmax "
            "AND NOT EXISTS (SELECT 1 FROM monitor.reply_terms y WHERE y.user_id = :u AND y.term_hash = r.term_hash) "
            "AND NOT EXISTS (SELECT 1 FROM monitor.question_terms q WHERE q.user_id = :u AND q.term_hash = r.term_hash)"),
            {"h": list(terms), "u": user_id, "t": now, "cut": now - timedelta(hours=c["relay_hours"]), "rar": now - timedelta(days=c["rarity_days"]), "rmax": c["r_max"]}).all()
        for sender, h, _at, sess in rows:
            cells = session_cells(conn, sess) if sess else {}
            if not any(cid not in approved for cid in cells.values()):
                continue                                   # colleagues approved for the same data are not flagged for sharing results
            hit = hits.setdefault(sender, {"sender": str(sender), "receiver": str(user_id), "terms": [], "sessions": set(), "at": now.isoformat()})
            hit["terms"].append(terms[h])
            hit["sessions"].add(str(sess))
    for h in terms:      # the check records what this user typed, so it can never count as receiving it later
        conn.execute(text("INSERT INTO monitor.question_terms (user_id, term_hash, first_at) VALUES (:u, :h, :n) ON CONFLICT DO NOTHING"), {"u": user_id, "h": h, "n": now})
    out = []
    for sender, hit in sorted(hits.items(), key=lambda kv: str(kv[0])):
        x, y = pair_of(sender, user_id)
        before = {t for (d,) in conn.execute(text("SELECT detail FROM monitor.pair_evidence WHERE user_a = :a AND user_b = :b AND family = 'relay' "
                                                  "AND detail->>'sender' = :s AND created_at > :cut"), {"a": x, "b": y, "s": str(sender), "cut": now - timedelta(days=c["edge_ttl_days"])}) for t in d.get("terms", [])}
        distinct = before | set(hit["terms"])
        hit = {**hit, "sessions": sorted(hit["sessions"]), "terms": sorted(hit["terms"])}
        add_evidence(conn, sender, user_id, "relay", "strong" if len(distinct) >= 2 else "weak", hit, config_version, now, "P4")
        out.append({**hit, "strength": "strong" if len(distinct) >= 2 else "weak"})
        log.decision("RELAY evidence: a rare term from another account's reply appeared in this question", strength="strong" if len(distinct) >= 2 else "weak",
                     distinct_terms=len(distinct), pair=f"{str(sender)[:8]}~{str(user_id)[:8]}")
    if not out:
        log.step("relay check clean", user=str(user_id)[:8], terms=len(terms))
    return out


# ---- near copy (sections 4.4 and 6.5) -----------------------------------------------------------------------------------------

def record_rejection(conn: Connection, user_id: UUID, session_id: UUID | None, layer: str, vector: list[float], model: str, now: datetime | None = None) -> None:
    """Called with the embedding of a redacted rejected request. The text itself is never stored, and neither is the vector in Postgres: it
    goes to Qdrant only. With no Qdrant, or a Qdrant failure, the request is simply not recorded for the near-copy check and nothing fails."""
    at = now or datetime.now(UTC)
    idx = near_copy.current()
    if idx is None:
        log.warn("no vector store configured: this rejected request is not kept for the near-copy check", layer=layer, user=str(user_id)[:8])
        return
    try:
        idx.add(user_id, session_id, layer, vector, model, at)
        log.tool("qdrant", "rejected-request vector stored", layer=layer, user=str(user_id)[:8])
    except Exception:  # noqa: BLE001
        log.warn("qdrant write failed: this rejected request is not kept for the near-copy check", layer=layer)


def check_request(conn: Connection, user_id: UUID, vector: list[float], model: str, config_version: int = 1, cfg: dict | None = None, now: datetime | None = None) -> list[dict]:
    """Near copy after rejection: a request with cosine >= 0.90 to another account's request that was rejected in the last 24 hours.
    Qdrant answers. With no Qdrant, or a Qdrant failure, the check finds nothing (it never blocks the request)."""
    from sluice_monitoring.collusion import DEFAULT_CONFIG  # noqa: PLC0415
    c = {**DEFAULT_CONFIG, **(cfg or {})}
    now = now or datetime.now(UTC)
    if not any(vector):
        return []
    idx = near_copy.current()
    if idx is None:
        log.warn("no vector store configured: near-copy check skipped")
        return []
    since, until = near_copy.window(now)
    try:
        hits = idx.search(user_id, vector, model, since, until, c["near_copy"])
        log.tool("qdrant", "near-copy search", hits=len(hits))
    except Exception:  # noqa: BLE001
        log.warn("qdrant search failed: near-copy check skipped")
        return []
    out = []
    for h in hits:
        detail = {"rejected_user": str(h["owner"]), "layer": h["layer"], "similarity": round(h["similarity"], 3), "rejected_at": h["at"].isoformat()}
        add_evidence(conn, h["owner"], user_id, "near_copy", "weak", detail, config_version, now, "P5")
        log.decision("near-copy evidence: a request closely matches another account's rejected request", layer=h["layer"], similarity=detail["similarity"])
        out.append(detail)
    return out


# ---- declared ties (section 3.4) -----------------------------------------------------------------------------------------------

def declare_ties(conn: Connection, request_id: UUID, user_id: UUID) -> int:
    """Collaborators the applicant named by email become declared ties with accounts that exist. A tie widens nobody's approval."""
    emails = conn.execute(text("SELECT collaborator_emails FROM access.request_answers WHERE request_id = :r"), {"r": request_id}).scalar() or []
    n = 0
    for e in emails:
        other = conn.execute(text("SELECT user_id FROM identity.users WHERE lower(email::text) = lower(:e) AND user_id <> :u"), {"e": e.strip(), "u": user_id}).scalar()
        if other:
            a, b = pair_of(user_id, other)
            n += conn.execute(text("INSERT INTO monitor.declared_ties (user_a, user_b, source, request_id) VALUES (:a, :b, 'form', :r) ON CONFLICT DO NOTHING"),
                              {"a": a, "b": b, "r": request_id}).rowcount
            ensure_candidate(conn, a, b, "P2")
    return n
