"""Plot a generated map using its display rotation and an equal XY scale."""

from __future__ import annotations

import argparse
from math import cos, radians, sin
from pathlib import Path
import sys


# Make direct execution use this checkout instead of an older installed copy.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from xy2pct.givetrackarray import givetrackarray


def read_map(circuit_short_name: str) -> tuple[float, list[str], list[str]]:
    """Return a map's display rotation, track lines and pit-lane lines."""
    first_line = givetrackarray(circuit_short_name, raw=True).splitlines()[0]
    label, _, value = first_line.partition(":")
    rotation = float(value) if label.strip().lower() == "rotation" else 0.0
    _, track_lines, pit_lines = givetrackarray(circuit_short_name)
    return rotation, track_lines, pit_lines


def _point(coordinate: str) -> tuple[float, float]:
    values = dict(
        component.strip().split(":", 1) for component in coordinate.split(",")
    )
    return float(values["x"]), float(values["y"])


def _rotate(point: tuple[float, float], rotation: float) -> tuple[float, float]:
    angle = radians(rotation)
    x, y = point
    return (
        x * cos(angle) - y * sin(angle),
        x * sin(angle) + y * cos(angle),
    )


def plot(circuit_short_name: str) -> None:
    import matplotlib.pyplot as plt
    import numpy as np
    from matplotlib.widgets import Button

    figure, axis = plt.subplots()
    plt.subplots_adjust(bottom=0.2)

    def draw() -> None:
        rotation, track_lines, pit_lines = read_map(circuit_short_name)
        track = [_rotate(_point(line), rotation) for line in track_lines]
        pit_lane = [_rotate(_point(line), rotation) for line in pit_lines]
        axis.clear()
        axis.scatter(
            [point[0] for point in track],
            [point[1] for point in track],
            c=plt.cm.winter(np.linspace(0, 1, len(track))),
            s=10,
        )
        axis.scatter(
            [point[0] for point in pit_lane],
            [point[1] for point in pit_lane],
            c=plt.cm.autumn(np.linspace(0, 1, len(pit_lane))),
            s=10,
        )
        axis.scatter(*track[0], color="red", marker="x", s=60)
        axis.scatter(*pit_lane[0], color="orange", marker="x", s=60)
        axis.set_aspect("equal", adjustable="box")
        axis.set_title(
            f"{circuit_short_name} Track and Pit Lane ({rotation:g} degrees)"
        )

    draw()
    button_axis = plt.axes([0.4, 0.05, 0.2, 0.075])
    reload_button = Button(button_axis, "Reload")

    def reload(_event) -> None:
        draw()
        figure.canvas.draw_idle()

    reload_button.on_clicked(reload)
    plt.show()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("circuit_short_name")
    arguments = parser.parse_args()
    plot(arguments.circuit_short_name)


if __name__ == "__main__":
    main()
