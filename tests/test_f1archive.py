import base64
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import AsyncMock
import zlib

import pytest

from xy2pct import f1archive
from xy2pct.f1 import account, web
from xy2pct.mapgeneration import generatelaparray

BEGAN = datetime(2026, 7, 4, 14, 0, 0, tzinfo=timezone.utc)


def line(seconds, data):
    minutes, seconds = divmod(seconds, 60)
    return f"00:{minutes:02.0f}:{seconds:06.3f}{json.dumps(data)}"


def positions(second, x, y):
    # F1 sends each position a moment after it was measured.
    packer = zlib.compressobj(wbits=-15)
    stamp = (BEGAN + timedelta(seconds=second)).strftime("%Y-%m-%dT%H:%M:%S.%f0Z")
    entry = {"Status": "OnTrack", "X": 1000 + x, "Y": y, "Z": 1965}
    data = {"Position": [{"Timestamp": stamp, "Entries": {"4": entry}}]}
    raw = packer.compress(json.dumps(data).encode()) + packer.flush()
    return base64.b64encode(raw).decode()


def timing(**values):
    return {"Lines": {"4": values}}


def sector(index, value):
    return {"Sectors": {str(index): {"Value": value}}}


@pytest.fixture
def archive(monkeypatch):
    # A car that drives a 60-second lap round a square, and then through the pits.
    route = []
    for second in range(0, 200):
        side, along = divmod((second % 60) * 100, 1500)
        x, y = ((along, 0), (1500, along), (1500 - along, 1500), (0, 1500 - along))[side]
        if 130 <= second <= 150:
            x, y = (second - 130) * 75, 100
        route.append(line(second + (0.2 if second % 7 else 0), positions(second, x, y)))
    laps = [
        line(1, timing(NumberOfLaps=1, Sectors=[{"Value": ""}] * 3)),
        line(5, timing(InPit=False)),
        line(60, timing(NumberOfLaps=2)),
        line(80, timing(**sector(0, "20.000"))),
        line(100, timing(**sector(1, "20.000"))),
        line(120, timing(NumberOfLaps=3, LastLapTime={"Value": "1:00.000"}, **sector(2, "20.000"))),
    ]
    files = {
        "2026/Index.json": json.dumps(
            {
                "Meetings": [
                    {
                        "Circuit": {"ShortName": "Square"},
                        "Sessions": [
                            {
                                "Key": 7, "Name": "Qualifying", "Path": "2026/Square/Q/",
                                "EndDate": "2026-07-04T16:00:00", "GmtOffset": "01:00:00",
                            },
                            {"Key": 8, "Name": "Race", "EndDate": "2026-07-05T16:00:00"},
                            {
                                "Key": 9, "Name": "Practice 1", "Path": "2026/Square/P/",
                                "EndDate": "2999-07-05T16:00:00", "GmtOffset": "-05:00:00",
                            },
                        ],
                    }
                ]
            }
        ),
        "2026/Square/Q/Position.z.jsonStream": "\r\n".join(route),
        "2026/Square/Q/TimingData.jsonStream": "\r\n".join(laps),
        "2026/Square/Q/PitLaneTimeCollection.jsonStream": line(
            150, {"PitTimes": {"4": {"Duration": "20.0", "Lap": "3"}}}
        ),
    }

    def fetch(path):
        if path not in files:
            raise web.HttpError(404, "missing")
        return files[path]

    monkeypatch.setattr(f1archive, "fetch", fetch)
    return files


def test_only_finished_sessions_that_were_held_are_listed(archive):
    assert f1archive.get_sessions(2026) == [
        {
            "circuit_short_name": "Square",
            "session_name": "Qualifying",
            "session_key": 7,
            "year": 2026,
            "path": "2026/Square/Q/",
        }
    ]


def test_a_recording_gives_laps_pit_events_and_unchanged_coordinates(archive):
    recording = f1archive.SessionRecording(f1archive.get_sessions(2026)[0])

    lap = generatelaparray.select_reference_lap(recording.laps)
    assert (lap["lap_number"], lap["lap_duration"]) == (2, 60.0)
    assert lap["date_start"] == "2026-07-04T14:01:00.000000+00:00"
    assert recording.pit_events[0]["lane_duration"] == 20.0
    points = recording.locations(
        4, BEGAN + timedelta(seconds=59.5), BEGAN + timedelta(seconds=61.5)
    )
    assert [(point["x"], point["y"], point["z"]) for point in points] == [
        (1000, 0, 1965),
        (1100, 0, 1965),
    ]


def test_a_map_is_generated_from_the_archive(archive, tmp_path, monkeypatch):
    monkeypatch.setattr(generatelaparray, "TRACK_DATA_DIRECTORY", tmp_path)

    path, *_, track_count, pit_count = generatelaparray.generate_lap_array(
        "Square", year=2026
    )

    text = path.read_text(encoding="utf-8")
    assert text.startswith("Rotation: 0\nTrack\nx: 1000, y: 0, z: 1965\n")
    assert "Pit Lane\nx: 1000, y: 100, z: 1965\n" in text
    assert (track_count, pit_count) == (61, 21)


def test_a_session_without_positions_is_said_plainly(archive):
    archive["2026/Square/Q/Position.z.jsonStream"] = ""
    with pytest.raises(RuntimeError, match="no car positions"):
        f1archive.SessionRecording(f1archive.get_sessions(2026)[0])


@pytest.mark.parametrize("decimals", ["", ".5", ".123", ".1234567"])
def test_f1s_times_are_read_with_any_number_of_decimals(decimals):
    parsed = f1archive.parse_timestamp(f"2026-07-04T14:00:01{decimals}Z")
    assert parsed.replace(microsecond=0) == BEGAN + timedelta(seconds=1)
    assert parsed.microsecond == int((decimals[1:7] or "0").ljust(6, "0"))


def answer(status, body=b""):
    async def request(context, method, url, headers, consume):
        request.seen = (url, headers)
        if status == 200:
            consume(body)
        return status, b""

    return request


@pytest.fixture
def login(monkeypatch):
    monkeypatch.setattr(f1archive, "_token", None)
    monkeypatch.setenv("F1TV_EMAIL", "me@example.com")
    monkeypatch.setenv("F1TV_PASSWORD", "secret")
    sign_in = AsyncMock(return_value=account.Token("token-1", account.unix_time() + 9999))
    monkeypatch.setattr(f1archive.account, "sign_in", sign_in)
    return sign_in


def test_the_archive_is_read_with_one_f1tv_login(login, monkeypatch):
    request = answer(200, b"\xef\xbb\xbf{}")
    monkeypatch.setattr(f1archive.web, "request", request)

    assert f1archive.fetch("2026/São Paulo/Index.json") == "{}"
    assert f1archive.fetch("2026/Index.json") == "{}"

    login.assert_awaited_once()
    assert request.seen == (
        "https://livetiming.formula1.com/static/2026/Index.json",
        {"Authorization": "Bearer token-1"},
    )


@pytest.mark.parametrize("status, error", [(401, f1archive.F1LoginError), (404, web.HttpError)])
def test_a_refused_login_is_not_taken_for_a_missing_session(login, monkeypatch, status, error):
    monkeypatch.setattr(f1archive.web, "request", answer(status))
    with pytest.raises(error):
        f1archive.fetch("2026/Index.json")


def test_a_missing_login_is_said_plainly(login, monkeypatch):
    monkeypatch.delenv("F1TV_PASSWORD")
    with pytest.raises(f1archive.F1LoginError, match="set F1TV_EMAIL and F1TV_PASSWORD"):
        f1archive.fetch("2026/Index.json")
    login.assert_not_awaited()
