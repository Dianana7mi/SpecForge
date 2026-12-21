import argparse
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, StringConstraints, ValidationError

from app.config import settings

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")]
bearer = HTTPBearer(auto_error=False)


class Identity(BaseModel):
    tenant_id: Identifier
    subject: Identifier


def issue_token(identity: Identity, minutes: int) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": identity.subject,
            "tenant": identity.tenant_id,
            "iss": "specforge",
            "aud": "specforge-api",
            "iat": now,
            "exp": now + timedelta(minutes=minutes),
        },
        settings().signing_key.get_secret_value(),
        algorithm="HS256",
    )


def authenticate(
    credential: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Identity:
    if credential:
        try:
            claims = jwt.decode(
                credential.credentials,
                settings().signing_key.get_secret_value(),
                algorithms=["HS256"],
                issuer="specforge",
                audience="specforge-api",
                options={"require": ["sub", "tenant", "iat", "exp"]},
            )
            return Identity(tenant_id=claims["tenant"], subject=claims["sub"])
        except (jwt.InvalidTokenError, ValidationError):
            pass
    raise HTTPException(401, "Valid bearer authentication required", headers={"WWW-Authenticate": "Bearer"})


Auth = Annotated[Identity, Depends(authenticate)]


def main() -> None:
    cli = argparse.ArgumentParser(description="Issue a bearer token using the operator's signing key")
    cli.add_argument("tenant")
    cli.add_argument("subject")
    cli.add_argument("--minutes", type=int, default=120)
    args = cli.parse_args()
    if not 1 <= args.minutes <= 1440:
        cli.error("--minutes must be between 1 and 1440")
    print(issue_token(Identity(tenant_id=args.tenant, subject=args.subject), args.minutes))


if __name__ == "__main__":
    main()
