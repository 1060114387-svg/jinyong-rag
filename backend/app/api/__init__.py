"""API 路由聚合。"""
from fastapi import APIRouter

from app.api import auth, chat, documents, health, knowledge_bases, logs, roles, system, users

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(roles.router)
api_router.include_router(knowledge_bases.router)
api_router.include_router(documents.router)
api_router.include_router(chat.router)
api_router.include_router(logs.router)
api_router.include_router(system.router)
