# Docker Images and Tags

This is not an install guide. How to install Curio is explained in one place, the [README](README.md#-installation). This page lists the published images and what their tags mean.

## Available Images

All images are published to GitHub Container Registry (ghcr.io), for `linux/amd64`:

- **Curio (all-in-one)**: `ghcr.io/cyberdns/curio`. The web app, the backend and the database in one container. This is the image the README installs.
- **Backend**: `ghcr.io/cyberdns/curio-backend`
- **Frontend**: `ghcr.io/cyberdns/curio-frontend`

The backend and frontend images are the building blocks of the all-in-one image. There is no install guide for running them separately; use `ghcr.io/cyberdns/curio`.

## Image Tags

All three images carry the same tags. Tags have no `v`.

| Channel    | Tags                          | Moves when                                     |
| ---------- | ----------------------------- | ---------------------------------------------- |
| **stable** | `latest`, `2`, `2.0`          | a release is published on GitHub, with notes   |
| **edge**   | `edge`, `2.0.0`               | a version is tagged, before its release notes  |
| **dev**    | `dev`                         | every change merged to `main`                  |

- `2` follows the stable releases of version 2 (new features and fixes, no breaking changes); `1` stays on the last release of version 1. `latest` follows every stable release, so it also moves to the next major version when there is one. Publishing an older release never moves them back.
- `2.0` stays on the newest `2.0.x`; `2.0.0` is one exact version and never changes.
- `edge` and `dev` are for testing: they can reach you before anything explains them.

The version a container runs is shown in the web interface and in `GET /api/status`. See [RELEASE.md](RELEASE.md) for how releases are made, and [Updating](README.md#-updating) in the README for which tag to use.
