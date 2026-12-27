from __future__ import annotations

import functools
import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import DataError

from app.config import settings
from app.db import engine, system_engine
from app.carrier.service import CarrierError
from app.models import utcnow
from app.routes import (alerts, backup911, buttons, carriers, console, dashboard, devices, directory_notify, extensions, integrations, me, monitor, move_over, phone_system, phones,
                        platform, summary, tenants, transfers, yealink)

problem = settings.production_safe()
if problem:
    raise RuntimeError(f"Unsafe production configuration: {problem}")

_prod = settings.environment == "production"
app = FastAPI(title="PhotonVox API", docs_url=None if _prod else "/docs", redoc_url=None, openapi_url=None if _prod else "/openapi.json")
app.include_router(me.router)
app.include_router(tenants.router)
app.include_router(phone_system.router)
app.include_router(move_over.router)
app.include_router(dashboard.router)
app.include_router(alerts.router)
app.include_router(platform.router)
app.include_router(carriers.router)
app.include_router(backup911.router)
app.include_router(transfers.router)
app.include_router(transfers.customer)
app.include_router(directory_notify.router)
app.include_router(summary.router)
app.include_router(monitor.router)
app.include_router(integrations.manage)
app.include_router(integrations.entry)
app.include_router(console.manage)
app.include_router(console.router)
app.include_router(devices.tenant)
app.include_router(devices.me)
app.include_router(devices.pair)
app.include_router(extensions.router)     # before phones.router: its /phones/{phone_id} would take /phones/ext
app.include_router(phones.router)
app.include_router(buttons.router)
app.include_router(phones.notify)
app.include_router(phones.platform)
app.include_router(yealink.router)
app.include_router(yealink.files)
app.include_router(yealink.platform)

# Every verb the web app uses; a verb missing here fails in the browser only, as a preflight the API never answers.
CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]

if settings.cors_list:
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_list, allow_methods=CORS_METHODS,
                       allow_headers=["Authorization", "Content-Type"], max_age=600)


class SummaryCors:
    """CORS for the home dashboard (the PhotonID account app) on GET /v1/summary only: its origin may call that one route, and nothing else
    (every other route answers only PhotonVox's own web app). Outermost, so a preflight for the summary never reaches the general rule."""

    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/v1/summary":
            return await self.app(scope, receive, send)
        origin = dict(scope["headers"]).get(b"origin", b"").decode()
        if origin not in settings.summary_origin_list:
            return await self.app(scope, receive, send)
        allow = [(b"access-control-allow-origin", origin.encode()), (b"vary", b"Origin")]
        if scope["method"] == "OPTIONS":
            await send({"type": "http.response.start", "status": 204, "headers": allow + [
                (b"access-control-allow-methods", b"GET"), (b"access-control-allow-headers", b"Authorization"), (b"access-control-max-age", b"600")]})
            return await send({"type": "http.response.body", "body": b""})

        async def with_cors(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [h for h in message.get("headers", []) if h[0] not in (b"access-control-allow-origin", b"vary")] + allow}
            await send(message)
        return await self.app(scope, receive, with_cors)


app.add_middleware(SummaryCors)


@app.on_event("startup")
def refuse_a_database_role_that_bypasses_row_level_security() -> None:
    """In production neither login may be an owner or superuser: either would skip every policy, which would make them decoration."""
    if not _prod:
        return
    for name, eng in (("DATABASE_URL", engine), ("SYSTEM_DATABASE_URL", system_engine)):
        with eng.connect() as c:
            bypass = c.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")).scalar()
        if bypass:
            raise RuntimeError(f"{name} connects as a role that bypasses row-level security. Use vox_app / vox_system")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


# FastAPI's 422 names, for each error, the `input` it was sent. For a request that carries a secret that echoes the secret back (and, for an error of
# the whole body such as a model validator's, the whole body with it): the push token, a pairing code, a device's proof. So the device routes
# (/devices/v1/: pair, self/push) never echo an input, and nor does any other route for an error that is about a field that holds a secret or
# about a whole object. Everything else of FastAPI's answer (type, loc, msg, ctx, url) is kept, so the callers' error handling is unchanged.
# A transfer's routes neither (docs/PORTING.md): a name, an address, an account number, a PIN.
DEVICE_ROUTES = "/devices/v1/"
QUIET_ROUTES = (DEVICE_ROUTES, "/platform/transfers")
SECRET_FIELDS = frozenset({"token", "push", "code", "sig", "secret", "password", "credential", "credentials", "api_key", "private_key"})


def _holds_a_secret(path: str, error: dict) -> bool:
    if path.startswith(QUIET_ROUTES):
        return True
    loc = {str(part).lower() for part in error.get("loc", ())}
    return bool(SECRET_FIELDS & loc) or isinstance(error.get("input"), (dict, list))


@app.exception_handler(RequestValidationError)
async def validation_failed(request: Request, exc: RequestValidationError):
    errors = [{k: v for k, v in e.items() if k != "input"} if _holds_a_secret(request.url.path, e) else e for e in exc.errors()]
    # Written as ASCII: a request may hold half a character ("\ud800" alone), which can't be sent back as UTF-8 (it was a 500).
    return Response(json.dumps({"detail": jsonable_encoder(errors)}), status_code=422, media_type="application/json")


@app.exception_handler(DataError)
async def unstorable_value(request: Request, exc: DataError):
    """The database refused a value as malformed (a NUL character in text, a number that does not fit): the request's fault, a 422, not a 500."""
    return JSONResponse({"detail": "The request holds a value that can't be stored"}, status_code=422)


@app.exception_handler(CarrierError)
async def carrier_refused(request: Request, exc: CarrierError):
    """A staff route's plain refusal about a carrier (app/carrier/service.py): {"detail": {"code", "detail", ...}}, like every platform route's."""
    return JSONResponse({"detail": exc.body}, status_code=exc.status)


@app.get("/healthz")
def healthz():
    """Liveness: the process answers. No dependencies, so a database blip never restarts the API (suite OPERATIONS §2.5)."""
    return {"ok": True}


@functools.lru_cache(maxsize=1)
def _migrations():
    """(the newest migration of this build, every one it has): the image carries them (api/Dockerfile)."""
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parent.parent / "alembic"))
    script = ScriptDirectory.from_config(config)
    return script.get_current_head(), frozenset(r.revision for r in script.walk_revisions())


def _age(t: Optional[datetime]) -> Optional[int]:
    return int((utcnow() - t).total_seconds()) if t else None


@app.get("/readyz")
def readyz():
    """Readiness: the database answers and its schema is at the migration this build expects (December audit VOX-A-9), else 503. A migration this
    build does not know is a newer deploy's: fine, since migrations only add. And the ages, in seconds, of the directory copy's last good pull and
    last try (VOX-A-4): the worker tries every five minutes, so a try much older than that says the worker has stopped. They never make it 503."""
    with system_engine.connect() as c:
        # (a database before migration 0027 does not let this login read it, which is an answer too: it is behind)
        may = c.execute(text("select has_table_privilege('alembic_version', 'select')")).scalar()
        schema = c.execute(text("select version_num from alembic_version")).scalar() if may else None
        copy = c.execute(text("select last_ok_at, last_pull_at from sync_state where id = 1")).first()
    head, known = _migrations()
    ok = schema == head or (schema is not None and schema not in known)
    body = {"ok": ok, "schema": schema, "expected": head,
            "directory": {"ok_age_s": _age(copy.last_ok_at) if copy else None, "try_age_s": _age(copy.last_pull_at) if copy else None}}
    return body if ok else JSONResponse(body, status_code=503)
