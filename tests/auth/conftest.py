from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import SecretStr

from soltura.auth.google import google_client
from soltura.config import settings

GOOGLE_METADATA = {
    "issuer": "https://accounts.google.com",
    "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
    "token_endpoint": "https://oauth2.googleapis.com/token",
}


@dataclass
class FakeGoogle:
    # The claims the next id_token carries, and what the app sent Google along the way.
    claims: dict[str, Any] = field(
        default_factory=lambda: {
            "sub": "google-sub-1",
            "email": "ana@example.com",
            "email_verified": True,
        }
    )
    code_verifiers: list[str] = field(default_factory=list)
    nonces: list[str] = field(default_factory=list)


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGoogle]:
    monkeypatch.setattr(settings.auth, "google_client_id", "client-id")
    monkeypatch.setattr(settings.auth, "google_client_secret", SecretStr("client-secret"))
    google_client.cache_clear()
    client = google_client()
    fake = FakeGoogle()

    async def load_server_metadata() -> dict[str, Any]:
        return GOOGLE_METADATA

    async def fetch_access_token(**params: Any) -> dict[str, Any]:
        fake.code_verifiers.append(params["code_verifier"])
        return {"access_token": "access", "id_token": "id-token"}

    async def parse_id_token(token: dict[str, Any], nonce: str, **kwargs: Any) -> dict[str, Any]:
        fake.nonces.append(nonce)
        return dict(fake.claims)

    monkeypatch.setattr(client, "load_server_metadata", load_server_metadata)
    monkeypatch.setattr(client, "fetch_access_token", fetch_access_token)
    monkeypatch.setattr(client, "parse_id_token", parse_id_token)
    yield fake
    google_client.cache_clear()


@pytest.fixture
async def signed_out_client(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setattr(settings.auth, "dev_telegram_user_id", None)
    yield client
