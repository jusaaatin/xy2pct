# THIS FILE makes HTTPS requests and WebSocket connections on CPython and MicroPython

import asyncio
import binascii
import hashlib
import os


USER_AGENT = "luxray/1.0"
MAX_BODY_BYTES = 262144
MAX_MESSAGE_BYTES = 2097152
_WEBSOCKET_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class HttpError(Exception):
    def __init__(self, status, message):
        # MicroPython exposes base exception initialization through super().
        super().__init__(message)
        self.status = status


def tls_context(ca_path=None):
    # The ESP32 has no list of trusted authorities, so it gets the one it needs.
    import ssl

    if ca_path is None:
        return ssl.create_default_context()
    with open(ca_path, "rb") as certificate:
        authority = certificate.read(4097)
    if not authority or len(authority) > 4096:
        raise ValueError("Invalid CA certificate")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cadata=authority)
    return context


def random_text(size):
    return base64url(os.urandom(size))


def base64url(data):
    text = binascii.b2a_base64(data).decode().strip()
    return text.replace("+", "-").replace("/", "_").rstrip("=")


def quote(value):
    safe = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~"
    return "".join(
        chr(byte) if chr(byte) in safe else "%{:02X}".format(byte)
        for byte in str(value).encode("utf-8")
    )


def encode_form(values):
    return "&".join("{}={}".format(name, quote(value)) for name, value in values)


class Cookies:
    # One host's cookies for the length of one exchange.
    def __init__(self):
        self._values = {}

    def store(self, headers):
        for name, value in headers:
            if name == "set-cookie" and "=" in value:
                key, content = value.split(";", 1)[0].split("=", 1)
                self._values[key.strip()] = content.strip()

    def add_to(self, headers):
        if self._values:
            headers["Cookie"] = "; ".join(
                "{}={}".format(name, value) for name, value in self._values.items()
            )


async def request(context, method, url, headers=None, body=None, cookies=None, consume=None):
    # Returns (status, body). With consume(chunk), a successful body is handed over
    # in pieces instead, and an answer of True ends the download early.
    host, path = _split_url(url)
    fields = {"Accept": "application/json", "Connection": "close"}
    fields.update(headers or {})
    if isinstance(body, str):
        body = body.encode("utf-8")
    if body is not None or method == "POST":
        fields["Content-Length"] = str(len(body or b""))
    if cookies is not None:
        cookies.add_to(fields)
    reader, writer = await _open(context, host)
    try:
        await _send_head(writer, "{} {} HTTP/1.1".format(method, path), host, fields)
        if body:
            writer.write(body)
            await writer.drain()
        status, answer = await _read_head(reader)
        if cookies is not None:
            cookies.store(answer)
        parts = []
        total = 0
        stream = consume if 200 <= status < 300 else None
        reads = _Body(reader, dict(answer))
        while True:
            chunk = await reads.next()
            if not chunk:
                break
            if stream is not None:
                if stream(chunk):
                    break
                continue
            total += len(chunk)
            if total > MAX_BODY_BYTES:
                raise HttpError(status, "The answer from {} is too long".format(host))
            parts.append(chunk)
        return status, b"".join(parts)
    finally:
        await _close(writer)


class _Body:
    def __init__(self, reader, headers):
        self._reader = reader
        self._chunked = headers.get("transfer-encoding", "").lower() == "chunked"
        length = headers.get("content-length")
        self._left = None if length is None else int(length)
        self._done = False

    async def next(self):
        if self._done:
            return b""
        if self._chunked and not self._left:
            size = int((await self._reader.readline()).split(b";", 1)[0].strip() or b"0", 16)
            if size == 0:
                self._done = True
                return b""
            self._left = size
        if self._left == 0:
            return b""
        chunk = await self._reader.read(
            4096 if self._left is None else min(4096, self._left)
        )
        if not chunk:
            if self._left:
                raise OSError("The connection ended early")
            return b""
        if self._left is not None:
            self._left -= len(chunk)
            if self._chunked and self._left == 0:
                await self._reader.readline()
        return chunk


