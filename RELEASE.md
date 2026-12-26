# Release model

How Curio's versions are numbered, how images are published, and how a version
reaches users.

---

## Version source of truth

The version lives in **`VERSION`**, and `frontend/package.json` must carry the
same one. Every CI run fails when the two differ, and a version tag `vX.Y.Z`
must name exactly that version: a tag that does not stops its run before the
tests, and nothing is published.

The images get the version as the build argument `CURIO_VERSION`; the backend
reports it in `GET /`, in the OpenAPI document and in `GET /api/status`, and the
web interface shows it to signed-in users. A local run without a build version
reports `VERSION` with `+local` (e.g. `1.10.0+local`).

---

## Release channels

| Channel    | How a version gets there                               | Image tags                          |
|------------|--------------------------------------------------------|-------------------------------------|
| **dev**    | every push to `main` whose tests pass                  | `dev`, `<dev version>`              |
| **edge**   | tag `vX.Y.Z` pushed, tests pass                        | `edge`, `X.Y.Z`                     |
| **stable** | the GitHub release of `vX.Y.Z` is published            | `latest`, `X`, `X.Y` (retagged, not rebuilt) |

Each channel covers all three images:

```
ghcr.io/cyberdns/curio            all-in-one (Unraid)
ghcr.io/cyberdns/curio-backend
ghcr.io/cyberdns/curio-frontend
```

Image tags carry no `v` (`1.10.0`, not `v1.10.0`). Only `linux/amd64` is built.
The `main` and `sha-…` tags of earlier builds are no longer updated; `dev`
replaces `main`.

The dev version is the patch after the newest release tag, then `-dev.` and the
commit's time in UTC, e.g. `1.10.1-dev.20261226153012`
(`scripts/release.py dev-version`).

---

## Workflow overview

```
push to main ──► version check ──► tests ──► :dev, :<dev version>

tag v1.11.0 ──► version check ──► tests ──► :edge, :1.11.0 ──► draft GitHub release
               (tag = VERSION =                                 (generated notes)
                package.json?)                                        │
                                                     rewrite the notes, "Publish"
                                                                      │
                                                                      ▼
                                       stable.yml: :latest, :1, :1.11 → the 1.11.0 images
```

| Workflow | File | Triggered by |
|---|---|---|
| CI/CD Pipeline | `ci-cd.yml` | pull requests (tests, images built without push), push to `main` (dev), tag `v*.*.*` (edge and draft) |
| Stable images | `stable.yml` | a release published as a full release; or "Run workflow" with a version |

- In `ci-cd.yml` each step starts only after the one before succeeded: when the
  tests fail, no image is pushed and no release is drafted. "Re-run failed jobs"
  reruns the tests; the images and the draft follow with the same version.
- The draft is created only after all three edge images exist, so a release
  cannot be published without its images. If a release for the tag already
  exists, it is left as it is.
- `stable.yml` copies the `X.Y.Z` images unchanged, by digest (`docker buildx imagetools create --prefer-index=false`), so a stable tag has the same digest as the `X.Y.Z` image,
  for all three images, one run at a time. The logic is in
  `scripts/release.py promote` (tests: `python3 -m unittest discover -s scripts`).

### Rules for the stable tags

- A tag moves only when `X.Y.Z` is the highest **published, non-pre-release**
  GitHub release in its range: `latest` across all versions, `X` within the
  major version, `X.Y` within the minor version. Publishing `1.9.2` after
  `1.10.0` moves `1.9`, never `1` or `latest`.
- Publishing a pre-release moves nothing; turning it into a full release later
  moves the tags as above. Editing the notes of a published release moves
  nothing.
- When the `X.Y.Z` image of any of the three images is missing, the run fails
  and no tag of any image moves.
- "Run workflow" on **Stable images** does the same for a given version (without
  `v`), optionally as a dry run. It only accepts a published, non-pre-release
  version. Use it for a release whose tag was pushed before `stable.yml`
  existed: the release event runs the workflow file of the tagged commit, so
  publishing such a release starts nothing by itself.

No secrets beyond the automatic `GITHUB_TOKEN` are needed.

---

## Making a release

1. Set the version in both files, e.g. `1.11.0`:
   ```bash
   echo 1.11.0 > VERSION
   npm --prefix frontend version 1.11.0 --no-git-tag-version
   ```
   (`npm version` also updates `frontend/package-lock.json`.)
2. Merge it to `main` as `chore: bump version to 1.11.0`.
3. Tag that commit and push the tag:
   ```bash
   git tag v1.11.0
   git push origin v1.11.0
   ```
4. Wait for the run: tests, then `:edge` and `:1.11.0` of all three images, then
   a **draft** release with generated notes.
5. Rewrite the draft's notes for users: what changed, and a section
   **"What you need to do"** (the steps, or "Nothing"). Then **publish** it.
   Tick "Set as a pre-release" to publish without moving the stable tags.
6. Publishing starts **Stable images**: `latest`, `1` and `1.11` now point at
   the `1.11.0` images. Unraid installations on `:1` or `:latest` get the
   version on their next update.

### Release notes

GitHub Releases are the release notes. The generated notes are a starting
point only (titles of merged pull requests) and never reach users unedited.

### Checks for the first release with this process

Not yet seen on a real tag; confirm once:

- The draft appears only after the edge images, and `edge` and `X.Y.Z` exist for
  all three images.
- Publishing moves `latest`, `1` and `1.x` of all three images to the digests of
  `X.Y.Z` (compare with `docker buildx imagetools inspect`).
- A `dev` image shows its dev version in the web interface.
- A release published as a pre-release moves nothing.
