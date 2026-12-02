from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException
from pydantic import ValidationError

from app.main import create_app
from app.schemas.profile_details import EducationCreate, EducationUpdate, SkillCreate, SkillUpdate
from app.services import profile_details
from app.services import storage as storage_module
from app.services.storage import FileUploadService


def test_skill_requires_exactly_one_catalog_or_custom_source() -> None:
    with pytest.raises(ValidationError):
        SkillCreate.model_validate({})
    with pytest.raises(ValidationError):
        SkillCreate.model_validate(
            {
                "skill_catalog_id": str(ObjectId()),
                "custom_name_en": "Graphic design",
                "custom_name_bn": "গ্রাফিক ডিজাইন",
            }
        )


def test_skill_rejects_unsafe_links_duplicate_samples_and_moderator_fields() -> None:
    with pytest.raises(ValidationError):
        SkillCreate.model_validate(
            {
                "custom_name_en": "Graphic design",
                "custom_name_bn": "গ্রাফিক ডিজাইন",
                "video_links": ["javascript:alert(1)"],
            }
        )
    sample_id = str(ObjectId())
    with pytest.raises(ValidationError):
        SkillCreate.model_validate(
            {
                "custom_name_en": "Graphic design",
                "custom_name_bn": "গ্রাফিক ডিজাইন",
                "sample_file_ids": [sample_id, sample_id],
            }
        )
    with pytest.raises(ValidationError):
        SkillUpdate.model_validate({"verified": True})


def test_education_year_rules_and_verification_fields() -> None:
    with pytest.raises(ValidationError):
        EducationCreate.model_validate(
            {
                "level": "bachelors",
                "institution": "University",
                "field_of_study": "Design",
                "start_year": 2020,
                "end_year": 2019,
            }
        )
    with pytest.raises(ValidationError):
        EducationUpdate.model_validate({"verification_status": "verified"})


@pytest.mark.asyncio
async def test_skill_limit_is_enforced_before_any_file_or_catalog_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class QueryField:
        def __eq__(self, _value: object) -> object:
            return self

        async def count(self) -> int:
            return 1

    class FakeUserSkill:
        user_id = QueryField()

        @classmethod
        def find(cls, *_filters: object) -> QueryField:
            return QueryField()

    monkeypatch.setattr(profile_details, "UserSkill", FakeUserSkill)
    monkeypatch.setattr(
        profile_details,
        "get_settings",
        lambda: SimpleNamespace(profile_skills_max_per_user=1),
    )
    user = SimpleNamespace(id=ObjectId(), roles=["worker"])
    payload = SkillCreate.model_validate({"skill_catalog_id": str(ObjectId())})

    with pytest.raises(HTTPException) as caught:
        await profile_details.ProfileDetailsService().add_skill(user, payload)  # type: ignore[arg-type]

    assert caught.value.status_code == 409


@pytest.mark.asyncio
async def test_skill_mutation_is_scoped_to_owning_user(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeSkill:
        user_id = "another-user"

        @classmethod
        async def get(cls, _skill_id: ObjectId) -> "FakeSkill":
            return cls()

    monkeypatch.setattr(profile_details, "UserSkill", FakeSkill)
    user = SimpleNamespace(id=ObjectId(), roles=["worker"])

    with pytest.raises(HTTPException) as caught:
        await profile_details.ProfileDetailsService()._get_user_skill(  # type: ignore[arg-type]
            user, str(ObjectId())
        )

    assert caught.value.status_code == 404


def test_profile_detail_routes_and_public_response_contract_are_registered() -> None:
    schema = create_app().openapi()
    paths = schema["paths"]

    assert "/api/v1/users/me/skills" in paths
    assert "/api/v1/users/{user_id}/education" in paths
    assert "/api/v1/users/me/profile/completeness" in paths
    assert "/api/v1/moderation/profile-verifications" in paths
    public_skill = schema["components"]["schemas"]["PublicSkillResponse"]["properties"]
    assert "certificate_file_id" not in public_skill
    public_education = schema["components"]["schemas"]["PublicEducationResponse"]["properties"]
    assert "certificate_file_id" not in public_education


@pytest.mark.asyncio
async def test_skill_sample_upload_accepts_private_pdf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved: list[tuple[str, bytes, str]] = []

    class FakeStorage:
        async def save(self, object_key: str, content: bytes, content_type: str) -> None:
            saved.append((object_key, content, content_type))

    class FakeScanner:
        async def scan(self, _content: bytes) -> None:
            return None

    class FakeUpload:
        filename = "sample.pdf"

        async def read(self, _size: int) -> bytes:
            return b"%PDF-1.7 sample"

    class FakeAsset:
        instance: "FakeAsset | None" = None

        def __init__(self, **values: object) -> None:
            for key, value in values.items():
                setattr(self, key, value)
            self.private = True
            FakeAsset.instance = self

        async def insert(self) -> None:
            return None

    monkeypatch.setattr(storage_module, "FileAsset", FakeAsset)
    user = SimpleNamespace(id=ObjectId())
    service = FileUploadService(FakeStorage(), FakeScanner())  # type: ignore[arg-type]

    asset = await service.upload(user, "skill_sample", FakeUpload())  # type: ignore[arg-type]

    assert asset.purpose == "skill_sample"
    assert asset.content_type == "application/pdf"
    assert saved[0][1:] == (b"%PDF-1.7 sample", "application/pdf")
