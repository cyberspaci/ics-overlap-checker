import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timezone
from pathlib import Path

from ics_overlap import ICSError, Event, find_conflicts, main, parse_calendar


def calendar(*vevents):
    return "BEGIN:VCALENDAR\nVERSION:2.0\n" + "".join(vevents) + "END:VCALENDAR\n"


def event(start, end, summary="Event"):
    return f"BEGIN:VEVENT\nSUMMARY:{summary}\nDTSTART:{start}\nDTEND:{end}\nEND:VEVENT\n"


class CalendarParsingTests(unittest.TestCase):
    def test_parses_utc_events_and_escaped_summary(self):
        result = parse_calendar(calendar(event("20261227T090000Z", "20261227T100000Z", r"Planning\, review")))
        self.assertEqual(result[0].summary, "Planning, review")
        self.assertEqual(result[0].start.tzinfo, timezone.utc)

    def test_folded_summary_is_unfolded(self):
        text = calendar("BEGIN:VEVENT\nSUMMARY:Long meet\n ing\nDTSTART:20261227T090000Z\nDTEND:20261227T100000Z\nEND:VEVENT\n")
        self.assertEqual(parse_calendar(text)[0].summary, "Long meeting")

    def test_all_day_date_events(self):
        text = calendar("BEGIN:VEVENT\nSUMMARY:Full day\nDTSTART;VALUE=DATE:20261227\nDTEND;VALUE=DATE:20261228\nEND:VEVENT\n")
        parsed = parse_calendar(text)
        self.assertEqual(parsed[0].kind, "DATE")
        self.assertEqual(parsed[0].end.day, 28)

    def test_missing_end_rejected(self):
        text = calendar("BEGIN:VEVENT\nDTSTART:20261227T090000Z\nEND:VEVENT\n")
        with self.assertRaisesRegex(ICSError, "missing DTEND"):
            parse_calendar(text)

    def test_timezone_parameter_rejected(self):
        text = calendar("BEGIN:VEVENT\nDTSTART;TZID=Europe/London:20261227T090000\nDTEND;TZID=Europe/London:20261227T100000\nEND:VEVENT\n")
        with self.assertRaisesRegex(ICSError, "TZID"):
            parse_calendar(text)

    def test_floating_local_datetime_rejected(self):
        text = calendar(event("20261227T090000", "20261227T100000"))
        with self.assertRaisesRegex(ICSError, "must be UTC"):
            parse_calendar(text)

    def test_recurring_event_rejected(self):
        text = calendar("BEGIN:VEVENT\nDTSTART:20261227T090000Z\nDTEND:20261227T100000Z\nRRULE:FREQ=WEEKLY\nEND:VEVENT\n")
        with self.assertRaisesRegex(ICSError, "RRULE"):
            parse_calendar(text)

    def test_date_and_datetime_endpoints_must_match(self):
        text = calendar("BEGIN:VEVENT\nDTSTART;VALUE=DATE:20261227\nDTEND:20261227T100000Z\nEND:VEVENT\n")
        with self.assertRaisesRegex(ICSError, "both be DATE"):
            parse_calendar(text)

    def test_missing_calendar_wrapper_rejected(self):
        with self.assertRaisesRegex(ICSError, "VCALENDAR"):
            parse_calendar("BEGIN:VEVENT\nEND:VEVENT\n")

    def test_invalid_interval_rejected(self):
        text = calendar(event("20261227T100000Z", "20261227T090000Z"))
        with self.assertRaisesRegex(ICSError, "later than"):
            parse_calendar(text)


class ConflictTests(unittest.TestCase):
    def dt(self, hour, minute=0):
        return datetime(2026, 12, 27, hour, minute, tzinfo=timezone.utc)

    def ev(self, title, start, end, kind="DATE-TIME"):
        return Event(title, start, end, kind, 1)

    def test_finds_overlap_and_reports_intersection(self):
        conflicts = find_conflicts([self.ev("A", self.dt(9), self.dt(10)), self.ev("B", self.dt(9, 30), self.dt(11))])
        self.assertEqual(len(conflicts), 1)
        self.assertEqual((conflicts[0].overlap_start, conflicts[0].overlap_end), (self.dt(9, 30), self.dt(10)))

    def test_touching_events_do_not_conflict(self):
        self.assertEqual(find_conflicts([self.ev("A", self.dt(9), self.dt(10)), self.ev("B", self.dt(10), self.dt(11))]), [])

    def test_three_way_overlap_returns_all_pairs(self):
        result = find_conflicts([self.ev("A", self.dt(9), self.dt(12)), self.ev("B", self.dt(10), self.dt(11)), self.ev("C", self.dt(10), self.dt(11))])
        self.assertEqual(len(result), 3)

    def test_cli_conflict_exit_json_and_clean_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "calendar.ics"
            path.write_text(calendar(event("20261227T090000Z", "20261227T100000Z", "A") + event("20261227T093000Z", "20261227T103000Z", "B")), encoding="utf-8")
            output = io.StringIO()
            with redirect_stdout(output):
                result = main([str(path), "--json"])
            self.assertEqual(result, 1)
            self.assertEqual(len(json.loads(output.getvalue())["conflicts"]), 1)

            path.write_text(calendar(event("20261227T090000Z", "20261227T100000Z", "A")), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                result = main([str(path)])
            self.assertEqual(result, 0)

    def test_cli_invalid_file_exit_two(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.ics"
            path.write_text("nope", encoding="utf-8")
            with redirect_stderr(io.StringIO()):
                result = main([str(path)])
            self.assertEqual(result, 2)


if __name__ == "__main__":
    unittest.main()
