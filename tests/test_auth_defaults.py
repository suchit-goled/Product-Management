import os
import subprocess
import sys
import tempfile
import unittest

class AuthenticationDefaultsTest(unittest.TestCase):
    def test_fresh_non_demo_database_has_no_known_accounts(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "DEMO_MODE": "false", "DATABASE": directory + "/fresh.db"}
            code = "import database; database.init_db(); c=database.get_db_connection(); assert c.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0; c.close()"
            result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
