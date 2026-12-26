# scoop-bucket

[Scoop](https://scoop.sh) bucket for moexx399's tools.

```powershell
scoop bucket add moexx399 https://github.com/moexx399/scoop-bucket
scoop install moexx399/vaultctx
```

| App | Description |
| --- | --- |
| [ghstat](https://github.com/moexx399/ghstat) | GitHub Actions and commit check status for your repos, as a TUI, CLI summary and tmux badge |
| [vaultctx](https://github.com/moexx399/vaultctx) | Switch between HashiCorp Vault contexts and cache their tokens |
| [vaultui](https://github.com/moexx399/vaultui) | Terminal UI for HashiCorp Vault (installs vaultctx too) |
| [square_impact](https://github.com/moexx399/square_impact) | Instant high-speed replays from the Square Omni launch monitor's own cameras |
| [tee-deck](https://github.com/moexx399/tee-deck) | A touch control deck for your golf simulator, on your tablet. Works with Pureplay |

Manifests in `bucket/` are updated automatically after a release is published;
don't edit them by hand.

`vaultctx`, `vaultui`, `infi9` and `ghstat` are kept current by the `update packages`
workflow. Every 4 hours (or when run from the Actions tab) it looks for a newer release,
checks the downloads against the release's `checksums.txt` and, for vaultctx and vaultui,
their build attestation. It installs the result with Scoop on Windows, and only then
pushes it. The tools' own repos need no access to this one.

`square_impact.json` is
kept current by the `square_impact update` workflow, which checks for a new
release every 4 hours (run it from the Actions tab to update at once) and
then install-tests it with Scoop on Windows. `tee-deck.json` works the same way
(the `tee-deck update` workflow, every 4 hours): each Tee Deck release carries its
own manifest, which is copied here once the zip's SHA-256 checks out.

GitHub turns scheduled workflows off after 60 days without activity in a public repo. If
updates stop, turn the workflows back on in the Actions tab.
