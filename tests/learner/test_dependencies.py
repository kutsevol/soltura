from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from soltura.config import settings
from soltura.learner.dependencies import SESSION_LEARNER_ID, current_learner
from soltura.learner.models import Learner


async def test_current_learner_rejects_requests_without_a_session_or_dev_login(
    session: AsyncSession, web_request: Request, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.auth, "dev_telegram_user_id", None)

    with pytest.raises(HTTPException) as error:
        await current_learner(web_request, session)

    assert error.value.status_code == 401


async def test_current_learner_uses_the_dev_telegram_user(
    session: AsyncSession, web_request: Request, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.auth, "dev_telegram_user_id", 777)

    learner = await current_learner(web_request, session)

    assert learner.telegram_user_id == 777


async def test_the_signed_in_learner_comes_before_the_dev_login(
    session: AsyncSession,
    web_request: Request,
    request_session: dict[str, Any],
    learner: Learner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings.auth, "dev_telegram_user_id", 777)
    request_session[SESSION_LEARNER_ID] = learner.id

    assert (await current_learner(web_request, session)).id == learner.id


async def test_a_session_of_a_deleted_learner_is_dropped(
    session: AsyncSession,
    web_request: Request,
    request_session: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings.auth, "dev_telegram_user_id", None)
    request_session[SESSION_LEARNER_ID] = 999_999

    with pytest.raises(HTTPException):
        await current_learner(web_request, session)

    assert request_session == {}
