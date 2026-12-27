# THIS FILE connects to F1's live timing server and reads its messages

import binascii
import json

from . import web


HOST = "livetiming.formula1.com"
RECORD_END = "\x1e"
# Sent to everyone, without a login.
FREE_TOPICS = (
    "SessionInfo",
    "SessionData",
    "DriverList",
    "TimingData",
    "TimingAppData",
    "TimingStats",
    "RaceControlMessages",
    "PitLaneTimeCollection",
)
# Sent only with an F1 TV plan (Access or higher).
LOCATION_TOPIC = "Position.z"
PAID_TOPICS = (LOCATION_TOPIC, "PitStopSeries")


class LoginRefused(Exception):
    # F1 did not accept the F1 TV token. Without one, the free topics still work.
    pass


class Feed:
    # F1 sends the whole current state once, on subscribing, and then only what
    # changes. After a lost connection, subscribing again brings the state up to date.
    def __init__(self, context, topics=FREE_TOPICS, token=None):
        self._context = context
        self._topics = topics
        self._token = token
        self._socket = None
        self._records = []
        self._partial = ""
        self._early = []

    async def open(self):
        # Returns the current state: {topic: data}.
        headers = {}
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        # The cookie keeps both requests on one of F1's servers.
        cookies = web.Cookies()
        try:
            status, body = await web.request(
                self._context,
                "POST",
                "https://{}/signalrcore/negotiate?negotiateVersion=1".format(HOST),
                headers,
                cookies=cookies,
            )
            if status in (401, 403) and self._token:
                raise LoginRefused("F1 did not accept the F1 TV login")
            if status != 200:
                raise web.HttpError(status, "F1 live timing returned status {}".format(status))
            address = "wss://{}/signalrcore?id={}".format(
                HOST, web.quote(json.loads(body)["connectionToken"])
            )
            self._socket = await web.WebSocket.connect(
                self._context, address, headers, cookies
            )
        except web.HttpError as exc:
            if exc.status in (401, 403) and self._token:
                raise LoginRefused("F1 did not accept the F1 TV login")
            raise
        await self._send({"protocol": "json", "version": 1})
        answer = await self._next_record()
        if answer.get("error"):
            raise OSError("F1 live timing refused the connection")
        await self._send(
            {
                "type": 1,
                "invocationId": "1",
                "target": "Subscribe",
                "arguments": [list(self._topics)],
            }
        )
        while True:
            record = await self._next_record()
            if record.get("type") == 3:
                if not isinstance(record.get("result"), dict):
                    raise OSError("F1 live timing refused the subscription")
                return record["result"]
            await self._handle(record)

    async def receive(self):
        # Waits for the next (topic, data, UTC time). F1 pings every 15 seconds, so
        # a quiet connection still answers: then the result is None.
        if self._early:
            return self._early.pop(0)
        await self._handle(await self._next_record())
        return self._early.pop(0) if self._early else None

    async def close(self):
        socket, self._socket = self._socket, None
        if socket is not None:
            await socket.close()

    def abort(self):
        socket, self._socket = self._socket, None
        if socket is not None:
            socket.abort()

    async def _handle(self, record):
        kind = record.get("type")
        if kind == 1 and record.get("target") == "feed":
            arguments = record.get("arguments") or ()
            if len(arguments) >= 2:
                self._early.append(
                    (arguments[0], arguments[1], arguments[2] if len(arguments) > 2 else None)
                )
        elif kind == 6:
            await self._send({"type": 6})
        elif kind == 7:
            raise OSError("F1 live timing ended the connection")

    async def _send(self, record):
        await self._socket.send(json.dumps(record) + RECORD_END)

    async def _next_record(self):
        while not self._records:
            if self._socket is None:
                raise OSError("F1 live timing is not connected")
            text = self._partial + (await self._socket.receive()).decode("utf-8")
            records = text.split(RECORD_END)
            self._partial = records.pop()
            self._records = [record for record in records if record]
        return json.loads(self._records.pop(0))


def inflate(text):
    # Topics that end in ".z" are JSON, compressed and then written as base64.
    data = binascii.a2b_base64(text)
    try:
        import zlib

        data = zlib.decompress(data, -15)
    except (ImportError, AttributeError):
        import deflate
        import io

        data = deflate.DeflateIO(io.BytesIO(data), deflate.RAW, 15).read()
    if data[:3] == b"\xef\xbb\xbf":
        data = data[3:]
    return json.loads(data)
