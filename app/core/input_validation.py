import re
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator

BANGLADESH_PHONE_RE = re.compile(r"^\+8801[3-9]\d{8}$")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="after")
    @classmethod
    def reject_operator_keys(cls, value: Any) -> Any:
        if isinstance(value, dict):
            for key in value:
                if isinstance(key, str) and (key.startswith("$") or "." in key):
                    raise ValueError("Operator keys are not allowed")
        if isinstance(value, str) and ("\x00" in value):
            raise ValueError("Null bytes are not allowed")
        return value
