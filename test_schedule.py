#!/usr/bin/env python3
"""三次定时推送与页面计划保持一致（无第三方 YAML 依赖）。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class ScheduleTest(unittest.TestCase):
    def test_three_daily_crons_and_page(self):
        expected = ["0 1 * * *", "30 4 * * *", "30 11 * * *"]
        for name in (".github/workflows/daily-push.yml", "docs/daily-push.workflow.yml"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertEqual(re.findall(r'- cron: "([^"]+)"', text), expected)
            self.assertIn("workflow_dispatch", text)
            self.assertIn("ALPHAPILOT_ACCESS_TOKEN", text)
        page = (ROOT / "index.html").read_text(encoding="utf-8")
        for value in ("09:00", "12:30", "19:30", "北京时间／澳门时间", "30 对 A+H"):
            self.assertIn(value, page)
        script = (ROOT / "app.js").read_text(encoding="utf-8")
        self.assertIn("09:00 / 12:30 / 19:30", script)
        self.assertIn("k-macao/002/actions/workflows/daily-push.yml", script)


if __name__ == "__main__":
    unittest.main(verbosity=2)
