from fastapi import APIRouter, HTTPException

router = APIRouter(tags=["Unavailable Features"])


def unavailable(feature: str) -> None:
    raise HTTPException(
        status_code=501,
        detail=f"{feature} is not enabled yet",
    )


@router.get("/wallet")
async def wallet() -> None:
    unavailable("Wallet")


@router.get("/payments")
async def payments() -> None:
    unavailable("Payments")


@router.post("/ai/recommendations")
async def ai_recommendations() -> None:
    unavailable("AI recommendations")
