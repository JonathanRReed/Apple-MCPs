# Publishing to PyPI and the MCP Registry

Runbook for releasing all 12 Python packages (the shared library and 11 servers) to PyPI, GitHub Releases, and the [MCP Registry](https://registry.modelcontextprotocol.io) under `io.github.JonathanRReed`.

## 0. Bump versions

`scripts/bump_version.py` updates every source version across all 12 packages (up to four files per server package) along with `.claude-plugin/plugin.json` and `plugin.json`. Run it, update `CHANGELOG.md` and any pinned `uvx` version (such as in `SECURITY.md`, `README.md` and `docs/i18n/`), refresh the lockfile, and run the checks:

```bash
python3 scripts/bump_version.py X.Y.Z
uv sync --all-packages
python3 scripts/check_release.py --tag vX.Y.Z
```

`scripts/check_release.py --tag` also fails when the `CHANGELOG.md` entry has no date or `uv.lock` is out of date. Commit, then push tag `vX.Y.Z` to trigger `.github/workflows/release.yml`.

## 1. Automated publication

The release workflow runs in this order: build distributions and `.mcpb` bundles (with `bundle_smoke.py` and `SHA256SUMS`), attest every release asset, publish `apple-mcp-common`, publish the ten app packages, publish `apple-tools-mcp`, create the GitHub release, and publish all 11 records to the MCP Registry. Because `publish-common` depends on `attest-release-assets`, nothing is published to PyPI or GitHub if attestation fails. After a release that published only partly, use "Re-run failed jobs" in GitHub Actions, never "Re-run all jobs".

### Post-release verification

Check a downloaded file against its SHA-256 in `SHA256SUMS`, then verify its workflow attestation (replace the filename and tag with your download):

```bash
gh attestation verify ./apple-mail-X.Y.Z.mcpb \
  --repo JonathanRReed/Apple-MCPs \
  --signer-workflow JonathanRReed/Apple-MCPs/.github/workflows/release.yml \
  --source-ref refs/tags/vX.Y.Z
```

The same command verifies wheels, sdists, `*.server.json` records, and `SHA256SUMS`.

## 2. Manual recovery

Use this only if `publish-registry` fails after PyPI and the GitHub release have succeeded. The `publish-registry` job cannot be re-run after it has published some entries, because the workflow pins `mcp-publisher` 1.8.23 (`--skip-existing` was added in 1.8.27); use the manual loop below instead. Download the `*.server.json` files from that GitHub release into `release-metadata/` without regenerating or editing them, because their URLs and hashes match the attached bundles.

Install `mcp-publisher` (`brew install mcp-publisher` or grab a release binary from `modelcontextprotocol/registry`), sign in with the GitHub account that owns `JonathanRReed`, validate all 11 files, then publish them:

```bash
mcp-publisher login github
for metadata in release-metadata/*.server.json; do mcp-publisher validate "$metadata"; done
for metadata in release-metadata/*.server.json; do mcp-publisher publish "$metadata"; done
curl "https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.JonathanRReed"
```

If publishing fails with "Registry validation failed for package", the PyPI README is missing its `<!-- mcp-name: ... -->` comment or its name differs from `server.json`. A permissions error means the signed-in GitHub account does not own `JonathanRReed`.

## 3. Manual artifact build

Each checked-in `server.json` points at an existing `.mcpb` release asset and its SHA-256, so leave MCPB entries untouched until the matching bundle exists. To build and validate every artifact locally:

```bash
uv build --all-packages --build-constraint scripts/release-build/requirements.txt --require-build-hashes
bash scripts/build_mcpb.sh
python3 scripts/check_release.py --tag vX.Y.Z --artifacts
```

## 4. Trusted publishing setup

PyPI requires a unique `(owner, repo, workflow, environment)` tuple per pending publisher, so each of the 12 packages uses its own GitHub environment named `pypi-<package-name>` (for example `pypi-apple-tools-mcp`). Register each entry on `https://pypi.org/manage/account/publishing/` with its own environment name, because a shared name fails with "matching this configuration has already been registered".

The MCP Registry is in preview and may change or reset data.
