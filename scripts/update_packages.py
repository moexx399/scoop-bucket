"""Point this repo's package files at the latest GitHub release of each tool.

scripts/packages.json lists the tools. Only the version, the URLs and the
SHA-256 hashes in the existing package file are ever changed. The URLs are built
here, never copied from the release, and the hashes come from files downloaded
and checked here.

A tool's "unattested" is its last release from before it had attestations (and, for
square_impact, checksums.txt). Those checks are skipped only to rebuild the file that
is already on that version, never for an update. Remove it after the next release.

    check     find newer releases, verify them, write the new files to --out
    apply     put checked files into this working copy, to test them
    publish   commit and push the files that passed the tests

homebrew-tap and scoop-bucket use the same script; keep the copies identical.
Standard library only. Needs git, and gh for the attestation checks.
"""
import argparse
import hashlib
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_BYTES = 300 * 1024 * 1024
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"

VERSION = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")
SHA256 = re.compile(r"[0-9a-f]{64}")
# The value to change is group 2. Homebrew files are Ruby, Scoop's are JSON.
FIELDS = {
    ".rb": {
        "version": re.compile(r'^([ ]*version ")([^"\n]*)(")$', re.MULTILINE),
        "url": re.compile(r'^([ ]*url ")([^"\n]*)(")$', re.MULTILINE),
        "hash": re.compile(r'^([ ]*sha256 ")([^"\n]*)(")$', re.MULTILINE),
    },
    ".json": {
        "version": re.compile(r'^([ ]*"version": ")([^"\n]*)(",?)$', re.MULTILINE),
        "url": re.compile(r'^([ ]*"url": ")([^"\n]*)(",?)$', re.MULTILINE),
        "hash": re.compile(r'^([ ]*"hash": ")([^"\n]*)(",?)$', re.MULTILINE),
    },
}


class Problem(Exception):
    """This tool can't be updated. The others can."""


# --- package files ---------------------------------------------------------

def parse_version(text):
    if not VERSION.fullmatch(text):
        raise Problem(f"version {text!r} isn't plain X.Y.Z")
    return tuple(int(part) for part in text.split("."))


def asset_url(tool, version, asset):
    return f"https://github.com/{tool['repo']}/releases/download/v{version}/{asset}"


def asset_names(tool, version):
    return [name.replace("{version}", version) for name in tool["assets"]]


class PackageFile:
    """A cask, formula or Scoop manifest, edited in place as text."""

    def __init__(self, tool, text):
        self.text = text
        self.fields = FIELDS[os.path.splitext(tool["file"])[1]]
        versions = self._values("version")
        if len(versions) != 1:
            raise Problem(f"{tool['file']} has {len(versions)} version lines, expected 1")
        self.version = versions[0]
        parse_version(self.version)

        urls = [m for m in self.fields["url"].finditer(text)]
        hashes = [m for m in self.fields["hash"].finditer(text)]
        if len(urls) != len(tool["assets"]) or len(hashes) != len(urls):
            raise Problem(f"{tool['file']} has {len(urls)} URLs and {len(hashes)} hashes, "
                          f"expected {len(tool['assets'])} of each")
        # each hash must sit next to its own URL, before the next pair starts
        pairs = [(min(u.start(), h.start()), max(u.end(), h.end())) for u, h in zip(urls, hashes)]
        if any(a[1] > b[0] for a, b in itertools.pairwise(pairs)):
            raise Problem(f"{tool['file']}: can't tell which hash belongs to which URL")

        by_url = {asset_url(tool, self.version, name): i
                  for i, name in enumerate(asset_names(tool, self.version))}
        self.order = []     # for each URL in the file, its index in tool["assets"]
        for m in urls:
            url = m[2].replace("#{version}", self.version)
            if url not in by_url:
                raise Problem(f"{tool['file']} has an unexpected URL: {url!r}")
            self.order.append(by_url.pop(url))
        self.hashes = [m[2] for m in hashes]
        if not all(SHA256.fullmatch(h) for h in self.hashes):
            raise Problem(f"{tool['file']} has a malformed SHA-256")

    def _values(self, field):
        return [m[2] for m in self.fields[field].finditer(self.text)]

    def _fill(self, field, text, values):
        values = iter(values)
        return self.fields[field].sub(lambda m: m[1] + next(values) + m[3], text)

    def updated(self, tool, version, sha_by_asset):
        names = asset_names(tool, version)
        urls = []
        for old, i in zip(self._values("url"), self.order):
            # keep Ruby's #{version} where the file uses it
            urls.append(old if "#{version}" in old else asset_url(tool, version, names[i]))
        text = self._fill("version", self.text, [version])
        text = self._fill("url", text, urls)
        text = self._fill("hash", text, [sha_by_asset[names[i]] for i in self.order])
        PackageFile(tool, text)     # the result must pass the same checks
        return text

    def skeleton(self):
        """The file without the parts an update may change."""
        text = self.text
        for field in self.fields:
            text = self.fields[field].sub(r"\1\3", text)
        return text


