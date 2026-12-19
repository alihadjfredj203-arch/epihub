import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.schedule import analysis_python
from backend.timetables import course, text_cards


class TimetableTests(unittest.TestCase):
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
