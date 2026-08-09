# pindou-ai

Optional, non-deterministic candidate generation for AJ-pindou. This package
creates provider job manifests and candidate image files only. It never reads,
writes, or mutates `grid.json`.

This package is not the default route for users who already have image
generation included with ChatGPT or Codex. To avoid additional Platform API
charges, generate the candidate with that included feature, download the image,
and register it through `pindou-core candidate register` as a `local-file`
candidate. Availability and limits depend on the user's current plan/workspace.
ChatGPT/Codex included usage and Platform API billing are separate; this package's
real `openai-images` calls use API billing unless free or promotional API credits
remain on the API account.

Exhausted, rate-limited, unavailable, or unobservable included usage never
triggers this package automatically. The host must first report what it actually
observed, state that no API call or API cost occurred, and offer the API only as
an explicit option. A real provider plan may be created only after the user opts
in, and execution still requires the separate upload and maximum-cost approvals.
This is enforced before a job directory or copied input is created: real plans
require `--confirm-api-opt-in`; exhausted, rate-limited, and unavailable states
also require `--included-status-reported`.

The safe workflow is deliberately three-stage:

```text
provider plan -> user reviews privacy/cost -> provider execute -> provider register
```

`openai-images` is an explicit, metered automation option that uses the OpenAI Images edit endpoint. `fake` is deterministic,
offline, and intended for CI. API keys are read from the environment and are
never written to manifests.

## CLI contract

Planning is local and does not call a provider:

```powershell
pindou-ai provider plan `
  --project projects/example `
  --source photo.png `
  --style chibi-bust --style-version 1.0.0 `
  --provider openai-images `
  --count 3 --size 1024x1024 --quality medium --max-retries 1 `
  --included-generation-status included_unknown --confirm-api-opt-in --json
```

After an observed exhausted/rate-limited/unavailable state has been reported to
the user, pass that exact state plus `--included-status-reported`. The immutable
manifest records the status, report acknowledgement, and explicit API opt-in.

The plan records the source/style/spec hashes, composed prompt, model snapshot,
timeout, output-only estimate, privacy notice, and the fact that the local
approval limit is not a provider-side billing hard cap. Execution requires two
separate approvals and reads `OPENAI_API_KEY` from the environment:

```powershell
pindou-ai provider execute `
  --project projects/example --job provider-job-0001 `
  --approve-upload --approve-max-cost-usd 0.40 --approved-by user --json
```

Execution only writes immutable provider outputs and its manifest. Registration
is a separate deterministic bridge. It builds the normal palette/grid proxies,
QC report, and contact sheet, but deliberately does not select a candidate:

```powershell
pindou-ai provider register `
  --project projects/example --job provider-job-0001 --json
```

`provider register` is restart-safe through a separate `registration.json`
sidecar; it never changes the succeeded provider manifest whose hash is stored
with each core candidate.

## Retry and billing boundary

- Automatic retry is capped at one and is limited to HTTP 429 and 5xx.
- Connection failures, client timeouts, HTTP 408, and HTTP 409 are not retried
  because the billing outcome can be ambiguous.
- OpenAI's image response reports usage, not an authoritative billed USD amount.
  The manifest therefore labels output-table calculations as estimates. The
  provider dashboard remains authoritative.
- CI uses the offline `fake` provider. A real OpenAI canary must be a separate,
  manually approved `count=1`, `quality=low` plan; normal tests never read an
  API key or make a network request.

Current OpenAI implementation uses `POST /v1/images/edits` with the pinned
`gpt-image-2-2026-04-21` snapshot, PNG output, and no `input_fidelity` field
because GPT Image 2 processes image inputs at high fidelity automatically.

Official references:

- https://developers.openai.com/api/docs/models/gpt-image-2
- https://developers.openai.com/api/docs/guides/image-generation
- https://developers.openai.com/api/reference/resources/images/methods/edit
- https://developers.openai.com/api/docs/guides/your-data
