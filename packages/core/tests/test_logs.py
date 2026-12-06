import io
import json
import logging
import os

from sluice_core import logs


def run(tmp_path, color="0"):
    buf = io.StringIO()
    os.environ["SLUICE_LOG_COLOR"] = color
    folder = logs.setup("test", stream=buf, directory=str(tmp_path))
    return buf, folder


def test_every_kind_is_written_to_terminal_and_files(tmp_path):
    buf, folder = run(tmp_path)
    log = logs.get_logger("drift")
    log.step("loaded", session="s1")
    log.decision("rule fired", rule="R1", level="mild")
    log.tool("sql_filter", "allowed", tables=2)
    log.model("necessity", "call", attempts=1)
    log.db("written", table="drift_flag")
    log.event("session.closed", "handled")
    log.alert("volume", flags=99)
    log.warn("careful")
    log.error("bad")
    out = buf.getvalue()
    for kind in ("STEP", "DECISION", "TOOL", "MODEL", "DB", "EVENT", "ALERT", "WARNING", "ERROR"):
        assert kind in out
    assert "[drift]" in out and "rule=R1" in out and "tool=sql_filter" in out
    assert "rule fired" in (folder / "test.log").read_text()
    rows = [json.loads(x) for x in (folder / "test.jsonl").read_text().splitlines()]
    d = next(r for r in rows if r["kind"] == "DECISION")
    assert d["component"] == "drift" and d["details"]["rule"] == "R1"


def test_colors_only_when_asked(tmp_path):
    buf, _ = run(tmp_path, color="1")
    logs.get_logger("collusion").decision("flag opened")
    assert "\033[" in buf.getvalue()
    buf2, _ = run(tmp_path, color="0")
    logs.get_logger("collusion").decision("flag opened")
    assert "\033[" not in buf2.getvalue()


def test_sensitive_details_are_redacted_and_long_values_cut(tmp_path):
    buf, folder = run(tmp_path)
    logs.get_logger("api").step("login", password="hunter2", email="a@b.c", question="my secret idea", token="tok123",
                                user_id="u1", note="x" * 500)
    out = buf.getvalue()
    assert "hunter2" not in out and "a@b.c" not in out and "my secret idea" not in out and "tok123" not in out
    assert out.count("[redacted]") == 4 and "user_id=u1" in out and "…" in out
    assert "hunter2" not in (folder / "test.log").read_text()


def test_request_id_is_shown(tmp_path):
    buf, _ = run(tmp_path)
    t = logs.request_id.set("abcdef1234567890")
    try:
        logs.get_logger("api").info("hello")
    finally:
        logs.request_id.reset(t)
    assert "abcdef12" in buf.getvalue()


def test_level_filters_and_files_can_be_switched_off(tmp_path, monkeypatch):
    monkeypatch.setenv("SLUICE_LOG_LEVEL", "WARNING")
    buf, _ = run(tmp_path)
    logs.get_logger("api").step("quiet")
    logs.get_logger("api").warn("loud")
    assert "quiet" not in buf.getvalue() and "loud" in buf.getvalue()
    monkeypatch.setenv("SLUICE_LOG_FILE", "0")
    assert logs.setup("none", stream=io.StringIO(), directory=str(tmp_path / "x")) is None
    assert not (tmp_path / "x").exists()


def teardown_module(module):
    root = logging.getLogger("sluice")
    for h in list(root.handlers):
        root.removeHandler(h)
    root.propagate = True
    os.environ.pop("SLUICE_LOG_COLOR", None)
