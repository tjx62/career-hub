"""Tests for engine.settings (plan D6 / task 1.3)."""
import hashlib
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine.settings import SettingsError, parse_settings, parse_settings_text  # noqa: E402

# Real vault reference, derived from the user's home dir — a hard-coded absolute user
# path would trip the repo's own pre-commit LOCAL_PATH_RE scan (plan D10).
REAL = Path.home() / "OneDrive" / "Documents" / "SecondBrain" / "Career" / "Career Settings.md"

EMPTY_BLOCK = "```yaml\ndream_companies: []\nnever_work_for: []\ntier_overrides: {}\n```"

POPULATED = """```yaml
dream_companies:
  - Example Cloud Co
  - "Acme Rocket Works"
never_work_for:
- Consulting R Us
tier_overrides: {}
```"""


class SettingsTests(unittest.TestCase):
    def test_empty_block_parses_to_three_empty_structures(self):
        s = parse_settings_text(EMPTY_BLOCK)
        self.assertEqual(s.dream_companies, ())
        self.assertEqual(s.never_work_for, ())
        self.assertEqual(s.tier_overrides, {})
        self.assertTrue(s.is_default)

    def test_populated_lists(self):
        s = parse_settings_text(POPULATED)
        self.assertEqual(s.dream_companies, ("Example Cloud Co", "Acme Rocket Works"))
        self.assertEqual(s.never_work_for, ("Consulting R Us",))
        self.assertEqual(s.tier_overrides, {})

    def test_populated_overrides(self):
        s = parse_settings_text(EMPTY_BLOCK.replace("tier_overrides: {}", "tier_overrides:\n  Anyscale Rocket Labs: hold\n  Example Cloud Co: dream"))
        self.assertEqual(s.tier_overrides, {"Anyscale Rocket Labs": "hold", "Example Cloud Co": "dream"})

    def test_missing_fence_raises(self):
        with self.assertRaises(SettingsError):
            parse_settings_text("dream_companies: []")

    def test_unclosed_fence_raises(self):
        with self.assertRaises(SettingsError):
            parse_settings_text("```yaml\ndream_companies: []\n")

    def test_unknown_key_raises(self):
        bad = "```yaml\ndream_companies: []\nnever_work_for: []\ntier_overrides: {}\nextra_key: []\n```"
        with self.assertRaises(SettingsError):
            parse_settings_text(bad)

    def test_unknown_tier_raises(self):
        text = EMPTY_BLOCK.replace("tier_overrides: {}", "tier_overrides:\n  Example Cloud Co: urgent")
        with self.assertRaises(SettingsError):
            parse_settings_text(text)

    def test_list_where_map_expected_raises(self):
        text = EMPTY_BLOCK.replace("tier_overrides: {}", "tier_overrides:\n  - Example Cloud Co")
        with self.assertRaises(SettingsError):
            parse_settings_text(text)

    def test_duplicate_key_raises(self):
        text = EMPTY_BLOCK.replace("never_work_for: []", "never_work_for: []\ndream_companies: []")
        with self.assertRaises(SettingsError):
            parse_settings_text(text)

    def test_tier_resolution_and_tie_break(self):
        s = parse_settings_text(
            "```yaml\ndream_companies:\n  - Example Cloud Co\nnever_work_for:\n  - Example Cloud Co\n"
            "tier_overrides:\n  Acme Rocket Works: boost\n```".replace("```yaml\n", "```yaml\n")
        )
        # never_work_for wins the tie over the dream list
        self.assertEqual(s.tier("Example Cloud Co"), "never")
        self.assertEqual(s.tier("Example Cloud  CO"), "never")  # normalized match
        self.assertEqual(s.tier("Acme Rocket Works"), "boost")
        self.assertEqual(s.tier("Nobody Ltd"), "normal")

    def test_real_settings_file_untouched(self):
        if not REAL.exists():
            self.skipTest("real vault not present")
        h0 = hashlib.sha256(REAL.read_bytes()).hexdigest()
        s = parse_settings(REAL)
        self.assertEqual(s.dream_companies, ())
        self.assertEqual(s.never_work_for, ())
        self.assertEqual(s.tier_overrides, {})
        h1 = hashlib.sha256(REAL.read_bytes()).hexdigest()
        self.assertEqual(h0, h1, "settings file must not be modified by parsing")


if __name__ == "__main__":
    unittest.main()
