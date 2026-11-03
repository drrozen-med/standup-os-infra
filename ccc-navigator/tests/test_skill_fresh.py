import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import nav


class TestSkillFresh(unittest.TestCase):
    def test_skill_fresh(self):
        here = Path(__file__).resolve().parent.parent
        skill_path = here / "skill" / "SKILL.md"
        self.assertTrue(skill_path.exists(), f"missing {skill_path}")
        with open(skill_path, encoding="utf-8") as f:
            current = f.read()
        generated = nav.skill_text(current)
        self.assertEqual(generated, current, "skill/SKILL.md is out of date; run: python3 nav.py skill --write skill/SKILL.md")
