import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from check_network_examples import main


class NetworkExamplesTest(unittest.TestCase):
    def test_examples_and_container_dns(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "README.md"
            path.write_text("https://app.example.test 192.0.2.10 host.docker.internal")
            self.assertEqual(main([path]), 0)

    def test_private_examples_in_comments_are_redacted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "client.rs"
            for value in ("10." + "254.123.42", "service.office." + "internal"):
                path.write_text(f"// Client\n// https://{value}:443")
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main([path]), 1)
                self.assertIn("client.rs:2:", output.getvalue())
                self.assertNotIn(value, output.getvalue())
