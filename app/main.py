from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from starlette.exceptions import HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app import config
from app.auth import LoginRequired
from app.routes.web import router
from app.templating import render

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.ai import jobs
    from app.seed.seed import ensure_schema, ensure_users

    ensure_schema()
    ensure_users()
    if os.getenv("DISABLE_WORKER") != "1":
        jobs.recover()
        jobs.start_worker()
    yield


app = FastAPI(title="Nestmed Coding Workflow", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)   # no public API docs
app.add_middleware(SessionMiddleware, secret_key=config.SESSION_SECRET, max_age=12 * 3600,
                   https_only=config.IS_PROD, same_site="lax", session_cookie="nm_session")
app.mount("/static", StaticFiles(directory=str(config.BASE_DIR / "app" / "static")), name="static")
app.include_router(router)


@app.exception_handler(LoginRequired)
async def _login_required(request: Request, exc: LoginRequired):
    if request.url.path.startswith("/api/") or request.url.path.endswith(".json"):
        from fastapi.responses import JSONResponse

        return JSONResponse({"error": "login required"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: HTTPException):
    titles = {403: "Not allowed", 404: "Not found", 409: "Conflict"}
    return render(request, "error.html", {"code": exc.status_code, "title": titles.get(exc.status_code, "Error"),
                                          "message": exc.detail}, status_code=exc.status_code)


@app.exception_handler(Exception)
async def _unexpected(request: Request, exc: Exception):
    logging.getLogger("app").exception("unhandled error")
    return render(request, "error.html", {"code": 500, "title": "Something went wrong",
                                          "message": "An unexpected error occurred. Please try again."}, status_code=500)
