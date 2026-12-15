import asyncio
from typing import Any

import httpx
from fastapi import FastAPI

# The job API answers only loopback callers addressing a local host name.
BASE_URL = "http://127.0.0.1"


def request(app: FastAPI, method: str, path: str, **options: Any) -> httpx.Response:
    """Send one request in-process. Lifespan events are not run."""

    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
            return await client.request(method, path, **options)

    return asyncio.run(send())


def get(app: FastAPI, path: str) -> httpx.Response:
    return request(app, "GET", path)
