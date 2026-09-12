"""Generate the available 2026 calendar maps plus Imola."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import time
from urllib.error import HTTPError, URLError

from xy2pct.mapgeneration.generatelaparray import (
    _openf1_url,
    generate_lap_array,
)
from xy2pct.openf1 import get_json


# FastF1's circuit-info rotations provide the common broadcast-style
# orientations. Madring is matched directly to the supplied F1 preview because
# FastF1 does not have metadata for the new circuit yet.
CIRCUIT_ROTATIONS = {
    "Austin": 0.0,
    "Baku": 357.0,
    "Catalunya": 303.0,
    "Hungaroring": 40.0,
    "Interlagos": 258.0,
    "Jeddah": 104.0,
    "Kuala Lumpur": None,
    "Las Vegas": 90.0,
    "Lusail": 61.0,
    "Madring": 270.0,
    "Melbourne": 44.0,
    "Mexico City": 36.0,
    "Miami": 2.0,
    "Monte Carlo": 315.0,
    "Montreal": 62.0,
    "Monza": 95.0,
    "Sakhir": 92.0,
    "Shanghai": 237.0,
    "Silverstone": 92.0,
    "Singapore": 335.0,
    "Spa-Francorchamps": 91.0,
    "Spielberg": 1.0,
    "Suzuka": 49.0,
    "Yas Marina Circuit": 280.0,
    "Zandvoort": 0.0,
    "Imola": 0.0,
}

SESSION_PREFERENCE = (
    "Qualifying",
    "Sprint Qualifying",
    "Practice 3",
    "Practice 2",
    "Practice 1",
    "Race",
)
SOURCE_YEARS = (2026, 2025, 2024, 2023)
NETWORK_ATTEMPTS = 3


def _completed_sessions(years: tuple[int, ...]) -> list[dict[str, object]]:
    now = datetime.now(timezone.utc)
    sessions = []
    for year in years:
        for session in get_json(_openf1_url("sessions", year=year)):
            date_end = session.get("date_end")
            if not date_end:
                continue
            completed = datetime.fromisoformat(
                str(date_end).replace("Z", "+00:00")
            )
            if completed <= now:
                sessions.append(session)
    return sessions


def source_candidates(
    circuit_short_name: str,
    sessions: list[dict[str, object]],
) -> list[tuple[int, str]]:
    if circuit_short_name == "Madring":
        return [(2026, "Practice 3")]

    circuit_sessions = [
        session
        for session in sessions
        if session.get("circuit_short_name") == circuit_short_name
    ]
    return [
        (year, session_name)
        for year in SOURCE_YEARS
        for session_name in SESSION_PREFERENCE
        if any(
            session.get("year") == year
            and session.get("session_name") == session_name
            for session in circuit_sessions
        )
    ]


def generate_calendar(
    circuit_names: list[str] | None = None,
) -> tuple[list[str], dict[str, str]]:
    wanted = circuit_names or list(CIRCUIT_ROTATIONS)
    unknown = sorted(set(wanted) - set(CIRCUIT_ROTATIONS))
    if unknown:
        raise ValueError(f"Unknown circuits: {', '.join(unknown)}")

    sessions = _completed_sessions(SOURCE_YEARS)
    generated = []
    unavailable = {}
    for circuit_short_name in wanted:
        rotation = CIRCUIT_ROTATIONS[circuit_short_name]
        if rotation is None:
            unavailable[circuit_short_name] = "no display rotation or location data"
            continue
        candidates = source_candidates(circuit_short_name, sessions)
        if not candidates:
            unavailable[circuit_short_name] = "no completed OpenF1 source session"
            continue
        last_error = None
        for year, session_name in candidates:
            source_missing = False
            for attempt in range(1, NETWORK_ATTEMPTS + 1):
                try:
                    generate_lap_array(
                        circuit_short_name,
                        session_name=session_name,
                        year=year,
                        rotation_degrees=rotation,
                    )
                except HTTPError as error:
                    last_error = error
                    source_missing = True
                    break
                except URLError as error:
                    last_error = error
                    if attempt == NETWORK_ATTEMPTS:
                        raise RuntimeError(
                            f"OpenF1 remained unavailable while generating "
                            f"{circuit_short_name}"
                        ) from error
                    time.sleep(attempt)
                    continue
                except RuntimeError as error:
                    last_error = error
                    source_missing = True
                    break
                else:
                    break
            if source_missing:
                continue
            break
        else:
            unavailable[circuit_short_name] = str(last_error)
            continue
        generated.append(circuit_short_name)
        print(
            f"Generated {circuit_short_name} from {year} {session_name} "
            f"with rotation {rotation:g} degrees"
        )
    return generated, unavailable


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("circuits", nargs="*")
    return parser.parse_args()


def main() -> None:
    arguments = _parse_args()
    generated, unavailable = generate_calendar(arguments.circuits or None)
    print(f"Generated {len(generated)} maps")
    for name, reason in unavailable.items():
        print(f"Unavailable: {name}: {reason}")


if __name__ == "__main__":
    main()
