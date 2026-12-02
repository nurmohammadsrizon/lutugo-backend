import pytest
from pydantic import ValidationError

from app.core.input_validation import BANGLADESH_PHONE_RE, StrictModel


class Payload(StrictModel):
    phone: str


def test_strict_model_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        Payload(phone="+8801712345678", role="admin")


def test_strict_model_rejects_nosql_operator_keys() -> None:
    with pytest.raises(ValidationError):
        StrictModel.model_validate({"filter": {"$ne": None}})


def test_bangladesh_phone_format() -> None:
    assert BANGLADESH_PHONE_RE.fullmatch("+8801712345678")
