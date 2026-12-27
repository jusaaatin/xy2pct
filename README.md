# xy2pct
A tool that pinpoints the percentage along a predetermined track of given coordinates.

## Installation

To install the Python package, run:

```
pip install xy2pct
```

## Workflow

### Create track map

Generate one map from a completed OpenF1 session:

```bash
PYTHONPATH=src python3 -m xy2pct.mapgeneration.generatelaparray \
  Madring --year 2026 --session-name "Practice 3" --rotation 270
```

Generate all currently available 2026-calendar maps plus Imola:

```bash
PYTHONPATH=src python3 -m xy2pct.mapgeneration.generatecalendar
```

Generated files are written to `src/xy2pct/expy`. Each file stores a display-only
`Rotation` followed by chronological `Track` and `Pit Lane` coordinates. OpenF1
coordinates are not transformed, so runtime location matching stays compatible.
Pit traces include genuine OpenF1 approach and exit samples up to a protected
150-unit corridor around the main loop. The timed pit-event coordinates remain
unchanged, and no display-only or interpolated coordinates are added.

Use `parselaparray` to inspect a map with equal X/Y scale and its configured rotation:

```bash
PYTHONPATH=src python3 -m xy2pct.mapgeneration.parselaparray Madring
```


### Use xy2pct
```
def xy2pct(x, y, z, circuit_short_name) -> [onTrack, percentage]
```
1. use the function xy2pct(x, y, z, circuit_short_name) to convert any x, y, and z(optional) to a percentage along the track you specify in circuit_short_name. to find the variable, use the openf1 docs: https://api.openf1.org/v1/meetings?year=2026&country_name=Singapore and replace the country name with the one you want, and then find the name beside `circuit_short_name`.
