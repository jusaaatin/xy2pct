"""Find how far along a circuit's track or pit lane a coordinate is."""

from functools import lru_cache
import re

import numpy as np

from .givetrackarray import givetrackarray


COORDINATE = re.compile(
    r"x:\s*(-?\d+(?:\.\d+)?),\s*y:\s*(-?\d+(?:\.\d+)?)(?:,\s*z:\s*(-?\d+(?:\.\d+)?))?"
)


def to_xyz_array(lines):
    return np.array(
        [
            [float(x), float(y), float(z or 0)]
            for x, y, z in COORDINATE.findall("\n".join(lines))
        ]
    )


@lru_cache(maxsize=None)
def _load_map(circuit_short_name):
    """Return the track and pit lane points, reading each map file only once."""
    _, track_lines, pit_lines = givetrackarray(circuit_short_name)
    return to_xyz_array(track_lines), to_xyz_array(pit_lines)


def _nearest(points, point):
    """Return the index of the nearest point and its squared distance."""
    distances = np.sum((points[:, : len(point)] - point) ** 2, axis=1)
    index = int(np.argmin(distances))
    return index, distances[index]


def xy2pct(x, y, z=None, circuit_short_name=None):
    """Return (on_track, percentage) for a position on the named circuit.

    on_track is False when the nearest map point is in the pit lane, and the
    percentage is then along the pit lane. z may be left out: xy2pct(x, y, name).
    """
    if isinstance(z, str) and circuit_short_name is None:
        z, circuit_short_name = None, z
    if circuit_short_name is None:
        raise ValueError("circuit_short_name is required, such as 'Singapore'")

    track, pit_lane = _load_map(circuit_short_name)
    point = np.array([x, y] if z is None else [x, y, z])
    track_index, track_distance = _nearest(track, point)
    pit_index, pit_distance = _nearest(pit_lane, point)

    if track_distance <= pit_distance:
        return True, track_index / len(track) * 100
    return False, pit_index / len(pit_lane) * 100
