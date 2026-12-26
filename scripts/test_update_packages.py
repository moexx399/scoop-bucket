"""Tests for update_packages.py with made-up releases. No network.

    python3 -m unittest discover -s scripts

They start from this repo's own package files, so they also check that every file
in packages.json can be updated. homebrew-tap and scoop-bucket use the same tests.
"""
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import update_packages as up

with open(os.path.join(up.ROOT, "scripts", "packages.json"), encoding="utf-8") as fh:
    TOOLS = json.load(fh)
ATTESTED = "vaultctx"
PLAIN = "ghstat"
OLD, NEW = "1.2.3", "1.3.0"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class FakeGitHub:
    """Serves one good release per tool until a test breaks something."""

    def __init__(self, version=NEW):
        self.releases, self.files, self.attested, self.bad_attestations = {}, {}, [], set()
        for tool in TOOLS.values():
            self.add(tool, version)

    def add(self, tool, version):
        names = up.asset_names(tool, version)
        data = {n: f"{tool['repo']} {version} {n}".encode() for n in names}
        if tool["checksums"]:
            data["checksums.txt"] = "".join(f"{sha256(d)}  {n}\n" for n, d in data.items()).encode()
        assets = []
        for n, d in data.items():
            url = f"https://github.com/{tool['repo']}/releases/download/v{version}/{n}"
            self.files[url] = d
            assets.append({"name": n, "browser_download_url": url, "digest": f"sha256:{sha256(d)}"})
        self.releases[tool["repo"]] = {"tag_name": f"v{version}", "draft": False, "prerelease": False,
                                       "assets": assets}

    def asset(self, tool, name):
        return next(a for a in self.releases[tool["repo"]]["assets"] if a["name"] == name)

    def latest_release(self, repo):
        return self.releases[repo]

    def download(self, url, path):
        with open(path, "wb") as fh:
            fh.write(self.files[url])

    def verify_attestation(self, path, repo, workflow, tag):
        name = os.path.basename(path)
        if name in self.bad_attestations:
            raise up.Problem(f"attestation check failed for {name}")
        self.attested.append((name, repo, workflow, tag))


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.out = os.path.join(folder.name, "repo"), os.path.join(folder.name, "out")
        # this repo's real files, set back to an old version with other hashes
        for tool in TOOLS.values():
            package = up.PackageFile(tool, up.read_text(os.path.join(up.ROOT, tool["file"])))
            old = package.updated(tool, OLD, {n: sha256(n.encode()) for n in up.asset_names(tool, OLD)})
            up.write_text(os.path.join(self.root, tool["file"]), old)
        self.github = FakeGitHub()
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("GITHUB_OUTPUT", None)

    def check(self, **kwargs):
        self.log = io.StringIO()
        with contextlib.redirect_stdout(self.log):
            return up.check(TOOLS, self.out, self.github, root=self.root, **kwargs)

    def text(self, name, folder=None):
        return up.read_text(os.path.join(folder or self.root, TOOLS[name]["file"]))

    def assert_only_fails(self, name, message):
        files, failed = self.check()
        self.assertEqual(failed, [name])
        self.assertEqual(set(files), set(TOOLS) - {name})       # the others still go on
        self.assertFalse(os.path.exists(os.path.join(self.out, TOOLS[name]["file"])))
        self.assertIn(message, self.log.getvalue())


