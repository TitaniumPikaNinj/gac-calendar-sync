import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from app.engine import (
    extract_schedule_items,
    filter_candidates_by_months,
    find_overlapping_events,
    parse_duration_minutes,
    parse_hhmm,
    resolve_calendar_map,
    split_title_and_verses,
)

TEST_CALENDAR_MAP = {
    "English Service": "test-en@group.calendar.google.com",
    "Vietnamese Service": "test-vi@group.calendar.google.com",
    "Joint Service": "test-joint@group.calendar.google.com",
    "CẦU NGUYỆN": "test-prayer@group.calendar.google.com",
}


def test_parse_hhmm_and_duration():
    assert parse_hhmm("7:30 PM") == (19, 30)
    assert parse_hhmm("12:00 AM") == (0, 0)
    assert parse_hhmm("8PM") == (20, 0)
    assert parse_duration_minutes("1h30m") == 90
    assert parse_duration_minutes("") == 60


def test_split_title_and_verses():
    assert split_title_and_verses("Living Hope (1 Peter 1:3-9)") == ("Living Hope", "1 Peter 1:3-9")
    assert split_title_and_verses("Romans 8:28") == ("", "Romans 8:28")


def test_resolve_calendar_map_requires_all_categories():
    assert resolve_calendar_map(TEST_CALENDAR_MAP) == TEST_CALENDAR_MAP

    with pytest.raises(ValueError, match="required"):
        resolve_calendar_map(None)

    incomplete = dict(TEST_CALENDAR_MAP)
    del incomplete["CẦU NGUYỆN"]
    with pytest.raises(ValueError, match="CẦU NGUYỆN"):
        resolve_calendar_map(incomplete)


def test_extract_schedule_items_and_month_filter(tmp_path):
    xlsx_path = tmp_path / "schedule.xlsx"
    rows = [
        ["Date", "ES Scriptures", "ES Speaker", "Scriptures", "Speaker", "Special Event", "Notes", "Friday", "", ""],
        ["05/03/2026", "John 3:16", "Pastor A", "Giăng 3:16", "Mục sư B", "", "", "05/01/2026", "Cầu nguyện", "Trưởng lão C"],
        ["06/07/2026", "Psalm 23", "Pastor A", "", "", "Joint Service", "", "", "", ""],
    ]
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        pd.DataFrame(rows).to_excel(writer, sheet_name="2026", index=False, header=False)

    candidates, standby = extract_schedule_items(
        str(xlsx_path),
        years=["2026"],
        calendar_map=TEST_CALENDAR_MAP,
    )
    assert standby == []
    assert len(candidates) == 4  # EN, VI, Friday, Joint
    assert all(c["calendar_id"] == TEST_CALENDAR_MAP[c["category"]] for c in candidates)

    may_only = filter_candidates_by_months(candidates, ["2026-05"])
    assert all(c["date"].strftime("%Y-%m") == "2026-05" for c in may_only)
    assert len(may_only) == 3


def test_find_overlapping_events_half_open():
    tz = ZoneInfo("America/Los_Angeles")
    existing = [
        {
            "id": "ev-1",
            "summary": "Existing Service",
            "start": {"dateTime": datetime.datetime(2026, 5, 3, 9, 45, tzinfo=tz).isoformat()},
            "end": {"dateTime": datetime.datetime(2026, 5, 3, 11, 0, tzinfo=tz).isoformat()},
        },
        {
            "id": "ev-2",
            "summary": "Cancelled Service",
            "status": "cancelled",
            "start": {"dateTime": datetime.datetime(2026, 5, 3, 9, 45, tzinfo=tz).isoformat()},
            "end": {"dateTime": datetime.datetime(2026, 5, 3, 11, 0, tzinfo=tz).isoformat()},
        },
    ]

    cand_start = datetime.datetime(2026, 5, 3, 9, 45, tzinfo=tz)
    cand_end = datetime.datetime(2026, 5, 3, 11, 0, tzinfo=tz)
    overlaps = find_overlapping_events(existing, cand_start, cand_end)
    assert [e["id"] for e in overlaps] == ["ev-1"]

    adjacent_start = datetime.datetime(2026, 5, 3, 11, 0, tzinfo=tz)
    adjacent_end = datetime.datetime(2026, 5, 3, 12, 0, tzinfo=tz)
    assert find_overlapping_events(existing, adjacent_start, adjacent_end) == []