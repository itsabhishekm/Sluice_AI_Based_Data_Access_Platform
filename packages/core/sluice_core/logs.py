"""Platform logger: one place for every log line, in the terminal (color coded) and in files.

Use it like this:

    from sluice_core.logs import get_logger
    log = get_logger("drift")                      # the component name decides the color of the tag
    log.step("session facts loaded", session=sid)  # a step in a process
    log.decision("rule R1 fired", rule="R1", level="mild")   # a decision the system took, with its reason
    log.tool("sql_filter", "query allowed", tables=3)        # a tool or sub-component that was used
    log.model("necessity", "model call", attempts=1)         # a call to a model route
    log.db("rows written", table="drift_flag", n=1)          # a database write or read of note
    log.event("session.closed", "event handled")             # an outbox event
    log.alert("volume check tripped", flags=120)             # something an admin should look at
    log.info / log.warn / log.error / log.exception

Every line has a time, a kind (STEP, DECISION, TOOL ...), a component tag, the request id (when there is one), a message and
key=value details. The terminal gets colors (when it is a terminal, or SLUICE_LOG_COLOR=1; NO_COLOR turns them off). The files get
the same lines without colors (`sluice.log`) and as JSON lines (`sluice.jsonl`).

Privacy: details whose name looks sensitive (password, token, key, email, question, text ...) are replaced with "[redacted]",
long values are cut, and callers are expected to pass ids and counts, never researcher free text.

Settings (environment): SLUICE_LOG_LEVEL (default INFO; DEBUG shows everything), SLUICE_LOG_DIR (default ./logs),
SLUICE_LOG_FILE=0 (no files), SLUICE_LOG_COLOR=1/0, SLUICE_LOG_JSON=1 (the terminal prints JSON lines too).
"""
import contextlib
import contextvars
import json
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = "sluice"

# custom levels (between INFO and WARNING so that INFO level shows them all)
KINDS = {"STEP": 21, "DECISION": 22, "TOOL": 23, "MODEL": 24, "DB": 25, "EVENT": 26, "ALERT": 35}
for _name, _lvl in KINDS.items():
    logging.addLevelName(_lvl, _name)

request_id: contextvars.ContextVar[str] = contextvars.ContextVar("sluice_request_id", default="")

RESET, DIM, BOLD = "\033[0m", "\033[2m", "\033[1m"
KIND_COLOR = {  # the color of the kind word: what sort of line this is
    "DEBUG": "\033[90m", "INFO": "\033[37m", "STEP": "\033[36m", "DECISION": "\033[1;35m", "TOOL": "\033[34m",
    "MODEL": "\033[38;5;208m", "DB": "\033[33m", "EVENT": "\033[32m", "WARNING": "\033[1;33m", "ALERT": "\033[1;97;41m",
    "ERROR": "\033[1;31m", "CRITICAL": "\033[1;97;41m",
}
COMPONENT_COLOR = {  # the color of the [component] tag: where in the platform this line comes from
    "api": "\033[96m", "auth": "\033[95m", "worker": "\033[92m", "scheduler": "\033[92m", "outbox": "\033[92m",
    "drift": "\033[93m", "collusion": "\033[91m", "monitor": "\033[1;91m", "access": "\033[94m", "maps": "\033[94m",
    "views": "\033[36m", "agents": "\033[95m", "gateway": "\033[38;5;208m", "guard": "\033[1;93m", "sql": "\033[96m",
    "profiler": "\033[35m", "retrieval": "\033[1;94m", "admin": "\033[1;96m", "copilot": "\033[1;95m", "vectors": "\033[32m", "db": "\033[33m",
}
SENSITIVE = ("password", "passwd", "secret", "token", "apikey", "api_key", "key", "authorization", "cookie", "email",
             "question", "text", "message", "answer", "prompt", "ip", "content")
MAX_VALUE = 160
_KINDS_BY_LEVEL = {v: k for k, v in KINDS.items()}


def _clean(key: str, value) -> str:
    low = key.lower()
    if any(low == s or low.endswith("_" + s) or low.startswith(s + "_") for s in SENSITIVE) and not low.endswith("_count"):
        return "[redacted]"
    if isinstance(value, float):
        text = f"{value:.4g}"
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
        text = "[" + ",".join(str(x) for x in items[:8]) + (f",+{len(items) - 8}" if len(items) > 8 else "") + "]"
    elif isinstance(value, dict):
        text = "{" + ",".join(f"{k}={v}" for k, v in list(value.items())[:8]) + "}"
    else:
        text = str(value)
    text = text.replace("\n", " ")
    return text if len(text) <= MAX_VALUE else text[:MAX_VALUE] + "…"


def _details(record: logging.LogRecord) -> dict:
    return getattr(record, "sluice_details", {}) or {}


def _kind(record: logging.LogRecord) -> str:
    return _KINDS_BY_LEVEL.get(record.levelno) or record.levelname


def _component(record: logging.LogRecord) -> str:
    return record.name.removeprefix(ROOT + ".") if record.name.startswith(ROOT + ".") else record.name


