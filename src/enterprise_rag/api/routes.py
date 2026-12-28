"""Thin HTTP routes for service health and readiness."""

from fastapi import APIRouter, Request, Response, status

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    """Report that the process can respond to HTTP requests."""
    return {"status": "ok"}


@router.get("/ready")
async def readiness(
    request: Request,
    response: Response,
) -> dict[str, str]:
    """Report whether application startup has completed."""
    ready = getattr(request.app.state, "ready", False)
    if ready:
        ready = await request.app.state.readiness_service.is_ready()
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if ready else "not_ready"}
