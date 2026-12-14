import logging
from typing import Annotated

from authlib.integrations.starlette_client import OAuthError
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from soltura.auth.google import GoogleNotConfiguredError, google_client
from soltura.db import get_session
from soltura.learner.dependencies import SESSION_LEARNER_ID
from soltura.templating import templates
from soltura.use_cases.auth import UnverifiedEmailError, sign_in_with_google

logger = logging.getLogger(__name__)

router = APIRouter()

NOT_CONFIGURED = "Вхід через Google не налаштовано: додайте AUTH_GOOGLE_CLIENT_ID і AUTH_GOOGLE_CLIENT_SECRET у .env."
FAILED = "Не вдалося увійти через Google. Спробуйте ще раз."
UNVERIFIED = (
    "Google не підтвердив адресу пошти цього акаунта. Підтвердьте її в Google і спробуйте ще раз."
)


def _login_page(request: Request, error: str | None = None, status_code: int = 200) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "login.html", {"error": error}, status_code=status_code
    )


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    return _login_page(request)


@router.get("/auth/google/start")
async def google_start(request: Request) -> Response:
    try:
        client = google_client()
    except GoogleNotConfiguredError as error:
        logger.warning(f"Google sign-in requested: {error}")
        return _login_page(request, NOT_CONFIGURED, status.HTTP_503_SERVICE_UNAVAILABLE)
    response: Response = await client.authorize_redirect(
        request, request.url_for("google_callback")
    )
    return response


@router.get("/auth/google/callback", name="google_callback")
async def google_callback(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> Response:
    try:
        token = await google_client().authorize_access_token(request)
        claims = token.get("userinfo")
        if claims is None:
            raise OAuthError(description="Google returned no id_token")
        learner_id = await sign_in_with_google(session, claims)
    except GoogleNotConfiguredError as error:
        logger.warning(f"Google callback without a client: {error}")
        return _login_page(request, NOT_CONFIGURED, status.HTTP_503_SERVICE_UNAVAILABLE)
    except OAuthError as error:
        logger.warning(f"Google sign-in failed: {error}")
        return _login_page(request, FAILED, status.HTTP_400_BAD_REQUEST)
    except UnverifiedEmailError as error:
        logger.warning(f"Google sign-in refused: {error}")
        return _login_page(request, UNVERIFIED, status.HTTP_403_FORBIDDEN)
    # A fresh session on sign-in, so nothing set before it carries over to the learner.
    request.session.clear()
    request.session[SESSION_LEARNER_ID] = learner_id
    return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/logout")
async def logout(request: Request) -> RedirectResponse:
    request.session.clear()
    return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)
