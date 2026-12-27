#!/usr/bin/env python3
"""Find overlapping events in a deliberately strict, dependency-free ICS subset."""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


class ICSError(ValueError):
    """The input is outside the supported iCalendar subset or malformed."""


@dataclass(frozen=True)
class Event:
    summary: str
    start: datetime
    end: datetime
    kind: str
    source_line: int


@dataclass(frozen=True)
class Conflict:
    first: Event
    second: Event
    overlap_start: datetime
    overlap_end: datetime


_DATE = re.compile(r"\d{8}\Z")
_UTC_DATETIME = re.compile(r"\d{8}T\d{6}Z\Z")


def _parse_time(value: str, params: dict[str, str], line: int) -> tuple[datetime, str]:
    if params.get("VALUE", "DATE-TIME").upper() == "DATE":
        if params.keys() - {"VALUE"}:
            raise ICSError(f"line {line}: DATE values may only use VALUE=DATE")
        if not _DATE.fullmatch(value):
            raise ICSError(f"line {line}: expected an eight-digit YYYYMMDD date")
        try:
            parsed = date.strptime(value, "%Y%m%d") if hasattr(date, "strptime") else datetime.strptime(value, "%Y%m%d").date()
        except ValueError as exc:
            raise ICSError(f"line {line}: invalid calendar date {value!r}") from exc
        return datetime(parsed.year, parsed.month, parsed.day, tzinfo=timezone.utc), "DATE"

    if params:
        raise ICSError(f"line {line}: DATE-TIME parameters (including TZID) are unsupported")
    if not _UTC_DATETIME.fullmatch(value):
        raise ICSError(f"line {line}: DATE-TIME must be UTC in YYYYMMDDTHHMMSSZ form")
    try:
        parsed_dt = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ICSError(f"line {line}: invalid UTC date-time {value!r}") from exc
    return parsed_dt, "DATE-TIME"


def _unfold(text: str) -> list[tuple[int, str]]:
    physical = text.lstrip("\ufeff").splitlines()
    logical: list[tuple[int, str]] = []
    for line_no, line in enumerate(physical, 1):
        if line.startswith((" ", "\t")):
            if not logical:
                raise ICSError(f"line {line_no}: folded line has no preceding content")
            old_no, old = logical[-1]
            logical[-1] = (old_no, old + line[1:])
        else:
            logical.append((line_no, line))
    return logical


