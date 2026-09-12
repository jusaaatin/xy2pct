"""Plot a generated map using its display rotation and an equal XY scale."""

from __future__ import annotations

import argparse
from math import cos, radians, sin
from pathlib import Path


TRACK_DATA_DIRECTORY = Path(__file__).resolve().parents[1] / "expy"


def file_to_array(
    circuit_short_name: str,
) -> tuple[float, list[str], list[str]]:
    file_path = TRACK_DATA_DIRECTORY / f"{circuit_short_name}.txt"
    if not file_path.is_file():
        raise FileNotFoundError(f"Track map does not exist: {file_path}")

    rotation = 0.0
    track_coordinates = []
    pit_lane_coordinates = []
    current_section = None
    for raw_line in file_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line == "Track":
            current_section = track_coordinates
        elif line == "Pit Lane":
            current_section = pit_lane_coordinates
        elif line.lower().startswith("rotation:") and current_section is None:
            rotation = float(line.split(":", 1)[1].strip())
        elif current_section is not None:
            current_section.append(line)
    return rotation, track_coordinates, pit_lane_coordinates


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
        rotation, track_lines, pit_lines = file_to_array(circuit_short_name)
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
