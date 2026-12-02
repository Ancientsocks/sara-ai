"""Model registry endpoint."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.database import get_db
from core.dependencies import get_current_user
from models import User
from schemas import ModelListResponse, ModelRouteRequest, ModelRouteResponse
from services import model_router, provider_service

router = APIRouter(tags=["models"])


@router.post("/models/route", response_model=ModelRouteResponse)
async def route_model(
    payload: ModelRouteRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ModelRouteResponse:
    from services import preference_service

    prefs = await preference_service.get_preferences(db, user.id)
    effective_limit = payload.max_cost_per_task_usd
    if effective_limit is None:
        effective_limit = prefs.max_cost_per_task_usd
    if effective_limit is None:
        effective_limit = settings.max_cost_per_task_usd
    result = await model_router.route(
        db,
        model_router.RouteRequest(
            task_type=payload.task_type,
            preference=payload.preference,
            usage_mode=payload.usage_mode,
            provider=payload.provider,
            model_id=payload.model_id,
            require_tools=payload.require_tools,
            require_vision=payload.require_vision,
            min_context=payload.min_context,
            max_cost_per_task_usd=effective_limit,
            paid_approval_required=prefs.paid_approval_required,
        ),
    )
    return ModelRouteResponse(
        selected=result.get("selected"),
        reason=result.get("reason", ""),
        fallbacks=result.get("fallbacks", []),
        task_type=result.get("task_type", payload.task_type),
        preference=result.get("preference", payload.preference),
        estimated_cost_usd=result.get("estimated_cost_usd"),
        requires_paid_approval=result.get("requires_paid_approval", False),
    )


@router.get("/models", response_model=ModelListResponse)
async def list_models(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ModelListResponse:
    models = await provider_service.registry_models(db)
    return ModelListResponse(model_count=len(models), models=models)
