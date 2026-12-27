# THIS FILE turns F1 live timing messages into the records that Luxray and its replays use
#
# A record is (topic, data), such as ("position", {"driver_number": 4, "position": 1}).

from .feed import LOCATION_TOPIC, inflate


RACE_START = "SESSION STARTED"
SESSION_MESSAGES = {
    "Started": RACE_START,
    "Aborted": "SESSION ABORTED",
    "Finished": "SESSION FINISHED",
}
# F1 sends the end of a lap a moment after the next one has begun.
LATE_SECONDS = 10


class _Car:
    # What F1 last said about one car.
    def __init__(self, number):
        self.number = number
        self.position = None
        self.gap = None
        self.interval = None
        self.in_pit = False
        self.stopped = False
        self.lap = None
        self.previous_lap = None
        self.lap_began = None
        # The status of every mini-sector of the lap, and how many each sector has.
        self.marks = []
        self.sizes = []
        self.mark = -1
        self.stints = {}
        self.sent_stints = {}


class Converter:
    # With details off, laps carry only their number and tyres are left out: Shinx
    # shows neither. `estimator` places the cars when F1 sends no positions.
    # F1 sends about four positions per car at a time, of which newest_only keeps one.
    def __init__(self, details=True, newest_only=False):
        self._details = details
        self._newest_only = newest_only
        self.estimator = None
        self.session_key = None
        self.meeting_key = None
        self.is_race = False
        self.qualifying_phase = None
        self._cars = {}
        self._messages_seen = set()
        self._pit_stops_seen = set()
        self._chequered = False

    def begin(self, state, utc=None, now=0):
        # `state` is the whole state, sent on every new connection. Returns what it
        # says that was not known yet, oldest first.
        info = state.get("SessionInfo") or {}
        self.session_key = whole_number(info.get("Key"))
        meeting = info.get("Meeting") or {}
        self.meeting_key = whole_number(meeting.get("Key"))
        self.is_race = str(info.get("Type") or "").lower() == "race"
        records = self._race_control(state)
        for car in self._cars.values():
            car.marks = []
        records.extend(self._best_laps(state))
        for topic in ("TimingData", "TimingAppData", "PitLaneTimeCollection", "PitStopSeries"):
            if isinstance(state.get(topic), dict):
                records.extend(self.update(topic, state[topic], utc, now, whole=True))
        return records

    def update(self, topic, data, utc=None, now=0, whole=False):
        # `now` is any clock in seconds that only the estimator uses.
        if topic == LOCATION_TOPIC:
            return self._locations(data)
        if not isinstance(data, dict):
            return []
        if topic == "TimingData":
            return self._timing(data, utc, now, whole)
        if topic == "TimingAppData":
            return self._tyres(data) if self._details else []
        if topic in ("RaceControlMessages", "SessionData"):
            return self._race_control({topic: data})
        if topic == "PitLaneTimeCollection":
            return self._pit_times(data, utc)
        if topic == "PitStopSeries":
            return self._pit_stops(data)
        return []

    def estimated_locations(self, now, utc):
        if self.estimator is None:
            return []
        records = []
        for number in self._cars:
            point = self.estimator.locate(number, now)
            if point is not None:
                records.append(
                    (
                        "location",
                        self._record(number, utc, x=point[0], y=point[1], z=point[2]),
                    )
                )
        return records

    def _record(self, number, utc, **values):
        values["date"] = _date(utc)
        values["driver_number"] = number
        values["session_key"] = self.session_key
        values["meeting_key"] = self.meeting_key
        return values

    def _car(self, number):
        car = self._cars.get(number)
        if car is None:
            car = self._cars[number] = _Car(number)
        return car

    # Positions, gaps, laps and mini-sectors

    def _timing(self, data, utc, now, whole):
        records = []
        for number, line in _items(data.get("Lines")):
            if not isinstance(line, dict):
                continue
            car = self._car(number)
            position = whole_number(line.get("Line"))
            if position is not None and position != car.position:
                car.position = position
                records.append(("position", self._record(number, utc, position=position)))
            if self._details:
                self._gaps(car, line, utc, records)
            if whole:
                self._whole_laps(car, line, utc, records)
            else:
                self._lap_changes(car, line, utc, records)
            self._place(car, line, now, whole)
        return records

    def _gaps(self, car, line, utc, records):
        if not self.is_race:
            return
        ahead = line.get("IntervalToPositionAhead")
        gap = _gap(line.get("GapToLeader"))
        interval = _gap(ahead.get("Value")) if isinstance(ahead, dict) else None
        if gap is None and interval is None:
            return
        car.gap = car.gap if gap is None else gap
        car.interval = car.interval if interval is None else interval
        records.append(
            (
                "intervals",
                self._record(car.number, utc, gap_to_leader=car.gap, interval=car.interval),
            )
        )

    def _new_lap(self, car, number, utc):
        car.previous_lap, car.lap = car.lap, {
            "driver_number": car.number,
            "session_key": self.session_key,
            "meeting_key": self.meeting_key,
            "lap_number": number,
            "date_start": _date(utc),
            "is_pit_out_lap": False,
        }
        if self._details:
            for name in (
                "duration_sector_1", "duration_sector_2", "duration_sector_3",
                "i1_speed", "i2_speed", "st_speed", "lap_duration",
                "segments_sector_1", "segments_sector_2", "segments_sector_3",
            ):
                car.lap[name] = None
        car.lap_began = _seconds(utc)

    def _lap_number(self, line):
        # F1 counts finished laps in a race, and the current lap everywhere else.
        laps = whole_number(line.get("NumberOfLaps"))
        return None if laps is None else laps + (1 if self.is_race else 0)

    def _whole_laps(self, car, line, utc, records):
        number = self._lap_number(line)
        if number is None:
            if self.is_race:
                self._new_lap(car, 1, None)
            return
        if car.lap is not None and car.lap["lap_number"] == number:
            return
        # F1 does not say when a lap that was already running began.
        sectors = [sector for _index, sector in _items(line.get("Sectors"))]
        times = [_seconds_text(sector.get("Value")) for sector in sectors]
        finished = len(times) == 3 and None not in times
        if number > 1 and self._details:
            self._new_lap(car, number - 1, None)
            car.lap["lap_duration"] = _seconds_text(_value(line.get("LastLapTime")))
            if finished:
                for index, time in enumerate(times):
                    car.lap["duration_sector_{}".format(index + 1)] = time
            if car.lap["lap_duration"] is not None:
                records.append(("laps", dict(car.lap)))
        self._new_lap(car, number, None)
        if self._details and not finished:
            for index, time in enumerate(times):
                if time is None:
                    break
                car.lap["duration_sector_{}".format(index + 1)] = time
        car.lap["is_pit_out_lap"] = line.get("PitOut") is True or line.get("InPit") is True
        records.append(("laps", dict(car.lap)))

    def _lap_changes(self, car, line, utc, records):
        touched = []
        late = (
            car.lap is not None
            and car.previous_lap is not None
            and car.lap_began is not None
            and _seconds(utc) is not None
            and _seconds(utc) - car.lap_began < LATE_SECONDS
        )
        ended = car.previous_lap if late else car.lap

        def set_value(lap, name, value):
            if lap is not None and value is not None and lap.get(name) != value:
                lap[name] = value
                if lap not in touched:
                    touched.append(lap)
                if name.startswith("duration_sector") and lap["lap_duration"] is None:
                    _complete_lap(lap)

        if self._details:
            set_value(ended, "lap_duration", _seconds_text(_value(line.get("LastLapTime"))))
            for index, sector in _items(line.get("Sectors")):
                if not isinstance(sector, dict) or index > 2:
                    continue
                lap = ended if index > 0 else car.lap
                set_value(
                    lap,
                    "duration_sector_{}".format(index + 1),
                    _seconds_text(sector.get("Value")),
                )
                name = "segments_sector_{}".format(index + 1)
                for place, segment in _items(sector.get("Segments")):
                    status = segment.get("Status") if isinstance(segment, dict) else None
                    if not status or lap is None:
                        continue
                    statuses = list(lap[name] or ())
                    while len(statuses) <= place:
                        statuses.append(None)
                    statuses[place] = status
                    # On its own this changes nothing on screen, so it goes out with
                    # the next time.
                    lap[name] = statuses
            for name, speed in (line.get("Speeds") or {}).items():
                if name in ("I1", "I2", "ST"):
                    set_value(
                        car.lap,
                        name.lower() + "_speed",
                        whole_number(_value(speed)),
                    )
        number = self._lap_number(line)
        if number is not None and (car.lap is None or number > car.lap["lap_number"]):
            if self.is_race and self._chequered:
                # Cars roll on after the flag, but no new lap begins.
                number = None
            else:
                if self._details and number == 2 and car.lap is not None:
                    self._finish_first_lap(car, utc, touched)
                self._new_lap(car, number, utc)
                car.lap["is_pit_out_lap"] = car.in_pit
                touched.append(car.lap)
        if line.get("PitOut") is True:
            set_value(car.lap, "is_pit_out_lap", True)
        for lap in touched:
            if self._details or lap is car.lap:
                records.append(("laps", dict(lap)))

    def _finish_first_lap(self, car, utc, touched):
        # F1 gives no time for the lap from the grid, nor for its first sector.
        lap = car.lap
        end = _seconds(utc)
        if not self.is_race or lap["lap_duration"] or None in (car.lap_began, end):
            return
        lap["lap_duration"] = round(end - car.lap_began, 3)
        others = (lap["duration_sector_2"], lap["duration_sector_3"])
        if lap["duration_sector_1"] is None and None not in others:
            lap["duration_sector_1"] = round(lap["lap_duration"] - sum(others), 3)
        if lap not in touched:
            touched.append(lap)

    def _place(self, car, line, now, whole):
        if "InPit" in line:
            car.in_pit = line["InPit"] is True
        if "Stopped" in line or "Retired" in line:
            car.stopped = line.get("Stopped") is True or line.get("Retired") is True
        moved = self._read_marks(car, line)
        if self.estimator is None:
            return
        if "InPit" in line:
            self.estimator.pit(car.number, car.in_pit, now, self.is_race)
        if "Stopped" in line or "Retired" in line:
            self.estimator.stop(car.number, car.stopped)
        if moved and car.marks:
            self.estimator.passed(car.number, car.mark, len(car.marks), now, whole)

    def _read_marks(self, car, line):
        # Every car lights one mini-sector after the other, and the first one of a
        # new lap clears the rest. So the last lit one is where the car has been.
        changed = False
        sectors = _items(line.get("Sectors"))
        if not car.marks:
            sizes = [
                len(_items(sector.get("Segments"))) if isinstance(sector, dict) else 0
                for _index, sector in sectors
            ]
            if len(sizes) != 3 or 0 in sizes:
                return False
            car.sizes = sizes
            car.marks = [0] * sum(sizes)
        for index, sector in sectors:
            if not isinstance(sector, dict) or index >= len(car.sizes):
                continue
            offset = sum(car.sizes[:index])
            for place, segment in _items(sector.get("Segments")):
                if isinstance(segment, dict) and "Status" in segment and place < car.sizes[index]:
                    car.marks[offset + place] = segment["Status"] or 0
                    changed = True
        if not changed:
            return False
        last = len(car.marks) - 1
        while last >= 0 and not car.marks[last]:
            last -= 1
        if last == car.mark:
            return False
        car.mark = last
        return True

    # Times from before the connection

    def _best_laps(self, state):
        # Practice and qualifying compare laps with the best so far, which can be
        # older than the last lap.
        if self.is_race or not self._details or self._cars:
            return []
        records = []
        timing = state.get("TimingData") or {}
        best_sectors = dict(_items((state.get("TimingStats") or {}).get("Lines")))
        phase = self.qualifying_phase
        for number, line in _items(timing.get("Lines")):
            best = line.get("BestLapTime") or {}
            parts = dict(_items(line.get("BestLapTimes")))
            if phase is not None and parts:
                best = parts.get(phase - 1) or {}
            time = _seconds_text(best.get("Value"))
            lap = whole_number(best.get("Lap"))
            if time is None or lap is None or lap == self._lap_number(line):
                continue
            record = self._record(
                number, None, lap_number=lap, lap_duration=time, is_pit_out_lap=False
            )
            record["date_start"] = record.pop("date")
            if phase is None:
                sectors = _items((best_sectors.get(number) or {}).get("BestSectors"))
                for index, sector in sectors:
                    record["duration_sector_{}".format(index + 1)] = _seconds_text(_value(sector))
            records.append(("laps", record))
        return records

    # Tyres and pit stops

    def _tyres(self, data):
        records = []
        for number, line in _items(data.get("Lines")):
            if not isinstance(line, dict) or not line.get("Stints"):
                continue
            car = self._car(number)
            for index, change in _items(line["Stints"]):
                if isinstance(change, dict):
                    stint = car.stints.setdefault(index, {})
                    for name in ("Compound", "StartLaps", "TotalLaps"):
                        if change.get(name) is not None:
                            stint[name] = change[name]
            start = 1
            for index in sorted(car.stints):
                stint = car.stints[index]
                age = whole_number(stint.get("StartLaps")) or 0
                laps = max((whole_number(stint.get("TotalLaps")) or 0) - age, 0)
                record = {
                    "driver_number": number,
                    "session_key": self.session_key,
                    "meeting_key": self.meeting_key,
                    "stint_number": index + 1,
                    "lap_start": start,
                    "lap_end": max(start, start + laps - 1),
                    "compound": stint.get("Compound"),
                    "tyre_age_at_start": age,
                }
                start += laps
                if car.sent_stints.get(index) != record:
                    car.sent_stints[index] = record
                    records.append(("stints", dict(record)))
        return records

    def _pit_times(self, data, utc):
        records = []
        for number, stop in _items(data.get("PitTimes")):
            if isinstance(stop, dict) and stop.get("Duration"):
                records.extend(
                    self._pit(number, utc, stop.get("Lap"), stop["Duration"], None)
                )
        return records

    def _pit_stops(self, data):
        records = []
        for number, stops in _items(data.get("PitTimes")):
            for _index, entry in _items(stops):
                stop = entry.get("PitStop") if isinstance(entry, dict) else None
                if isinstance(stop, dict):
                    records.extend(
                        self._pit(
                            number,
                            entry.get("Timestamp"),
                            stop.get("Lap"),
                            stop.get("PitLaneTime"),
                            stop.get("PitStopTime"),
                        )
                    )
        return records

    def _pit(self, number, utc, lap, lane, stop):
        lap = whole_number(lap)
        identity = (number, lap, stop is not None)
        if identity in self._pit_stops_seen:
            return []
        self._pit_stops_seen.add(identity)
        return [
            (
                "pit",
                self._record(
                    number,
                    utc,
                    lap_number=lap,
                    lane_duration=_seconds_text(lane),
                    stop_duration=_seconds_text(stop),
                ),
            )
        ]

    # Flags and the start and end of the session

    def _race_control(self, state):
        found = []
        session = state.get("SessionData") or {}
        for _index, item in _items(session.get("Series")):
            phase = whole_number(item.get("QualifyingPart")) if isinstance(item, dict) else None
            if phase:
                found.append((item.get("Utc"), 0, phase))
        for _index, item in _items(session.get("StatusSeries")):
            message = (
                SESSION_MESSAGES.get(item.get("SessionStatus"))
                if isinstance(item, dict)
                else None
            )
            if message:
                found.append(
                    (item.get("Utc"), 1, {"category": "SessionStatus", "message": message})
                )
        for _index, item in _items((state.get("RaceControlMessages") or {}).get("Messages")):
            if isinstance(item, dict) and item.get("Message"):
                found.append(
                    (
                        item.get("Utc"),
                        2,
                        {
                            "category": item.get("Category"),
                            "flag": item.get("Flag"),
                            "scope": item.get("Scope"),
                            "sector": item.get("Sector"),
                            "message": item["Message"],
                            "driver_number": whole_number(item.get("RacingNumber")),
                            "lap_number": whole_number(item.get("Lap")),
                        },
                    )
                )
        # Times are texts of different lengths, so compare only up to the second.
        order = sorted(
            (str(entry[0] or "")[:19], entry[1], index) for index, entry in enumerate(found)
        )
        records = []
        for _second, kind, index in order:
            utc, _kind, value = found[index]
            if kind == 0:
                self.qualifying_phase = value
                continue
            identity = (utc, value["message"])
            if identity in self._messages_seen:
                continue
            self._messages_seen.add(identity)
            if value["message"].upper().startswith("CHEQUERED"):
                self._chequered = True
            if value["message"] == RACE_START and self.is_race:
                records.extend(self._first_laps(utc))
            value["date"] = _date(utc)
            value["session_key"] = self.session_key
            value["meeting_key"] = self.meeting_key
            value["qualifying_phase"] = self.qualifying_phase
            records.append(("race_control", value))
        return records

    def _first_laps(self, utc):
        records = []
        for car in self._cars.values():
            if car.lap is not None and car.lap["lap_number"] == 1 and not car.lap["date_start"]:
                car.lap["date_start"] = _date(utc)
                car.lap_began = _seconds(utc)
                records.append(("laps", dict(car.lap)))
        return records

    # Exact positions, which need an F1 TV plan

    def _locations(self, data):
        if isinstance(data, str):
            data = inflate(data)
        records = []
        samples = data.get("Position") or ()
        for sample in samples[-1:] if self._newest_only else samples:
            for number, entry in _items(sample.get("Entries")):
                records.append(
                    (
                        "location",
                        self._record(
                            number,
                            sample.get("Timestamp"),
                            x=entry.get("X"),
                            y=entry.get("Y"),
                            z=entry.get("Z"),
                        ),
                    )
                )
        return records


