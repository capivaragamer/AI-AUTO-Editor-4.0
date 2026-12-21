import sys
import unittest

import main


class EntrypointTests(unittest.TestCase):
    def test_windowed_bootstrap_recovers_missing_standard_streams(self):
        original_out, original_err = sys.stdout, sys.stderr
        generated = []
        try:
            sys.stdout = None
            sys.stderr = None
            main._ensure_stdio()
            self.assertIsNotNone(sys.stdout)
            self.assertIsNotNone(sys.stderr)
            generated = [sys.stdout, sys.stderr]
        finally:
            for stream in generated:
                try:
                    stream.close()
                except Exception:
                    pass
            sys.stdout, sys.stderr = original_out, original_err


if __name__ == "__main__":
    unittest.main()
