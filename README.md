# scoop-bucket

[Scoop](https://scoop.sh) bucket for moexx399's tools.

```powershell
scoop bucket add moexx399 https://github.com/moexx399/scoop-bucket
scoop install moexx399/vaultctx
```

| App | Description |
| --- | --- |
| [vaultctx](https://github.com/moexx399/vaultctx) | Switch between HashiCorp Vault contexts and cache their tokens |
| [vaultui](https://github.com/moexx399/vaultui) | Terminal UI for HashiCorp Vault (installs vaultctx too) |

Manifests in `bucket/` are updated automatically by GoReleaser when a
release is published; don't edit them by hand.
