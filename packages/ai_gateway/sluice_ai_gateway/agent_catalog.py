"""Agent gateway: the sub-agent catalog per role. The planner reads allowed_agents(role); its output is checked against it."""
from dataclasses import dataclass
from pathlib import Path

import yaml


class CatalogError(ValueError):
    pass


@dataclass(frozen=True)
class AgentCatalog:
    agents: dict[str, dict]  # name -> {"roles": [...], "tools": [...], "description": str}

    def allowed_agents(self, role: str) -> list[str]:
        return sorted(n for n, a in self.agents.items() if role in a["roles"])

    def check_plan(self, role: str, sub_agents: list[str]) -> None:
        """Raise when a planner output names an agent the role may not use."""
        bad = [a for a in sub_agents if a not in self.allowed_agents(role)]
        if bad:
            raise ValueError(f"agents not allowed for role {role!r}: {bad}")


def load_catalog(path: str | Path) -> AgentCatalog:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    agents = data.get("agents")
    if not agents:
        raise CatalogError("agent catalog has no agents")
    for name, a in agents.items():
        if not a.get("roles"):
            raise CatalogError(f"agent {name!r} has no roles")
        unknown = set(a["roles"]) - {"visitor", "researcher", "admin"}
        if unknown:
            raise CatalogError(f"agent {name!r} has unknown roles {sorted(unknown)}")
    return AgentCatalog(agents)
