import ast
import asyncio
import html
import re
import unicodedata
import unittest
import sqlite3
import tempfile
from pathlib import Path

from map_search import apply_street_name_dictionary, get_street_dictionary_names, load_geopackage_street_names


class StreetDictionaryTests(unittest.TestCase):
    def test_unambiguous_old_name_is_resolved(self):
        self.assertEqual(
            apply_street_name_dictionary("Екскаваторна 15"),
            "вулиця Авіаконструктора Петра Балабуєва 15",
        )

    def test_existing_street_prefix_is_not_duplicated(self):
        self.assertEqual(
            apply_street_name_dictionary("вул. Екскаваторна 15"),
            "вул. Авіаконструктора Петра Балабуєва 15",
        )

    def test_ambiguous_old_name_is_not_guessed(self):
        self.assertEqual(
            apply_street_name_dictionary("Горького 10"),
            "Горького 10",
        )

    def test_dictionary_names_are_available_to_announcement_parser(self):
        names = get_street_dictionary_names()
        self.assertIn("Екскаваторна", names)
        self.assertIn("вулиця Авіаконструктора Петра Балабуєва", names)

    def test_geopackage_street_names_are_loaded_without_pois(self):
        with tempfile.NamedTemporaryFile(suffix=".gpkg") as file:
            with sqlite3.connect(file.name) as db:
                db.execute(
                    "CREATE TABLE lines (name TEXT, highway TEXT, other_tags TEXT)"
                )
                db.executemany(
                    "INSERT INTO lines VALUES (?, ?, ?)",
                    [
                        ("вулиця Тестова", "residential", None),
                        ("проспект Прикладний", "primary", None),
                        ("Річка Тестова", None, None),
                    ],
                )
                db.execute(
                    "CREATE TABLE points (name TEXT, other_tags TEXT)"
                )
                db.execute(
                    "INSERT INTO points VALUES (?, ?)",
                    ("ТЦ Приклад", "shop=>mall"),
                )
            names = load_geopackage_street_names(file.name)
            self.assertIn("вулиця Тестова", names)
            self.assertIn("проспект Прикладний", names)
            self.assertNotIn("Річка Тестова", names)

    @classmethod
    def setUpClass(cls):
        source = Path("bot.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        function = next(
            node for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "find_location_in_announcement"
        )
        module = ast.Module(body=[function], type_ignores=[])
        namespace = {
            "get_street_dictionary_names": get_street_dictionary_names,
            "re": re,
            "html": html,
            "unicodedata": unicodedata,
        }
        exec(compile(module, "bot.py", "exec"), namespace)
        cls.find_location = staticmethod(namespace["find_location_in_announcement"])

    def test_announcement_parser_recognizes_bare_dictionary_street(self):
        result = asyncio.run(self.find_location("Екскаваторна"))
        self.assertTrue(result)
        self.assertEqual(result[0], "Екскаваторна, Київ")

    def test_announcement_parser_recognizes_dictionary_street_with_house(self):
        result = asyncio.run(self.find_location("вул. Екскаваторна 15"))
        self.assertTrue(result)
        self.assertEqual(result[0], "Екскаваторна 15, Київ")

    def test_announcement_parser_recognizes_multiword_dictionary_street_with_house_without_prefix(self):
        result = asyncio.run(
            self.find_location("Авіаконструктора Петра Балабуєва 15")
        )
        self.assertTrue(result)
        self.assertEqual(
            result[0],
            "Авіаконструктора Петра Балабуєва 15, Київ",
        )


if __name__ == "__main__":
    unittest.main()
