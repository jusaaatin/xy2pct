from __future__ import annotations

import json
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TOKEN_URL = "https://api.openf1.org/token"
DEFAULT_TIMEOUT_SECONDS = 15
DEFAULT_TOKEN_LIFETIME_SECONDS = 3600
TOKEN_REFRESH_MARGIN_SECONDS = 300


class AccessToken:
    __slots__ = ("value", "expires_at")

    def __init__(self, value: str, expires_at: float):
        self.value = value
        self.expires_at = expires_at

    def refresh_due(self) -> bool:
        return time.time() >= self.expires_at - TOKEN_REFRESH_MARGIN_SECONDS


_cached_access_token: AccessToken | None = None


def _credentials_module():
    try:
        from . import apicreds
    except ImportError as exc:
        raise RuntimeError(
            "OpenF1 credentials are missing; create xy2pct/apicreds.py"
        ) from exc
    return apicreds


def _credentials() -> tuple[object, str, str]:
    credentials = _credentials_module()
    username = getattr(credentials, "username", None)
    password = getattr(credentials, "password", None)
    if not username or not password:
        raise RuntimeError("OpenF1 credentials are missing from apicreds.py")
    return credentials, str(username), str(password)


def _get_access_token() -> str:
    global _cached_access_token

    credentials, username, password = _credentials()
    payload = urlencode(
        {
            "username": username,
            "password": password,
        }
    ).encode("utf-8")
    request = Request(
        TOKEN_URL,
        data=payload,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )

    with urlopen(request, timeout=DEFAULT_TIMEOUT_SECONDS) as response:
        token_data = json.loads(response.read().decode("utf-8"))

    access_token = token_data.get("access_token")
    if not access_token:
        raise RuntimeError("OpenF1 token response did not contain an access token")

    try:
        expires_in = int(token_data.get("expires_in", DEFAULT_TOKEN_LIFETIME_SECONDS))
    except (TypeError, ValueError):
        expires_in = DEFAULT_TOKEN_LIFETIME_SECONDS
    if expires_in <= 0:
        expires_in = DEFAULT_TOKEN_LIFETIME_SECONDS

    access_token = str(access_token)
    _cached_access_token = AccessToken(
        access_token,
        time.time() + expires_in,
    )
    credentials.updateToken(access_token)
    return access_token


def _open_authenticated(url: str, access_token: str):
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {access_token}",
        },
    )
    return urlopen(request, timeout=DEFAULT_TIMEOUT_SECONDS)


def get_json(url: str):
    """Fetch an OpenF1 endpoint with a credentials-backed Bearer token."""
    global _cached_access_token

    if _cached_access_token is None or _cached_access_token.refresh_due():
        access_token = _get_access_token()
    else:
        access_token = _cached_access_token.value

    try:
        response = _open_authenticated(url, access_token)
    except HTTPError as exc:
        if exc.code != 401:
            raise
        # The token may have expired server-side before its local expiry time.
        response = _open_authenticated(url, _get_access_token())

    with response:
        return json.loads(response.read().decode("utf-8"))
