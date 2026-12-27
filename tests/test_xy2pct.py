import pytest

from xy2pct import givetrackarray, xy2pct


def point(line):
    return tuple(float(part.split(": ")[1]) for part in line.split(", "))


def test_the_maps_are_found_from_any_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _, track, pit_lane = givetrackarray("Singapore")

    assert xy2pct(*point(track[0]), "Singapore") == (True, 0.0)
    assert xy2pct(*point(pit_lane[0]), "Singapore") == (False, 0.0)


def test_z_can_be_left_out_and_nothing_is_printed(capsys):
    _, track, _ = givetrackarray("Singapore")
    middle = len(track) // 2
    x, y, _ = point(track[middle])

    assert xy2pct(x, y, "Singapore") == (True, middle / len(track) * 100)
    assert capsys.readouterr().out == ""


def test_z_tells_the_two_levels_of_suzukas_crossover_apart():
    _, track, _ = givetrackarray("Suzuka")
    for index, line in enumerate(track):
        assert xy2pct(*point(line), "Suzuka") == (True, index / len(track) * 100)


def test_a_missing_or_unknown_circuit_is_an_error():
    with pytest.raises(ValueError, match="circuit_short_name"):
        xy2pct(0, 0, 0)
    with pytest.raises(FileNotFoundError):
        xy2pct(0, 0, 0, "Atlantis")
