import logging
from collections.abc import Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from soltura.learner.models import IdentityProvider
from soltura.learner.repository import get_or_create_learner_by_identity

logger = logging.getLogger(__name__)


class UnverifiedEmailError(Exception):
    pass


async def sign_in_with_google(session: AsyncSession, claims: Mapping[str, Any]) -> int:
    # Google sets email_verified once it has confirmed the address; nothing else is trusted.
    if claims.get("email_verified") is not True:
        raise UnverifiedEmailError(f"Google has not verified the email of {claims.get('sub')}")
    learner = await get_or_create_learner_by_identity(
        session, IdentityProvider.GOOGLE, str(claims["sub"]), claims.get("email")
    )
    if learner.id is None:
        raise ValueError("get_or_create_learner_by_identity returned an unsaved learner")
    logger.info(f"Learner {learner.id} signed in with Google")
    return learner.id
