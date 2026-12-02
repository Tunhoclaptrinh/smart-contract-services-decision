"""Starts the decision service the same way as the Node services: `/api/v1` prefix, request id,
problem+json errors, `{ success, data, requestId }` envelope, `/health` with a database check."""

import time
import uuid

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from . import db, errors
from .auth import Actor, actor
from .config import settings

STARTED = time.time()


def ok(request: Request, data):
    """The success envelope every service returns."""
    return {"success": True, "data": data, "requestId": request.state.request_id}


def create_app() -> FastAPI:
    app = FastAPI(title=settings().service_name, docs_url="/api/docs", openapi_url="/api/docs-json")
    errors.install(app)
    if settings().web_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings().web_origin,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        # A request id given by the gateway is kept, so one id follows the call across services.
        rid = request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["x-request-id"] = rid
        return response

    api = APIRouter(prefix="/api/v1")

    @api.get("/health")
    def health(request: Request):
        try:
            latency = db.ping()
        except Exception as exc:  # noqa: BLE001 - any storage failure means not ready
            raise errors.Problem(503, "STORAGE_UNAVAILABLE") from exc
        return ok(
            request,
            {
                "status": "ok",
                "service": settings().service_name,
                "storage": "postgres" if latency is not None else "none",
                "storageLatencyMs": latency,
                "uptimeSeconds": round(time.time() - STARTED),
            },
        )

    @api.get("/whoami")
    def whoami(request: Request, who: Actor = Depends(actor)):
        """Template route showing authentication; replace with the service's own routes."""
        return ok(request, {"id": who.id, "role": who.role, "organizationId": who.organization_id})

    app.include_router(api)
    # The service's own routers go here: app.include_router(evaluations.router), ...
    from .routers import evaluations

    app.include_router(evaluations.router)
    return app


app = create_app()
