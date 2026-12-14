from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from soltura.config import settings
from soltura.db import get_session
from soltura.learner.models import Learner
from soltura.use_cases.learner import find_learner, identify_learner

# The key of the signed session cookie that holds the signed-in learner.
SESSION_LEARNER_ID = "learner_id"


async def current_learner(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> Learner:
    learner_id = request.session.get(SESSION_LEARNER_ID)
    if learner_id is not None:
        learner = await find_learner(session, learner_id)
        if learner is not None:
            return learner
        # The learner was deleted after signing in; the cookie no longer means anyone.
        request.session.pop(SESSION_LEARNER_ID)
    telegram_user_id = settings.auth.dev_telegram_user_id
    if telegram_user_id is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not logged in")
    return await identify_learner(session, telegram_user_id)


async def current_learner_id(learner: Annotated[Learner, Depends(current_learner)]) -> int:
    if learner.id is None:
        raise ValueError("current_learner returned an unsaved learner")
    return learner.id


LearnerDep = Annotated[Learner, Depends(current_learner)]
LearnerIdDep = Annotated[int, Depends(current_learner_id)]
