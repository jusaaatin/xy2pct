"""Generate chronological track and pit-lane maps from OpenF1 location data."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from math import hypot
from pathlib import Path
import sys
from urllib.parse import urlencode


# Make direct execution use this checkout instead of an older installed copy.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from xy2pct.openf1 import get_json


TRACK_DATA_DIRECTORY = Path(__file__).resolve().parents[1] / "expy"
DEFAULT_CLEARANCE_GAP = 50.0
LOCATION_TIME_BUFFER = timedelta(seconds=1)
MINIMUM_PIT_LANE_SECONDS = 15.0
MAXIMUM_PIT_LANE_SECONDS = 120.0
MINIMUM_PIT_POINTS = 5
MINIMUM_PIT_LENGTH = 500.0
MAXIMUM_PIT_ENDPOINT_GAP = 1500.0
PIT_LOCATION_CONTEXT = timedelta(seconds=20)
PIT_TRACK_CLEARANCE = 150.0


def _openf1_url(endpoint: str, **parameters: object) -> str:
    query = urlencode(
        [(key, value) for key, value in parameters.items() if value is not None]
    )
    return f"https://api.openf1.org/v1/{endpoint}?{query}"


def _timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def get_session_info(
    circuit_short_name: str,
    session_name: str,
    year: int,
) -> dict[str, object]:
    sessions = get_json(
        _openf1_url(
            "sessions",
            circuit_short_name=circuit_short_name,
            session_name=session_name,
            year=year,
        )
    )
    if not sessions:
        raise RuntimeError(
            f"No {year} {session_name!r} session found for {circuit_short_name!r}"
        )
    if len(sessions) > 1:
        raise RuntimeError(
            f"Expected one session for {circuit_short_name!r}, found {len(sessions)}"
        )
    return sessions[0]


def select_reference_lap(laps: list[dict[str, object]]) -> dict[str, object]:
    candidates = [
        lap
        for lap in laps
        if lap.get("date_start")
        and isinstance(lap.get("lap_duration"), (int, float))
        and lap["lap_duration"] > 0
        and not lap.get("is_pit_out_lap")
        and all(
            isinstance(lap.get(field), (int, float))
            for field in (
                "duration_sector_1",
                "duration_sector_2",
                "duration_sector_3",
            )
        )
    ]
    if not candidates:
        raise RuntimeError("The session has no complete non-pit-out lap")
    return min(candidates, key=lambda lap: lap["lap_duration"])


def select_pit_event(
    pit_events: list[dict[str, object]],
    preferred_driver_number: int,
) -> dict[str, object]:
    candidates = [
        event
        for event in pit_events
        if event.get("date")
        and isinstance(event.get("lane_duration"), (int, float))
        and MINIMUM_PIT_LANE_SECONDS
        <= event["lane_duration"]
        <= MAXIMUM_PIT_LANE_SECONDS
    ]
    if not candidates:
        raise RuntimeError("The session has no complete pit-lane traversal")

    return pit_event_candidates(candidates, preferred_driver_number)[0]


def pit_event_candidates(
    pit_events: list[dict[str, object]],
    preferred_driver_number: int,
) -> list[dict[str, object]]:
    candidates = [
        event
        for event in pit_events
        if event.get("date")
        and isinstance(event.get("lane_duration"), (int, float))
        and MINIMUM_PIT_LANE_SECONDS
        <= event["lane_duration"]
        <= MAXIMUM_PIT_LANE_SECONDS
    ]
    # A shorter traversal is less likely to contain a stationary interval that
    # contributes many redundant samples around a pit box. Prefer the track
    # driver's trace, but retain other drivers as geometric fallbacks.
    return sorted(
        candidates,
        key=lambda event: (
            event.get("driver_number") != preferred_driver_number,
            event["lane_duration"],
        ),
    )


def _get_locations(
    session_key: int,
    driver_number: int,
    date_start: datetime,
    date_end: datetime,
) -> list[dict[str, object]]:
    locations = get_json(
        _openf1_url(
            "location",
            session_key=session_key,
            driver_number=driver_number,
            **{
                "date>": (date_start - LOCATION_TIME_BUFFER).isoformat(),
                "date<": (date_end + LOCATION_TIME_BUFFER).isoformat(),
            },
        )
    )
    usable = [
        point
        for point in locations
        if point.get("date")
        and isinstance(point.get("x"), (int, float))
        and isinstance(point.get("y"), (int, float))
        and isinstance(point.get("z"), (int, float))
        and not (point["x"] == 0 and point["y"] == 0)
    ]
    usable.sort(key=lambda point: _timestamp(point["date"]))
    if not usable:
        raise RuntimeError(
            f"No locations found for driver {driver_number} in the selected interval"
        )

    # Keep actual OpenF1 coordinates, choosing the samples nearest the timing
    # boundaries instead of synthesising/interpolating new coordinates.
    first = min(
        range(len(usable)),
        key=lambda index: abs(
            (_timestamp(usable[index]["date"]) - date_start).total_seconds()
        ),
    )
    last = min(
        range(len(usable)),
        key=lambda index: abs(
            (_timestamp(usable[index]["date"]) - date_end).total_seconds()
        ),
    )
    if first > last:
        raise RuntimeError("Location timestamps do not follow the selected interval")
    return usable[first : last + 1]


def _distance_to_segment(
    point: dict[str, object],
    start: dict[str, object],
    end: dict[str, object],
) -> float:
    segment_x = end["x"] - start["x"]
    segment_y = end["y"] - start["y"]
    length_squared = segment_x * segment_x + segment_y * segment_y
    if length_squared == 0:
        return _distance(point, start)
    progress = (
        (point["x"] - start["x"]) * segment_x
        + (point["y"] - start["y"]) * segment_y
    ) / length_squared
    progress = max(0.0, min(1.0, progress))
    nearest = {
        "x": start["x"] + progress * segment_x,
        "y": start["y"] + progress * segment_y,
    }
    return _distance(point, nearest)


def _distance_to_track(
    point: dict[str, object],
    track: list[dict[str, object]],
) -> float:
    return min(
        _distance_to_segment(point, start, end)
        for start, end in zip(track, track[1:] + track[:1])
    )


def get_pit_lane_locations(
    session_key: int,
    driver_number: int,
    pit_start: datetime,
    pit_end: datetime,
    track: list[dict[str, object]],
    track_clearance: float = PIT_TRACK_CLEARANCE,
    clearance_gap: float = DEFAULT_CLEARANCE_GAP,
) -> list[dict[str, object]]:
    """Return a pit traversal plus safe, real OpenF1 entry/exit samples.

    The pit event timestamps define the guaranteed pit-lane core. Samples just
    outside that interval contain the physical entry and exit curves. Extend
    into those samples only while they remain outside a protected corridor
    around the main-loop polyline, so normal racing-line locations still match
    the track rather than the pit lane.
    """
    if track_clearance < 0:
        raise ValueError("track_clearance must not be negative")

    locations = get_json(
        _openf1_url(
            "location",
            session_key=session_key,
            driver_number=driver_number,
            **{
                "date>": (pit_start - PIT_LOCATION_CONTEXT).isoformat(),
                "date<": (pit_end + PIT_LOCATION_CONTEXT).isoformat(),
            },
        )
    )
    usable = [
        point
        for point in locations
        if point.get("date")
        and isinstance(point.get("x"), (int, float))
        and isinstance(point.get("y"), (int, float))
        and isinstance(point.get("z"), (int, float))
        and not (point["x"] == 0 and point["y"] == 0)
    ]
    usable.sort(key=lambda point: _timestamp(point["date"]))
    if not usable:
        raise RuntimeError(
            f"No locations found for driver {driver_number} in the selected interval"
        )

    first = min(
        range(len(usable)),
        key=lambda index: abs(
            (_timestamp(usable[index]["date"]) - pit_start).total_seconds()
        ),
    )
    last = min(
        range(len(usable)),
        key=lambda index: abs(
            (_timestamp(usable[index]["date"]) - pit_end).total_seconds()
        ),
    )
    if first > last:
        raise RuntimeError("Location timestamps do not follow the pit interval")

    entry_start = first
    best_entry_clearance = _distance_to_track(usable[first], track)
    candidate_index = first - 1
    while candidate_index >= 0:
        candidate = usable[candidate_index]
        candidate_clearance = _distance_to_track(candidate, track)
        if candidate_clearance < track_clearance:
            break
        if candidate_clearance < best_entry_clearance:
            entry_start = candidate_index
            best_entry_clearance = candidate_clearance
        candidate_index -= 1

    exit_end = last
    best_exit_clearance = _distance_to_track(usable[last], track)
    candidate_index = last + 1
    while candidate_index < len(usable):
        candidate = usable[candidate_index]
        candidate_clearance = _distance_to_track(candidate, track)
        if candidate_clearance < track_clearance:
            break
        if candidate_clearance < best_exit_clearance:
            exit_end = candidate_index
            best_exit_clearance = candidate_clearance
        candidate_index += 1

    # Deduplicate the approach, timed pit-event core, and exit separately. This
    # preserves the exact core that the original generator exported while only
    # adding real samples before and after it.
    entry = deduplicate_locations(usable[entry_start:first], clearance_gap)
    core = deduplicate_locations(usable[first : last + 1], clearance_gap)
    exit_points = deduplicate_locations(
        usable[last + 1 : exit_end + 1],
        clearance_gap,
    )
    return entry + core + exit_points


def deduplicate_locations(
    locations: list[dict[str, object]],
    clearance_gap: float = DEFAULT_CLEARANCE_GAP,
) -> list[dict[str, object]]:
    """Remove only consecutive nearby samples while retaining temporal order."""
    if clearance_gap < 0:
        raise ValueError("clearance_gap must not be negative")

    retained: list[dict[str, object]] = []
    for location in locations:
        if not retained:
            retained.append(location)
            continue
        previous = retained[-1]
        if (
            hypot(
                location["x"] - previous["x"],
                location["y"] - previous["y"],
            )
            > clearance_gap
        ):
            retained.append(location)

    if locations and retained[-1] is not locations[-1]:
        retained.append(locations[-1])
    return retained


def _distance(first: dict[str, object], second: dict[str, object]) -> float:
    return hypot(first["x"] - second["x"], first["y"] - second["y"])


def pit_lane_is_usable(
    pit_lane: list[dict[str, object]],
    track: list[dict[str, object]],
) -> bool:
    if len(pit_lane) < MINIMUM_PIT_POINTS:
        return False
    length = sum(
        _distance(first, second)
        for first, second in zip(pit_lane, pit_lane[1:])
    )
    if length < MINIMUM_PIT_LENGTH:
        return False
    return all(
        min(_distance(endpoint, track_point) for track_point in track)
        <= MAXIMUM_PIT_ENDPOINT_GAP
        for endpoint in (pit_lane[0], pit_lane[-1])
    )


def _format_coordinate(point: dict[str, object]) -> str:
    return f"x: {point['x']}, y: {point['y']}, z: {point['z']}"


def export_to_file(
    track: list[dict[str, object]],
    pit_lane: list[dict[str, object]],
    circuit_short_name: str,
    rotation_degrees: float = 0.0,
) -> Path:
    TRACK_DATA_DIRECTORY.mkdir(parents=True, exist_ok=True)
    file_path = TRACK_DATA_DIRECTORY / f"{circuit_short_name}.txt"
    track_text = "\n".join(_format_coordinate(point) for point in track)
    pit_text = "\n".join(_format_coordinate(point) for point in pit_lane)
    file_path.write_text(
        f"Rotation: {rotation_degrees:g}\n"
        f"Track\n{track_text}\n\nPit Lane\n{pit_text}\n",
        encoding="utf-8",
    )
    return file_path


def plot_locations(
    circuit_short_name: str,
    track: list[dict[str, object]],
    pit_lane: list[dict[str, object]],
) -> None:
    import matplotlib.pyplot as plt
    import numpy as np

    track_x = [point["x"] for point in track]
    track_y = [point["y"] for point in track]
    pit_x = [point["x"] for point in pit_lane]
    pit_y = [point["y"] for point in pit_lane]

    plt.scatter(
        track_x,
        track_y,
        c=plt.cm.winter(np.linspace(0, 1, len(track))),
        s=10,
        label="Track",
    )
    plt.scatter(
        pit_x,
        pit_y,
        c=plt.cm.autumn(np.linspace(0, 1, len(pit_lane))),
        s=10,
        label="Pit lane",
    )
    plt.scatter(
        track_x[0], track_y[0], c="red", marker="x", s=60, label="Start line"
    )
    plt.scatter(
        pit_x[0], pit_y[0], c="orange", marker="x", s=60, label="Pit entry"
    )
    plt.axis("equal")
    plt.title(f"{circuit_short_name} track and pit lane")
    plt.legend()
    plt.show()


def generate_lap_array(
    circuit_short_name: str,
    session_name: str = "Qualifying",
    year: int | None = None,
    clearance_gap: float = DEFAULT_CLEARANCE_GAP,
    rotation_degrees: float = 0.0,
) -> tuple[Path, dict[str, object], dict[str, object], int, int]:
    year = year or datetime.now(timezone.utc).year
    session = get_session_info(circuit_short_name, session_name, year)
    session_key = session["session_key"]

    laps = get_json(_openf1_url("laps", session_key=session_key))
    reference_lap = select_reference_lap(laps)
    driver_number = reference_lap["driver_number"]
    lap_start = _timestamp(reference_lap["date_start"])
    lap_end = lap_start + timedelta(seconds=reference_lap["lap_duration"])
    track = deduplicate_locations(
        _get_locations(session_key, driver_number, lap_start, lap_end),
        clearance_gap,
    )

    pit_events = get_json(_openf1_url("pit", session_key=session_key))
    pit_event = None
    pit_lane = None
    for candidate in pit_event_candidates(pit_events, driver_number):
        pit_end = _timestamp(candidate["date"])
        pit_start = pit_end - timedelta(seconds=candidate["lane_duration"])
        try:
            candidate_lane = get_pit_lane_locations(
                session_key,
                candidate["driver_number"],
                pit_start,
                pit_end,
                track,
                clearance_gap=clearance_gap,
            )
        except RuntimeError:
            continue
        if pit_lane_is_usable(candidate_lane, track):
            pit_event = candidate
            pit_lane = candidate_lane
            break
    if pit_event is None or pit_lane is None:
        raise RuntimeError("The session has no geometrically complete pit lane")

    file_path = export_to_file(
        track,
        pit_lane,
        circuit_short_name,
        rotation_degrees,
    )
    return file_path, reference_lap, pit_event, len(track), len(pit_lane)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("circuit_short_name")
    parser.add_argument("--session-name", default="Qualifying")
    parser.add_argument("--year", type=int)
    parser.add_argument("--clearance-gap", type=float, default=DEFAULT_CLEARANCE_GAP)
    parser.add_argument(
        "--rotation",
        type=float,
        default=0.0,
        help="counter-clockwise display rotation in degrees",
    )
    parser.add_argument("--plot", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    result = generate_lap_array(
        args.circuit_short_name,
        session_name=args.session_name,
        year=args.year,
        clearance_gap=args.clearance_gap,
        rotation_degrees=args.rotation,
    )
    file_path, lap, pit_event, track_count, pit_count = result
    print(
        f"Exported {track_count} track points and {pit_count} pit-lane points "
        f"to {file_path}"
    )
    print(
        f"Track: driver {lap['driver_number']}, lap {lap['lap_number']}, "
        f"{lap['lap_duration']} seconds, starting {lap['date_start']}"
    )
    print(
        f"Pit lane: driver {pit_event['driver_number']}, lap "
        f"{pit_event['lap_number']}, {pit_event['lane_duration']} seconds"
    )

    if args.plot:
        from xy2pct.givetrackarray import givetrackarray

        _, track_lines, pit_lines = givetrackarray(args.circuit_short_name)

        def parse(lines: list[str]) -> list[dict[str, float]]:
            points = []
            for line in lines:
                values = dict(
                    part.strip().split(": ", 1) for part in line.split(",")
                )
                points.append(
                    {axis: float(values[axis]) for axis in ("x", "y", "z")}
                )
            return points

        plot_locations(
            args.circuit_short_name,
            parse(track_lines),
            parse(pit_lines),
        )


if __name__ == "__main__":
    main()
