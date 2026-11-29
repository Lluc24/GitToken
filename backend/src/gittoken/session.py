from datetime import datetime, timedelta

import jwt
from pydantic import BaseModel, Field, SecretStr, ValidationError

from gittoken.domain import (
    GITHUB_LOGIN_PATTERN,
    GithubUser,
    GithubUserId,
    InvalidSessionError,
    VerifiedGithubUsername,
)

SESSION_LIFETIME = timedelta(days=30)
_ALGORITHM = "HS256"


class _SessionClaims(BaseModel):
    github_id: int = Field(gt=0)
    login: str = Field(pattern=GITHUB_LOGIN_PATTERN)
    expires_at_seconds: float


def encode_session(secret: SecretStr, user: GithubUser, now: datetime) -> str:
    """Post: decode_session accepts the token for SESSION_LIFETIME from now."""
    claims = _SessionClaims(
        github_id=user.github_id,
        login=user.login,
        expires_at_seconds=(now + SESSION_LIFETIME).timestamp(),
    )
    return jwt.encode(claims.model_dump(), secret.get_secret_value(), algorithm=_ALGORITHM)


def decode_session(secret: SecretStr, token: str, now: datetime) -> GithubUser:
    """Post: the user the token names, or InvalidSessionError when it is forged, malformed or
    expired at now."""
    try:
        claims = _SessionClaims.model_validate(
            jwt.decode(token, secret.get_secret_value(), algorithms=[_ALGORITHM])
        )
    except (jwt.InvalidTokenError, ValidationError) as error:
        raise InvalidSessionError("the session token is forged or malformed") from error
    if now.timestamp() >= claims.expires_at_seconds:
        raise InvalidSessionError("the session token has expired")
    return GithubUser(GithubUserId(claims.github_id), VerifiedGithubUsername(claims.login))
