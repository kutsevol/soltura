from functools import cache

from authlib.integrations.starlette_client import OAuth, StarletteOAuth2App

from soltura.config import settings

GOOGLE_METADATA_URL = "https://accounts.google.com/.well-known/openid-configuration"


class GoogleNotConfiguredError(Exception):
    pass


@cache
def google_client() -> StarletteOAuth2App:
    client_id = settings.auth.google_client_id
    client_secret = settings.auth.google_client_secret
    if client_id is None or client_secret is None:
        raise GoogleNotConfiguredError(
            "AUTH_GOOGLE_CLIENT_ID and AUTH_GOOGLE_CLIENT_SECRET are not set"
        )
    oauth = OAuth()
    # Authlib adds and checks state and, for the openid scope, the nonce; S256 adds PKCE.
    oauth.register(
        name="google",
        client_id=client_id,
        client_secret=client_secret.get_secret_value(),
        server_metadata_url=GOOGLE_METADATA_URL,
        client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"},
    )
    client: StarletteOAuth2App = oauth.create_client("google")
    return client
