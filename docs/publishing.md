# Publishing to PyPI and the MCP Registry

Runbook for publishing the 11 Apple MCP servers to PyPI and the official
[MCP Registry](https://registry.modelcontextprotocol.io) under the
`io.github.JonathanRReed` namespace.

## 0. Bump versions

The suite version lives in up to four files per package. Bump every copy in
one step, then update `CHANGELOG.md` (move `[Unreleased]` entries under the new
heading) and the pinned `uvx` version in `SECURITY.md` and
`docs/troubleshooting.md`, refresh the lockfile, and run the test suites:

```bash
python3 scripts/bump_version.py X.Y.Z
uv sync --all-packages
python3 scripts/check_release.py --tag vX.Y.Z
```

Tagging `vX.Y.Z` after committing triggers the release workflow.

## 1. Automated publication

The tag-triggered release workflow is the default publication path.

### Post-release verification

- Check a downloaded asset against the SHA-256 in `SHA256SUMS`.
- Verify that the downloaded file came from the release workflow. Replace the
  example filename and tag with the file and version you downloaded.

  ```bash
  gh attestation verify ./apple-mail-X.Y.Z.mcpb \
    --repo JonathanRReed/Apple-MCPs \
    --signer-workflow JonathanRReed/Apple-MCPs/.github/workflows/release.yml \
    --source-ref refs/tags/vX.Y.Z
  ```

  The same command works for wheels, sdists, registry metadata, and
  `SHA256SUMS`. Check the release run's **Attest release assets** job if
  verification reports a missing attestation. Publication can succeed when
  that job fails.

## 2. Manual recovery

Use the manual path only to recover from a failed registry job after PyPI and
the GitHub release have succeeded. Download the generated `*.server.json`
assets from that GitHub release. Do not regenerate or edit them during
recovery, since their MCPB URLs and hashes describe the attached release files.

Install `mcp-publisher`:

```bash
brew install mcp-publisher
```

or grab a release binary:

```bash
curl -L "https://github.com/modelcontextprotocol/registry/releases/latest/download/mcp-publisher_$(uname -s | tr '[:upper:]' '[:lower:]')_$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/').tar.gz" | tar xz mcp-publisher
sudo mv mcp-publisher /usr/local/bin/
```

Authenticate and publish:

GitHub auth grants the `io.github.JonathanRReed/*` namespace (must match the
GitHub account that owns the repo):

```bash
mcp-publisher login github   # device-code flow in the browser
```

Put the downloaded records in `release-metadata/`. Validate all 11 before
publishing any of them, then publish the same files:

```bash
for metadata in release-metadata/*.server.json; do
  mcp-publisher validate "$metadata"
done

for metadata in release-metadata/*.server.json; do
  mcp-publisher publish "$metadata"
done
```

Verify:

```bash
curl "https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.JonathanRReed"
```

If publishing fails with "Registry validation failed for package", the PyPI
README marker is missing or does not match the `name` in `server.json`. If it
fails with a permissions error, the logged-in GitHub account does not own the
`JonathanRReed` namespace.

## 3. Updating MCPB packages at release time

Each checked-in `server.json` includes both its PyPI package and a `.mcpb` asset
from an existing release. MCPB entries require the SHA-256 of the exact asset.
Do not change an MCPB package version until the matching bundle exists.

For a manual release, generate the registry metadata only after building every
artifact:

```bash
uv build --all-packages --build-constraint scripts/release-build/requirements.txt --require-build-hashes
bash scripts/build_mcpb.sh
python3 scripts/check_release.py --tag vX.Y.Z --artifacts
```

## 4. GitHub Actions authentication

- **Trusted-publisher setup for this monorepo**: PyPI requires a unique
  (owner, repo, workflow, environment) tuple per pending publisher, so each
  of the 12 packages has its own GitHub environment named
  `pypi-<package-name>` (e.g. `pypi-apple-tools-mcp`), and `release.yml`
  publishes through a per-package matrix job bound to that environment.
  When registering the pending publishers on
  https://pypi.org/manage/account/publishing/, set Environment name to
  `pypi-<package-name>` for each entry. A shared environment name will be
  rejected with "matching this configuration has already been registered".

## Notes

- The MCP Registry is in preview; breaking changes or data resets may occur.
