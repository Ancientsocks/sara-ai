"""Intelligent model routing.

Selects a suitable model for a task from the verified SARA registry. The router
never invents capabilities: unknown values are treated as unknown and only
penalise a candidate instead of excluding it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from services import provider_service


TASK_REQUIREMENTS: dict[str, dict[str, Any]] = {
    "general": {"tools": False, "vision": False, "long_context": False},
    "reasoning": {"tools": False, "vision": False, "long_context": True},
    "coding": {"tools": True, "vision": False, "long_context": True},
    "website": {"tools": True, "vision": False, "long_context": True},
    "app": {"tools": True, "vision": False, "long_context": True},
    "debugging": {"tools": True, "vision": False, "long_context": True},
    "file_analysis": {"tools": False, "vision": False, "long_context": True},
    "vision": {"tools": False, "vision": True, "long_context": False},
    "agent": {"tools": True, "vision": False, "long_context": True},
}

PREFERENCES = {"auto", "free_only", "lowest_cost", "fastest", "best_quality", "specific_provider", "specific_model"}


@dataclass
class RouteRequest:
    task_type: str = "general"
    preference: str = "auto"
    usage_mode: str = "balanced"
    provider: Optional[str] = None
    model_id: Optional[str] = None
    require_tools: Optional[bool] = None
    require_vision: Optional[bool] = None
    min_context: Optional[int] = None
    max_cost_per_task_usd: Optional[float] = None
    paid_approval_required: bool = True


def _capability(model: Dict[str, Any], name: str) -> Optional[bool]:
    value = (model.get("capabilities") or {}).get(name)
    if isinstance(value, bool):
        return value
    return None


def _score(model: Dict[str, Any], request: RouteRequest, reqs: dict[str, Any]) -> float:
    score = 0.0
    status = model.get("verification_status") or "unverified"
    if status == "available":
        score += 40
    elif status == "unverified":
        score += 10
    else:
        score -= 100

    context_length = model.get("context_length")
    if isinstance(context_length, int):
        score += min(context_length / 10000, 30)
    if reqs.get("long_context") and isinstance(context_length, int) and context_length >= 32000:
        score += 15

    tools = _capability(model, "tools")
    if reqs.get("tools"):
        if tools is True:
            score += 20
        elif tools is False:
            score -= 50
    vision = _capability(model, "vision")
    if reqs.get("vision"):
        if vision is True:
            score += 20
        elif vision is False:
            score -= 50

    is_free = model.get("is_free")
    preference = request.preference
    if preference == "free_only":
        if is_free is True:
            score += 25
        elif is_free is False:
            score -= 100
    elif preference == "lowest_cost":
        if is_free is True:
            score += 20
    elif preference == "best_quality":
        score += min((context_length or 0) / 20000, 10)
        if tools is True:
            score += 5
    elif preference == "fastest":
        # Smaller context windows usually imply faster/cheaper models.
        if isinstance(context_length, int) and context_length <= 16000:
            score += 10

    if request.min_context and isinstance(context_length, int):
        if context_length < request.min_context:
            score -= 100

    if request.require_tools is True and tools is False:
        score -= 100
    if request.require_vision is True and vision is False:
        score -= 100

    return score


def _estimate_cost_usd(model: dict[str, Any]) -> Optional[float]:
    pricing = model.get("pricing")
    if not isinstance(pricing, dict):
        return None
    try:
        # Assume a modest 1k input + 1k output request when only unit prices exist.
        prompt_price = float(pricing.get("prompt", pricing.get("input", 0)) or 0)
        completion_price = float(pricing.get("completion", pricing.get("output", 0)) or 0)
    except (TypeError, ValueError):
        return None
    # Prices are commonly quoted per token.
    return round(prompt_price * 1000 + completion_price * 1000, 6)


async def route(session, request: RouteRequest) -> dict[str, Any]:
    if request.preference not in PREFERENCES:
        request.preference = "auto"
    if request.task_type not in TASK_REQUIREMENTS:
        request.task_type = "general"
    # Map user-facing usage modes onto routing preferences unless an explicit
    # preference was supplied by the caller.
    if request.preference == "auto":
        if request.usage_mode == "free_only":
            request.preference = "free_only"
        elif request.usage_mode == "best_quality":
            request.preference = "best_quality"
    reqs = dict(TASK_REQUIREMENTS[request.task_type])
    if request.require_tools is not None:
        reqs["tools"] = request.require_tools
    if request.require_vision is not None:
        reqs["vision"] = request.require_vision

    models = await provider_service.registry_models(session)

    if request.preference == "specific_model" and request.model_id:
        for model in models:
            if model.get("id") == request.model_id:
                return {
                    "selected": model,
                    "reason": "Selected the explicitly requested model.",
                    "fallbacks": [],
                    "task_type": request.task_type,
                    "preference": request.preference,
                }
        return {"selected": None, "reason": "The requested model is not available.", "fallbacks": [], "task_type": request.task_type, "preference": request.preference}

    if request.preference == "specific_provider" and request.provider:
        models = [m for m in models if m.get("provider") == request.provider]

    # Hard filters for capability requirements.
    filtered: list[dict[str, Any]] = []
    for model in models:
        tools = _capability(model, "tools")
        vision = _capability(model, "vision")
        context_length = model.get("context_length")
        if reqs.get("tools") and tools is False:
            continue
        if reqs.get("vision") and vision is False:
            continue
        if request.min_context and isinstance(context_length, int) and context_length < request.min_context:
            continue
        if request.preference == "free_only" and model.get("is_free") is not True:
            continue
        if request.max_cost_per_task_usd is not None and model.get("is_free") is False:
            estimated = _estimate_cost_usd(model)
            if estimated is None or estimated > request.max_cost_per_task_usd:
                continue
        filtered.append(model)

    if not filtered:
        filtered = models

    ranked = sorted(filtered, key=lambda m: _score(m, request, reqs), reverse=True)
    selected = ranked[0] if ranked else None
    fallbacks = ranked[1:4]

    if selected is None:
        reason = "No suitable model is available."
    else:
        parts = [f"Best match for {request.task_type} task"]
        if (selected.get("capabilities") or {}).get("tools") is True and reqs.get("tools"):
            parts.append("with tool support")
        if selected.get("is_free") is True:
            parts.append("(free)")
        reason = " ".join(parts) + "."

    # Never silently switch to paid when free_only was requested.
    if request.preference == "free_only" and selected is not None and selected.get("is_free") is not True:
        return {
            "selected": None,
            "reason": "No free model with the required capabilities is available.",
            "fallbacks": fallbacks,
            "task_type": request.task_type,
            "preference": request.preference,
        }

    return {
        "selected": selected,
        "reason": reason,
        "fallbacks": fallbacks,
        "task_type": request.task_type,
        "preference": request.preference,
        "estimated_cost_usd": _estimate_cost_usd(selected) if selected else None,
        "requires_paid_approval": bool(
            selected
            and selected.get("is_free") is False
            and (request.paid_approval_required or request.usage_mode in {"free_first", "balanced"})
        ),
    }