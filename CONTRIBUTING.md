# Contributing

## Templates are canonical

Make changes to shared memory-store or hook content in `templates/`. The copies in `packages/npm/templates/` and `packages/python/src/agent_memory_kit/templates/` are package inputs, not independent sources of truth. The tagged release workflow replaces both copies from `templates/` before building.

When working on a change locally, keep the package copies synchronized with the canonical files so package builds and local reviews use the same content. Compare all three template directories before submitting a template change.

## Package and installer changes

The npm CLI is in `packages/npm/bin/cli.js`; the Python CLI is in `packages/python/src/agent_memory_kit/cli.py`. Standalone installers are `scripts/install.sh` and `scripts/install.ps1`. If behavior changes in one interface, check whether the other interfaces and the root and package READMEs need corresponding updates. Keep documented command names, option behavior, supported targets, and store paths aligned with the implementation.

## Release workflow

`.github/workflows/release.yml` runs on pushed tags matching `v*`. It synchronizes canonical templates, builds the npm tarball and Python distributions, and attaches those artifacts and the standalone installer scripts to a GitHub Release. It does not publish to npm or PyPI. Review the workflow and package metadata before preparing a release tag.