def parse_calendar(text: str) -> list[Event]:
    """Parse a supported VCALENDAR; unsupported time rules fail closed."""
    lines = _unfold(text)
    if not lines or lines[0][1].upper() != "BEGIN:VCALENDAR" or lines[-1][1].upper() != "END:VCALENDAR":
        raise ICSError("expected one complete VCALENDAR with BEGIN:VCALENDAR and END:VCALENDAR")

    events: list[Event] = []
    current: dict[str, tuple[str, dict[str, str], int]] | None = None
    seen_calendar = False
    for line_no, raw in lines:
        upper = raw.upper()
        if upper == "BEGIN:VCALENDAR":
            if seen_calendar or current is not None:
                raise ICSError(f"line {line_no}: nested or repeated VCALENDAR")
            seen_calendar = True
            continue
        if upper == "END:VCALENDAR":
            if current is not None:
                raise ICSError(f"line {line_no}: VCALENDAR ended before VEVENT")
            continue
        if upper == "BEGIN:VEVENT":
            if current is not None:
                raise ICSError(f"line {line_no}: nested VEVENT is unsupported")
            current = {}
            continue
        if upper == "END:VEVENT":
            if current is None:
                raise ICSError(f"line {line_no}: END:VEVENT without BEGIN:VEVENT")
            for required in ("DTSTART", "DTEND"):
                if required not in current:
                    raise ICSError(f"VEVENT starting near line {line_no} is missing {required}")
            start_value, start_params, start_line = current["DTSTART"]
            end_value, end_params, end_line = current["DTEND"]
            start, start_kind = _parse_time(start_value, start_params, start_line)
            end, end_kind = _parse_time(end_value, end_params, end_line)
            if start_kind != end_kind:
                raise ICSError(f"VEVENT at line {start_line}: DTSTART and DTEND must both be DATE or both UTC DATE-TIME")
            if end <= start:
                raise ICSError(f"VEVENT at line {start_line}: DTEND must be later than DTSTART")
            summary = current.get("SUMMARY", ("(untitled)", {}, start_line))[0]
            events.append(Event(summary=summary, start=start, end=end, kind=start_kind, source_line=start_line))
            current = None
            continue
        if upper.startswith("BEGIN:") or upper.startswith("END:"):
            component = raw.split(":", 1)[1] if ":" in raw else raw
            raise ICSError(f"line {line_no}: nested component {component!r} is unsupported")
        if current is None:
            # Calendar-level metadata is ignored, but must at least be a property line.
            if ":" not in raw or not raw.split(":", 1)[0]:
                raise ICSError(f"line {line_no}: malformed property")
            continue

        if ":" not in raw:
            raise ICSError(f"line {line_no}: malformed property")
        left, value = raw.split(":", 1)
        bits = left.split(";")
        prop = bits[0].upper()
        params: dict[str, str] = {}
        for parameter in bits[1:]:
            if "=" not in parameter:
                raise ICSError(f"line {line_no}: malformed parameter {parameter!r}")
            key, val = parameter.split("=", 1)
            key = key.upper()
            if key in params:
                raise ICSError(f"line {line_no}: repeated {key} parameter")
            params[key] = val
        if prop in {"RRULE", "RDATE", "EXDATE", "RECURRENCE-ID"}:
            raise ICSError(f"line {line_no}: recurrence property {prop} is unsupported; expand recurrence before checking")
        if prop not in {"DTSTART", "DTEND", "SUMMARY"}:
            continue
        if prop in current:
            raise ICSError(f"line {line_no}: duplicate {prop} property")
        if prop == "SUMMARY":
            if params:
                raise ICSError(f"line {line_no}: SUMMARY parameters are unsupported")
            value = value.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")
        current[prop] = (value, params, line_no)

    if not seen_calendar:
        raise ICSError("missing VCALENDAR")
    if current is not None:
        raise ICSError("unterminated VEVENT")
    return events


def find_conflicts(events: list[Event]) -> list[Conflict]:
    """Return each intersecting pair; touching endpoints are not conflicts."""
    ordered = sorted(events, key=lambda event: (event.start, event.end, event.summary))
    conflicts: list[Conflict] = []
    for index, first in enumerate(ordered):
        for second in ordered[index + 1:]:
            if second.start >= first.end:
                break
            overlap_start = max(first.start, second.start)
            overlap_end = min(first.end, second.end)
            if overlap_start < overlap_end:
                conflicts.append(Conflict(first, second, overlap_start, overlap_end))
    return conflicts


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Find conflicts in a strict, non-recurring .ics calendar.")
    parser.add_argument("file", type=Path, help="iCalendar file to inspect (read-only)")
    parser.add_argument("--json", action="store_true", help="emit a JSON result")
    args = parser.parse_args(argv)
    try:
        text = args.file.read_text(encoding="utf-8-sig")
        events = parse_calendar(text)
    except (OSError, UnicodeError, ICSError) as exc:
        if args.json:
            print(json.dumps({"file": str(args.file), "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"ics-overlap: {exc}", file=sys.stderr)
        return 2

    conflicts = find_conflicts(events)
    if args.json:
        print(json.dumps({
            "file": str(args.file),
            "events": len(events),
            "conflicts": [
                {"first": asdict(item.first), "second": asdict(item.second),
                 "overlap_start": _iso(item.overlap_start), "overlap_end": _iso(item.overlap_end)}
                for item in conflicts
            ],
        }, default=lambda obj: _iso(obj) if isinstance(obj, datetime) else obj, ensure_ascii=False, indent=2))
    elif conflicts:
        for item in conflicts:
            print(f"CONFLICT: {item.first.summary!r} (line {item.first.source_line}) overlaps "
                  f"{item.second.summary!r} (line {item.second.source_line}) "
                  f"from {_iso(item.overlap_start)} to {_iso(item.overlap_end)}")
        print(f"{len(events)} event(s), {len(conflicts)} conflicting pair(s).")
    else:
        print(f"OK: {len(events)} event(s), no conflicts.")
    return 1 if conflicts else 0


if __name__ == "__main__":
    raise SystemExit(main())
