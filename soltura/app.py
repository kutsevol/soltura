import logging
import secrets
import sys
from typing import Annotated

from fastapi import Depends, FastAPI, Request, status
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from soltura.auth.routes import router as auth_router
from soltura.config import settings
from soltura.conjugation.routes import router as conjugation_router
from soltura.db import get_session
from soltura.grammar.routes import router as grammar_router
from soltura.home.routes import router as home_router
from soltura.lifespan import lifespan
from soltura.llm.client import LLMNotConfiguredError, LLMUnavailableError
from soltura.onboarding.routes import router as onboarding_router
from soltura.pages.routes import router as pages_router
from soltura.reading.routes import router as reading_router
from soltura.study.routes import router as study_router
from soltura.templating import STATIC_DIR, templates
from soltura.warmup.routes import router as warmup_router
from soltura.words.routes import router as words_router
from soltura.writing.routes import router as journal_router

logger = logging.getLogger(__name__)

SESSION_MAX_AGE = 7 * 24 * 60 * 60


class HealthResponse(BaseModel):
    status: str = Field(description="Always 'ok' when the app and its database respond")


def configure_logging(level: str) -> None:
    # Uvicorn configures only its own loggers and leaves root without a handler,
    # so the app's records need a handler of their own to be visible at all.
    app_logger = logging.getLogger("soltura")
    app_logger.setLevel(level)
    if not app_logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
        app_logger.addHandler(handler)


async def llm_unavailable(request: Request, error: Exception) -> HTMLResponse:
    logger.warning(f"LLM unavailable: {error}")
    message = (
        "Модель не налаштована: додайте ANTHROPIC_API_KEY у .env і перезапустіть застосунок."
        if isinstance(error, LLMNotConfiguredError)
        else "Зараз не вдається отримати відповідь від моделі. Спробуйте ще раз."
    )
    return templates.TemplateResponse(
        request, "reading/error.html", {"message": message}, status_code=503
    )


async def not_logged_in(request: Request, error: Exception) -> Response:
    if not isinstance(error, StarletteHTTPException):
        raise error
    if error.status_code == status.HTTP_401_UNAUTHORIZED:
        # htmx swaps nothing on a redirect it did not ask for; HX-Redirect makes it load the page.
        if request.headers.get("HX-Request"):
            return Response(status_code=error.status_code, headers={"HX-Redirect": "/login"})
        if request.method == "GET":
            return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)
    return await http_exception_handler(request, error)


def session_secret() -> str:
    secret = settings.auth.session_secret
    if secret is not None:
        return secret.get_secret_value()
    if settings.auth.google_client_id is not None:
        logger.warning("AUTH_SESSION_SECRET is not set; every restart signs everyone out")
    return secrets.token_urlsafe(32)


def create_app() -> FastAPI:
    configure_logging(settings.logging.level)
    app = FastAPI(title="Soltura", lifespan=lifespan)
    app.add_exception_handler(LLMUnavailableError, llm_unavailable)
    app.add_exception_handler(StarletteHTTPException, not_logged_in)
    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret(),
        max_age=SESSION_MAX_AGE,
        same_site="lax",
        https_only=settings.auth.session_https_only,
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(auth_router)
    app.include_router(home_router)
    app.include_router(pages_router)
    app.include_router(reading_router)
    app.include_router(warmup_router)
    app.include_router(conjugation_router)
    app.include_router(grammar_router)
    app.include_router(journal_router)
    app.include_router(study_router)
    app.include_router(words_router)
    app.include_router(onboarding_router)

    @app.get("/health")
    async def health(session: Annotated[AsyncSession, Depends(get_session)]) -> HealthResponse:
        await session.execute(text("SELECT 1"))
        return HealthResponse(status="ok")

    return app


app = create_app()
