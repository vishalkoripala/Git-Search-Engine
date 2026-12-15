"""Aggregates all v1 route modules into a single router.

New route modules (search, repositories, rag, ...) get included here as
they're built in later phases — main.py only ever needs to import this one
router, not each module individually.
"""

from fastapi import APIRouter

from app.api.v1.routes import health, repositories, search

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(search.router)
api_router.include_router(repositories.router)
