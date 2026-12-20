"""Verifies a Google ID token (the credential Google's sign-in button hands to the browser)."""

import logging

from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from app.core.errors import GoogleAuthFailed
from app.services.auth import GoogleIdentity

logger = logging.getLogger("app.auth")


class GoogleIdTokenVerifier:
    """Checks the signature, expiry and audience, so a token made for another app is refused."""

    def __init__(self, client_id: str) -> None:
        self._client_id = client_id

    def verify(self, credential: str) -> GoogleIdentity:
        try:
            claims = id_token.verify_oauth2_token(  # type: ignore[no-untyped-call]
                credential, google_requests.Request(), self._client_id
            )
        except Exception as exc:  # invalid, expired, wrong audience, or Google unreachable
            logger.warning("google_token_rejected", extra={"ctx": {"reason": type(exc).__name__}})
            raise GoogleAuthFailed() from exc
        return GoogleIdentity(
            sub=str(claims["sub"]),
            email=str(claims.get("email", "")),
            email_verified=bool(claims.get("email_verified", False)),
            name=str(claims.get("name", "")),
            picture=str(claims["picture"]) if claims.get("picture") else None,
        )
