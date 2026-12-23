# CI and Trusted Release (`LQA-001`, `LIB-003`)

This page describes how library code is checked and released. There are two separate paths:

- **Untrusted validation** runs on every pull request. It has no secrets and no write permission.
- **Trusted release** runs only when a maintainer dispatches it on the protected `main` branch. Its only privileged job waits for approval in the protected `library-release` environment.

Nothing built in a pull request ever becomes a release input. The release workflow rebuilds everything from its own protected checkout and checks every byte again before anything is written.

## 1. Untrusted Pull Request Validation

Two workflows run on every pull request to `main`, and again on pushes to `main`. Both have `contents: read` permissions, use no `secrets.*` and no deployment environment, and set `persist-credentials: false` on every checkout.

| Workflow | What it does |
| --- | --- |
| `repository-checks.yml` | Runs `python scripts/check-repository.py` and the unittest suite (`python -m unittest discover -s tests`). This includes the adversarial fixtures in section 3. |
| `validate.yml` (pinned engine package build) | Builds the engine from public source at the commit pinned in `schemas/engine-schema-lock.json` (`scripts/ci-engine.py build`). Then it packs, validates and inspects every curated recipe, and runs the real-engine release tests (`scripts/ci-engine.py validate`). |

The engine job reads only two values from the lock: the commit and the toolchain. The source repository is fixed to `Astraive/asciiwall` in `scripts/ci-engine.py`, so a pull request that edits the lock can move the commit, which reviewers will see, but it can never change where the source comes from.

A runner's linker may produce an executable that is not byte-identical to the reviewed one. In that case the job continues with the `source-build` identity. That build has the same pinned commit and toolchain, and it still runs every pack, validate and inspection step. Its receipts record its real digest, and `build-catalog.py` refuses them (`E-PIN`). The job's outputs are written to `$RUNNER_TEMP` and are never uploaded.

### Workflow policy

`scripts/check-repository.py` applies these rules to every file in `.github/workflows/`. The regression fixtures in `tests/workflow-fixtures/` (`expected.json`) pin each rule.

- `pull_request_target` and `workflow_run` are forbidden, and so is checking out the PR head by ref.
- Pull-request workflows may not use `secrets.*` other than `GITHUB_TOKEN`, `secrets: inherit`, or a deployment environment.
- Every action is pinned to a full commit SHA, and every checkout sets `persist-credentials: false`.
- Event fields are passed to `run:` only through `env:`.
- Top-level `permissions` are read-only. A `write` scope may appear only:
  - on a job in a workflow whose only trigger is `workflow_dispatch`;
  - on a job that names the protected `library-release` environment;
  - for the scopes `contents`, `id-token` and `attestations`.

  `security-events: write` (CodeQL upload) is the only exception: it writes analysis results, not code.
- A workflow that writes must not download artifacts or check out sources from another run or another repository (`run-id`, `github-token`, or a foreign `repository:`). The one exception is the pinned engine source, `Astraive/asciiwall`.

## 2. Bounded Builds

`scripts/build-library.py build` never decodes media or runs the engine inside the CI controller process. Every child program goes through `scripts/bounded-run.py`, which enforces three limits: a wall-clock timeout, a memory ceiling (a Windows Job Object, or `RLIMIT_AS` on POSIX), and a combined output cap. When any limit trips, the whole process tree is killed.

| Child | Limits | Breach finding |
| --- | --- | --- |
| Media decoder (`inspect-media.py --batch`, run as `python -I -S`) | 300 s, 1 GiB, 4 MiB output | `E-MEDIA-TIMEOUT`, `E-MEDIA-MEMORY`, `E-MEDIA-OUTPUT`, `E-MEDIA-WORKER` |
| Engine `package pack` / `package validate` | 600 s, 2 GiB, 1 MiB output | `E-ENGINE-RUN` |

The decoder worker reports the SHA-256 and size of the exact bytes it inspected. If they differ from the planned file, the recipe is refused (`E-STAGING`).

Static previews (thumbnails) are inspected by the same worker after packing. A failed thumbnail is `E-PREVIEW` and fails the whole release set. Each recipe is built in a private work directory, and outputs reach `--out` only when every recipe in the set has passed. A refusal therefore leaves no package, preview, attribution or receipt behind.

### Source kinds

`python scripts/build-library.py kinds` prints the truthful matrix:

| Source kind | Status |
| --- | --- |
| `scene` | buildable. Scene `image-source` nodes may reference declared `image/png` or `image/jpeg` assets. |
| `image` (`image/png`, `image/jpeg`) | buildable |
| `video`, `rendered-video` (`video/webm`), scene `video-source` | **blocked** (`E-SOURCE-BLOCKED`). Decoding, inspecting and previewing WebM needs the restricted FFmpeg video worker, which library builds do not have. The pinned engine also refuses to validate WebM without it. |
| `ascii-clip` (`application/vnd.asciiwall.ascii-clip`, extension `.ascii-clip`) | buildable **only while the reviewed lock marks `bake` `conformant`** (`LQA-002`); otherwise `E-SOURCE-BLOCKED`. The clip is decoded by the isolated worker before the engine starts: header, glyph table, frame index, region overlap, every payload CRC-32 and glyph reference, under the engine's caps (1,048,576 cells per frame, 65,536 frames, 64 MiB decoded). Only the raw baseline that `bake` writes is accepted; zstd clips and delta frames are refused (`E-MEDIA-CLIP`). The receipt records a `clips` report (grid, glyphs, frames, duration). Library clips must come from `bake --format ascii-clip` with the built-in face, because the library publishes only original, engine-generated media. |

