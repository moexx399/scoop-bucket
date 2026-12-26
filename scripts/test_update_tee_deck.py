"""Tests for update_tee_deck.py with made-up releases. No network."""
import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import update_tee_deck as td

ZIP = b"the zip"


class TeeDeckTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "tee-deck.json")
        patch = mock.patch.object(td, "MANIFEST", self.path)
        patch.start()
        self.addCleanup(patch.stop)

    def update(self, version):
        """Run the updater with this latest release and return what it printed."""
        base = f"https://github.com/{td.REPO}/releases/download/v{version}/"
        manifest = {"version": version, "architecture": {"64bit": {
            "url": base + "tee-deck.zip", "hash": hashlib.sha256(ZIP).hexdigest()}}}
        release = {"tag_name": f"v{version}", "assets": [
            {"name": n, "browser_download_url": base + n} for n in ("tee-deck.json", "tee-deck.zip")]}
        answers = {f"https://api.github.com/repos/{td.REPO}/releases/latest": json.dumps(release).encode(),
                   base + "tee-deck.json": json.dumps(manifest).encode(), base + "tee-deck.zip": ZIP}
        out = io.StringIO()
        with mock.patch.object(td, "get", lambda url, accept=None: io.BytesIO(answers[url])), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            td.main()
        return out.getvalue().strip()

    def version(self):
        with open(self.path, encoding="utf-8") as fh:
            return json.load(fh)["version"]

    def test_first_and_newer(self):
        for version in ("1.2.9", "1.2.10", "2.0.0"):
            self.assertEqual(self.update(version), version)
            self.assertEqual(self.version(), version)

    def test_same_and_older_change_nothing(self):
        self.update("1.2.10")
        for version in ("1.2.10", "1.2.9", "0.99.99"):
            self.assertEqual(self.update(version), "")
            self.assertEqual(self.version(), "1.2.10")

    def test_bad_versions(self):
        for version in ("1.3", "1.3.0-rc.1", "x"):
            with self.assertRaises(SystemExit):
                self.update(version)
            self.assertFalse(os.path.exists(self.path))


if __name__ == "__main__":
    unittest.main()
