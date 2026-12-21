# Program Updates

OpenNavicat checks a small signed release feed and can download and replace its
own frozen executable.  The design follows the desktop updater pattern used by
DBX: a JSON manifest, per-platform artifacts, a download cache, signature and
hash verification, and a delayed replacement helper on Windows.

## Release feed

The default feed is:

```text
https://github.com/hackmagic/OpenNavicat/releases/latest/download/latest.json
```

`latest.json` lists the version, release notes, publication time, channel
(`stable` or `beta`) and a `platforms` map:

```json
{
  "version": "0.13.0",
  "notes": "What changed...",
  "pub_date": "2026-12-21T00:00:00Z",
  "channel": "stable",
  "platforms": {
    "windows-x64-gui": {
      "url": "https://github.com/hackmagic/OpenNavicat/releases/download/v0.13.0/opennavicat-windows-x64.exe",
      "sha256": "...",
      "size": 123456789,
      "signature": "..."
    }
  }
}
```

Target keys are `<os>-<arch>-<flavor>`: `windows-x64-gui`, `windows-x64-cli`,
`macos-arm64-gui`, `macos-arm64-cli`, `linux-x64-gui`, `linux-x64-cli`.  A
generic `<os>-<arch>` entry is used as a fallback for GUI builds.

## Verification

* The manifest URL and every asset URL must use HTTPS.
* Downloads are capped at 512 MB, checked against the declared size while
  streaming, and verified against the SHA-256 in the manifest before use.
* When an asset carries a `signature`, it must be a valid Ed25519 signature over
  `opennavicat-update-v1\n{version}\n{target}\n{sha256}\n{size}\n{url}\n`.
* The embedded public key lives in `open_navicat/services/update_service.py`
  (`UPDATE_PUBLIC_KEY`) and can be overridden with
  `OPENNAVICAT_UPDATE_PUBLIC_KEY` for a private build.  Signing key rotation
  means updating both the GitHub secret and the embedded public key.

Release manifests are built in CI by `scripts/build_update_manifest.py` after
all six platform executables are collected.  The maintainer must add the
base64-encoded 32-byte Ed25519 seed as the repository secret
`OPENNAVICAT_UPDATE_SIGNING_KEY`.  Without the secret the workflow still
publishes an unsigned manifest and prints a warning; clients continue to verify
size and SHA-256 but cannot check signatures.  For production releases, set the
secret.  A new key pair can be generated with `cryptography` and the public half
replaced in `UPDATE_PUBLIC_KEY`.

## User controls

`open_navicat.config` stores these keys:

| Key | Default | Meaning |
|-----|---------|---------|
| `general.auto_update` | `true` | Check for updates when the GUI starts (at most once per 24 hours) |
| `general.auto_download` | `false` | Download an available update automatically |
| `update.manifest_url` | empty | Private HTTPS feed; empty uses the built-in URL |
| `update.ignored_version` | empty | Version skipped by update checks |

Environment overrides: `OPENNAVICAT_UPDATE_URL` (feed URL) and
`OPENNAVICAT_UPDATE_PUBLIC_KEY` (verification key).

CLI:

```bash
opennavicat update check [--json] [--allow-prerelease]
opennavicat update download [-o DIR]
opennavicat update install [--yes] [--restart] [--allow-prerelease]
opennavicat update status [--json]
opennavicat update ignore [--version X | --clear]
opennavicat update config [--auto-check/--no-auto-check]
                              [--auto-download/--no-auto-download]
                              [--manifest-url URL]
```

The GUI uses Help → Check for Updates and the same service.  A startup check is
skipped for an ignored version or for prereleases unless the running build is
itself a prerelease.  Failures during the automatic check are logged and never
block startup.

## Installation

* **Frozen Windows build**: the verified executable is staged next to the
  running program; a hidden PowerShell helper waits for the parent process to
  exit (up to 10 minutes), swaps the file while keeping a `.bak`, optionally
  relaunches it, and removes the staging directory.
* **Frozen macOS/Linux build**: the current executable is renamed to `.bak`, the
  verified replacement is atomically renamed into place, and the process can be
  relaunched with the original arguments.
* **Source / pip install**: OpenNavicat does not modify site-packages.  It
  prints the matching `pip install --upgrade open-navicat==<version>` command
  and the releases page instead.

## Release checklist

1. Bump `open_navicat/__init__.py` and push the version tag.
2. Ensure `OPENNAVICAT_UPDATE_SIGNING_KEY` is configured in GitHub secrets.
3. Let the release workflow build all executables; it writes
   `artifacts/latest.json` and uploads it with the release assets.
4. Verify `latest.json` is reachable from `releases/latest/download/latest.json`
   and that `opennavicat update check --allow-prerelease` sees the expected
   target.