class WebSocket:
    def __init__(self, reader, writer):
        self._reader = reader
        self._writer = writer

    @classmethod
    async def connect(cls, context, url, headers=None, cookies=None):
        host, path = _split_url(url)
        key = binascii.b2a_base64(os.urandom(16)).strip()
        fields = {
            "Upgrade": "websocket",
            "Connection": "Upgrade",
            "Sec-WebSocket-Key": key.decode(),
            "Sec-WebSocket-Version": "13",
        }
        fields.update(headers or {})
        if cookies is not None:
            cookies.add_to(fields)
        reader, writer = await _open(context, host)
        try:
            await _send_head(writer, "GET {} HTTP/1.1".format(path), host, fields)
            status, answer = await _read_head(reader)
            if status != 101:
                raise HttpError(status, "{} refused the live connection ({})".format(host, status))
            expected = binascii.b2a_base64(hashlib.sha1(key + _WEBSOCKET_GUID).digest()).strip()
            if dict(answer).get("sec-websocket-accept", "").encode() != expected:
                raise OSError("The live connection was not confirmed")
        except BaseException:
            await _close(writer)
            raise
        return cls(reader, writer)

    async def send(self, text):
        await self._send_frame(1, text.encode("utf-8"))

    async def receive(self):
        # Returns one whole message. F1 splits long ones into 4 KB frames.
        parts = []
        total = 0
        while True:
            first, second = await self._reader.readexactly(2)
            size = second & 0x7F
            if size == 126:
                size = int.from_bytes(await self._reader.readexactly(2), "big")
            elif size == 127:
                size = int.from_bytes(await self._reader.readexactly(8), "big")
            total += size
            if second & 0x80 or total > MAX_MESSAGE_BYTES:
                raise OSError("The live connection sent an invalid message")
            data = await self._reader.readexactly(size) if size else b""
            kind = first & 0x0F
            if kind == 8:
                raise OSError("The live connection was closed by F1")
            if kind == 9:
                await self._send_frame(10, data)
            if kind > 2:
                total -= size
                continue
            parts.append(data)
            if first & 0x80:
                return b"".join(parts)

    async def close(self):
        await _close(self._writer)

    def abort(self):
        # For callers that cannot wait.
        try:
            self._writer.close()
        except Exception:
            pass

    async def _send_frame(self, kind, data):
        size = len(data)
        if size < 126:
            header = bytes([0x80 | kind, 0x80 | size])
        else:
            header = bytes([0x80 | kind, 0x80 | 126]) + size.to_bytes(2, "big")
        mask = os.urandom(4)
        self._writer.write(
            header + mask + bytes([byte ^ mask[index % 4] for index, byte in enumerate(data)])
        )
        await self._writer.drain()


async def _open(context, host):
    # MicroPython needs the name to check the certificate against it.
    name, port = (host.split(":") + ["443"])[:2]
    return await asyncio.open_connection(name, int(port), ssl=context, server_hostname=name)


async def _close(writer):
    try:
        writer.close()
        await writer.wait_closed()
    except Exception:
        pass


async def _send_head(writer, first_line, host, fields):
    lines = [first_line, "Host: " + host, "User-Agent: " + USER_AGENT]
    lines.extend("{}: {}".format(name, value) for name, value in fields.items())
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
    await writer.drain()


async def _read_head(reader):
    # Returns the status and the (name, value) pairs; Set-Cookie can repeat.
    parts = (await reader.readline()).split(None, 2)
    if len(parts) < 2:
        raise OSError("The server did not answer")
    headers = []
    while True:
        line = (await reader.readline()).strip()
        if not line:
            return int(parts[1]), headers
        name, value = line.decode("utf-8").split(":", 1)
        headers.append((name.strip().lower(), value.strip()))


def _split_url(url):
    scheme, rest = url.split("://", 1)
    if scheme not in ("https", "wss"):
        raise ValueError("Only secure URLs are supported")
    host, _slash, path = rest.partition("/")
    return host, "/" + path
