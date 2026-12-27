from xy2pct import givetrackarray, xy2pct


def test_import():
    assert callable(xy2pct)


def test_the_maps_are_found_from_any_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    first = givetrackarray("Singapore")[1][0]
    x, y, z = (float(part.split(": ")[1]) for part in first.split(", "))

    assert xy2pct(x, y, z, "Singapore") == (True, 0.0)
