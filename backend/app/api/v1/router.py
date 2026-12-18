"""Version-1 API router: aggregates all v1 route modules."""

from fastapi import APIRouter

from app.api.v1 import (
    auth,
    github,
    health,
    monitoring,
    repository_imports,
    repository_scans,
    tasks,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(tasks.router)
api_router.include_router(auth.router)
api_router.include_router(github.router)
api_router.include_router(repository_imports.router)
# Scan routes mirror the imports nesting (…/github/repositories/{id}/scans/…)
# and are also mounted under /repositories/… for convenience.
api_router.include_router(repository_scans.router, prefix="/github/repositories")
api_router.include_router(repository_scans.router, prefix="/repositories")
api_router.include_router(repository_scans.lookup_router)
# Monitoring routes mirror the scans nesting; /monitoring/… is the
# cross-repository view used by the dashboard overview.
api_router.include_router(monitoring.router, prefix="/github/repositories")
api_router.include_router(monitoring.router, prefix="/repositories")
api_router.include_router(monitoring.lookup_router, prefix="/monitoring")
