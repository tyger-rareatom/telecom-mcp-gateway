"""Token checks. The gateway verifies tokens; it never issues them."""

from collections.abc import Collection

import jwt
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier

READ_SCOPE = "support:read"
WRITE_SCOPE = "support:write"


class JwtVerifier(TokenVerifier):
    """Accept a token only if it is signed by our issuer, for this gateway, for one known country."""

    def __init__(
        self, *, public_key: str, issuer: str, audience: str, countries: Collection[str]
    ) -> None:
        self._public_key = public_key
        self._issuer = issuer
        self._audience = audience
        self._countries = countries

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = jwt.decode(
                token,
                self._public_key,
                # Fixed here, never read from the token, so a caller cannot pick a weaker algorithm.
                algorithms=["RS256"],
                issuer=self._issuer,
                audience=self._audience,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.InvalidTokenError:
            return None

        country = claims.get("country")
        scope = claims.get("scope", "")
        if not isinstance(country, str) or country not in self._countries:
            return None
        if not isinstance(scope, str):
            return None

        return AccessToken(
            token=token,
            client_id=str(claims.get("client_id", "unknown")),
            scopes=scope.split(),
            expires_at=claims["exp"],
            resource=self._audience,
            subject=claims["sub"],
            claims={"iss": claims["iss"], "country": country},
        )


def current_caller() -> AccessToken:
    """The verified token for this request. Fail closed if there is none."""
    token = get_access_token()
    if token is None:
        raise PermissionError("No verified caller. Serve the gateway over HTTP, not stdio.")
    return token


def current_country_code() -> str:
    """The caller's country. This is the only place that a country is chosen."""
    return str((current_caller().claims or {})["country"])
