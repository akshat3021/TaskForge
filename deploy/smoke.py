"""An opt-in HTTP smoke check executed inside the isolated Compose API container."""

import json
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy.orm import sessionmaker

from taskforge.core.api_keys import create_project, issue_key, revoke_key, token_id
from taskforge.core.config import Settings
from taskforge.db.engine import create_database_engine

BASE = "http://127.0.0.1:8000"


def require_sandbox(settings: Settings) -> None:
    url = urlsplit(settings.database_url.get_secret_value()) if settings.database_url else None
    if (
        settings.environment != "local"
        or not settings.api_auth_required
        or url is None
        or url.hostname != "postgres"
        or url.path != "/taskforge_sandbox"
    ):
        raise RuntimeError("Smoke requires the authenticated isolated Compose sandbox")


def request(
    path: str, *, token: str | None = None, body: dict | None = None, key: str | None = None
) -> tuple[int, dict]:
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if key:
        headers["Idempotency-Key"] = key
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers=headers)
    # Never consult host proxy configuration; the API is inside this container.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        response = opener.open(req, timeout=10)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.code, json.load(response)


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> None:
    settings = Settings()
    require_sandbox(settings)
    check(request("/health/live") == (200, {"status": "ok"}), "Liveness failed")
    check(request("/health/ready") == (200, {"status": "ready"}), "Readiness failed")
    engine = create_database_engine(settings)
    sessions = sessionmaker(engine)
    key_id = None
    try:
        project = create_project(sessions, f"compose-smoke-{uuid4()}")
        token = issue_key(sessions, project, days=1)
        key_id = token_id(token)
        check(key_id is not None, "Invalid generated credential")
        path = "/api/v1/jobs"
        check(request(path)[0] == 401, "Missing credential accepted")
        body = {"task_type": "math.sum", "payload": {"values": [10, 20, 30]}}
        idempotency = str(uuid4())
        status, job = request(path, token=token, body=body, key=idempotency)
        check(status == 202, "Submission failed")
        status, replay = request(path, token=token, body=body, key=idempotency)
        check(
            status == 200 and replay["id"] == job["id"] and replay["idempotent_replay"],
            "Idempotent replay failed",
        )
        detail_path = f"{path}/{job['id']}"
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            status, detail = request(detail_path, token=token)
            check(status == 200, "Job retrieval failed")
            if detail["status"] in ("SUCCEEDED", "DEAD_LETTER"):
                break
            time.sleep(1)
        else:
            raise RuntimeError("Worker did not complete job before smoke deadline")
        check(
            detail["status"] == "SUCCEEDED"
            and detail["result"] == {"sum": 60}
            and detail["attempt_count"] == 1,
            "Unexpected terminal job result",
        )
        status, attempts = request(detail_path + "/attempts", token=token)
        check(
            status == 200
            and len(attempts["items"]) == 1
            and attempts["items"][0]["outcome"] == "SUCCEEDED",
            "Unexpected attempt history",
        )
        revoke_key(sessions, key_id)
        check(request(path, token=token)[0] == 401, "Revoked credential accepted")
        print("PASS: readiness, auth, submit, replay, worker result, attempt, revocation")
    finally:
        try:
            if key_id is not None:
                revoke_key(sessions, key_id)
        finally:
            engine.dispose()


if __name__ == "__main__":
    main()
