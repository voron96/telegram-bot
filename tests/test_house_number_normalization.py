import ast
import re
import unittest
from pathlib import Path


class HouseNumberNormalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path("bot.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "normalize_house_number"
        )
        module = ast.Module(body=[function], type_ignores=[])
        namespace = {"re": re}
        exec(compile(module, "bot.py", "exec"), namespace)
        cls.normalize = staticmethod(namespace["normalize_house_number"])

    def test_hyphenated_letter_matches_without_hyphen(self):
        self.assertEqual(self.normalize("15-А"), "15а")
        self.assertEqual(self.normalize("15А"), "15а")
        self.assertEqual(self.normalize("15‑А"), "15а")

    def test_fraction_remains_distinct(self):
        self.assertEqual(self.normalize("15/2"), "15/2")
        self.assertNotEqual(self.normalize("15/2"), self.normalize("15-2"))

    def test_compound_house_is_not_reduced_to_base_number(self):
        self.assertNotEqual(self.normalize("15-А"), self.normalize("15"))
        self.assertNotEqual(self.normalize("15/2"), self.normalize("15"))


if __name__ == "__main__":
    unittest.main()
