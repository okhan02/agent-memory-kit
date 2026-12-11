# Contributing

## Templates are canonical

Make changes to shared memory-store or hook content in `templates/`. The copies in `packages/npm/templates/` and `packages/python/src/agent_memory_kit/templates/` are package inputs, not independent sources of truth. CI and the tagged release workflow verify that both copies match `templates/` byte for byte.

When working on a change locally, keep the package copies synchronized with the canonical files so package builds and local reviews use the same content. Compare all three template directories before submitting a template change.

## Package and installer changes

The npm CLI is in `packages/npm/bin/cli.js`; the Python CLI is in `packages/python/src/agent_memory_kit/cli.py`. Standalone installers are `scripts/install.sh` and `scripts/install.ps1`. If behavior changes in one interface, check whether the other interfaces and the root and package READMEs need corresponding updates. Keep documented command names, option behavior, supported targets, and store paths aligned with the implementation.

## Release workflow

`.github/workflows/release.yml` runs on pushed tags matching `v*`. The tag must match both package versions. After the GitHub Release is created, separate jobs publish to npm and PyPI. Configure Trusted Publishing for `release.yml` on both registries before preparing a release tag.
