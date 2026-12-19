# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
"""The release the site's flasher installs, the beta it offers (site/rfoundrysite/build.py release_and_beta) and the
footer's firmware line. Needs site/requirements.txt (tools/ci.sh runs it with the site build's Python).

    python3 site/tests/release_test.py
"""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from rfoundrysite import build, repo  # noqa: E402


class Release(unittest.TestCase):
	def test_newest_release_and_newer_beta(self):
		self.assertEqual(build.release_and_beta(["v26.11", "v26.11"], "v26.12b1"), ("v26.11", "v26.12b1"))

	def test_beta_older_than_release_is_dropped(self):
		self.assertEqual(build.release_and_beta(["v26.12"], "v26.12b2"), ("v26.12", ""))
		self.assertEqual(build.release_and_beta(["v27.1"], "v26.12b1"), ("v27.1", ""))

	def test_no_release(self):
		self.assertEqual(build.release_and_beta([], ""), ("", ""))
		self.assertEqual(build.release_and_beta([], "v26.12b1"), ("", "v26.12b1"))

	def test_bad_beta_refused(self):
		with self.assertRaises(repo.SourceError):
			build.release_and_beta(["v26.11"], "v1.0.0")

	def test_footer_line(self):
		with tempfile.TemporaryDirectory() as out:
			site = build.Site(out, "https://github.com/o/r", "main", log=lambda *a: None)
			site.release = ""
			self.assertEqual(site.firmware_line("en"), '<a href="https://github.com/o/r/commits/main">Changelog</a>')
			site.release = "v26.11"
			self.assertEqual(site.firmware_line("en"), '<a href="https://github.com/o/r/releases/tag/v26.11">Firmware v26.11</a>'
					 ' · <a href="https://github.com/o/r/releases">Changelog</a>')


class ReleaseRebuild(unittest.TestCase):
	def run_hook(self, hook, curl_status=0):
		workflow = Path(__file__).resolve().parents[2] / ".github/workflows/site.yml"
		match = re.search(r"(?m)^        run: (?:\|\n((?:          .*\n|\n)*)|([^\n]+))",
				  workflow.read_text())
		self.assertIsNotNone(match)
		with tempfile.TemporaryDirectory() as tmp:
			curl = Path(tmp) / "curl"
			curl.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CURL_ARGS"\nexit "$CURL_STATUS"\n')
			curl.chmod(0o755)
			args = Path(tmp) / "args"
			env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], HOOK=hook,
				   CURL_ARGS=str(args), CURL_STATUS=str(curl_status))
			result = subprocess.run(["bash", "-e", "-c", textwrap.dedent(match.group(1) or match.group(2))],
						env=env, text=True, capture_output=True)
			return result, args.read_text().splitlines() if args.exists() else None

	def test_missing_hook_warns_without_request(self):
		result, args = self.run_hook("")
		self.assertEqual(result.returncode, 0)
		self.assertIn("::warning::", result.stdout)
		self.assertIsNone(args)

	def test_configured_hook_requests_rebuild(self):
		result, args = self.run_hook("https://example.invalid/deploy")
		self.assertEqual(result.returncode, 0)
		self.assertEqual(args, ["-fsS", "-X", "POST", "https://example.invalid/deploy"])
		self.assertIn("Pages build of main requested", result.stdout)

	def test_failed_request_fails_job(self):
		result, args = self.run_hook("https://example.invalid/deploy", curl_status=22)
		self.assertNotEqual(result.returncode, 0)
		self.assertIsNotNone(args)
		self.assertNotIn("Pages build of main requested", result.stdout)


if __name__ == "__main__":
	unittest.main()
