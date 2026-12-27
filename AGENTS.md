# xy2pct map-generation guide

## Program goals

- Convert F1 `x`, `y`, and `z` locations to a stable percentage around an F1 circuit.
- Keep map coordinates in the exact coordinate system of F1's `Position.z` feed. OpenF1 passes the same coordinates on unchanged.
- Prioritise correct circuit shape, start/finish placement, pit-lane shape, and pit entry over unnecessary point density; the consumer is a low-resolution LED display.
- Store each map in `src/xy2pct/expy/<circuit_short_name>.txt`, with `Rotation` display metadata followed by chronological `Track` coordinates and chronological `Pit Lane` coordinates.

## Data source

- `src/xy2pct/f1archive.py` reads finished sessions from F1's archive (`livetiming.formula1.com/static/`). It needs an F1 TV account in `F1TV_EMAIL` and `F1TV_PASSWORD`. The shipped maps and `xy2pct()` need none.
- `src/xy2pct/f1` is a copy of files in luxray's `src/backend/f1`. Change them there first, then copy them here.
- The maps shipped with 1.1.0 were made from OpenF1's copy of the same coordinates.

## Map-generation pipeline

1. Run `python -m xy2pct.mapgeneration.generatelaparray <circuit_short_name> --year <year> --session-name <session>` with `PYTHONPATH=src`. Use `--plot` only when visual inspection is useful.
2. Generate the main track from the fastest complete non-pit-out lap. The lap's `date_start` is the authoritative start/finish boundary; the first retained location must be the actual F1 sample nearest that timestamp.
3. Generate the pit lane from a completed pit event. Its interval ends at the event `date` and starts one `lane_duration` earlier, so its first retained location is the pit entry side of the traversal.
4. Preserve timestamp order. Remove only consecutive samples within the clearance distance. Never remove every spatial duplicate globally: a later point may legitimately revisit the same XY location, and Suzuka crosses itself.
5. Preserve Z from F1. It is required to disambiguate vertically separated track sections such as Suzuka's crossover.
6. Inspect the output directly or with `parselaparray.py`. Confirm the first track point is at the start line, the first pit point is at pit entry, the pit trace runs in driving order, and no large chronological jumps exist.
   Include real F1 approach and exit samples outside the timed pit event only while they remain at least 150 XY units from the main-track polyline. Stop at the protected track corridor, and keep the closest safe sample as the endpoint. Deduplicate the approach, timed pit core, and exit separately so extending a pit lane never changes its established core coordinates.
7. Run the automated tests before accepting a generated map. Do not hand-sort a timestamped clean lap unless the source data is demonstrably defective.
8. Keep coordinates unchanged for matching live positions. `Rotation` is counter-clockwise degrees in Cartesian XY space and is display-only; the generator and consumers must never rotate incoming telemetry before nearest-point lookup.

## Current special case

- Madring was first generated from 2026 Practice 3 (`session_key=11364`) because Qualifying had only just begun. Use `--session-name "Practice 3"`; do not permanently change the generator's default away from Qualifying.
- Madring uses a 270-degree display rotation matched to the supplied F1 preview. Other supported maps use FastF1 circuit-info rotation metadata.
- Do not rely on a fixed interval from the published session start. Madring Practice 3 was interrupted and resumed after its nominal end, so select a complete lap from the lap endpoint first and fetch locations by that lap's timestamps.
- Kuala Lumpur has a scheduled 2026 entry but no completed location data yet. Do not fabricate a map from image pixels or old coordinate systems; generate it when matching F1 telemetry exists.
- A session in the catalogue does not guarantee that its laps and locations exist. These were found while the maps came from OpenF1: Baku 2025 Qualifying returned 404 and required Practice 3 fallback. Shanghai 2026 Qualifying exposed a detached two-point pit trace and required Practice 1 fallback.

## Validation and future improvements

- Compare track length and shape against a reliable circuit diagram when visual evidence is needed, but do not transform diagram pixels into map coordinates: runtime matching requires F1 coordinates.
- Validate generated files for non-empty track and pit sections, chronological continuity, realistic point spacing, and a closed main-lap shape.
- A pit candidate must have at least five retained points, at least 500 F1 XY units (0.1 m each) of path length, and entry/exit endpoints within 1,500 units of the main track. Try other pit events before falling back to another session.
- When several drivers are available, a future enhancement may combine clean laps to reduce GPS jitter, but it must retain the original F1 coordinate frame and use lap timestamps for alignment.
