# THIS FILE signs in to an F1 account and returns its F1 TV token
#
# Only a paid F1 TV plan (Access or higher) gives a token that opens the exact car
# positions. The password goes to F1's own login service and nowhere else.

import binascii
import hashlib
import json
import time

from . import web


SETTINGS_URL = "https://account.formula1.com/scripts/main.min.js"
LOGIN_ORIGIN = "https://id.formula1.com/"
RENEW_MARGIN_SECONDS = 600


class LoginError(Exception):
    pass


class Token:
    __slots__ = ("value", "expires_at")

    def __init__(self, value, expires_at):
        self.value = value
        self.expires_at = expires_at

    def usable(self):
        return unix_time() < self.expires_at - RENEW_MARGIN_SECONDS


async def sign_in(context, email, password):
    client_id, flow = await _login_settings(context)
    cookies = web.Cookies()
    verifier = web.random_text(48)
    state = web.random_text(18)
    form = await _json(
        context,
        "GET",
        LOGIN_ORIGIN + "as/authorize?" + web.encode_form(
            (
                ("client_id", client_id),
                ("response_type", "code"),
                ("response_mode", "pi.flow"),
                ("scope", "openid"),
                ("state", state),
                ("nonce", web.random_text(18)),
                ("code_challenge", web.base64url(hashlib.sha256(verifier.encode()).digest())),
                ("code_challenge_method", "S256"),
                ("acr_values", flow),
            )
        ),
        {"X-Requested-With": "ping-sdk"},
        cookies=cookies,
    )
    try:
        address = form["_links"]["next"]["href"]
        interaction = form["interactionId"]
        submission = {
            "id": form["id"],
            "eventName": form["eventName"],
            "interactionId": interaction,
            "parameters": {
                "eventType": "submit",
                "data": {
                    "actionKey": "SIGNIN",
                    "formData": {"username": email, "password": password},
                },
            },
        }
    except (KeyError, TypeError):
        raise LoginError("F1's login page has changed")
    if not address.startswith(LOGIN_ORIGIN):
        raise LoginError("F1's login page points somewhere unexpected")
    answer = await _json(
        context,
        "POST",
        address,
        {
            "X-Requested-With": "ping-sdk",
            "interactionId": interaction,
            "Content-Type": "application/json",
        },
        json.dumps(submission),
        cookies,
        any_status=True,
    )
    result = answer.get("authorizeResponse") or {}
    if answer.get("status") != "COMPLETED" or not result.get("code"):
        raise LoginError("F1 did not accept this email and password")
    if result.get("state") != state:
        raise LoginError("F1's login answered a different request")
    tokens = await _json(
        context,
        "POST",
        LOGIN_ORIGIN + "as/token",
        {"Content-Type": "application/x-www-form-urlencoded"},
        web.encode_form(
            (
                ("grant_type", "authorization_code"),
                ("client_id", client_id),
                ("code", result["code"]),
                ("code_verifier", verifier),
            )
        ),
        cookies,
    )
    value = _claims(tokens.get("access_token")).get("subscriptionToken")
    if not value:
        raise LoginError("This F1 account has no F1 TV plan")
    return token_from(value)


def token_from(value):
    expires_at = _claims(value).get("exp")
    if not isinstance(expires_at, (int, float)):
        raise LoginError("F1 returned an unreadable F1 TV token")
    return Token(value, int(expires_at))


def unix_time():
    # MicroPython on the ESP32 counts from 2000 instead of 1970.
    offset = 946684800 if time.gmtime(0)[0] == 2000 else 0
    return int(time.time()) + offset


async def _login_settings(context):
    # F1 can change these two values, so they are read from its login page's script.
    held = [b"", None]

    def look(chunk):
        text = held[0] + chunk
        start = text.find(b'davinci:{clientId:"')
        end = text.find(b"}", start) if start >= 0 else -1
        if end >= 0:
            held[1] = text[start:end].decode()
            return True
        held[0] = text[start:] if start >= 0 else text[-32:]
        return len(held[0]) > 8192

    status, _body = await web.request(
        context, "GET", SETTINGS_URL, {"Accept": "*/*"}, consume=look
    )
    if status != 200:
        raise LoginError("F1's login page returned status {}".format(status))
    client_id = _field(held[1], "{clientId:")
    flow = _field(held[1], ",acrValues:")
    if not client_id or not flow:
        raise LoginError("F1's login page has changed")
    return client_id, flow


def _field(text, name):
    start = (text or "").find(name + '"')
    if start < 0:
        return None
    start += len(name) + 1
    return text[start : text.find('"', start)]


async def _json(context, method, url, headers, body=None, cookies=None, any_status=False):
    status, data = await web.request(context, method, url, headers, body, cookies)
    if not any_status and not 200 <= status < 300:
        raise LoginError("F1's login returned status {}".format(status))
    try:
        answer = json.loads(data)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise LoginError("F1's login gave an unexpected answer (status {})".format(status))
    return answer


def _claims(token):
    # Only reads the token. F1 checks its signature whenever it is used.
    try:
        middle = token.split(".")[1].replace("-", "+").replace("_", "/")
        claims = json.loads(binascii.a2b_base64(middle + "=" * (-len(middle) % 4)))
    except (AttributeError, IndexError, ValueError):
        claims = None
    if not isinstance(claims, dict):
        raise LoginError("F1 returned an unreadable login token")
    return claims
