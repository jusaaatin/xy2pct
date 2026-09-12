from xy2pct.mapgeneration import generatecalendar


def test_source_candidates_prefer_newest_qualifying_session():
    sessions = [
        {
            "circuit_short_name": "Example",
            "year": 2025,
            "session_name": "Qualifying",
        },
        {
            "circuit_short_name": "Example",
            "year": 2026,
            "session_name": "Practice 3",
        },
        {
            "circuit_short_name": "Example",
            "year": 2026,
            "session_name": "Qualifying",
        },
    ]

    assert generatecalendar.source_candidates("Example", sessions) == [
        (2026, "Qualifying"),
        (2026, "Practice 3"),
        (2025, "Qualifying"),
    ]


def test_madring_source_is_pinned_to_practice_three():
    assert generatecalendar.source_candidates("Madring", []) == [
        (2026, "Practice 3")
    ]
