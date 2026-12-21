"""Generate and verify high-entropy API credentials; never store the raw token."""

import hashlib
import hmac
import re
import secrets
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from taskforge.db.models import ApiKey, Project

_TOKEN = re.compile(r"tf_([0-9a-f]{32})\.[0-9a-f]{64}")
_DUMMY_DIGEST = bytes(32)


def token_id(token: str) -> str | None:
    match = _TOKEN.fullmatch(token)
    return match[1] if match else None


def digest_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


def create_project(sessions: sessionmaker[Session], name: str) -> UUID:
    name = name.strip()
    if not 1 <= len(name) <= 200 or not name.isprintable():
        raise ValueError("Project name must be 1-200 printable characters")
    with sessions.begin() as session:
        project = Project(name=name)
        session.add(project)
        session.flush()
        project_id = project.id
    return project_id


def issue_key(sessions: sessionmaker[Session], project_id: UUID, days: int = 90) -> str:
    """Return the secret only after the transaction commits."""
    if not 1 <= days <= 365:
        raise ValueError("Key lifetime must be 1-365 days")
    key_id = secrets.token_hex(16)
    token = f"tf_{key_id}.{secrets.token_hex(32)}"
    with sessions.begin() as session:
        if session.get(Project, project_id) is None:
            raise ValueError("Project not found")
        now = session.scalar(select(func.clock_timestamp()))
        session.add(
            ApiKey(
                key_id=key_id,
                project_id=project_id,
                secret_digest=digest_token(token),
                created_at=now,
                expires_at=now + timedelta(days=days),
            )
        )
    return token


def authenticate(sessions: sessionmaker[Session], token: str) -> UUID | None:
    key_id = token_id(token)
    if key_id is None:
        return None
    with sessions() as session:
        # Database time and an uncached lookup make revocation effective for new requests.
        now = func.statement_timestamp()
        row = session.execute(
            select(ApiKey.project_id, ApiKey.secret_digest).where(
                ApiKey.key_id == key_id,
                ApiKey.revoked_at.is_(None),
                (ApiKey.expires_at.is_(None) | (ApiKey.expires_at > now)),
            )
        ).one_or_none()
    matches = hmac.compare_digest(digest_token(token), row.secret_digest if row else _DUMMY_DIGEST)
    return row.project_id if row and matches else None


def revoke_key(sessions: sessionmaker[Session], key_id: str) -> bool:
    """Idempotent: an already revoked or unknown ID changes nothing."""
    if not re.fullmatch(r"[0-9a-f]{32}", key_id):
        raise ValueError("Expected a key ID, not a secret token")
    with sessions.begin() as session:
        result = session.execute(
            update(ApiKey)
            .where(ApiKey.key_id == key_id, ApiKey.revoked_at.is_(None))
            .values(revoked_at=func.greatest(func.clock_timestamp(), ApiKey.created_at))
            .returning(ApiKey.key_id)
        ).scalar_one_or_none()
    return result is not None