def whole_number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value or "").strip()
    return int(text) if text.isdigit() else None


def _complete_lap(lap):
    times = [lap["duration_sector_{}".format(sector)] for sector in (1, 2, 3)]
    if None not in times:
        lap["lap_duration"] = round(sum(times), 3)


def _items(value):
    # F1 sends a list the first time, and then only the changed places by number.
    if isinstance(value, list):
        return list(enumerate(value))
    if not isinstance(value, dict):
        return []
    return [(int(key), item) for key, item in value.items() if str(key).isdigit()]


def _value(item):
    return item.get("Value") if isinstance(item, dict) else None


def _seconds_text(value):
    # "1:16.013" or "23.949"
    text = str(value or "").strip().lstrip("+")
    if not text:
        return None
    minutes, _colon, seconds = text.rpartition(":")
    try:
        return round(int(minutes or 0) * 60 + float(seconds), 3)
    except ValueError:
        return None


def _gap(value):
    text = str(value or "").strip()
    if not text:
        return None
    if text.upper().startswith("LAP"):
        # The leader's gap is the lap the race is on.
        return 0.0
    seconds = _seconds_text(text)
    return text if seconds is None else seconds


def _date(utc):
    if not isinstance(utc, str) or not utc:
        return None
    text = utc[:-1] if utc.endswith("Z") else utc
    whole, dot, fraction = text.partition(".")
    return whole + dot + fraction[:6] + "+00:00"


def _seconds(utc):
    # Seconds into the month, enough to compare two times of one session.
    if not isinstance(utc, str) or len(utc) < 19:
        return None
    try:
        return (
            int(utc[8:10]) * 86400
            + int(utc[11:13]) * 3600
            + int(utc[14:16]) * 60
            + float(utc[17:-1] if utc.endswith("Z") else utc[17:26])
        )
    except ValueError:
        return None
