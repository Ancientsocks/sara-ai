"""API router aggregation."""

from fastapi import APIRouter

from api.v1.routes import admin, agents, chat, conversations, files, models, projects, providers, voice

api_router = APIRouter()
api_router.include_router(projects.router)
api_router.include_router(conversations.router)
api_router.include_router(chat.router)
api_router.include_router(voice.router)
api_router.include_router(models.router)
api_router.include_router(providers.router)
api_router.include_router(files.router)
api_router.include_router(agents.router)
api_router.include_router(admin.router)
