"""FastAPI application factory.

Routes stay thin: they authenticate, authorize, and delegate to ``enduranceos`` use cases.
E0-01 exposes only a liveness probe; readiness checks (DB/queue) arrive with E0-05.
"""

from typing import Literal

from fastapi import APIRouter, FastAPI
from pydantic import BaseModel, ConfigDict

API_PREFIX = "/api/v1"


class HealthResponse(BaseModel):
    """Liveness payload. Deliberately contains no version, host, or dependency detail."""

    model_config = ConfigDict(frozen=True)

    status: Literal["ok"]


health_router = APIRouter(tags=["health"])


@health_router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness: the process is serving requests. Does not probe dependencies."""
    return HealthResponse(status="ok")


def create_app() -> FastAPI:
    app = FastAPI(title="EnduranceOS API", version="0.0.0")
    app.include_router(health_router, prefix=API_PREFIX)
    return app


app = create_app()