class CheckTest(Case):
    def test_newer(self):
        files, failed = self.check()
        self.assertEqual((set(files), failed), (set(TOOLS), []))
        for name, tool in TOOLS.items():
            old, new = self.text(name), self.text(name, self.out)
            self.assertEqual(files[name], {"version": NEW, "sha256": sha256(new.encode())})
            self.assertNotIn(OLD, new)
            before, after = up.PackageFile(tool, old), up.PackageFile(tool, new)
            self.assertEqual(before.skeleton(), after.skeleton())
            for asset in up.asset_names(tool, NEW):
                self.assertIn(self.github.asset(tool, asset)["digest"].removeprefix("sha256:"), after.hashes)

    def test_each_hash_belongs_to_its_url(self):
        self.check()
        for name, tool in TOOLS.items():
            package = up.PackageFile(tool, self.text(name, self.out))
            names = up.asset_names(tool, NEW)
            for i, sha in zip(package.order, package.hashes):
                self.assertEqual(self.github.asset(tool, names[i])["digest"], f"sha256:{sha}")

    def test_attestations_cover_every_file(self):
        self.check()
        want = {(n, t["repo"], t["attested_by"], f"v{NEW}")
                for t in TOOLS.values() if t.get("attested_by") for n in up.asset_names(t, NEW)}
        self.assertEqual(set(self.github.attested), want)
        self.assertEqual({w[1] for w in want}, {t["repo"] for t in TOOLS.values()})

    def test_same_and_older_change_nothing(self):
        for version in (OLD, "1.2.2", "0.99.99"):
            with self.subTest(version):
                self.github = FakeGitHub(version)
                self.assertEqual(self.check(), ({}, []))
                self.assertFalse(os.path.exists(self.out))

    def test_versions_compare_as_numbers(self):
        self.github = FakeGitHub("1.2.10")
        self.assertEqual(set(self.check()[0]), set(TOOLS))

    def test_prerelease_and_draft(self):
        for flag in ("prerelease", "draft"):
            with self.subTest(flag):
                self.github = FakeGitHub()
                self.github.releases["moexx399/ghstat"][flag] = True
                self.assert_only_fails(PLAIN, "draft or prerelease")
                shutil.rmtree(self.out)

    def test_bad_versions(self):
        for tag in ("v1.3.0-rc.1", "1.3.0", "v1.3", "v01.3.0", "v1.3.0\n", "v1.3.0/../../x", "v1.3.0\"", "v1.3.٣", ""):
            with self.subTest(tag):
                self.github = FakeGitHub()
                self.github.releases["moexx399/ghstat"]["tag_name"] = tag
                self.assert_only_fails(PLAIN, "::error title=ghstat::")
                shutil.rmtree(self.out)

    def test_download_differs_from_checksums(self):
        asset = up.asset_names(TOOLS[PLAIN], NEW)[0]
        entry = self.github.asset(TOOLS[PLAIN], asset)
        self.github.files[entry["browser_download_url"]] = b"tampered"
        del entry["digest"]
        self.assert_only_fails(PLAIN, "doesn't match checksums.txt")

    def test_download_differs_from_github_digest(self):
        asset = up.asset_names(TOOLS[PLAIN], NEW)[0]
        self.github.files[self.github.asset(TOOLS[PLAIN], asset)["browser_download_url"]] = b"tampered"
        self.assert_only_fails(PLAIN, "doesn't match GitHub's")

    def test_missing_file(self):
        for asset in (up.asset_names(TOOLS[PLAIN], NEW)[-1], "checksums.txt"):
            with self.subTest(asset):
                self.github = FakeGitHub()
                release = self.github.releases["moexx399/ghstat"]
                release["assets"] = [a for a in release["assets"] if a["name"] != asset]
                self.assert_only_fails(PLAIN, f"has no {asset}")
                shutil.rmtree(self.out)

    def test_file_missing_from_checksums(self):
        entry = self.github.asset(TOOLS[PLAIN], "checksums.txt")
        data = self.github.files[entry["browser_download_url"]].splitlines(keepends=True)[1:]
        self.github.files[entry["browser_download_url"]] = b"".join(data)
        entry["digest"] = f"sha256:{sha256(b''.join(data))}"
        self.assert_only_fails(PLAIN, "doesn't match checksums.txt (None)")

    def test_wrong_url_in_release(self):
        asset = up.asset_names(TOOLS[PLAIN], NEW)[0]
        for url in (f"https://github.com/someone/ghstat/releases/download/v{NEW}/{asset}",
                    f"https://example.com/{asset}"):
            with self.subTest(url):
                self.github = FakeGitHub()
                self.github.asset(TOOLS[PLAIN], asset)["browser_download_url"] = url
                self.assert_only_fails(PLAIN, "unexpected URL")
                shutil.rmtree(self.out)

    def test_wrong_url_in_package_file(self):
        path = os.path.join(self.root, TOOLS[PLAIN]["file"])
        up.write_text(path, up.read_text(path).replace("github.com/moexx399/ghstat/releases",
                                                       "github.com/someone/ghstat/releases", 1))
        self.assert_only_fails(PLAIN, "unexpected URL")

    def test_failed_attestation(self):
        self.github.bad_attestations.add(up.asset_names(TOOLS[ATTESTED], NEW)[-1])
        self.assert_only_fails(ATTESTED, "attestation check failed")

    def unattested(self, on, release, listed):
        """PLAIN's file is on version `on`; its latest release has no checksums.txt or attestations."""
        tool = {**TOOLS[PLAIN], "unattested": listed}
        self.github = FakeGitHub(release)
        self.github.bad_attestations.update(up.asset_names(tool, release))
        assets = self.github.releases[tool["repo"]]["assets"]
        assets[:] = [a for a in assets if a["name"] != "checksums.txt"]
        shas = {n: self.github.asset(tool, n)["digest"].removeprefix("sha256:") if on == release else "0" * 64
                for n in up.asset_names(tool, release)}
        package = up.PackageFile(tool, self.text(PLAIN))
        shas = {n.replace(release, on): sha for n, sha in shas.items()}
        up.write_text(os.path.join(self.root, tool["file"]), package.updated(tool, on, shas))
        return mock.patch.dict(TOOLS, {PLAIN: tool})

    def test_unattested_release_can_only_be_rebuilt(self):
        with self.unattested(on=OLD, release=OLD, listed=OLD):
            self.assertEqual(self.check(), ({}, []))        # on schedule: up to date
            files, _ = self.check(rebuild=True)
            self.assertEqual(files[PLAIN]["version"], OLD)
            self.assertEqual(self.text(PLAIN, self.out), self.text(PLAIN))
            # and only if the files are still the same
            asset = up.asset_names(TOOLS[PLAIN], OLD)[0]
            entry = self.github.asset(TOOLS[PLAIN], asset)
            self.github.files[entry["browser_download_url"]] = b"tampered"
            del entry["digest"]
            files, failed = self.check(rebuild=True)
            self.assertIn(PLAIN, failed)
            self.assertIn(f"doesn't match release v{OLD}", self.log.getvalue())

    def test_unattested_never_allows_an_update(self):
        for listed in (NEW, OLD):
            for rebuild in (False, True):
                with self.subTest(listed=listed, rebuild=rebuild), self.unattested(OLD, NEW, listed):
                    files, failed = self.check(rebuild=rebuild)
                    self.assertNotIn(PLAIN, files)
                    self.assertEqual(failed, [PLAIN])
                    self.assertIn("has no checksums.txt", self.log.getvalue())

    def test_other_versions_are_not_excused(self):
        with self.unattested(on=NEW, release=NEW, listed=OLD):
            files, failed = self.check(rebuild=True)
            self.assertIn(PLAIN, failed)

    def test_older_release_is_not_excused(self):
        with self.unattested(on=NEW, release=OLD, listed=OLD):
            files, failed = self.check(rebuild=True)
            self.assertIn(PLAIN, failed)

    def test_network_error(self):
        del self.github.releases["moexx399/ghstat"]
        self.assert_only_fails(PLAIN, "KeyError")

    def test_release_text_cannot_start_a_workflow_command(self):
        self.github.releases["moexx399/ghstat"]["tag_name"] = "v1\n::add-mask::x"
        self.check()
        self.assertFalse([l for l in self.log.getvalue().splitlines() if l.startswith("::add-mask")])

    def test_rebuild_finds_a_wrong_hash(self):
        self.github = FakeGitHub(OLD)       # same version, but other hashes than the files have
        files, failed = self.check(rebuild=True)
        self.assertEqual((files, failed), ({}, list(TOOLS)))
        self.assertIn("doesn't match release", self.log.getvalue())


