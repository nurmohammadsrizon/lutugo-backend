import pytest
from cryptography.exceptions import InvalidTag
from pydantic import ValidationError

from app.core.security import decrypt_sensitive, encrypt_sensitive
from app.models.profile import UserProfile
from app.schemas.profile import ProfileUpdate


def test_sensitive_encryption_requires_correct_user_context() -> None:
    encrypted = encrypt_sensitive("1234567890", "test-encryption-key", "user-a")

    assert decrypt_sensitive(encrypted, "test-encryption-key", "user-a") == "1234567890"
    with pytest.raises(InvalidTag):
        decrypt_sensitive(encrypted, "test-encryption-key", "user-b")


def test_profile_update_rejects_privileged_fields() -> None:
    with pytest.raises(ValidationError):
        ProfileUpdate(name_en="Worker", roles=["admin"])


def test_profile_point_has_a_geospatial_index() -> None:
    index = next(
        index.document
        for index in UserProfile.Settings.indexes
        if index.document["key"].get("location_point") == "2dsphere"
    )

    assert index["sparse"] is True
