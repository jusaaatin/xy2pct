"""Read finished sessions from F1's own timing archive, which needs an F1 TV login."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import re

from xy2pct.f1 import account, feed, records, web

ARCHIVE_URL = "https://livetiming.formula1.com/static/"
REQUEST_SECONDS = 300
# F1 sends the positions of a moment up to a few seconds later.
LATEST_ARRIVAL = timedelta(seconds=30)
TIMING_TOPICS = ("TimingData", "PitLaneTimeCollection")
STREAM_LINE = re.compile(r"(\d+):(\d\d):(\d\d(?:\.\d+)?)(.*)")

_token = None


class F1LoginError(Exception):
    """F1 needs a working F1 TV login before it gives any session."""


def parse_timestamp(value: str) -> datetime:
    """Parse F1's times, which have any number of decimals and are always UTC."""
    whole, _, fraction = value.removesuffix("Z").removesuffix("+00:00").partition(".")
    return datetime.fromisoformat(whole).replace(
        microsecond=int(fraction[:6].ljust(6, "0")), tzinfo=timezone.utc
    )


async def _sign_in(context: object) -> str:
    global _token

    if _token is None or not _token.usable():
        email = os.environ.get("F1TV_EMAIL")
        password = os.environ.get("F1TV_PASSWORD")
        if not email or not password:
            raise F1LoginError(
                "F1's archive needs an F1 TV Access, Pro or Premium account: "
                "set F1TV_EMAIL and F1TV_PASSWORD"
            )
        try:
            _token = await account.sign_in(context, email, password)
        except account.LoginError as error:
            raise F1LoginError(str(error)) from None
    return _token.value


async def _download(path: str) -> bytes:
    context = web.tls_context()
    headers = {"Authorization": f"Bearer {await _sign_in(context)}"}
    parts: list[bytes] = []
    status, _ = await web.request(
        context, "GET", ARCHIVE_URL + _quote_path(path), headers, consume=parts.append
    )
    if status == 401:
        raise F1LoginError("F1 did not accept the F1 TV login for its archive")
    if status != 200:
        raise web.HttpError(status, f"F1's archive returned status {status} for {path}")
    return b"".join(parts)


def _quote_path(path: str) -> str:
    return "/".join(web.quote(part) for part in path.split("/"))


def fetch(path: str) -> str:
    """Download one file of the archive, such as '2026/Index.json'."""
    try:
        data = asyncio.run(asyncio.wait_for(_download(path), REQUEST_SECONDS))
    except (EOFError, asyncio.TimeoutError):
        raise OSError(f"F1's archive did not send all of {path}") from None
    return data.decode("utf-8-sig")


def _has_ended(session: dict[str, object]) -> bool:
    # The times are local to the circuit, with an offset such as "08:00:00" beside.
    offset = str(session.get("GmtOffset") or "00:00:00")
    hours, minutes = offset.lstrip("-").split(":")[:2]
    ahead = timedelta(hours=int(hours), minutes=int(minutes))
    end = parse_timestamp(str(session["EndDate"]))
    end += ahead if offset.startswith("-") else -ahead
    return end <= datetime.now(timezone.utc)


def get_sessions(year: int) -> list[dict[str, object]]:
    """List the year's finished sessions in F1's archive."""
    sessions = []
    for meeting in json.loads(fetch(f"{year}/Index.json"))["Meetings"]:
        circuit = (meeting.get("Circuit") or {}).get("ShortName")
        for session in meeting.get("Sessions") or ():
            # A cancelled session has no path.
            if session.get("Path") and session.get("EndDate") and _has_ended(session):
                sessions.append(
                    {
                        "circuit_short_name": circuit,
                        "session_name": session.get("Name"),
                        "session_key": session.get("Key"),
                        "year": year,
                        "path": session["Path"],
                    }
                )
    return sessions


def _read_stream(text: str) -> list[tuple[timedelta, str]]:
    """Split a .jsonStream file into (time since the recording began, JSON) pairs."""
    lines = []
    for line in text.splitlines():
        match = STREAM_LINE.fullmatch(line.strip().lstrip("\ufeff"))
        if match:
            hours, minutes, seconds, content = match.groups()
            lines.append(
                (
                    timedelta(
                        hours=int(hours), minutes=int(minutes), seconds=float(seconds)
                    ),
                    content,
                )
            )
    return lines


class SessionRecording:
    """The laps, pit-lane visits and car positions of one finished session."""

    def __init__(self, session: dict[str, object]):
        self._path = str(session["path"])
        self._positions = _read_stream(self._fetch(feed.LOCATION_TOPIC))
        self._began = self._find_beginning()
        self.laps, self.pit_events = self._read_timing()

    def _fetch(self, topic: str) -> str:
        return fetch(f"{self._path}{topic}.jsonStream")

    def _find_beginning(self) -> datetime:
        # The archive does not say when a recording began, only how much later every
        # line came. No line can hold a position from after its own arrival, so the
        # line that arrived the quickest gives the time.
        candidates = []
        for offset, content in self._positions:
            samples = feed.inflate(json.loads(content)).get("Position")
            if samples:
                candidates.append(parse_timestamp(samples[-1]["Timestamp"]) - offset)
        if not candidates:
            raise RuntimeError("F1's archive has no car positions for this session")
        return max(candidates)

    def _read_timing(self) -> tuple[list[dict], list[dict]]:
        lines = []
        for topic in TIMING_TOPICS:
            try:
                text = self._fetch(topic)
            except web.HttpError:
                # The missing laps or pit lane are reported when they are needed.
                continue
            lines.extend(
                (offset, topic, content) for offset, content in _read_stream(text)
            )
        lines.sort(key=lambda line: line[0])
        converter = records.Converter()
        laps = {}
        pit_events = []
        for offset, topic, content in lines:
            utc = (self._began + offset).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            for kind, record in converter.update(topic, json.loads(content), utc):
                if kind == "laps":
                    # Every record holds all that is known of the lap by then.
                    laps[record["driver_number"], record["lap_number"]] = record
                elif kind == "pit":
                    pit_events.append(record)
        return list(laps.values()), pit_events

    def locations(
        self, driver_number: int, date_start: datetime, date_end: datetime
    ) -> list[dict[str, object]]:
        """Return the car's unchanged F1 coordinates between two moments."""
        locations = []
        for offset, content in self._positions:
            arrived = self._began + offset
            if not date_start <= arrived <= date_end + LATEST_ARRIVAL:
                continue
            for sample in feed.inflate(json.loads(content)).get("Position") or ():
                entry = (sample.get("Entries") or {}).get(str(driver_number))
                date = parse_timestamp(sample["Timestamp"])
                if entry and date_start < date < date_end:
                    locations.append(
                        {
                            "date": date.isoformat(),
                            "driver_number": driver_number,
                            "x": entry.get("X"),
                            "y": entry.get("Y"),
                            "z": entry.get("Z"),
                        }
                    )
        return locations