class TextFormatter(logging.Formatter):
    def __init__(self, color: bool):
        super().__init__()
        self.color = color

    def format(self, record: logging.LogRecord) -> str:
        kind, comp = _kind(record), _component(record)
        when = self.formatTime(record, "%H:%M:%S") + f".{int(record.msecs):03d}"
        rid = request_id.get()
        details = " ".join(f"{k}={v}" for k, v in _details(record).items())
        msg = record.getMessage()
        if self.color:
            kc, cc = KIND_COLOR.get(kind, ""), COMPONENT_COLOR.get(comp.split(".")[0], "\033[37m")
            line = (f"{DIM}{when}{RESET} {kc}{kind:<8}{RESET} {cc}[{comp}]{RESET}"
                    + (f" {DIM}{rid[:8]}{RESET}" if rid else "") + f" {BOLD if kind in ('DECISION', 'ALERT') else ''}{msg}{RESET}"
                    + (f" {DIM}{details}{RESET}" if details else ""))
        else:
            line = f"{self.formatTime(record, '%Y-%m-%d %H:%M:%S')}.{int(record.msecs):03d} {kind:<8} [{comp}]" \
                   + (f" {rid[:8]}" if rid else "") + f" {msg}" + (f" | {details}" if details else "")
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S") + f".{int(record.msecs):03d}", "kind": _kind(record),
               "component": _component(record), "request_id": request_id.get() or None, "message": record.getMessage(),
               "details": _details(record)}
        if record.exc_info:
            out["exception"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


class PlatformLogger:
    def __init__(self, component: str):
        self.component = component
        self._log = logging.getLogger(f"{ROOT}.{component}")

    def _emit(self, level: int, msg: str, details: dict, exc_info=None) -> None:
        if self._log.isEnabledFor(level):
            self._log.log(level, msg, extra={"sluice_details": {k: _clean(k, v) for k, v in details.items()}}, exc_info=exc_info)

    def debug(self, msg, **kv): self._emit(logging.DEBUG, msg, kv)
    def info(self, msg, **kv): self._emit(logging.INFO, msg, kv)
    def warn(self, msg, **kv): self._emit(logging.WARNING, msg, kv)
    def error(self, msg, **kv): self._emit(logging.ERROR, msg, kv)
    def exception(self, msg, **kv): self._emit(logging.ERROR, msg, kv, exc_info=sys.exc_info())
    def step(self, msg, **kv): self._emit(KINDS["STEP"], msg, kv)
    def decision(self, msg, **kv): self._emit(KINDS["DECISION"], msg, kv)
    def alert(self, msg, **kv): self._emit(KINDS["ALERT"], msg, kv)
    def tool(self, name, msg, **kv): self._emit(KINDS["TOOL"], msg, {"tool": name, **kv})
    def model(self, route, msg, **kv): self._emit(KINDS["MODEL"], msg, {"route": route, **kv})
    def db(self, msg, **kv): self._emit(KINDS["DB"], msg, kv)
    def event(self, topic, msg, **kv): self._emit(KINDS["EVENT"], msg, {"topic": topic, **kv})

    @contextlib.contextmanager
    def timed(self, msg, **kv):
        """Log '<msg>: start', then '<msg>: done' with the milliseconds taken (or an ERROR line with them if it raised). A hung step
        shows as a start with no matching done, which is exactly what you want when something stops moving."""
        t0 = time.perf_counter()
        self._emit(KINDS["STEP"], f"{msg}: start", kv)
        try:
            yield
        except BaseException:
            self._emit(logging.ERROR, f"{msg}: FAILED", {**kv, "ms": round((time.perf_counter() - t0) * 1000)}, exc_info=sys.exc_info())
            raise
        self._emit(KINDS["STEP"], f"{msg}: done", {**kv, "ms": round((time.perf_counter() - t0) * 1000)})


def get_logger(component: str) -> PlatformLogger:
    return PlatformLogger(component)


def _color_wanted(stream) -> bool:
    flag = os.environ.get("SLUICE_LOG_COLOR")
    if flag is not None:
        return flag == "1"
    if os.environ.get("NO_COLOR"):
        return False
    return bool(getattr(stream, "isatty", lambda: False)())


def setup(service: str = "sluice", stream=None, directory: str | None = None) -> Path | None:
    """Attach the terminal handler and the two file handlers to the `sluice` logger. Safe to call more than once.
    Returns the log directory, or None when files are switched off."""
    root = logging.getLogger(ROOT)
    for h in list(root.handlers):
        if getattr(h, "_sluice", False):
            root.removeHandler(h)
    level = os.environ.get("SLUICE_LOG_LEVEL", "INFO").upper()
    root.setLevel(getattr(logging, level, logging.INFO))
    root.propagate = False
    stream = stream or sys.stderr
    console = logging.StreamHandler(stream)
    console.setFormatter(JsonFormatter() if os.environ.get("SLUICE_LOG_JSON") == "1" else TextFormatter(_color_wanted(stream)))
    console._sluice = True  # type: ignore[attr-defined]
    root.addHandler(console)
    folder = None
    if os.environ.get("SLUICE_LOG_FILE", "1") != "0":
        folder = Path(directory or os.environ.get("SLUICE_LOG_DIR", "logs"))
        folder.mkdir(parents=True, exist_ok=True)
        for name, fmt in ((f"{service}.log", TextFormatter(False)), (f"{service}.jsonl", JsonFormatter())):
            fh = RotatingFileHandler(folder / name, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
            fh.setFormatter(fmt)
            fh._sluice = True  # type: ignore[attr-defined]
            root.addHandler(fh)
    get_logger("core").info("logging started", service=service, level=level, dir=str(folder) if folder else "off")
    return folder
