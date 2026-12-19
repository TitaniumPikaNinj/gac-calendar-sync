import datetime
import re
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

DEFAULT_YEARS: list[str] | None = ["2026", "2027"]
SUNDAY_JOINT_DURATION_MINUTES = 120
FRIDAY_TIME_HM = (20, 0)
FRIDAY_DURATION_MINUTES = 60
TZ = ZoneInfo("America/Los_Angeles")

SCOPES = ["https://www.googleapis.com/auth/calendar.events"]

CATEGORY_MAP = {
    "English": "English Service",
    "Vietnamese": "Vietnamese Service",
    "Joint": "Joint Service",
    "Friday": "CẦU NGUYỆN",
    "CẦU NGUYỆN": "CẦU NGUYỆN",
}

REQUIRED_CATEGORIES = (
    "English Service",
    "Vietnamese Service",
    "Joint Service",
    "CẦU NGUYỆN",
)


def resolve_calendar_map(calendar_map: dict[str, str] | None) -> dict[str, str]:
    if not calendar_map:
        raise ValueError("A calendar_map with all required service categories is required.")
    resolved: dict[str, str] = {}
    missing: list[str] = []
    for category in REQUIRED_CATEGORIES:
        cal_id = str(calendar_map.get(category, "")).strip()
        if not cal_id:
            missing.append(category)
        else:
            resolved[category] = cal_id
    if missing:
        raise ValueError(f"Missing calendar ID(s) for: {', '.join(missing)}")
    return resolved


def clean_text(val: Any) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    s = str(val).strip()
    if not s or re.fullmatch(r"-+", s):
        return ""
    return re.sub(r"\s+", " ", s)


def parse_hhmm(time_str: str) -> tuple[int, int]:
    s = time_str.strip().upper()
    m12 = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(AM|PM)", s)
    if m12:
        hour = int(m12.group(1))
        minute = int(m12.group(2) or 0)
        ampm = m12.group(3)
        if not (1 <= hour <= 12 and 0 <= minute <= 59):
            raise ValueError(f"Invalid 12-hour time: '{time_str}'")
        if ampm == "AM":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
        return hour, minute

    m24 = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if m24:
        hour, minute = int(m24.group(1)), int(m24.group(2))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute

    raise ValueError(f"Invalid time '{time_str}'. Use formats like '7:30 PM', '19:30', or '8PM'.")


def parse_duration_minutes(dur_str: str) -> int:
    s = dur_str.strip().lower()
    if not s:
        return 60
    if re.fullmatch(r"\d+", s):
        mins = int(s)
        if mins <= 0:
            raise ValueError("Duration must be greater than 0.")
        return mins

    total = 0
    hm = re.fullmatch(r"(?:(\d+)h)?\s*(?:(\d+)m)?", s)
    if hm and (hm.group(1) or hm.group(2)):
        if hm.group(1):
            total += int(hm.group(1)) * 60
        if hm.group(2):
            total += int(hm.group(2))
        if total > 0:
            return total

    raise ValueError(f"Invalid duration '{dur_str}'. Use minutes (e.g. '90') or '1h30m'.")


