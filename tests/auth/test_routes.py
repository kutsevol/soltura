from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, func, select

from soltura.auth.google import google_client
from soltura.config import settings
from soltura.learner.models import Learner, LearnerIdentity
from tests.auth.conftest import FakeGoogle


async def _sign_in(client: AsyncClient) -> str:
    start = await client.get("/auth/google/start")
    assert start.status_code == 302
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    callback = await client.get("/auth/google/callback", params={"code": "code", "state": state})
    assert callback.status_code == 303
    return str(callback.headers["location"])


async def _identities(session: AsyncSession) -> list[tuple[str, int]]:
    rows = await session.execute(
        select(col(LearnerIdentity.subject), col(LearnerIdentity.learner_id)).order_by(
            col(LearnerIdentity.subject)
        )
    )
    return [(subject, learner_id) for subject, learner_id in rows]


async def test_a_page_without_a_session_redirects_to_the_login(
    signed_out_client: AsyncClient,
) -> None:
    response = await signed_out_client.get("/words")

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


@pytest.mark.parametrize(("method", "path"), [("GET", "/words"), ("POST", "/reading/gist")])
async def test_an_htmx_call_without_a_session_is_told_to_load_the_login(
    signed_out_client: AsyncClient, method: str, path: str
) -> None:
    response = await signed_out_client.request(method, path, headers={"HX-Request": "true"})

    assert response.status_code == 401
    assert response.headers["HX-Redirect"] == "/login"


async def test_a_missing_page_is_still_a_404(signed_out_client: AsyncClient) -> None:
    assert (await signed_out_client.get("/no-such-page")).status_code == 404


async def test_the_login_page_offers_google_without_the_tab_bar(
    signed_out_client: AsyncClient,
) -> None:
    page = (await signed_out_client.get("/login")).text

    assert 'href="/auth/google/start"' in page
    assert "Увійти через Google" in page
    assert 'class="tabbar"' not in page


async def test_the_start_sends_the_browser_to_google_with_state_nonce_and_pkce(
    signed_out_client: AsyncClient, google: FakeGoogle
) -> None:
    response = await signed_out_client.get("/auth/google/start")

    location = urlparse(response.headers["location"])
    query = parse_qs(location.query)
    assert f"{location.scheme}://{location.netloc}{location.path}" == (
        "https://accounts.google.com/o/oauth2/v2/auth"
    )
    assert query["redirect_uri"] == ["http://test/auth/google/callback"]
    assert query["scope"] == ["openid email profile"]
    assert query["code_challenge_method"] == ["S256"]
    assert {"state", "nonce", "code_challenge"} <= query.keys()


async def test_a_first_sign_in_makes_a_new_learner_and_lands_on_the_hub(
    signed_out_client: AsyncClient, session: AsyncSession, google: FakeGoogle
) -> None:
    learners_before = await session.scalar(select(func.count()).select_from(Learner))

    assert await _sign_in(signed_out_client) == "/"

    hub = await signed_out_client.get("/")
    assert hub.status_code == 200
    assert "Вийти" in hub.text
    [(subject, learner_id)] = await _identities(session)
    assert subject == "google-sub-1"
    assert await session.scalar(select(func.count()).select_from(Learner)) == (
        (learners_before or 0) + 1
    )
    learner = await session.get(Learner, learner_id)
    assert learner is not None
    assert learner.telegram_user_id is None
    # Authlib checked the id_token against the nonce it sent and redeemed the code with PKCE.
    assert len(google.nonces) == 1
    assert len(google.code_verifiers) == 1


async def test_signing_in_again_returns_the_same_learner_and_another_account_another(
    signed_out_client: AsyncClient, session: AsyncSession, google: FakeGoogle
) -> None:
    await _sign_in(signed_out_client)
    await signed_out_client.post("/logout")
    await _sign_in(signed_out_client)
    google.claims = {"sub": "google-sub-2", "email": "bo@example.com", "email_verified": True}
    await _sign_in(signed_out_client)

    [(first, first_learner), (second, second_learner)] = await _identities(session)
    assert (first, second) == ("google-sub-1", "google-sub-2")
    assert first_learner != second_learner


async def test_a_callback_with_a_wrong_state_is_refused_and_makes_no_learner(
    signed_out_client: AsyncClient, session: AsyncSession, google: FakeGoogle
) -> None:
    await signed_out_client.get("/auth/google/start")

    response = await signed_out_client.get(
        "/auth/google/callback", params={"code": "code", "state": "forged"}
    )

    assert response.status_code == 400
    assert "Не вдалося увійти" in response.text
    assert await _identities(session) == []
    assert google.code_verifiers == []


async def test_an_unverified_google_email_is_refused_and_makes_no_learner(
    signed_out_client: AsyncClient, session: AsyncSession, google: FakeGoogle
) -> None:
    google.claims["email_verified"] = False
    start = await signed_out_client.get("/auth/google/start")
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]

    response = await signed_out_client.get(
        "/auth/google/callback", params={"code": "code", "state": state}
    )

    assert response.status_code == 403
    assert "не підтвердив" in response.text
    assert await _identities(session) == []
    assert (await signed_out_client.get("/")).headers["location"] == "/login"


async def test_logout_clears_the_session_and_the_next_page_redirects_to_the_login(
    signed_out_client: AsyncClient, google: FakeGoogle
) -> None:
    await _sign_in(signed_out_client)

    logout = await signed_out_client.post("/logout")

    assert logout.status_code == 303
    assert logout.headers["location"] == "/login"
    page = await signed_out_client.get("/")
    assert page.status_code == 303
    assert page.headers["location"] == "/login"


async def test_the_start_without_a_google_client_says_so(
    signed_out_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.auth, "google_client_id", None)
    google_client.cache_clear()

    response = await signed_out_client.get("/auth/google/start")

    assert response.status_code == 503
    assert "AUTH_GOOGLE_CLIENT_ID" in response.text
