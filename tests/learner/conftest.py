from typing import Any

import pytest
from starlette.requests import Request


@pytest.fixture
def request_session() -> dict[str, Any]:
    return {}


@pytest.fixture
def web_request(request_session: dict[str, Any]) -> Request:
    return Request({"type": "http", "method": "GET", "headers": [], "session": request_session})
