"""Point bucket/tee-deck.json at Tee Deck's latest GitHub release.

Tee Deck's releases don't push here, so the tee-deck-update workflow runs this on a schedule. Each
release carries its own Scoop manifest (tee-deck.json, made by tee-deck's tools/release/package.sh);
this copies it after checking the zip it points at hashes to what it says.
Prints the new version, or nothing if there is no newer release or no public release yet.
Standard library only; GITHUB_TOKEN (optional) avoids API rate limits.
"""
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

from update_packages import Problem, parse_version

REPO = "moexx399/tee-deck"
MANIFEST_ASSET = "tee-deck.json"
MANIFEST = os.path.join(os.path.dirname(__file__), "..", "bucket", "tee-deck.json")


def get(url, accept="application/vnd.github+json"):
    headers = {"Accept": accept, "User-Agent": "scoop-bucket-updater"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120)


def main():
    try:
        with get(f"https://api.github.com/repos/{REPO}/releases/latest") as r:
            release = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:   # no release yet, or the repository isn't public yet
            print(f"{REPO} has no public release yet", file=sys.stderr)
            return
        raise
    version = release["tag_name"].lstrip("v")
    current = None
    if os.path.exists(MANIFEST):
        with open(MANIFEST, encoding="utf-8") as fh:
            current = json.load(fh)
    try:
        if current and parse_version(version) <= parse_version(current["version"]):
            print(f"release {version} isn't newer than {current['version']}", file=sys.stderr)
            return
        parse_version(version)
    except Problem as e:
        sys.exit(str(e))

    assets = {a["name"]: a for a in release["assets"]}
    if MANIFEST_ASSET not in assets:
        sys.exit(f"release {release['tag_name']} has no {MANIFEST_ASSET} (yet?)")
    with get(assets[MANIFEST_ASSET]["browser_download_url"], accept="application/octet-stream") as r:
        manifest = json.load(r)
    if manifest.get("version") != version:
        sys.exit(f"{MANIFEST_ASSET} says version {manifest.get('version')}, the release is {version}")

    arch = manifest["architecture"]["64bit"]
    zip_name = arch["url"].rsplit("/", 1)[-1]
    asset = assets.get(zip_name)
    if asset is None or asset["browser_download_url"] != arch["url"]:
        sys.exit(f"{MANIFEST_ASSET} points at {arch['url']}, which isn't one of the release's assets")
    with get(arch["url"], accept="application/octet-stream") as r:   # hash what Scoop will download
        sha = hashlib.sha256(r.read()).hexdigest()
    if sha != arch["hash"]:
        sys.exit(f"{zip_name}: downloaded sha256 {sha} doesn't match the manifest's {arch['hash']}")
    if asset.get("digest") and asset["digest"] != f"sha256:{sha}":
        sys.exit(f"{zip_name}: downloaded sha256 {sha} doesn't match GitHub's {asset['digest']}")

    with open(MANIFEST, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=4)
        fh.write("\n")
    print(version)


if __name__ == "__main__":
    main()