class GitHubTest(unittest.TestCase):
    def test_redirects_stay_on_github(self):
        self.assertTrue(up.allowed_host("https://release-assets.githubusercontent.com/x"))
        for url in ("http://github.com/x", "https://github.com.example.com/x", "https://example.com/x",
                    "https://githubusercontent.com.example.com/", "file:///etc/passwd"):
            self.assertFalse(up.allowed_host(url), url)
        with self.assertRaises(up.Problem):
            up.GitHubRedirects().redirect_request(None, None, 302, "", {}, "https://example.com/x")

    def test_attestation_command(self):
        with mock.patch.object(up.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            up.GitHub().verify_attestation("/x/f.zip", "moexx399/vaultui", ".github/workflows/release.yml", "v1.3.0")
            command = " ".join(run.call_args[0][0])
            self.assertIn("--repo moexx399/vaultui", command)
            self.assertIn("--signer-workflow moexx399/vaultui/.github/workflows/release.yml", command)
            self.assertIn("--source-ref refs/tags/v1.3.0", command)
            run.return_value = subprocess.CompletedProcess([], 1, "", "no attestations")
            with self.assertRaisesRegex(up.Problem, "no attestations"):
                up.GitHub().verify_attestation("/x/f.zip", "moexx399/vaultui", "w", "v1.3.0")


class WorkflowTest(unittest.TestCase):
    def test_each_test_job_only_reports_its_own_tool(self):
        text = up.read_text(os.path.join(up.ROOT, ".github", "workflows", "update-packages.yml"))
        blocks = re.findall(r"^    outputs:   # the SHA-256 of each file that passed.*\n((?:      .*\n)+)", text, re.MULTILINE)
        self.assertEqual(len(blocks), len(re.findall(r"^  test-\w+:$", text, re.MULTILINE)))
        self.assertTrue(blocks)
        for block in blocks:
            self.assertEqual(block.splitlines(), [
                f"      {n}: ${{{{ matrix.tool == '{n}' && steps.passed.outputs.{n} || '' }}}}" for n in TOOLS])


class PublishTest(Case):
    def setUp(self):
        super().setUp()
        self.remote = self.root + ".git"
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "start")
        self.git("clone", "--quiet", "--bare", self.root, self.remote)
        self.git("remote", "add", "origin", self.remote)
        self.files, _ = self.check()
        self.passed = {name: f["sha256"] for name, f in self.files.items()}

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=cwd or self.root, check=True, capture_output=True, text=True).stdout

    def publish(self, tested, files=None):
        self.log = io.StringIO()
        with contextlib.redirect_stdout(self.log):
            return up.publish(TOOLS, files or self.files, tested, self.out, root=self.root)

    def pushed(self):
        return self.git("log", "--format=%s", "main", cwd=self.remote).split("\n")[:-2]

    def test_pushes_the_tested_files(self):
        self.assertEqual(self.publish([self.passed, self.passed]), [])
        self.assertEqual(self.pushed(), [f"{n} {NEW}" for n in reversed(TOOLS)])
        for name, tool in TOOLS.items():
            self.assertEqual(self.git("show", f"main:{tool['file']}", cwd=self.remote), self.text(name, self.out))

    def test_untested_tool_does_not_block_the_others(self):
        partly = {**self.passed, PLAIN: ""}
        self.assertEqual(self.publish([self.passed, partly]), [PLAIN])
        self.assertEqual(len(self.pushed()), len(TOOLS) - 1)
        self.assertNotIn(f"{PLAIN} {NEW}", self.pushed())

    def test_no_push(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(up.publish(TOOLS, self.files, [self.passed], self.out, root=self.root, push=False), [])
        self.assertEqual(self.pushed(), [])

    def test_nothing_tested(self):
        self.assertEqual(self.publish([{}]), list(TOOLS))
        self.assertEqual(self.publish([]), list(TOOLS))
        self.assertEqual(self.pushed(), [])

    def test_file_changed_after_the_check(self):
        path = os.path.join(self.out, TOOLS[PLAIN]["file"])
        up.write_text(path, up.read_text(path) + "\n")
        self.assertEqual(self.publish([self.passed]), [PLAIN])
        self.assertIn("isn't the file that was checked", self.log.getvalue())

    def test_other_changes_are_refused(self):
        path = os.path.join(self.out, TOOLS[PLAIN]["file"])
        new = up.read_text(path).replace("GitHub Actions", "GitHub Actionz")
        up.write_text(path, new)
        sha = sha256(new.encode())
        files = {**self.files, PLAIN: {"version": NEW, "sha256": sha}}
        self.assertEqual(self.publish([{**self.passed, PLAIN: sha}], files), [PLAIN])
        self.assertIn("differs in more than", self.log.getvalue())

    def test_second_run_makes_no_commit(self):
        self.publish([self.passed])
        before = self.pushed()
        self.assertEqual(self.publish([self.passed]), [])
        self.assertEqual(self.pushed(), before)

    def test_never_goes_back_to_an_older_version(self):
        self.publish([self.passed])
        newer, self.out = self.out, self.out + "-old"
        for name, tool in TOOLS.items():
            package = up.PackageFile(tool, self.text(name, newer))
            text = package.updated(tool, OLD, {n: "0" * 64 for n in up.asset_names(tool, OLD)})
            up.write_text(os.path.join(self.out, tool["file"]), text)
            self.files[name] = {"version": OLD, "sha256": sha256(text.encode())}
        tested = {n: f["sha256"] for n, f in self.files.items()}
        self.assertEqual(self.publish([tested]), list(TOOLS))
        self.assertIn("isn't newer", self.log.getvalue())

    def test_someone_else_pushed_meanwhile(self):
        other = self.root + "-other"
        self.git("clone", "--quiet", self.remote, other)
        up.write_text(os.path.join(other, "README.md"), "hello\n")
        self.git("add", ".", cwd=other)
        self.git("commit", "--quiet", "-m", "other", cwd=other)
        self.git("push", "--quiet", "origin", "main", cwd=other)
        self.assertEqual(self.publish([self.passed]), [])
        self.assertEqual(self.pushed(), [f"{n} {NEW}" for n in reversed(TOOLS)] + ["other"])


if __name__ == "__main__":
    unittest.main()
