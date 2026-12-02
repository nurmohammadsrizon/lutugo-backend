from pydantic import Field

from app.core.input_validation import StrictModel


class AccountDeletionRequest(StrictModel):
    current_password: str = Field(min_length=1, max_length=128)