A blocked kind is refused before the engine starts. Library wallpapers must be original and engine-generated, so fabricated media is never a substitute.

## 3. Adversarial Fixtures

The cases are listed in `tests/catalog-fixtures/ci-adversarial/cases.json` and run by `tests/test_ci_adversarial.py`.

- **Media cases** feed real hostile bytes through the real isolated worker: a bad CRC, a truncated PNG, a corrupt zlib stream, a truncated JPEG, 20000x20000 dimensions, and a zlib bomb (64 MiB of scanlines for a 64x64 header).
- **Worker, thumbnail and engine cases** replace the child with a real hostile process under `bounded-run.py`: an infinite loop, a 2 GiB allocation against a 256 MiB ceiling, an output flood, a forged digest reply, and a crash.

Every case must refuse the set within the deadline. The engine must not start unless the case is about the engine or the thumbnail stage. No output may be left behind. A control case builds the same recipe shape from honest inputs.

## 4. Trusted Release

`.github/workflows/release.yml` has a single trigger, `workflow_dispatch`. Its inputs are the release tag, the catalog sequence, `published_at` and `expires_at`. It runs three jobs:

1. **Preflight** (read-only). `scripts/release-gate.py preflight` refuses to continue unless all of these hold:
   - the run is on `refs/heads/main` at the branch's current head;
   - `main` is protected;
   - the `library-release` environment exists, has at least one required reviewer, and has a deployment-branch policy;
   - the tag matches `library-YYYY.MM.DD[-N]` and has no release yet;
   - the catalog inputs are well formed.

   A missing environment is refused, not created automatically by the first deployment, so the privileged job can never run without the approval a maintainer configured.
2. **Build** (read-only):
   - Rebuilds the pinned engine from source with `--require-reviewed`, which fails unless the executable is byte-identical to the reviewed digest.
   - Builds every curated recipe in `wallpapers/` and the catalog.
   - Runs `release-gate.py verify`.
   - Hands the release set only to the publish job of the same run.
3. **Publish** (environment `library-release`; `contents`, `id-token` and `attestations: write`). This job waits for a required reviewer to approve, then:
   - runs `release-gate.py verify` again, without trusting the build job's status. The check re-validates every ArtifactReceipt against the lock, requires each receipt's library revision to equal the protected commit, re-hashes every package, preview and attribution file, re-verifies the catalog against its receipt, and refuses any file that no receipt accounts for;
   - stages the publication with `publish-library.py stage`, which publishes only packages with an approved human review bound to the exact built recipe;
   - signs the exact catalog bytes with the catalog key, which exists only as this environment's secret, and verifies the signature against `schemas/catalog-signing-keys.json`;
   - records build provenance with GitHub OIDC attestations;
   - uploads everything to a draft release, compares GitHub's server-side digests, and only then publishes the release.

Preflight also runs `publish-library.py check-trust`, so the workflow stops before building anything while no production catalog key is pinned. That is the state today: production keys are a maintainer decision. Packages and catalogs are immutable: a correction is a new package version and a higher catalog sequence. The full flow, its rehearsal with the nonproduction test key, and the maintainer prerequisites are in the [release runbook](release-runbook.md).

### Maintainer setup (one-time, repository admin)

A pull request cannot configure environments. Until a maintainer completes these steps, the release workflow stops at preflight with `deployment environment 'library-release' does not exist`.

1. **Settings → Environments → New environment**. Name it `library-release`.
2. Under **Required reviewers**, add at least one maintainer and enable **Prevent self-review**.
3. Under **Deployment branches and tags**, choose **Protected branches only**, or a custom policy that allows only `main`.
4. Add exactly one environment secret, `LIBRARY_CATALOG_SIGNING_KEY` (the production catalog key seed, [release runbook](release-runbook.md#5-maintainer-decisions-before-the-first-production-release)), once the key custody decision is made. Nothing else: the workflow otherwise uses only the job's `GITHUB_TOKEN` and OIDC.
5. Keep `main` protected. Preflight refuses an unprotected `main`.

The same setup with the GitHub CLI (replace `<reviewer-user-id>` with the numeric user ID from `gh api users/<login> --jq .id`):

```sh
gh api -X PUT repos/Astraive/asciiwall-library/environments/library-release --input - <<'JSON'
{"reviewers": [{"type": "User", "id": <reviewer-user-id>}], "prevent_self_review": true,
 "deployment_branch_policy": {"protected_branches": true, "custom_branch_policies": false}}
JSON
gh api repos/Astraive/asciiwall-library/environments/library-release --jq '.protection_rules'
```

### Reproducing the engine pin

The reviewed executable is recorded in `schemas/engine-schema-lock.json`: `x86_64-pc-windows-msvc`, SHA-256 `72fcb748…d3da`, 17,391,616 bytes. It comes from engine commit `01c4030c` built with toolchain `1.100.0`. To reproduce it locally from a clean checkout at that commit:

```sh
python scripts/build-engine.py --engine-checkout <asciiwall checkout at the pinned commit> --target-dir <private dir> --check
LIBRARY_ENGINE_BIN=<that asciiwall.exe> python -m unittest discover -s tests
```

If a GitHub runner cannot reproduce these bytes, the release build fails closed. In that case a maintainer must either re-pin the lock to a reviewed runner build in a reviewed pull request, or release from a reviewed reproducible build host.
