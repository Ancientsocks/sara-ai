"""Model registry endpoint."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.dependencies import get_current_user
from models import User
from schemas import ModelListResponse
from services import provider_service

router = APIRouter(tags=["models"])


@router.get("/models", response_model=ModelListResponse)
async def list_models(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ModelListResponse:
    models = await provider_service.registry_models(db, owner_id=user.id)
    return ModelListResponse(model_count=len(models), models=models)
