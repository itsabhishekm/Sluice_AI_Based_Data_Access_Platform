import json

from pydantic import BaseModel
from sluice_ai_gateway import LLMGateway
from sluice_core.errors import SluiceError


def call[T: BaseModel](gateway: LLMGateway, route: str, system: str, payload: dict, model: type[T], validate=None) -> T:
    """Every agent model call goes through here, and from here through the LLM gateway."""
    messages = [{"role": "system", "content": system + " Reply with JSON only."},
                {"role": "user", "content": json.dumps(payload, default=str)}]
    def checked(out):
        if validate is None:
            return
        try:
            validate(out)
        except SluiceError as e:   # a rule failure becomes feedback for the model's one retry
            raise ValueError(f"{e.code}: {e.message}") from e
    return gateway.generate(route, messages, model, validate=checked).parsed  # type: ignore[return-value]