def read_text(path):
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError) as e:
        raise Problem(f"can't read {os.path.basename(path)}: {e}") from e


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


# --- GitHub ----------------------------------------------------------------

def allowed_host(url):
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and (host == "github.com" or host.endswith(".githubusercontent.com"))


class GitHubRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_host(newurl):
            raise Problem(f"download redirected outside GitHub: {newurl!r}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GitHub:
    """The outside world; the tests replace it."""

    def latest_release(self, repo):
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "package-updater"}
        if os.environ.get("GH_TOKEN"):
            headers["Authorization"] = f"Bearer {os.environ['GH_TOKEN']}"
        request = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest", headers=headers)
        with urllib.request.urlopen(request, timeout=60) as r:
            return json.load(r)

    def download(self, url, path):
        # without the token: these are public files
        opener = urllib.request.build_opener(GitHubRedirects)
        request = urllib.request.Request(url, headers={"User-Agent": "package-updater"})
        size = 0
        with opener.open(request, timeout=120) as r, open(path, "wb") as fh:
            while chunk := r.read(1 << 20):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise Problem(f"{url} is larger than {MAX_BYTES} bytes")
                fh.write(chunk)

    def verify_attestation(self, path, repo, workflow, tag):
        result = subprocess.run(
            ["gh", "attestation", "verify", path, "--repo", repo,
             "--signer-workflow", f"{repo}/{workflow}", "--source-ref", f"refs/tags/{tag}",
             "--deny-self-hosted-runners"],
            capture_output=True, text=True, timeout=300, check=False)
        if result.returncode:
            detail = (result.stderr or result.stdout).strip()[-300:]
            raise Problem(f"attestation check failed for {os.path.basename(path)}: {detail}")


# --- check -----------------------------------------------------------------

def parse_checksums(text):
    sums = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        m = re.fullmatch(r"([0-9a-f]{64}) [ *](\S+)", line)
        if not m or m[2] in sums:
            raise Problem(f"checksums.txt has a bad line: {line[:120]!r}")
        sums[m[2]] = m[1]
    return sums


def fetch(github, tool, version, asset, assets, folder):
    """Download one release file and return (path, sha256)."""
    entry = assets.get(asset)
    if entry is None:
        raise Problem(f"release v{version} has no {asset}")
    url = asset_url(tool, version, asset)
    if entry.get("browser_download_url") != url:
        raise Problem(f"{asset} has an unexpected URL: {entry.get('browser_download_url')!r}")
    path = os.path.join(folder, asset)
    github.download(url, path)
    with open(path, "rb") as fh:
        sha = hashlib.file_digest(fh, "sha256").hexdigest()
    if entry.get("digest") and entry["digest"] != f"sha256:{sha}":
        raise Problem(f"{asset}: SHA-256 {sha} doesn't match GitHub's {entry['digest']!r}")
    return path, sha


def check_tool(github, tool, text, rebuild=False):
    """Return (version, new text), or None if there's nothing newer.

    rebuild makes the file for the latest release even if it isn't newer.
    """
    current = PackageFile(tool, text)
    release = github.latest_release(tool["repo"])
    if release.get("draft") or release.get("prerelease"):
        raise Problem("the latest release is a draft or prerelease")
    tag = str(release.get("tag_name"))
    if not tag.startswith("v"):
        raise Problem(f"release tag {tag!r} isn't vX.Y.Z")
    version = tag[1:]
    newer = parse_version(version) > parse_version(current.version)
    if not newer and not rebuild:
        return None
    # check() then only accepts a file identical to the one that is already here
    unattested = not newer and version == current.version == tool.get("unattested")
    if unattested:
        print(f"{tool['repo']}: v{version} has no attestations, only comparing it with {tool['file']}")

    assets = {a["name"]: a for a in release["assets"]}
    with tempfile.TemporaryDirectory() as folder:
        sums = None
        if (tool["checksums"] and not unattested) or "checksums.txt" in assets:
            path, _ = fetch(github, tool, version, "checksums.txt", assets, folder)
            sums = parse_checksums(read_text(path))
        sha_by_asset = {}
        for asset in asset_names(tool, version):
            path, sha = fetch(github, tool, version, asset, assets, folder)
            if sums is not None and sums.get(asset) != sha:
                raise Problem(f"{asset}: SHA-256 {sha} doesn't match checksums.txt ({sums.get(asset)})")
            if tool.get("attested_by") and not unattested:
                github.verify_attestation(path, tool["repo"], tool["attested_by"], tag)
            sha_by_asset[asset] = sha
    return version, current.updated(tool, version, sha_by_asset)


