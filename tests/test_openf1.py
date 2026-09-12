import io
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import Mock, patch

import pytest

from xy2pct import openf1


class Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return self.payload.encode("utf-8")


@pytest.fixture(autouse=True)
def clear_cached_token():
    openf1._cached_access_token = None
    yield
    openf1._cached_access_token = None


def test_token_request_uses_configured_credentials():
    response = Response('{"access_token":"fresh-token","expires_in":600}')
    credentials = SimpleNamespace(
        username="name+tag@example.com",
        password="secret",
        updateToken=Mock(),
    )
    with (
        patch.object(openf1, "_credentials_module", return_value=credentials),
        patch.object(openf1, "urlopen", return_value=response) as urlopen,
    ):
        assert openf1._get_access_token() == "fresh-token"

    request = urlopen.call_args.args[0]
    assert request.full_url == openf1.TOKEN_URL
    assert request.method == "POST"
    assert request.get_header("Content-type") == "application/x-www-form-urlencoded"
    assert request.data == b"username=name%2Btag%40example.com&password=secret"
    credentials.updateToken.assert_called_once_with("fresh-token")


def test_get_json_adds_bearer_header_to_endpoint_request():
    openf1._cached_access_token = openf1.AccessToken("cached-token", 10**12)
    with patch.object(
        openf1,
        "_open_authenticated",
        return_value=Response('[{"x":1}]'),
    ) as open_authenticated:
        assert openf1.get_json("https://api.openf1.org/v1/location") == [{"x": 1}]

    open_authenticated.assert_called_once_with(
        "https://api.openf1.org/v1/location",
        "cached-token",
    )


def test_authenticated_request_contains_bearer_header():
    response = Response("{}")
    with patch.object(openf1, "urlopen", return_value=response) as urlopen:
        with openf1._open_authenticated(
            "https://api.openf1.org/v1/sessions",
            "endpoint-token",
        ):
            pass

    request = urlopen.call_args.args[0]
    assert request.get_header("Authorization") == "Bearer endpoint-token"
    assert request.get_header("Accept") == "application/json"


def test_get_json_refreshes_expired_token_before_request():
    openf1._cached_access_token = openf1.AccessToken("expired-token", 0)
    with (
        patch.object(
            openf1,
            "_get_access_token",
            return_value="new-token",
        ) as get_token,
        patch.object(
            openf1,
            "_open_authenticated",
            return_value=Response("{}"),
        ) as open_authenticated,
    ):
        assert openf1.get_json("https://api.openf1.org/v1/sessions") == {}

    get_token.assert_called_once_with()
    open_authenticated.assert_called_once_with(
        "https://api.openf1.org/v1/sessions",
        "new-token",
    )


def test_get_json_reauthenticates_after_server_rejects_cached_token():
    openf1._cached_access_token = openf1.AccessToken("stale-token", 10**12)
    unauthorized = HTTPError(
        "https://api.openf1.org/v1/sessions",
        401,
        "Unauthorized",
        {},
        io.BytesIO(b"{}"),
    )
    with (
        patch.object(
            openf1,
            "_get_access_token",
            return_value="new-token",
        ) as get_token,
        patch.object(
            openf1,
            "_open_authenticated",
            side_effect=[unauthorized, Response("[]")],
        ) as open_authenticated,
    ):
        assert openf1.get_json("https://api.openf1.org/v1/sessions") == []

    get_token.assert_called_once_with()
    assert open_authenticated.call_args_list[0].args == (
        "https://api.openf1.org/v1/sessions",
        "stale-token",
    )
    assert open_authenticated.call_args_list[1].args == (
        "https://api.openf1.org/v1/sessions",
        "new-token",
    )


def test_token_request_rejects_missing_credentials():
    credentials = SimpleNamespace(username="", password="")
    with (
        patch.object(openf1, "_credentials_module", return_value=credentials),
        patch.object(openf1, "urlopen") as urlopen,
        pytest.raises(RuntimeError, match="credentials are missing"),
    ):
        openf1._get_access_token()

    urlopen.assert_not_called()
