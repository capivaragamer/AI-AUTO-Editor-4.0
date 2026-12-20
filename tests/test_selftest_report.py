import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ui.selftest import Report


class SelftestReportTests(unittest.TestCase):
    def test_report_persists_step_start_and_result_incrementally(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "selftest-live.log"
            with patch.dict(os.environ, {"AIAE_SELFTEST_LOG": str(target)}):
                report = Report()
                report.begin("Construir janela")
                report.add("OK", "Construir janela", "janela criada")
                saved = target.read_text(encoding="utf-8")
            self.assertIn("[INICIO] Construir janela", saved)
            self.assertIn("[OK   ] Construir janela", saved)
            self.assertEqual(report.failed, 0)

    def test_report_counts_failures_and_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "selftest-live.log"
            with patch.dict(os.environ, {"AIAE_SELFTEST_LOG": str(target)}):
                report = Report()
                report.add("FALHA", "Exportação", "erro simulado")
                report.add("PULOU", "Preview", "stub")
            self.assertEqual(report.failed, 1)
            self.assertEqual(report.skipped, 1)
            self.assertIn("erro simulado", target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
