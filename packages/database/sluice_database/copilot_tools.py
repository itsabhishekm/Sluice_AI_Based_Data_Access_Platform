"""The admin copilot's read-only tools (collusion design 8). All four are scoped to one group, and the group comes from the run
context, never from an argument. Responses carry aliases (member-1, member-2 ...), evidence ids and counts: never plain-text relay
terms, reply text, raw identifiers or transcripts (8.3)."""
import hashlib
import json
from uuid import UUID

from sluice_core.logs import get_logger
from sqlalchemy import Connection, text

from .collusion import member_summaries

log = get_logger("copilot")
ARGS = {"get_group": set(), "get_pair_evidence": {"member_a", "member_b"}, "get_member_map": {"member"}, "get_footprint": {"table"}}
TOOLS = {
    "get_group": "The group's flag, level, rules, members (as member-1, member-2 ...), numbered evidence and explanation. No arguments.",
    "get_pair_evidence": "Evidence rows between two members: family, strength, a count of terms. Arguments: member_a, member_b (aliases).",
    "get_member_map": "One member's declared domain summary, core topics and intended outputs. Argument: member (alias).",
    "get_footprint": "The footprint ledger for this group, optionally for one table: union size, S, P, R, band, member bands, volume ratio, breach. Argument: table (optional).",
}


def group_of_flag(conn: Connection, flag_id: UUID) -> UUID | None:
    return conn.execute(text("SELECT group_id FROM monitor.collusion_flags WHERE flag_id = :f"), {"f": flag_id}).scalar()


class GroupTools:
    def __init__(self, conn: Connection, group_id: UUID):
        self.conn, self.group_id = conn, group_id
        self.members = [r[0] for r in conn.execute(text("SELECT user_id FROM monitor.collusion_group_members WHERE group_id = :g ORDER BY user_id"), {"g": group_id})]
        self.alias = {f"member-{i + 1}": u for i, u in enumerate(self.members)}
        self.calls = 0

    def evidence_ids(self, result: dict) -> set[str]:
        return {e["id"] for e in result.get("evidence", []) if "id" in e}

    def _bad(self, why: str) -> dict:
        return {"ok": False, "code": "invalid_argument", "message": why}

    def call(self, name: str, args: dict) -> dict:
        """Strict arguments: an unknown tool, an unknown argument or an argument that names someone outside the group is refused."""
        self.calls += 1
        if name not in ARGS:
            return self._bad(f"unknown tool {name!r}")
        if "group_id" in args:
            log.decision("copilot tool call refused: it named a group (the group comes from the run context)", tool=name)
            return self._bad("group_id is not an argument; the group is fixed for this run")
        if set(args) - ARGS[name]:
            return self._bad(f"unexpected arguments {sorted(set(args) - ARGS[name])}")
        log.tool(name, "copilot tool call", group=str(self.group_id)[:8], n=self.calls)
        try:
            return {"ok": True, **getattr(self, "_" + name)(**args)}
        except KeyError as e:
            log.decision("copilot tool call refused: not a member of this group", tool=name)
            return self._bad(f"{e.args[0]} is not a member of this group")

    def _user(self, alias: str) -> UUID:
        return self.alias[alias]

    def _get_group(self) -> dict:
        row = self.conn.execute(text("SELECT flag_id, status, level, rule_ids, evidence, explanation FROM monitor.collusion_flags WHERE group_id = :g ORDER BY opened_at DESC LIMIT 1"),
                                {"g": self.group_id}).first()
        if row is None:
            return {"flag": None, "members": list(self.alias)}
        evidence = [{"id": e.get("id"), "kind": e.get("kind"), "text": e.get("text")} for e in row[4]]
        return {"flag": {"status": row[1], "level": row[2], "rules": row[3]}, "members": list(self.alias), "evidence": evidence, "explanation": row[5]}

    def _get_pair_evidence(self, member_a: str, member_b: str) -> dict:
        a, b = sorted((self._user(member_a), self._user(member_b)), key=str)
        out = []
        for fam, strength, d, at in self.conn.execute(text("SELECT family, strength, detail, created_at FROM monitor.pair_evidence WHERE user_a = :a AND user_b = :b ORDER BY created_at"), {"a": a, "b": b}):
            out.append({"family": fam, "strength": strength, "at": at.isoformat(), "term_count": len(d.get("terms", [])), "session_count": len(d.get("sessions", [])),
                        "table": d.get("table"), "kind": d.get("kind"), "similarity": d.get("similarity")})
        return {"pair": [member_a, member_b], "evidence": out, "evidence_note": "ids here are rows, not citable; cite ids from get_group"}

    def _get_member_map(self, member: str) -> dict:
        user = self._user(member)
        summary = member_summaries(self.conn, [user])[0]
        return {"member": member, "domain_summary": summary["domain_summary"], "core_topics": summary["core_topics"], "intended_outputs": summary["intended_outputs"]}

    def _get_footprint(self, table: str | None = None) -> dict:
        rows = self.conn.execute(text(
            "SELECT t.name, f.window_end, jsonb_array_length(f.union_cells), f.s_value, f.p_value, f.r_value, f.threat, f.band, f.member_bands, f.volume_ratio, f.breach "
            "FROM monitor.group_footprints f JOIN catalog.catalog_tables t USING (table_id) WHERE f.group_id = :g AND (CAST(:t AS text) IS NULL OR t.name = :t) "
            "ORDER BY f.window_end DESC LIMIT 20"), {"g": self.group_id, "t": table}).all()
        alias_of = {str(u): a for a, u in self.alias.items()}
        return {"footprints": [{"table": r[0], "at": r[1].isoformat(), "union_size": r[2], "S": r[3], "P": r[4], "R": r[5], "threat": r[6], "band": r[7],
                                "member_bands": {alias_of.get(k, "?"): v for k, v in r[8].items()}, "volume_ratio": float(r[9]) if r[9] is not None else None, "breach": r[10]} for r in rows]}


def log_run(conn: Connection, admin_id: UUID, question: str, calls: list[dict], status: str, answer: dict | None) -> None:
    """Every copilot run is written to agent_runs (8.3): who asked, which tools it called, how it ended. The question is stored as a hash."""
    conn.execute(text("INSERT INTO platform.agent_runs (user_id, actor_role, agent, model, prompt_name, prompt_version, input_hash, output, loop_count, status) "
                      "VALUES (:u, 'admin', 'collusion_copilot', 'copilot', 'cc', '1', :h, CAST(:o AS jsonb), :n, :s)"),
                 {"u": admin_id, "h": hashlib.sha256(question.encode()).hexdigest(), "o": json.dumps({"calls": calls, "answer": answer}, default=str), "n": len(calls), "s": status})
