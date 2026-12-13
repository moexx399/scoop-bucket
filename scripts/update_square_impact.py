"""Point bucket/square_impact.json at square_impact's latest GitHub release.

square_impact's releases don't push here (the other manifests come from
GoReleaser), so the square-impact-update workflow runs this on a schedule.
Prints the new version, or nothing if the manifest is already current.
Standard library only; GITHUB_TOKEN (optional) avoids API rate limits.
"""
import hashlib
import json
import os
import sys
import urllib.request

REPO = "moexx399/square_impact"
ASSET = "square_impact-windows.zip"
MANIFEST = os.path.join(os.path.dirname(__file__), "..", "bucket", "square_impact.json")


def get(url, accept="application/vnd.github+json"):
    headers = {"Accept": accept, "User-Agent": "scoop-bucket-updater"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120)


def main():
    with get(f"https://api.github.com/repos/{REPO}/releases/latest") as r:
        release = json.load(r)
    version = release["tag_name"].lstrip("v")
    with open(MANIFEST, encoding="utf-8") as fh:
        manifest = json.load(fh)
    if manifest["version"] == version:
        return
    asset = next((a for a in release["assets"] if a["name"] == ASSET), None)
    if asset is None:
        sys.exit(f"release {release['tag_name']} has no {ASSET} (yet?)")
    url = asset["browser_download_url"]
    with get(url, accept="application/octet-stream") as r:   # hash what Scoop will download
        sha = hashlib.sha256(r.read()).hexdigest()
    if asset.get("digest") and asset["digest"] != f"sha256:{sha}":
        sys.exit(f"{ASSET}: downloaded sha256 {sha} doesn't match GitHub's {asset['digest']}")
    manifest["version"] = version
    manifest["architecture"]["64bit"].update(url=url, hash=sha)
    with open(MANIFEST, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=4)
        fh.write("\n")
    print(version)


if __name__ == "__main__":
    main()
