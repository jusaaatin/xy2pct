from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from xy2pct.mapgeneration import generatelaparray


def location(x, y, z=0, second=0):
    return {
        "x": x,
        "y": y,
        "z": z,
        "date": datetime(2026, 1, 1, 0, 0, second, tzinfo=timezone.utc).isoformat(),
    }


def test_select_reference_lap_uses_fastest_complete_non_pit_out_lap():
    laps = [
        {
            "lap_number": 1,
            "date_start": "2026-01-01T00:00:00+00:00",
            "lap_duration": 80.0,
            "duration_sector_1": 20.0,
            "duration_sector_2": 30.0,
            "duration_sector_3": 30.0,
            "is_pit_out_lap": True,
        },
        {
            "lap_number": 2,
            "date_start": "2026-01-01T00:02:00+00:00",
            "lap_duration": 82.0,
            "duration_sector_1": 22.0,
            "duration_sector_2": 30.0,
            "duration_sector_3": 30.0,
            "is_pit_out_lap": False,
        },
        {
            "lap_number": 3,
            "date_start": "2026-01-01T00:04:00+00:00",
            "lap_duration": 81.0,
            "duration_sector_1": 21.0,
            "duration_sector_2": 30.0,
            "duration_sector_3": 30.0,
            "is_pit_out_lap": False,
        },
    ]

    assert generatelaparray.select_reference_lap(laps)["lap_number"] == 3


def test_deduplicate_locations_only_removes_consecutive_nearby_points():
    points = [
        location(0, 0, second=0),
        location(10, 10, second=1),
        location(100, 0, second=2),
        location(0, 0, z=50, second=3),
    ]

    result = generatelaparray.deduplicate_locations(points, clearance_gap=50)

    assert result == [points[0], points[2], points[3]]


def test_deduplicate_locations_keeps_final_boundary_sample():
    points = [location(0, 0, second=0), location(10, 0, second=1)]

    assert generatelaparray.deduplicate_locations(points, 50) == points


def test_pit_event_candidates_prefer_reference_driver_and_reject_pauses():
    events = [
        {"driver_number": 1, "date": "date", "lane_duration": 25.0},
        {"driver_number": 3, "date": "date", "lane_duration": 38.0},
        {"driver_number": 3, "date": "date", "lane_duration": 2400.0},
    ]

    assert generatelaparray.pit_event_candidates(events, 3) == [
        events[1],
        events[0],
    ]


def test_pit_lane_validation_rejects_short_or_detached_trace():
    track = [location(0, 0), location(1000, 0)]
    usable = [
        location(0, 100),
        location(200, 100),
        location(400, 100),
        location(600, 100),
        location(1000, 100),
    ]
    detached = [dict(point, y=5000) for point in usable]

    assert generatelaparray.pit_lane_is_usable(usable, track)
    assert not generatelaparray.pit_lane_is_usable(usable[:2], track)
    assert not generatelaparray.pit_lane_is_usable(detached, track)


def test_pit_lane_context_keeps_real_samples_until_track_clearance():
    track = [location(0, 0), location(1000, 0)]
    samples = [
        location(0, 0, second=0),
        location(100, 100, second=1),
        location(200, 160, second=2),
        location(300, 300, second=3),
        location(700, 300, second=4),
        location(800, 160, second=5),
        location(900, 100, second=6),
        location(1000, 0, second=7),
    ]
    recording = Mock()
    recording.locations.return_value = samples

    pit_lane = generatelaparray.get_pit_lane_locations(
        recording,
        2,
        datetime(2026, 1, 1, 0, 0, 3, tzinfo=timezone.utc),
        datetime(2026, 1, 1, 0, 0, 4, tzinfo=timezone.utc),
        track,
    )

    assert pit_lane == samples[2:6]
    assert all(point in samples for point in pit_lane)


def test_pit_lane_context_rejects_negative_track_clearance():
    with pytest.raises(ValueError, match="must not be negative"):
        generatelaparray.get_pit_lane_locations(
            Mock(),
            2,
            datetime.now(timezone.utc),
            datetime.now(timezone.utc),
            [location(0, 0)],
            track_clearance=-1,
        )


def test_negative_clearance_is_rejected():
    with pytest.raises(ValueError, match="must not be negative"):
        generatelaparray.deduplicate_locations([], -1)


def test_export_writes_rotation_before_coordinate_sections(tmp_path, monkeypatch):
    monkeypatch.setattr(generatelaparray, "TRACK_DATA_DIRECTORY", tmp_path)
    track = [location(1, 2, 3), location(4, 5, 6)]
    pit = [location(7, 8, 9)]

    path = generatelaparray.export_to_file(
        track,
        pit,
        "Example",
        rotation_degrees=49.0,
    )

    assert path.read_text(encoding="utf-8").startswith(
        "Rotation: 49\nTrack\nx: 1, y: 2, z: 3\n"
    )
