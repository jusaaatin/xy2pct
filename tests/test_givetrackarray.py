from xy2pct import givetrackarray
from xy2pct.mapgeneration.generatecalendar import CIRCUIT_ROTATIONS
from xy2pct.mapgeneration.parselaparray import read_map


def test_givetrackarray_returns_track_and_pit_points():
    result = givetrackarray("Singapore")
    track_points, pit_track_points = result[1:]

    assert result[0] == "Singapore"
    assert track_points
    assert pit_track_points
    assert track_points[0].startswith("x: ")
    assert pit_track_points[0].startswith("x: ")


def test_givetrackarray_raw_returns_complete_file():
    raw_file = givetrackarray("Singapore", raw=True)

    assert raw_file.startswith("Rotation:")
    assert "\nTrack\n" in raw_file
    assert "Pit Lane" in raw_file


def test_givetrackarray_wildcard_returns_all_maps(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = givetrackarray("*")

    assert result[::3] == sorted(
        name for name, rotation in CIRCUIT_ROTATIONS.items() if rotation is not None
    )
    assert all(result[index] for index in range(1, len(result), 3))
    assert all(result[index] for index in range(2, len(result), 3))


def test_every_map_has_the_rotation_it_was_made_with():
    for name, rotation in CIRCUIT_ROTATIONS.items():
        if rotation is not None:
            assert read_map(name)[0] == rotation, name
