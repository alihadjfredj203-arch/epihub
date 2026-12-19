import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from backend.holidays import closure
from backend.schedule import analysis_python
from backend.timetables import assign_exam_offsets, course, text_cards


class TimetableTests(unittest.TestCase):
    def test_exam_offsets_keep_gaps_simultaneous_rows_and_groups(self):
        rows = [
            dict(group="A", date="2026-12-21"),
            dict(group="A", date="2026-12-21"),
            dict(group="A", date="2026-12-23"),
            dict(group="B", date="", weekday=5),
            dict(group="B", date="", weekday=0),
            dict(group="A", date="", weekday=3),
        ]
        assign_exam_offsets(rows)
        self.assertEqual([r["dayOffset"] for r in rows], [0, 0, 2, 0, 2, 3])

    def test_tunisian_university_break_boundaries_and_holidays(self):
        for value in ("2026-01-04", "2026-03-29", "2026-05-27", "2026-05-28", "2026-06-16",
                      "2026-08-25", "2026-10-15", "2026-12-13", "2026-12-27", "2027-01-01",
                      "2027-03-20", "2027-03-31", "2027-04-04", "2027-04-09", "2027-05-01"):
            self.assertTrue(closure(date.fromisoformat(value)), value)
        for value in ("2026-01-05", "2026-03-30", "2026-12-12", "2026-12-28",
                      "2027-03-19", "2027-04-05", "2027-04-10"):
            self.assertIsNone(closure(date.fromisoformat(value)), value)

    def test_stacked_cards_with_inline_frequency(self):
        cards = text_cards(
            "Circuits [TP - A1]\r\nTeacher A | Par Quinzaine\r\nLab 1 - Étage 3\r\n"
            "Networks [TP - A2]\r\nTeacher B | Par Quinzaine\r\nLab 2 - Étage 4"
        )
        first, second = [course(*fields) for fields in cards]
        self.assertEqual((first["subject"], first["teacher"], first["subgroup"], first["interval"]),
                         ("Circuits", "Teacher A", "A1", 2))
        self.assertEqual((second["subject"], second["room"], second["floor"], second["subgroup"]),
                         ("Networks", "Lab 2", "4", "A2"))
        self.assertEqual(text_cards("Math [CI]\nTeacher C | Par Semaine\nS 7"),
                         [("Math [CI]", "Teacher C", "Par Semaine", "S 7")])

    def test_incomplete_or_unrelated_text_uses_existing_parser(self):
        for text in ("+", "Math\nTeacher | Par Semaine", "Math\nTeacher\nRoom"):
            self.assertEqual(text_cards(text), [])

    def test_worker_prefers_virtualenv_over_web_server(self):
        with tempfile.TemporaryDirectory() as directory, patch("sys.prefix", directory), \
                patch("sys.executable", "/usr/bin/uwsgi"):
            python = Path(directory) / "bin" / "python"
            python.parent.mkdir()
            python.touch()
            self.assertEqual(analysis_python(), str(python))
