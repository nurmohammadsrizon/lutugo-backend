import re
from datetime import UTC, datetime
from typing import Literal

import bleach  # type: ignore[import-untyped]
from bson import ObjectId
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.core.config import get_settings
from app.core.security import decrypt_sensitive, encrypt_sensitive
from app.models.audit import AuditEvent
from app.models.file import FileAsset
from app.models.profile import UserProfile
from app.models.user import User
from app.models.verification import VerificationRequest
from app.schemas.profile import NIDSubmission, ProfileUpdate, VerificationDecision


class ProfileService:
    async def get_or_create_own_profile(self, user: User) -> UserProfile:
        profile = await UserProfile.find_one(UserProfile.user_id == str(user.id))
        if profile is not None:
            return profile

        profile = UserProfile(user_id=str(user.id))
        try:
            await profile.insert()
        except DuplicateKeyError:
            existing = await UserProfile.find_one(UserProfile.user_id == str(user.id))
            if existing is None:
                raise
            return existing
        return profile

    async def update_profile(self, user: User, payload: ProfileUpdate) -> UserProfile:
        profile = await UserProfile.find_one(UserProfile.user_id == str(user.id))
        is_new = profile is None
        if profile is None:
            profile = UserProfile(user_id=str(user.id))
        values = payload.model_dump(exclude_unset=True)
        if values.get("skills") is not None:
            profile.legacy_skills = list(values["skills"])
        if values.get("availability") == "available" and "worker" not in user.roles:
            raise HTTPException(status_code=403, detail="Worker role is required")
        photo_key = values.get("photo_key")
        if photo_key is not None:
            if not isinstance(photo_key, str) or not ObjectId.is_valid(photo_key):
                raise HTTPException(status_code=422, detail="Invalid profile photo")
            photo = await FileAsset.get(ObjectId(photo_key))
            if (
                photo is None
                or photo.owner_id != str(user.id)
                or photo.purpose != "profile_photo"
            ):
                raise HTTPException(status_code=422, detail="Invalid profile photo")
        point = values.pop("point", None)
        if point is not None:
            values["location_point"] = {
                "type": "Point",
                "coordinates": [point["longitude"], point["latitude"]],
            }
        await self._validate_location(values, profile)
        for field in ("bio_bn", "bio_en", "name_bn", "name_en"):
            if field in values and isinstance(values[field], str):
                values[field] = bleach.clean(values[field], tags=[], attributes={}, strip=True)
        for key, value in values.items():
            setattr(profile, key, value)
        profile.updated_at = datetime.now(UTC)
        if is_new:
            await profile.insert()
        else:
            await profile.save()
        if values.get("skills") is not None:
            from app.services.profile_details import ProfileDetailsService

            await ProfileDetailsService().sync_legacy_skills(str(user.id))
        return profile

    async def get_profile(self, user_id: str, requester_id: str | None = None) -> tuple[UserProfile, User]:
        if not ObjectId.is_valid(user_id):
            raise HTTPException(status_code=404, detail="Profile not found")
        user = await User.get(ObjectId(user_id))
        if user is None:
            raise HTTPException(status_code=404, detail="Profile not found")
        profile = await UserProfile.find_one(UserProfile.user_id == str(user.id))
        if profile is None:
            raise HTTPException(status_code=404, detail="Profile not found")
        if requester_id != str(user.id) and (
            not user.is_active or not profile.public_worker or "worker" not in user.roles
        ):
            raise HTTPException(status_code=404, detail="Profile not found")
        return profile, user

    async def search_workers(
        self,
        search: str | None,
        cursor: str | None,
        limit: int,
    ) -> tuple[list[UserProfile], str | None]:
        query = self._worker_search_filter(search)
        if cursor:
            if not ObjectId.is_valid(cursor):
                raise HTTPException(status_code=422, detail="Invalid cursor")
            query["_id"] = {"$lt": ObjectId(cursor)}
        profiles = await UserProfile.find(query).sort("-_id").limit(limit + 1).to_list()
        next_cursor = None
        if len(profiles) > limit:
            profiles = profiles[:limit]
            next_cursor = str(profiles[-1].id)
        return profiles, next_cursor

    @staticmethod
    def _worker_search_filter(search: str | None) -> dict[str, object]:
        query: dict[str, object] = {"public_worker": True}
        term = search.strip() if search else ""
        if term:
            pattern = re.escape(term)
            query["$or"] = [
                {field: {"$regex": pattern, "$options": "i"}}
                for field in ("name_en", "name_bn", "bio_en", "bio_bn", "skills", "legacy_skills")
            ]
        return query

    async def activate_role(self, user: User, role: Literal["worker", "client"]) -> User:
        if role not in {"worker", "client"}:
            raise HTTPException(status_code=422, detail="Unsupported role")
        if role == "worker" and not (
            user.email_verified or (not user.email and user.phone_verified)
        ):
            raise HTTPException(status_code=403, detail="Email verification required")
        if role not in user.roles:
            user.roles.append(role)
            await user.save()
        if role == "worker":
            profile = await UserProfile.find_one(UserProfile.user_id == str(user.id))
            if profile:
                profile.public_worker = True
                await profile.save()
        return user

    async def submit_nid(self, user: User, payload: NIDSubmission) -> VerificationRequest:
        if not ObjectId.is_valid(payload.file_id):
            raise HTTPException(status_code=400, detail="Invalid private verification image")
        image = await FileAsset.get(ObjectId(payload.file_id))
        if (
            image is None
            or image.owner_id != str(user.id)
            or image.purpose != "nid_document"
            or not image.private
        ):
            raise HTTPException(status_code=400, detail="Invalid private verification image")
        pending = await VerificationRequest.find_one(
            VerificationRequest.user_id == str(user.id),
            VerificationRequest.status == "pending",
        )
        if pending:
            raise HTTPException(status_code=409, detail="A verification request is already pending")
        encrypted = encrypt_sensitive(
            payload.nid_number,
            get_settings().data_encryption_key,
            str(user.id),
        )
        request = VerificationRequest(
            user_id=str(user.id),
            encrypted_nid=encrypted,
            private_image_key=image.object_key,
        )
        await request.insert()
        user.verification_level = "nid_submitted"
        await user.save()
        await AuditEvent(
            event="nid_submitted",
            actor_id=str(user.id),
            details={"verification_request_id": str(request.id)},
        ).insert()
        return request

    async def get_nid_review_data(
        self, request_id: str, reviewer: User, ip_address: str
    ) -> dict[str, str]:
        if not ObjectId.is_valid(request_id):
            raise HTTPException(status_code=404, detail="Verification request not found")
        request = await VerificationRequest.get(ObjectId(request_id))
        if request is None or request.status != "pending":
            raise HTTPException(status_code=404, detail="Pending verification request not found")
        image = await FileAsset.find_one(
            FileAsset.owner_id == request.user_id,
            FileAsset.object_key == request.private_image_key,
            FileAsset.purpose == "nid_document",
        )
        if image is None:
            raise HTTPException(status_code=404, detail="Verification document not found")
        url = f"/api/v1/files/admin/{image.id}/content"
        nid = decrypt_sensitive(
            request.encrypted_nid,
            get_settings().data_encryption_key,
            request.user_id,
        )
        await AuditEvent(
            event="nid_review_data_accessed",
            actor_id=str(reviewer.id),
            ip_address=ip_address,
            details={"verification_request_id": request_id},
        ).insert()
        return {
            "request_id": request_id,
            "user_id": request.user_id,
            "nid_number": nid,
            "private_image_url": url,
            "status": request.status,
        }

    async def review_nid(
        self, request_id: str, reviewer: User, payload: VerificationDecision
    ) -> None:
        if not ObjectId.is_valid(request_id):
            raise HTTPException(status_code=404, detail="Verification request not found")
        request = await VerificationRequest.get(ObjectId(request_id))
        if request is None or request.status != "pending":
            raise HTTPException(status_code=404, detail="Pending verification request not found")
        user = await User.get(ObjectId(request.user_id))
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        request.status = payload.decision
        request.reviewer_id = str(reviewer.id)
        request.review_note = bleach.clean(payload.note, tags=[], attributes={}, strip=True)
        request.reviewed_at = datetime.now(UTC)
        user.verification_level = (
            "nid_verified" if payload.decision == "approved" else "phone_verified"
        )
        await request.save()
        await user.save()
        await AuditEvent(
            event=f"nid_{payload.decision}",
            actor_id=str(reviewer.id),
            details={"verification_request_id": request_id, "user_id": str(user.id)},
        ).insert()

    async def _validate_location(
        self, values: dict[str, object], profile: UserProfile
    ) -> None:
        from app.models.location import Location

        division = values.get("division_code", profile.division_code)
        district = values.get("district_code", profile.district_code)
        upazila = values.get("upazila_code", profile.upazila_code)
        if division and not await Location.find_one(Location.code == division, Location.level == "division"):
            raise HTTPException(status_code=422, detail="Unknown division")
        if district and not await Location.find_one(
            Location.code == district,
            Location.level == "district",
            Location.parent_code == division,
        ):
            raise HTTPException(status_code=422, detail="District does not belong to division")
        if upazila and not await Location.find_one(
            Location.code == upazila,
            Location.level == "upazila",
            Location.parent_code == district,
        ):
            raise HTTPException(status_code=422, detail="Upazila does not belong to district")
