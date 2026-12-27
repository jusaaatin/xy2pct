# xy2pct
A tool that pinpoints the percentage along a predetermined track of given coordinates.

## Installation

To install the Python package, run:

```
pip install xy2pct
```

## Workflow

### Create track map

The maps that come with the package need no account. Generating new ones reads
finished sessions from F1's own timing archive, which needs an F1 TV Access, Pro or
Premium account. The email and password only go to F1's login server:

```bash
export F1TV_EMAIL="you@example.com"
read -rs F1TV_PASSWORD && export F1TV_PASSWORD
```

Generate one map from a finished session:

```bash
PYTHONPATH=src python3 -m xy2pct.mapgeneration.generatelaparray \
  Madring --year 2026 --session-name "Practice 3" --rotation 270
```

Generate all currently available 2026-calendar maps plus Imola:

```bash
PYTHONPATH=src python3 -m xy2pct.mapgeneration.generatecalendar
```

Generated files are written to `src/xy2pct/expy`. Each file stores a display-only
`Rotation` followed by chronological `Track` and `Pit Lane` coordinates. F1's
coordinates are not transformed, so they match F1's live `Position.z` positions, and
OpenF1's locations, which are copies of those.
Pit traces include genuine approach and exit samples up to a protected 150-unit
corridor around the main loop. The timed pit-event coordinates remain unchanged, and
no display-only or interpolated coordinates are added.

Use `parselaparray` to inspect a map with equal X/Y scale and its configured rotation:

```bash
PYTHONPATH=src python3 -m xy2pct.mapgeneration.parselaparray Madring
```


### Use xy2pct
```
def xy2pct(x, y, z, circuit_short_name) -> [onTrack, percentage]
```
1. use the function xy2pct(x, y, z, circuit_short_name) to convert any x, y, and z(optional) to a percentage along the track you specify in circuit_short_name. the name is F1's own short name for the circuit, which is also the name of its file in `src/xy2pct/expy`, such as `Singapore` or `Spa-Francorchamps`.
