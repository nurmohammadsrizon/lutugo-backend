import re
import unicodedata
from datetime import UTC, datetime
from typing import Any, TypeVar

import bleach  # type: ignore[import-untyped]
from bson import ObjectId
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.core.config import get_settings
from app.models.audit import AuditEvent
from app.models.category import Category
from app.models.file import FileAsset
from app.models.profile import UserProfile
from app.models.profile_details import (
    EducationEntry,
    SkillCatalog,
    SkillSuggestion,
    TrainingEntry,
    UserSkill,
)
from app.models.user import User
from app.schemas.profile_details import (
    EducationCreate,
    EducationUpdate,
    ProfileVerificationQueueItem,
    PublicSkillResponse,
    SkillCatalogCreate,
    SkillCatalogUpdate,
    SkillCreate,
    SkillResponse,
    SkillSuggestionDecision,
    SkillSuggestionResponse,
    SkillUpdate,
    TrainingCreate,
    TrainingUpdate,
    VerificationDecision,
)

ProfileEntry = TypeVar("ProfileEntry", EducationEntry, TrainingEntry)


class ProfileDetailsService:
    async def list_catalog(
        self, query: str | None, category_slug: str | None, limit: int
    ) -> list[SkillCatalog]:
        filters: dict[str, Any] = {"active": True}
        if category_slug:
            filters["category_slug"] = category_slug
        if query:
            escaped = re.escape(query.strip())
            filters["$or"] = [
                {"name_en": {"$regex": escaped, "$options": "i"}},
                {"name_bn": {"$regex": escaped, "$options": "i"}},
                {"synonyms": {"$regex": escaped, "$options": "i"}},
            ]
        return await SkillCatalog.find(filters).sort("name_en").limit(limit).to_list()

    async def create_catalog_skill(
        self, actor: User, payload: SkillCatalogCreate
    ) -> SkillCatalog:
        await self._validate_category(payload.category_slug)
        item = SkillCatalog(
            **payload.model_dump(),
            created_by=str(actor.id),
        )
        try:
            await item.insert()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="Skill slug already exists") from exc
        await self._audit(actor, "skill_catalog_created", {"skill_id": str(item.id)})
        return item

    async def update_catalog_skill(
        self, actor: User, skill_id: str, payload: SkillCatalogUpdate
    ) -> SkillCatalog:
        item = await self._get_catalog_by_id(skill_id)
        values = payload.model_dump(exclude_unset=True)
        await self._validate_category(values.get("category_slug"))
        for key, value in values.items():
            setattr(item, key, value)
        item.updated_at = datetime.now(UTC)
        await item.save()
        await self._audit(actor, "skill_catalog_updated", {"skill_id": skill_id})
        return item

    async def deactivate_catalog_skill(self, actor: User, skill_id: str) -> None:
        item = await self._get_catalog_by_id(skill_id)
        item.active = False
        item.updated_at = datetime.now(UTC)
        await item.save()
        await self._audit(actor, "skill_catalog_deactivated", {"skill_id": skill_id})

    async def add_skill(self, user: User, payload: SkillCreate) -> UserSkill:
        self._require_worker(user)
        user_id = str(user.id)
        current_count = await UserSkill.find(UserSkill.user_id == user_id).count()
        if current_count >= get_settings().profile_skills_max_per_user:
            raise HTTPException(status_code=409, detail="Skill limit reached")

        if payload.featured:
            await self._ensure_featured_capacity(user_id)

        common = {
            "user_id": user_id,
            "proficiency": payload.proficiency,
            "years_experience": payload.years_experience,
            "rate_poisha": payload.rate_poisha,
            "description": self._clean(payload.description),
            "sample_file_ids": payload.sample_file_ids,
            "video_links": payload.video_links,
            "certificate_file_id": payload.certificate_file_id,
            "featured": payload.featured,
            "display_order": current_count,
        }
        await self._validate_skill_files(user_id, payload.sample_file_ids, payload.certificate_file_id)

        if payload.skill_catalog_id:
            catalog = await self._get_catalog_by_id(payload.skill_catalog_id, active_only=True)
            normalized = self._normalize_name(catalog.name_en)
            skill = UserSkill(
                **common,
                skill_catalog_id=str(catalog.id),
                normalized_name=normalized,
                category_slug=catalog.category_slug,
                status="approved",
            )
        else:
            name_en = self._clean(payload.custom_name_en or "")
            name_bn = self._clean(payload.custom_name_bn or "")
            normalized = self._normalize_name(name_en)
            suggestion = await self._find_suggestion(normalized)
            if suggestion is None:
                try:
                    suggestion = SkillSuggestion(
                        name_en=name_en,
                        name_bn=name_bn,
                        normalized_name=normalized,
                        submitted_by=user_id,
                    )
                    await suggestion.insert()
                except DuplicateKeyError:
                    suggestion = await self._find_suggestion(normalized)
                    if suggestion is None:
                        raise
            if suggestion.status == "rejected":
                raise HTTPException(status_code=409, detail="This skill suggestion was rejected")
            resolved_catalog = (
                await self._catalog_for_name(normalized)
                if suggestion.status == "approved"
                else None
            )
            if suggestion.status == "approved" and resolved_catalog is None:
                raise HTTPException(
                    status_code=409,
                    detail="The approved skill is no longer available in the catalog",
                )
            skill = UserSkill(
                **common,
                skill_catalog_id=str(resolved_catalog.id) if resolved_catalog else None,
                custom_name_en=None if resolved_catalog else name_en,
                custom_name_bn=None if resolved_catalog else name_bn,
                normalized_name=normalized,
                category_slug=(
                    resolved_catalog.category_slug if resolved_catalog else suggestion.category_slug
                ),
                status="approved" if resolved_catalog else "pending",
            )

        try:
            await skill.insert()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="Skill is already on your profile") from exc
        if skill.status == "approved":
            await self.sync_legacy_skills(user_id)
        return skill

    async def update_skill(
        self, user: User, skill_id: str, payload: SkillUpdate
    ) -> UserSkill:
        skill = await self._get_user_skill(user, skill_id)
        values = payload.model_dump(exclude_unset=True)
        if "featured" in values and values["featured"] and not skill.featured:
            await self._ensure_featured_capacity(str(user.id))
        if "sample_file_ids" in values or "certificate_file_id" in values:
            await self._validate_skill_files(
                str(user.id),
                values.get("sample_file_ids", skill.sample_file_ids),
                values.get("certificate_file_id", skill.certificate_file_id),
            )
        for key, value in values.items():
            setattr(skill, key, value)
        skill.description = self._clean(skill.description)
        skill.verified = False
        skill.verification_status = "pending"
        skill.updated_at = datetime.now(UTC)
        await skill.save()
        return skill

    async def remove_skill(self, user: User, skill_id: str) -> None:
        skill = await self._get_user_skill(user, skill_id)
        user_id = str(user.id)
        await skill.delete()
        if skill.status == "approved":
            await self.sync_legacy_skills(user_id)

    async def reorder_skills(self, user: User, skill_ids: list[str]) -> None:
        if len(set(skill_ids)) != len(skill_ids) or any(not ObjectId.is_valid(item) for item in skill_ids):
            raise HTTPException(status_code=422, detail="Skill order must contain unique valid IDs")
        skills = await UserSkill.find(UserSkill.user_id == str(user.id)).to_list()
        if {str(item.id) for item in skills} != set(skill_ids):
            raise HTTPException(status_code=422, detail="Include every profile skill exactly once")
        by_id = {str(item.id): item for item in skills}
        now = datetime.now(UTC)
        for order, skill_id in enumerate(skill_ids):
            by_id[skill_id].display_order = order
            by_id[skill_id].updated_at = now
        for skill in skills:
            await skill.save()

    async def list_my_skills(self, user: User) -> list[SkillResponse]:
        skills = await UserSkill.find(UserSkill.user_id == str(user.id)).sort(
            "display_order"
        ).to_list()
        return await self._skill_responses(skills)

    async def list_public_skills(
        self, user_id: str, requester: User | None
    ) -> list[PublicSkillResponse]:
        await self._check_public_profile(user_id, requester)
        skills = await UserSkill.find(
            {"user_id": user_id, "status": "approved"}
        ).sort("display_order").to_list()
        responses = await self._skill_responses(skills)
        return [
            PublicSkillResponse(
                id=item.id,
                name_en=item.name_en,
                name_bn=item.name_bn,
                category_slug=item.category_slug,
                proficiency=item.proficiency,
                years_experience=item.years_experience,
                rate_poisha=item.rate_poisha,
                description=item.description,
                sample_file_ids=item.sample_file_ids,
                video_links=item.video_links,
                verified=item.verified,
                featured=item.featured,
                display_order=item.display_order,
            )
            for item in responses
            if item.status == "approved"
        ]

    async def pending_suggestions(self) -> list[SkillSuggestionResponse]:
        suggestions = await SkillSuggestion.find(
            SkillSuggestion.status == "pending"
        ).sort("created_at").limit(100).to_list()
        return [
            SkillSuggestionResponse(
                id=str(item.id),
                name_en=item.name_en,
                name_bn=item.name_bn,
                category_slug=item.category_slug,
                submitted_by=item.submitted_by,
                status=item.status,
                created_at=item.created_at,
            )
            for item in suggestions
        ]

    async def pending_profile_verifications(self) -> list[ProfileVerificationQueueItem]:
        education = await EducationEntry.find(
            EducationEntry.verification_status == "pending"
        ).sort("created_at").limit(100).to_list()
        training = await TrainingEntry.find(
            TrainingEntry.verification_status == "pending"
        ).sort("created_at").limit(100).to_list()
        skills = await UserSkill.find(
            {"status": "approved", "verification_status": "pending"}
        ).sort("created_at").limit(100).to_list()
        skill_responses = await self._skill_responses(skills)
        items = [
            ProfileVerificationQueueItem(
                entry_type="education",
                entry_id=str(item.id),
                user_id=item.user_id,
                label=f"{item.field_of_study} - {item.institution}",
                verification_status="pending",
                has_certificate=bool(item.certificate_file_id),
                created_at=item.created_at,
            )
            for item in education
        ]
        items.extend(
            ProfileVerificationQueueItem(
                entry_type="training",
                entry_id=str(item.id),
                user_id=item.user_id,
                label=f"{item.name} - {item.provider}",
                verification_status="pending",
                has_certificate=bool(item.certificate_file_id),
                created_at=item.created_at,
            )
            for item in training
        )
        items.extend(
            ProfileVerificationQueueItem(
                entry_type="skill",
                entry_id=skill.id,
                user_id=raw.user_id,
                label=skill.name_en,
                verification_status="pending",
                has_certificate=bool(raw.certificate_file_id),
                created_at=raw.created_at,
            )
            for raw, skill in zip(skills, skill_responses, strict=True)
        )
        return sorted(items, key=lambda item: item.created_at)[:100]

    async def decide_skill_suggestion(
        self,
        reviewer: User,
        suggestion_id: str,
        payload: SkillSuggestionDecision,
    ) -> None:
        suggestion = await self._get_suggestion(suggestion_id)
        if suggestion.status != "pending":
            raise HTTPException(status_code=409, detail="Skill suggestion was already reviewed")
        category_slug = payload.category_slug or suggestion.category_slug
        await self._validate_category(category_slug)
        now = datetime.now(UTC)
        if payload.decision == "approved":
            catalog = await self._catalog_for_name(suggestion.normalized_name)
            if catalog is None:
                slug = self._slugify(suggestion.name_en)
                if await SkillCatalog.find_one(SkillCatalog.slug == slug):
                    raise HTTPException(
                        status_code=409,
                        detail="A catalog skill uses this slug; edit the catalog before approving",
                    )
                catalog = SkillCatalog(
                    slug=slug,
                    name_en=suggestion.name_en,
                    name_bn=suggestion.name_bn,
                    category_slug=category_slug,
                    created_by=str(reviewer.id),
                )
                await catalog.insert()
            await UserSkill.find(
                UserSkill.normalized_name == suggestion.normalized_name,
                UserSkill.status == "pending",
            ).update(
                {
                    "$set": {
                        "skill_catalog_id": str(catalog.id),
                        "custom_name_en": None,
                        "custom_name_bn": None,
                        "category_slug": catalog.category_slug,
                        "status": "approved",
                        "updated_at": now,
                    }
                }
            )
            pending_users = await UserSkill.get_pymongo_collection().distinct(
                "user_id",
                {"normalized_name": suggestion.normalized_name, "status": "approved"},
            )
            for user_id in pending_users:
                await self.sync_legacy_skills(str(user_id))
        else:
            await UserSkill.find(
                UserSkill.normalized_name == suggestion.normalized_name,
                UserSkill.status == "pending",
            ).update(
                {
                    "$set": {
                        "status": "rejected",
                        "updated_at": now,
                    }
                }
            )
        suggestion.status = payload.decision
        suggestion.category_slug = category_slug
        suggestion.reviewed_by = str(reviewer.id)
        suggestion.review_note = self._clean(payload.note)
        suggestion.reviewed_at = now
        await suggestion.save()
        await self._audit(
            reviewer,
            f"skill_suggestion_{payload.decision}",
            {"suggestion_id": suggestion_id},
        )

    async def review_skill(
        self, reviewer: User, skill_id: str, payload: VerificationDecision
    ) -> None:
        if not ObjectId.is_valid(skill_id):
            raise HTTPException(status_code=404, detail="Skill not found")
        skill = await UserSkill.get(ObjectId(skill_id))
        if skill is None or skill.status != "approved":
            raise HTTPException(status_code=404, detail="Approved skill not found")
        if skill.verification_status != "pending":
            raise HTTPException(status_code=409, detail="Skill verification was already reviewed")
        skill.verified = payload.decision == "verified"
        skill.verification_status = payload.decision
        skill.updated_at = datetime.now(UTC)
        await skill.save()
        await self._audit(
            reviewer,
            f"user_skill_{payload.decision}",
            {"skill_id": skill_id, "user_id": skill.user_id, "note": self._clean(payload.note)},
        )

    async def create_education(self, user: User, payload: EducationCreate) -> EducationEntry:
        self._require_worker(user)
        await self._check_entry_limit(EducationEntry, str(user.id), "education_entries_max_per_user")
        await self._validate_certificate(str(user.id), payload.certificate_file_id)
        values = payload.model_dump()
        values["institution"] = self._clean(values["institution"])
        values["field_of_study"] = self._clean(values["field_of_study"])
        values["description"] = self._clean(values["description"])
        entry = EducationEntry(user_id=str(user.id), **values)
        await entry.insert()
        return entry

    async def update_education(
        self, user: User, entry_id: str, payload: EducationUpdate
    ) -> EducationEntry:
        entry = await self._get_owned_entry(EducationEntry, user, entry_id)
        values = payload.model_dump(exclude_unset=True)
        merged = {
            "level": entry.level,
            "institution": entry.institution,
            "field_of_study": entry.field_of_study,
            "start_year": entry.start_year,
            "end_year": entry.end_year,
            "ongoing": entry.ongoing,
            "result": entry.result,
            "description": entry.description,
            "visibility": entry.visibility,
            "certificate_file_id": entry.certificate_file_id,
            **values,
        }
        validated = EducationCreate.model_validate(merged)
        await self._validate_certificate(str(user.id), validated.certificate_file_id)
        for key, value in validated.model_dump().items():
            setattr(entry, key, value)
        entry.institution = self._clean(entry.institution)
        entry.field_of_study = self._clean(entry.field_of_study)
        entry.description = self._clean(entry.description)
        self._reset_verification(entry)
        await entry.save()
        return entry

    async def remove_education(self, user: User, entry_id: str) -> None:
        entry = await self._get_owned_entry(EducationEntry, user, entry_id)
        await entry.delete()

    async def create_training(self, user: User, payload: TrainingCreate) -> TrainingEntry:
        self._require_worker(user)
        await self._check_entry_limit(TrainingEntry, str(user.id), "training_entries_max_per_user")
        await self._validate_certificate(str(user.id), payload.certificate_file_id)
        values = payload.model_dump()
        values["name"] = self._clean(values["name"])
        values["provider"] = self._clean(values["provider"])
        values["description"] = self._clean(values["description"])
        entry = TrainingEntry(user_id=str(user.id), **values)
        await entry.insert()
        return entry

    async def update_training(
        self, user: User, entry_id: str, payload: TrainingUpdate
    ) -> TrainingEntry:
        entry = await self._get_owned_entry(TrainingEntry, user, entry_id)
        merged = {
            "name": entry.name,
            "provider": entry.provider,
            "completion_year": entry.completion_year,
            "credential_id": entry.credential_id,
            "credential_url": entry.credential_url,
            "description": entry.description,
            "visibility": entry.visibility,
            "certificate_file_id": entry.certificate_file_id,
            **payload.model_dump(exclude_unset=True),
        }
        validated = TrainingCreate.model_validate(merged)
        await self._validate_certificate(str(user.id), validated.certificate_file_id)
        values = validated.model_dump()
        values["name"] = self._clean(values["name"])
        values["provider"] = self._clean(values["provider"])
        values["description"] = self._clean(values["description"])
        for key, value in values.items():
            setattr(entry, key, value)
        self._reset_verification(entry)
        await entry.save()
        return entry

    async def remove_training(self, user: User, entry_id: str) -> None:
        entry = await self._get_owned_entry(TrainingEntry, user, entry_id)
        await entry.delete()

    async def list_my_education(self, user: User) -> tuple[list[EducationEntry], list[TrainingEntry]]:
        user_id = str(user.id)
        education = await EducationEntry.find(EducationEntry.user_id == user_id).sort(
            "-start_year"
        ).to_list()
        training = await TrainingEntry.find(TrainingEntry.user_id == user_id).sort(
            "-completion_year"
        ).to_list()
        return education, training

    async def list_public_education(
        self, user_id: str, requester: User | None
    ) -> tuple[list[EducationEntry], list[TrainingEntry]]:
        await self._check_public_profile(user_id, requester)
        viewer_is_owner = requester is not None and str(requester.id) == user_id
        can_view_clients = viewer_is_owner or (
            requester is not None and "client" in requester.roles
        )
        allowed_visibility = ["public"]
        if can_view_clients:
            allowed_visibility.append("clients_only")
        education_query: dict[str, Any] = {
            "user_id": user_id,
            "visibility": {"$in": allowed_visibility},
        }
        training_query = dict(education_query)
        education = await EducationEntry.find(education_query).sort("-start_year").to_list()
        training = await TrainingEntry.find(training_query).sort("-completion_year").to_list()
        return education, training

    async def review_education(
        self, reviewer: User, entry_id: str, payload: VerificationDecision
    ) -> EducationEntry:
        entry = await self._review_entry(EducationEntry, reviewer, entry_id, payload)
        return entry

    async def review_training(
        self, reviewer: User, entry_id: str, payload: VerificationDecision
    ) -> TrainingEntry:
        entry = await self._review_entry(TrainingEntry, reviewer, entry_id, payload)
        return entry

    async def get_certificate_for_review(
        self, reviewer: User, entry_type: str, entry_id: str
    ) -> FileAsset:
        model = {
            "education": EducationEntry,
            "training": TrainingEntry,
            "skill": UserSkill,
        }.get(entry_type)
        if model is None or not ObjectId.is_valid(entry_id):
            raise HTTPException(status_code=404, detail="Profile certificate not found")
        entry = await model.get(ObjectId(entry_id))
        if (
            entry is None
            or not entry.certificate_file_id
            or not ObjectId.is_valid(entry.certificate_file_id)
        ):
            raise HTTPException(status_code=404, detail="Profile certificate not found")
        asset = await FileAsset.get(ObjectId(entry.certificate_file_id))
        if (
            asset is None
            or asset.owner_id != entry.user_id
            or asset.purpose != "profile_document"
            or not asset.private
        ):
            raise HTTPException(status_code=404, detail="Profile certificate not found")
        await self._audit(
            reviewer,
            "profile_certificate_accessed",
            {"entry_type": entry_type, "entry_id": entry_id, "user_id": entry.user_id},
        )
        return asset

    async def profile_completeness(self, user: User) -> dict[str, Any]:
        profile = await UserProfile.find_one(UserProfile.user_id == str(user.id))
        profile = profile or UserProfile(user_id=str(user.id))
        completed: list[str] = []
        if profile.name_en.strip() or profile.name_bn.strip():
            completed.append("name")
        if profile.bio_en.strip() or profile.bio_bn.strip():
            completed.append("biography")
        if profile.photo_key:
            completed.append("photo")
        if profile.languages:
            completed.append("languages")
        if profile.division_code or profile.district_code or profile.upazila_code:
            completed.append("location")
        if profile.experience_years > 0:
            completed.append("experience")
        if await UserSkill.find(
            UserSkill.user_id == str(user.id),
            UserSkill.status == "approved",
        ).count():
            completed.append("skills")
        if (
            await EducationEntry.find(EducationEntry.user_id == str(user.id)).count()
            or await TrainingEntry.find(TrainingEntry.user_id == str(user.id)).count()
        ):
            completed.append("education")
        if profile.portfolio:
            completed.append("portfolio")
        sections = [
            "name",
            "biography",
            "photo",
            "languages",
            "location",
            "experience",
            "skills",
            "education",
            "portfolio",
        ]
        return {
            "score": round(len(completed) * 100 / len(sections)),
            "completed_sections": completed,
            "missing_sections": [section for section in sections if section not in completed],
        }

    async def _skill_responses(self, skills: list[UserSkill]) -> list[SkillResponse]:
        catalog_ids = [
            ObjectId(item.skill_catalog_id)
            for item in skills
            if item.skill_catalog_id and ObjectId.is_valid(item.skill_catalog_id)
        ]
        catalogs = (
            await SkillCatalog.find({"_id": {"$in": catalog_ids}}).to_list()
            if catalog_ids
            else []
        )
        catalogs_by_id = {str(item.id): item for item in catalogs}
        return [
            SkillResponse(
                id=str(skill.id),
                skill_catalog_id=skill.skill_catalog_id,
                name_en=(
                    catalogs_by_id[skill.skill_catalog_id].name_en
                    if skill.skill_catalog_id in catalogs_by_id
                    else skill.custom_name_en or ""
                ),
                name_bn=(
                    catalogs_by_id[skill.skill_catalog_id].name_bn
                    if skill.skill_catalog_id in catalogs_by_id
                    else skill.custom_name_bn or ""
                ),
                category_slug=(
                    catalogs_by_id[skill.skill_catalog_id].category_slug
                    if skill.skill_catalog_id in catalogs_by_id
                    else skill.category_slug
                ),
                proficiency=skill.proficiency,
                years_experience=skill.years_experience,
                rate_poisha=skill.rate_poisha,
                description=skill.description,
                sample_file_ids=skill.sample_file_ids,
                video_links=skill.video_links,
                certificate_file_id=skill.certificate_file_id,
                status=skill.status,
                verified=skill.verified,
                verification_status=skill.verification_status,
                featured=skill.featured,
                display_order=skill.display_order,
            )
            for skill in skills
        ]

    async def sync_legacy_skills(self, user_id: str) -> None:
        profile = await UserProfile.find_one(UserProfile.user_id == user_id)
        if profile is None:
            return
        legacy = list(
            profile.legacy_skills if profile.legacy_skills is not None else profile.skills
        )
        approved = await UserSkill.find(
            UserSkill.user_id == user_id,
            UserSkill.status == "approved",
        ).sort("display_order").to_list()
        names = await self._catalog_names_for_skills(approved)
        profile.legacy_skills = legacy
        profile.skills = list(dict.fromkeys([*legacy, *names]))
        profile.updated_at = datetime.now(UTC)
        await profile.save()

    async def _catalog_names_for_skills(self, skills: list[UserSkill]) -> list[str]:
        ids = [
            ObjectId(item.skill_catalog_id)
            for item in skills
            if item.skill_catalog_id and ObjectId.is_valid(item.skill_catalog_id)
        ]
        catalogs = await SkillCatalog.find({"_id": {"$in": ids}}).to_list() if ids else []
        by_id = {str(item.id): item for item in catalogs}
        return [
            by_id[item.skill_catalog_id].name_en
            if item.skill_catalog_id in by_id
            else item.custom_name_en or ""
            for item in skills
        ]

    async def _validate_skill_files(
        self, user_id: str, sample_ids: list[str], certificate_id: str | None
    ) -> None:
        if len(sample_ids) > 5:
            raise HTTPException(status_code=422, detail="A skill can have at most five samples")
        for file_id in sample_ids:
            if not ObjectId.is_valid(file_id):
                raise HTTPException(status_code=422, detail="Invalid skill sample")
            asset = await FileAsset.get(ObjectId(file_id))
            if (
                asset is None
                or asset.owner_id != user_id
                or asset.purpose != "skill_sample"
                or not asset.private
            ):
                raise HTTPException(status_code=422, detail="Invalid skill sample")
        await self._validate_certificate(user_id, certificate_id)

    async def _validate_certificate(self, user_id: str, file_id: str | None) -> None:
        if file_id is None:
            return
        if not ObjectId.is_valid(file_id):
            raise HTTPException(status_code=422, detail="Invalid private certificate")
        asset = await FileAsset.get(ObjectId(file_id))
        if (
            asset is None
            or asset.owner_id != user_id
            or asset.purpose != "profile_document"
            or not asset.private
        ):
            raise HTTPException(status_code=422, detail="Invalid private certificate")

    async def _ensure_featured_capacity(self, user_id: str) -> None:
        if await UserSkill.find({"user_id": user_id, "featured": True}).count() >= 5:
            raise HTTPException(status_code=409, detail="You can feature up to five skills")

    async def _get_catalog_by_id(
        self, skill_id: str, *, active_only: bool = False
    ) -> SkillCatalog:
        if not ObjectId.is_valid(skill_id):
            raise HTTPException(status_code=404, detail="Skill not found")
        item = await SkillCatalog.get(ObjectId(skill_id))
        if item is None or (active_only and not item.active):
            raise HTTPException(status_code=404, detail="Skill not found")
        return item

    async def _get_user_skill(self, user: User, skill_id: str) -> UserSkill:
        if not ObjectId.is_valid(skill_id):
            raise HTTPException(status_code=404, detail="Skill not found")
        skill = await UserSkill.get(ObjectId(skill_id))
        if skill is None or skill.user_id != str(user.id):
            raise HTTPException(status_code=404, detail="Skill not found")
        return skill

    async def _get_suggestion(self, suggestion_id: str) -> SkillSuggestion:
        if not ObjectId.is_valid(suggestion_id):
            raise HTTPException(status_code=404, detail="Skill suggestion not found")
        suggestion = await SkillSuggestion.get(ObjectId(suggestion_id))
        if suggestion is None:
            raise HTTPException(status_code=404, detail="Skill suggestion not found")
        return suggestion

    async def _find_suggestion(self, normalized: str) -> SkillSuggestion | None:
        return await SkillSuggestion.find_one(SkillSuggestion.normalized_name == normalized)

    async def _catalog_for_name(self, normalized: str) -> SkillCatalog | None:
        catalogs = await SkillCatalog.find(SkillCatalog.active == True).to_list()
        for catalog in catalogs:
            names = [catalog.name_en, catalog.name_bn, *catalog.synonyms]
            if any(self._normalize_name(name) == normalized for name in names):
                return catalog
        return None

    async def _validate_category(self, category_slug: str | None) -> None:
        if category_slug is None:
            return
        category = await Category.find_one(
            Category.slug == category_slug,
            Category.active == True,
        )
        if category is None:
            raise HTTPException(status_code=422, detail="Unknown or inactive category")

    async def _check_entry_limit(
        self, model: type[ProfileEntry], user_id: str, setting: str
    ) -> None:
        if await model.find(model.user_id == user_id).count() >= getattr(get_settings(), setting):
            raise HTTPException(status_code=409, detail="Profile entry limit reached")

    async def _get_owned_entry(
        self, model: type[ProfileEntry], user: User, entry_id: str
    ) -> ProfileEntry:
        if not ObjectId.is_valid(entry_id):
            raise HTTPException(status_code=404, detail="Profile entry not found")
        entry = await model.get(ObjectId(entry_id))
        if entry is None or entry.user_id != str(user.id):
            raise HTTPException(status_code=404, detail="Profile entry not found")
        return entry

    async def _review_entry(
        self,
        model: type[ProfileEntry],
        reviewer: User,
        entry_id: str,
        payload: VerificationDecision,
    ) -> ProfileEntry:
        if not ObjectId.is_valid(entry_id):
            raise HTTPException(status_code=404, detail="Profile entry not found")
        entry = await model.get(ObjectId(entry_id))
        if entry is None:
            raise HTTPException(status_code=404, detail="Profile entry not found")
        if entry.verification_status != "pending":
            raise HTTPException(status_code=409, detail="Profile entry was already reviewed")
        entry.verification_status = payload.decision
        entry.verified_by = str(reviewer.id)
        entry.verification_note = self._clean(payload.note)
        entry.verified_at = datetime.now(UTC)
        entry.updated_at = datetime.now(UTC)
        await entry.save()
        await self._audit(
            reviewer,
            f"{model.__name__.lower()}_{payload.decision}",
            {"entry_id": entry_id, "user_id": entry.user_id, "note": entry.verification_note},
        )
        return entry

    async def _check_public_profile(self, user_id: str, requester: User | None) -> None:
        from app.services.profiles import ProfileService

        await ProfileService().get_profile(
            user_id,
            str(requester.id) if requester is not None else None,
        )

    @staticmethod
    def _require_worker(user: User) -> None:
        if "worker" not in user.roles:
            raise HTTPException(status_code=403, detail="Worker role is required")

    @staticmethod
    def _normalize_name(value: str) -> str:
        normalized = unicodedata.normalize("NFKC", value).casefold()
        return " ".join(normalized.split())

    @staticmethod
    def _slugify(value: str) -> str:
        ascii_name = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
        slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.casefold()).strip("-")
        if len(slug) < 2:
            raise HTTPException(status_code=422, detail="English skill name cannot form a catalog slug")
        return slug[:80].rstrip("-")

    @staticmethod
    def _clean(value: str) -> str:
        return str(bleach.clean(value, tags=[], attributes={}, strip=True)).strip()

    @staticmethod
    def _reset_verification(entry: Any) -> None:
        entry.verification_status = "pending"
        entry.verified_by = None
        entry.verification_note = None
        entry.verified_at = None
        entry.updated_at = datetime.now(UTC)

    @staticmethod
    async def _audit(actor: User, event: str, details: dict[str, Any]) -> None:
        await AuditEvent(event=event, actor_id=str(actor.id), details=details).insert()