def parse_event_date(raw_date: Any, sheet_year: str) -> datetime.date | None:
    if raw_date is None or (isinstance(raw_date, float) and pd.isna(raw_date)):
        return None
    if isinstance(raw_date, (datetime.datetime, datetime.date, pd.Timestamp)):
        return raw_date.date() if hasattr(raw_date, "date") else raw_date

    s = str(raw_date).strip()
    m = re.search(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", s)
    if not m:
        return None

    month = int(m.group(1))
    day = int(m.group(2))
    year_str = m.group(3)

    if year_str:
        year = int(year_str)
        if year < 100:
            year += 2000
    else:
        year = int(sheet_year)

    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def split_title_and_verses(raw_text: str) -> tuple[str, str]:
    s = clean_text(raw_text)
    if not s:
        return "", ""

    m_paren = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", s)
    if m_paren:
        title_part = clean_text(m_paren.group(1))
        verses_part = clean_text(m_paren.group(2))
        if title_part:
            return title_part, verses_part
        return "", verses_part

    m_sel = re.match(r"^(.*?)\s+(Selected Scriptures?)\s*$", s, flags=re.IGNORECASE)
    if m_sel and clean_text(m_sel.group(1)):
        return clean_text(m_sel.group(1)), clean_text(m_sel.group(2))

    looks_like_verses_only = bool(
        re.match(r"^(?:(?:[1-3]\s*)?[A-Z][a-zA-Z]+\s+\d|KV\b|CG\b)", s)
    ) and not re.search(r"\b(?:Series|Mr\.|Mrs\.|Ms\.|Pastor|Rev\.|Elder)\b", s)
    if looks_like_verses_only:
        return "", s

    return s, ""


def format_sermon_summary(title: str, verses: str, fallback_label: str) -> str:
    clean_t = clean_text(title)
    clean_v = clean_text(verses)
    if clean_t and clean_v:
        return f"{clean_t} ({clean_v})"
    if clean_t:
        return clean_t
    if clean_v:
        return f"({clean_v})"
    return fallback_label


def find_header_map(df: pd.DataFrame) -> tuple[int, dict[str, int]]:
    for r in range(min(6, len(df))):
        row_map: dict[str, int] = {}
        friday_col = None
        for c in range(df.shape[1]):
            h = clean_text(df.iloc[r, c]).lower()
            if not h:
                continue
            if "friday" in h:
                friday_col = c
            elif "date" in h or "ngày" in h:
                row_map.setdefault("date", c)
            elif "es scriptures" in h:
                row_map["es_scriptures"] = c
            elif h.startswith("es") and "speaker" in h:
                row_map["es_speaker"] = c
            elif "scriptures" in h or "kinh thánh" in h or "đề tài" in h:
                row_map.setdefault("vs_scriptures", c)
            elif "speaker" in h or "giảng luận" in h:
                row_map.setdefault("vs_speaker", c)
            elif "special event" in h or "lễ/ngày đặc biệt" in h:
                row_map.setdefault("special_event", c)
            elif "notes" in h or "ghi chú" in h:
                row_map.setdefault("notes", c)
        if friday_col is not None:
            row_map["friday_date"] = friday_col
            if friday_col + 1 < df.shape[1]:
                row_map["friday_topic"] = friday_col + 1
            if friday_col + 2 < df.shape[1]:
                row_map["friday_speaker"] = friday_col + 2
        if "date" in row_map and ("vs_scriptures" in row_map or "vs_speaker" in row_map):
            return r, row_map
    return 3, {}


def resolve_years(
    available_sheets: list[str],
    requested_years: list[str] | None,
    default_years: list[str] | None = DEFAULT_YEARS,
) -> list[str]:
    available_str = [str(s) for s in available_sheets]
    if requested_years:
        tokens: list[str] = []
        for item in requested_years:
            tokens.extend(t.strip() for t in item.split(",") if t.strip())
        if any(t.lower() == "all" for t in tokens):
            return available_str
        return [y for y in tokens if y in available_str]
    if default_years is not None:
        return [str(y) for y in default_years if str(y) in available_str]
    return available_str


def parse_month_tokens(raw_months: list[str] | None) -> tuple[set[str] | None, set[int] | None]:
    if not raw_months:
        return None, None
    tokens: list[str] = []
    for item in raw_months:
        tokens.extend(t.strip() for t in item.split(",") if t.strip())
    if not tokens or any(t.lower() == "all" for t in tokens):
        return None, None

    ym_set: set[str] = set()
    month_num_set: set[int] = set()
    for tok in tokens:
        m_ym = re.fullmatch(r"(\d{4})[-/](\d{1,2})", tok)
        if m_ym:
            year = int(m_ym.group(1))
            month = int(m_ym.group(2))
            if not (1 <= month <= 12):
                raise ValueError(f"Invalid month in '{tok}': {month}")
            ym_set.add(f"{year:04d}-{month:02d}")
            continue
        if re.fullmatch(r"\d{1,2}", tok):
            month = int(tok)
            if not (1 <= month <= 12):
                raise ValueError(f"Invalid month number '{tok}'")
            month_num_set.add(month)
            continue
        raise ValueError(f"Invalid month filter '{tok}'. Use YYYY-MM (e.g. 2026-05), 1-12, or 'all'.")
    return ym_set, month_num_set


def filter_candidates_by_months(
    candidates: list[dict[str, Any]],
    months: list[str] | None,
) -> list[dict[str, Any]]:
    ym_set, month_num_set = parse_month_tokens(months)
    if ym_set is None and month_num_set is None:
        return candidates
    return [
        c
        for c in candidates
        if (ym_set is not None and c["date"].strftime("%Y-%m") in ym_set)
        or (month_num_set is not None and c["date"].month in month_num_set)
    ]


def build_candidate(
    event_date: datetime.date,
    time_hm: tuple[int, int],
    summary_title: str,
    verses: str,
    speaker: str,
    service_label: str,
    duration_minutes: int,
    calendar_map: dict[str, str],
    category_override: str | None = None,
) -> dict[str, Any]:
    category = category_override or CATEGORY_MAP.get(service_label, f"{service_label} Service")
    calendar_id = str(calendar_map.get(category, "")).strip()
    if not calendar_id:
        raise ValueError(f"No calendar ID configured for category '{category}'.")
    start_dt = datetime.datetime(
        event_date.year,
        event_date.month,
        event_date.day,
        time_hm[0],
        time_hm[1],
        tzinfo=TZ,
    )
    end_dt = start_dt + datetime.timedelta(minutes=duration_minutes)
    return {
        "id": f"{event_date.isoformat()}:{category}:{start_dt.strftime('%H%M')}",
        "date": event_date,
        "start_dt": start_dt,
        "end_dt": end_dt,
        "duration_minutes": duration_minutes,
        "summary_title": summary_title,
        "verses": verses,
        "speaker": speaker,
        "service_label": service_label,
        "category": category,
        "calendar_id": calendar_id,
        "source_key": f"gac:{event_date.isoformat()}:{category}:{start_dt.strftime('%H%M')}",
    }


def extract_schedule_items(
    xlsx_path: str,
    years: list[str] | None = None,
    calendar_map: dict[str, str] | None = None,
    non_sunday_joint_overrides: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Parses the workbook without interactive prompts.
    Requires calendar_map containing explicit IDs for every category in REQUIRED_CATEGORIES.
    non_sunday_joint_overrides maps ISO date string -> {"time_hm": (h, m), "duration_minutes": int}
    or {"skip": True}. Unresolved non-Sunday joint events are placed in standby_items.
    """
    resolved_map = resolve_calendar_map(calendar_map)
    overrides = non_sunday_joint_overrides or {}

    xls = pd.ExcelFile(xlsx_path)
    available_str = [str(s) for s in xls.sheet_names]
    selected_years = resolve_years(available_str, years, DEFAULT_YEARS)

    candidates: list[dict[str, Any]] = []
    standby_items: list[dict[str, Any]] = []

    for sheet_name in available_str:
        if sheet_name not in selected_years:
            continue

        df = pd.read_excel(xlsx_path, sheet_name=sheet_name, header=None)
        header_row, col_map = find_header_map(df)
        if not col_map:
            continue

        for r in range(header_row + 1, len(df)):
            event_date = parse_event_date(
                df.iloc[r, col_map["date"]] if "date" in col_map else None,
                sheet_name,
            )

            vs_raw = clean_text(df.iloc[r, col_map["vs_scriptures"]]) if "vs_scriptures" in col_map else ""
            vs_speaker = clean_text(df.iloc[r, col_map["vs_speaker"]]) if "vs_speaker" in col_map else ""
            special = clean_text(df.iloc[r, col_map["special_event"]]) if "special_event" in col_map else ""
            notes = clean_text(df.iloc[r, col_map["notes"]]) if "notes" in col_map else ""
            es_raw = clean_text(df.iloc[r, col_map["es_scriptures"]]) if "es_scriptures" in col_map else ""
            es_speaker = clean_text(df.iloc[r, col_map["es_speaker"]]) if "es_speaker" in col_map else ""

            if event_date:
                combined_joint_probe = " ".join([special, es_raw, es_speaker, notes]).lower()
                is_joint = "joint" in combined_joint_probe
                is_sunday = event_date.weekday() == 6

                if is_joint:
                    raw_joint_source = special or vs_raw or (es_raw if "joint" not in es_raw.lower() else "")
                    joint_title, joint_verses = split_title_and_verses(raw_joint_source)
                    joint_speaker = vs_speaker or es_speaker
                    summary_title = format_sermon_summary(joint_title, joint_verses, "Joint Worship")

                    if not is_sunday:
                        ov = overrides.get(event_date.isoformat())
                        if ov and ov.get("skip"):
                            standby_items.append(
                                {
                                    "date": event_date.isoformat(),
                                    "day": event_date.strftime("%a"),
                                    "service": "Joint (Standby)",
                                    "category": CATEGORY_MAP["Joint"],
                                    "title": summary_title,
                                    "verses": joint_verses or "TBD",
                                    "speaker": joint_speaker or "TBD",
                                }
                            )
                        elif ov and "time_hm" in ov:
                            candidates.append(
                                build_candidate(
                                    event_date=event_date,
                                    time_hm=tuple(ov["time_hm"]),
                                    summary_title=summary_title,
                                    verses=joint_verses,
                                    speaker=joint_speaker,
                                    service_label="Joint",
                                    duration_minutes=int(ov.get("duration_minutes", 60)),
                                    calendar_map=resolved_map,
                                )
                            )
                        else:
                            standby_items.append(
                                {
                                    "date": event_date.isoformat(),
                                    "day": event_date.strftime("%a"),
                                    "service": "Joint (Needs Time)",
                                    "category": CATEGORY_MAP["Joint"],
                                    "title": summary_title,
                                    "verses": joint_verses or "TBD",
                                    "speaker": joint_speaker or "TBD",
                                }
                            )
                    elif raw_joint_source or joint_speaker:
                        candidates.append(
                            build_candidate(
                                event_date=event_date,
                                time_hm=(10, 0),
                                summary_title=summary_title,
                                verses=joint_verses,
                                speaker=joint_speaker,
                                service_label="Joint",
                                duration_minutes=SUNDAY_JOINT_DURATION_MINUTES,
                                calendar_map=resolved_map,
                            )
                        )
                else:
                    if vs_raw or vs_speaker or special:
                        vs_source = vs_raw or special
                        vs_title, vs_verses = split_title_and_verses(vs_source)
                        summary_vs = format_sermon_summary(vs_title, vs_verses, "Vietnamese Worship")
                        candidates.append(
                            build_candidate(
                                event_date=event_date,
                                time_hm=(11, 15),
                                summary_title=summary_vs,
                                verses=vs_verses,
                                speaker=vs_speaker,
                                service_label="Vietnamese",
                                duration_minutes=75,
                                calendar_map=resolved_map,
                            )
                        )

                    if es_raw or es_speaker:
                        es_title, es_verses = split_title_and_verses(es_raw)
                        summary_es = format_sermon_summary(es_title, es_verses, "English Worship")
                        candidates.append(
                            build_candidate(
                                event_date=event_date,
                                time_hm=(9, 45),
                                summary_title=summary_es,
                                verses=es_verses,
                                speaker=es_speaker,
                                service_label="English",
                                duration_minutes=75,
                                calendar_map=resolved_map,
                            )
                        )

            fri_date = parse_event_date(
                df.iloc[r, col_map["friday_date"]] if "friday_date" in col_map else None,
                sheet_name,
            )
            fri_topic = clean_text(df.iloc[r, col_map["friday_topic"]]) if "friday_topic" in col_map else ""
            fri_speaker = clean_text(df.iloc[r, col_map["friday_speaker"]]) if "friday_speaker" in col_map else ""

            if fri_date and (fri_topic or fri_speaker):
                fri_title, fri_verses = split_title_and_verses(fri_topic)
                summary_fri = format_sermon_summary(fri_title, fri_verses, "CẦU NGUYỆN")
                is_prayer = "cầu nguyện" in fri_topic.lower()
                fri_service_label = "CẦU NGUYỆN" if is_prayer else "Friday"

                candidates.append(
                    build_candidate(
                        event_date=fri_date,
                        time_hm=FRIDAY_TIME_HM,
                        summary_title=summary_fri,
                        verses=fri_verses,
                        speaker=fri_speaker,
                        service_label=fri_service_label,
                        duration_minutes=FRIDAY_DURATION_MINUTES,
                        calendar_map=resolved_map,
                        category_override=CATEGORY_MAP["Friday"],
                    )
                )

    candidates.sort(key=lambda c: c["start_dt"])
    return candidates, standby_items


def parse_gcal_interval(event: dict[str, Any]) -> tuple[datetime.datetime, datetime.datetime] | None:
    start_raw = event.get("start", {})
    end_raw = event.get("end", {})

    if "dateTime" in start_raw and "dateTime" in end_raw:
        start_dt = datetime.datetime.fromisoformat(start_raw["dateTime"]).astimezone(TZ)
        end_dt = datetime.datetime.fromisoformat(end_raw["dateTime"]).astimezone(TZ)
        return start_dt, end_dt

    if "date" in start_raw and "date" in end_raw:
        start_d = datetime.date.fromisoformat(start_raw["date"])
        end_d = datetime.date.fromisoformat(end_raw["date"])
        start_dt = datetime.datetime(start_d.year, start_d.month, start_d.day, tzinfo=TZ)
        end_dt = datetime.datetime(end_d.year, end_d.month, end_d.day, tzinfo=TZ)
        return start_dt, end_dt

    return None


def find_overlapping_events(
    existing_events: list[dict[str, Any]],
    cand_start: datetime.datetime,
    cand_end: datetime.datetime,
) -> list[dict[str, Any]]:
    overlaps: list[dict[str, Any]] = []
    for ev in existing_events:
        if ev.get("status") == "cancelled":
            continue
        interval = parse_gcal_interval(ev)
        if not interval:
            continue
        ev_start, ev_end = interval
        if cand_start < ev_end and cand_end > ev_start:
            overlaps.append(ev)
    return overlaps


def build_gcal_body(candidate: dict[str, Any]) -> dict[str, Any]:
    description = "\n".join(
        [
            f"Service Type: {candidate['service_label']}",
            f"Verses: {candidate['verses'] or 'TBD'}",
            f"Speaker: {candidate['speaker'] or 'TBD'}",
        ]
    )
    return {
        "summary": candidate["summary_title"],
        "description": description,
        "start": {"dateTime": candidate["start_dt"].isoformat(), "timeZone": TZ.key},
        "end": {"dateTime": candidate["end_dt"].isoformat(), "timeZone": TZ.key},
        "extendedProperties": {
            "private": {
                "gac_source_key": candidate["source_key"],
                "gac_category": candidate["category"],
            }
        },
    }