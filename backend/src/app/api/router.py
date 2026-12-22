"""Versioned API router. New feature routers are included here and nowhere else."""

from fastapi import APIRouter

from app.api import admin, auth, chat, documents, drafts, health

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(admin.router)
api_router.include_router(auth.router)
api_router.include_router(chat.router)
api_router.include_router(documents.router)
api_router.include_router(drafts.router)