def annotate(level, title, message):
    # escaped, so text from a release can't start a workflow command of its own
    message = str(message).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{level} title={title}::{message}", flush=True)


def write_outputs(**values):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            for key, value in values.items():
                fh.write(f"{key}={value if isinstance(value, str) else json.dumps(value)}\n")


def check(tools, out, github, root=ROOT, rebuild=False):
    """Check every tool; one that fails doesn't stop the rest."""
    files, failed = {}, []
    for name, tool in tools.items():
        try:
            old = read_text(os.path.join(root, tool["file"]))
            found = check_tool(github, tool, old, rebuild)
            if found is None:
                print(f"{name}: up to date")
                continue
            version, new = found
            old_version = PackageFile(tool, old).version
            if version == old_version and new != old:
                raise Problem(f"{tool['file']} doesn't match release v{version}")
            write_text(os.path.join(out, tool["file"]), new)
            files[name] = {"version": version, "sha256": hashlib.sha256(new.encode()).hexdigest()}
            print(f"{name}: {old_version} -> {version}" if new != old else f"{name}: {version} rebuilt, identical")
        except Exception as e:  # noqa: BLE001 - network and gh errors too: report, then go on
            failed.append(name)
            annotate("error", name, e if isinstance(e, Problem) else f"{type(e).__name__}: {e}")
    write_outputs(changed=list(files), files=files, failed=failed)
    return files, failed


# --- apply and publish -----------------------------------------------------

def apply(tool, expected, source, root=ROOT, rebuild=False):
    """Copy a checked file into the working copy, if it's the exact file that was checked."""
    new = read_text(os.path.join(source, tool["file"]))
    sha = hashlib.sha256(new.encode()).hexdigest()
    if sha != expected["sha256"]:
        raise Problem(f"{tool['file']} isn't the file that was checked")
    path = os.path.join(root, tool["file"])
    before, after = PackageFile(tool, read_text(path)), PackageFile(tool, new)
    if after.version != expected["version"]:
        raise Problem(f"{tool['file']} has version {after.version}, expected {expected['version']}")
    if after.text == before.text:
        return False
    if after.skeleton() != before.skeleton():
        raise Problem(f"{tool['file']} differs in more than version, URLs and hashes")
    if parse_version(after.version) <= parse_version(before.version) and not rebuild:
        raise Problem(f"{after.version} isn't newer than {before.version}")
    write_text(path, new)
    return True


def git(root, *args, check=True):
    return subprocess.run(["git", "-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}", *args],
                          cwd=root, check=check, text=True)


def publish(tools, files, tested, source, root=ROOT, attempts=3, push=True):
    """Commit and push the tested files. Returns the tools that couldn't be published.

    tested has one {tool: sha256} per test job; a file must have passed in all of them.
    """
    failed, commits = [], 0
    for name, expected in files.items():
        try:
            if not tested or any(job.get(name) != expected["sha256"] for job in tested):
                raise Problem("not published: its tests didn't pass")
            if not apply(tools[name], expected, source, root):
                print(f"{name}: already published")
                continue
            git(root, "add", "--", tools[name]["file"])
            git(root, "commit", "--quiet", "-m", f"{name} {expected['version']}")
            commits += 1
        except Problem as e:
            failed.append(name)
            annotate("error", name, e)
    if not commits or not push:
        return failed
    for attempt in range(attempts):
        if git(root, "push", "origin", "HEAD:main", check=False).returncode == 0:
            return failed
        if attempt + 1 < attempts:      # someone else pushed meanwhile
            git(root, "pull", "--rebase", "--quiet", "origin", "main")
    raise SystemExit("git push failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("check")
    p.add_argument("--out", required=True)
    p.add_argument("--rebuild", action="store_true", help="also remake files that are current, to compare them")
    p = commands.add_parser("apply")
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--rebuild", action="store_true", help="accept a version that isn't newer")
    p.add_argument("tool")
    p = commands.add_parser("publish")
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--no-push", action="store_true", help="only commit, to rehearse it")
    args = parser.parse_args()

    with open(os.path.join(ROOT, "scripts", "packages.json"), encoding="utf-8") as fh:
        tools = json.load(fh)
    if args.command == "check":
        check(tools, args.out, GitHub(), rebuild=args.rebuild)
        return      # the workflow's last job turns failed tools into a failed run
    files = json.loads(os.environ["FILES"])     # from check, through the job's outputs
    if args.command == "apply":
        try:
            apply(tools[args.tool], files[args.tool], args.source, rebuild=args.rebuild)
        except Problem as e:
            sys.exit(f"{args.tool}: {e}")
        write_outputs(**files[args.tool])
    elif publish(tools, files, json.loads(os.environ["TESTED"]), args.source,
                   push=not args.no_push):
        sys.exit(1)


if __name__ == "__main__":
    main()
