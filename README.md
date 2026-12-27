# ics-overlap-checker

A read-only Python command-line tool that finds overlapping VEVENT intervals in a deliberately small, strict iCalendar subset. It has no third-party dependencies and fails closed when event-time syntax is outside that subset instead of silently guessing.

## Requirements and use

Python 3.10+; no install needed.

```sh
python ics_overlap.py examples/sample.ics
python ics_overlap.py calendar.ics --json
python -m unittest discover -s tests -v
```

Exit codes: `0` means no overlapping pair; `1` means one or more conflicts; `2` means the file could not be read or contains malformed/unsupported input. Event intervals are half-open: events that meet exactly at an endpoint do not conflict. Every pair with a non-empty intersection is reported (so three simultaneous events produce three pairs).

## Explicit supported subset

- A single `VCALENDAR` containing zero or more flat `VEVENT` components.
- Each event must have exactly one `DTSTART` and `DTEND`; `DTEND` must be later.
- Date-time values must be UTC in `YYYYMMDDTHHMMSSZ` form, with no parameters.
- All-day values may use `VALUE=DATE` and must be `YYYYMMDD`; both endpoints must use the same value type. All-day spans use the standard exclusive end date and are interpreted on a UTC calendar-day timeline for overlap comparison.
- `SUMMARY` is optional; omitted summaries display as `(untitled)`. RFC-style line folding is unfolded; common escaped summary characters are decoded.
- Calendar-level metadata is ignored. Other VEVENT properties (for example UID, LOCATION, ORGANIZER) are ignored and do not affect interval comparison.

## Rejected or not implemented

- Recurrence (`RRULE`, `RDATE`, `EXDATE`, `RECURRENCE-ID`) is rejected: this tool does not expand recurring instances.
- `TZID` and all local/floating date-times are rejected; no timezone database or DST inference is attempted. Convert event times to UTC first.
- `DURATION` in place of `DTEND` is unsupported; both endpoints are required.
- Nested components, including `VALARM`, are rejected.
- Multiple calendars/files are not merged, and event availability/status (such as `STATUS:CANCELLED` or `TRANSP:TRANSPARENT`) is not interpreted. All parsed VEVENTs count as scheduled events.
- This checks time overlap only; it does not check attendees, resource availability, travel buffers, or malformed semantics in ignored properties.

Input is expected to be UTF-8 (optional UTF-8 BOM). The implementation uses Python's standard library only.
