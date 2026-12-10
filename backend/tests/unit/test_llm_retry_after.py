from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import patch

import httpx
import pytest
from google.genai.errors import ClientError, ServerError
from langchain_google_genai.chat_models import _handle_client_error, _handle_server_error

from app.agents.llm.error_mapper import is_retryable_provider_error

pytestmark = pytest.mark.unit


def make_error(status, hint, wrapped=False):
    headers = {} if hint is None else {"Retry-After": hint}
    response = httpx.Response(status, headers=headers)
    cls = ClientError if status < 500 else ServerError
    error = cls(status, {"error": {"code": status, "message": "synthetic"}}, response=response)
    if not wrapped:
        return error
    try:
        if status < 500:
            _handle_client_error(error, {"model": "synthetic"})
        else:
            _handle_server_error(error)
    except Exception as exc:
        return exc
    raise AssertionError("Expected provider exception")


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize("hint, expected", [(None, True), ("0", True), ("1", True), ("2", False), ("30", False), ("", False), ("-1", False), ("0.5", False), ("invalid", False), ("9" * 129, False), ("1, 30", False)])
def test_provider_retry_hint(status, hint, expected, wrapped):
    assert is_retryable_provider_error(make_error(status, hint, wrapped)) is expected


@pytest.mark.parametrize("seconds, expected", [(-30, True), (0, True), (1, True), (2, False), (30, False)])
def test_http_date_retry_hint(seconds, expected):
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    hint = format_datetime(now + timedelta(seconds=seconds), usegmt=True)
    with patch("app.agents.llm.error_mapper.datetime") as clock:
        clock.now.return_value = now
        assert is_retryable_provider_error(make_error(429, hint, True)) is expected


@pytest.mark.parametrize("hint, expected", [("1", True), ("30", False)])
def test_httpx_retry_hint(hint, expected):
    request = httpx.Request("POST", "https://example.invalid")
    response = httpx.Response(429, headers={"Retry-After": hint}, request=request)
    error = httpx.HTTPStatusError("synthetic", request=request, response=response)
    assert is_retryable_provider_error(error) is expected


def test_permanent_error_with_short_hint():
    assert not is_retryable_provider_error(make_error(400, "0", True))
