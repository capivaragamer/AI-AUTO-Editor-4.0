"""Teste de fumaça da INTERFACE (com stub do Qt): constrói a janela, executa os manipuladores com dados reais e exporta de verdade."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class UiSmoke(unittest.TestCase):
    def test_interface_runs_end_to_end_with_stub(self):
        r = subprocess.run([sys.executable, str(ROOT / "tests" / "ui_smoke_runner.py")], capture_output=True, text=True, timeout=900, cwd=str(ROOT))
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out[-6000:])
        self.assertIn("UI-SMOKE: tudo certo", out)


class Lint(unittest.TestCase):
    def test_no_undefined_names_anywhere(self):
        sys.path.insert(0, str(ROOT))
        from tests import lint_names
        problems = lint_names.run()
        self.assertEqual(problems, [], "\n".join(problems[:20]))


if __name__ == "__main__":
    unittest.main()
