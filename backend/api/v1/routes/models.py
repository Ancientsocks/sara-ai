"""Model registry endpoint."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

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
            max_cost_per_task_usd=payload.max_cost_per_task_usd,
        ),
    )
    return ModelRouteResponse(
        selected=result.get("selected"),
        reason=result.get("reason", ""),
        fallbacks=result.get("fallbacks", []),
        task_type=result.get("task_type", payload.task_type),
        preference=result.get("preference", payload.preference),
        estimated_cost_usd=result.get("estimated_cost_usd"),
    )


@router.get("/models", response_model=ModelListResponse)
async def list_models(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ModelListResponse:
    models = await provider_service.registry_models(db)
    return ModelListResponse(model_count=len(models), models=models)
