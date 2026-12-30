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
  "version": "0.14.0",
  "notes": "What changed...",
  "pub_date": "2026-12-30T00:00:00Z",
  "channel": "stable",
  "platforms": {
    "windows-x64-gui": {
      "url": "https://github.com/hackmagic/OpenNavicat/releases/download/v0.14.0/opennavicat-windows-x64.exe",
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

Prerelease builds (for example a nightly `0.14.1-dev.2026123000`) read the
rolling nightly feed instead of `releases/latest`, unless
`update.manifest_url` or `OPENNAVICAT_UPDATE_URL` is set:

```text
https://github.com/hackmagic/OpenNavicat/releases/download/nightly/latest.json
```

## Release pipeline

Releases are assembled as a draft and published only when every artifact is
present (`release.yml`):

1. `create-release` verifies the tag matches `__version__`, generates release
   notes against the previous stable release and creates (or reuses) a draft
   release.  A tag that already has a published release fails the run.
2. `binaries` calls the reusable `release-build.yml` workflow, which builds the
   CLI and GUI executables on Windows x64, macOS ARM64 and Linux x64 and
   uploads each asset together with a `.sha256` checksum file.
3. `updater-manifest` downloads the assets, builds `latest.json` with
   `--require-all` (a missing platform fails the run instead of silently
   shipping a partial feed) and uploads it.
4. `publish` flips the draft to published.  Only then is the release visible
   and the update feed live.
5. Stable releases only: `pypi` publishes to PyPI and `docker` pushes the
   multi-arch image to GHCR.  Nightly and prerelease tags skip both.

## Nightly builds

`nightly.yml` runs daily at 18:00 UTC (02:00 Asia/Shanghai) and on manual
dispatch (`force` builds even when there are no new commits):

* The prepare job bumps the patch version to `<base>-dev.<YYYYMMDD><seq>`,
  commits the change to `open_navicat/__init__.py` and `pyproject.toml`, and
  pushes the tag only (no branch push).
* The release job calls `release.yml` with `nightly: true`, producing a
  prerelease with binaries, checksums and `latest.json`.
* The channel job copies `latest.json` to the rolling `nightly` prerelease
  (the feed nightly builds follow) and keeps only the newest 14 nightly
  releases, deleting older ones and their tags.

Nightly tags parse as prereleases, so their manifests are `beta` and the
default feed for a nightly build is the `nightly` release manifest.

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
all six platform executables are collected; the workflow passes
`--require-all`, so a partial upload fails the job.  The maintainer must add
the base64-encoded 32-byte Ed25519 seed as the repository secret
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

1. Bump `open_navicat/__init__.py` (and `pyproject.toml`) and push the version
   tag.
2. Ensure `OPENNAVICAT_UPDATE_SIGNING_KEY` is configured in GitHub secrets.
3. Let the release workflow run: it creates a draft release, uploads the six
   executables with `.sha256` checksums, builds the strict `latest.json` and
   only then publishes the release.  If any platform fails, the draft stays a
   draft and the feed is untouched.
4. Verify the assets and `.sha256` files are attached to the published release,
   `latest.json` is reachable from `releases/latest/download/latest.json`, and
   `opennavicat update check --allow-prerelease` sees the expected target.
5. Nightly builds need no manual step: `nightly.yml` creates the prerelease and
   moves the rolling `nightly` release to the newest manifest.
