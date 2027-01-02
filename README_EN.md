<p align="center">
  <img src="docs/assets/readme/logo.png" width="104" height="104" alt="VeriLens mark">
</p>

<h1 align="center">VeriLens</h1>

<p align="center">Domain-aware tamper evidence screening and forensic archiving</p>

<p align="center">
  <a href="https://github.com/YUXIANG-XIAO123/VeriLens-Forensics-dev/actions/workflows/ci.yml"><img src="https://github.com/YUXIANG-XIAO123/VeriLens-Forensics-dev/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/kernels-7-6E40C9" alt="7 kernels">
  <img src="https://img.shields.io/badge/tests-1349%20passed-1F883D" alt="1349 tests passing">
  <img src="https://img.shields.io/badge/status-public-2EA44F" alt="public">
</p>

<p align="center"><a href="./README.md">中文</a> · English</p>

## Demo

![Live demo](docs/assets/readme/demo.gif)

<p align="center"><sub>A real screen recording, compressed to GIF: upload a sample image, confirm the detected image type, run the analysis, read the verdict in the general view, open the evidence reading, send the same file again, then switch to the pro view for the decision basis and the read-out panel</sub></p>

![Recent build: API console creating a key and exporting usage](docs/assets/readme/console.gif)

<p align="center"><sub>Recent build: the API console (<code>/console</code>) — create a key, see the one-time plaintext (masked on screen), put it away, watch the new row appear in the list with its usage bar, then export this month's usage as CSV (illustrative data, not a bill)</sub></p>

## What it is for

The same screenshot, moved to another device or re-compressed, can flip a detector's verdict.
A single number like "84% tampered" cannot carry an accusation under that variance. VeriLens
replaces the accuracy claim with three things that survive scrutiny:

- **Kernel per domain**: UI screenshots, documents, natural photos and splicing each get a
  fitted kernel, with its applicability and failure conditions declared in the product
- **Evidence that can be checked**: per-channel raw scores, localization masks, SHA-256
  fingerprints; every sentence in the report maps back to a pixel region
- **Limits stated in the product**: detection rates are shown per domain, and what the system
  cannot do is written down

## Four questions it answers

| Question | Output |
|---|---|
| Tampered? | Suspicion score 0–100 and a risk band (low / mild / medium / high / severe) |
| Where? | Region boxes on the original image, mask and heatmap in one coordinate system |
| How? | Tampering method notes (splice, local repaint, text replacement) with the basis |
| Usable? | Evidence reading: usable (screening aid only) / limited (needs manual review) / unusable, with reasons |

## Screens

The general view answers what the verdict is, with the three questions expanding on demand and
per-kernel readiness lights under the detection-mode selector. The pro view lays out the decision
chain — fusion weights, per-channel scores, localization source, tunable read-out panel — with a
runtime status and self-check panel on the right. Four tabs sit at the top of the workbench: upload,
pending review, version compare, archive; the later three use stat bars, search and filter controls
and thumbnail cards, with a lightbox on click. The cover now keeps three entries only — workbench,
Batch (`/batch`) and API docs (`/developers`) — and every feature page shares a "← Back" top bar.
The workbench top bar leads to Batch, the operations dashboard, report verification and the report
page; the API docs page leads to the API console (`/console`), and the report page to verification
(`/verify`). Batch lives on its own page, not as a workbench tab. The four pages added in 2027-01 —
`/dashboard`, `/console`, `/batch` and `/verify` — are shown in the next section. All screenshots
are taken from the local build, using neutral WeChat wallet / Meituan demo samples without personal
or platform billing details.

<table>
<tr>
<td width="50%">
  <img src="docs/assets/readme/general.jpg" width="100%" alt="General view: verdict card and evidence image">
  <br><sub><b>General view</b> · verdict card (suspicion score / risk band / model and rule scores) with the localized evidence image</sub>
</td>
<td width="50%">
  <img src="docs/assets/readme/hero.jpg" width="100%" alt="Pro view: decision basis, channel details, read-out panel">
  <br><sub><b>Pro view</b> · decision basis, per-channel details and the read-out panel (recomputed locally, never alters the archived verdict)</sub>
</td>
</tr>
<tr>
<td width="50%">
  <img src="docs/assets/readme/review.jpg" width="100%" alt="Pending review: queue items with batch selection">
  <br><sub><b>Pending review</b> · anything medium and above is queued automatically; batch removal, re-open and manual review</sub>
</td>
<td width="50%">
  <img src="docs/assets/readme/versions.jpg" width="100%" alt="Version compare: same-source grouping and pixel difference">
  <br><sub><b>Version compare</b> · versions of one source image are grouped automatically, each with its own difference ratio and verdict</sub>
</td>
</tr>
<tr>
<td width="50%">
  <img src="docs/assets/readme/archive.jpg" width="100%" alt="Archive: case cards with thumbnails">
  <br><sub><b>Archive</b> · thumbnail cards per case, each carrying its latest verdict, with search, filter and sort</sub>
</td>
<td width="50%">
  <img src="docs/assets/readme/status.jpg" width="100%" alt="Runtime status: kernel readiness and environment self-check">
  <br><sub><b>Runtime status</b> · kernel readiness lights and an environment self-check (directories, weights, PyTorch / CUDA, cache)</sub>
</td>
</tr>
<tr>
<td width="50%">
  <img src="docs/assets/readme/report.jpg" width="100%" alt="Report: submitted image, verdict and report id">
  <br><sub><b>Report</b> · submitted image and fingerprint, verdict card and evidence, one click to a PDF report</sub>
</td>
<td width="50%">
  <img src="docs/assets/readme/api.jpg" width="100%" alt="API platform (internal preview)">
  <br><sub><b>API platform (internal preview)</b> · <code>/developers</code>: onboarding flow, reference and how to apply</sub>
</td>
</tr>
</table>

## Recent builds (2027-01)

The four pages added in 2027-01, captured from the same local build on an isolated instance.
Samples come from `examples/demo` only; the key list shows prefixes only, and the one-time
plaintext in the GIF is masked.

<table>
<tr>
<td width="50%">
  <img src="docs/assets/readme/dashboard.jpg" width="100%" alt="Operations dashboard: cases, risk distribution and 14-day analysis volume">
  <br><sub><b>Operations dashboard</b> · <code>/dashboard</code>: cases and analyzed files, risk distribution, 14-day trend, kernel usage, pending review, key usage, batch jobs and recent activity on one page; read-only over local data, API cost is indicative</sub>
</td>
<td width="50%">
  <img src="docs/assets/readme/batch.jpg" width="100%" alt="Batch screening: result table for four neutral samples with CSV export">
  <br><sub><b>Batch screening</b> · <code>/batch</code>: 1–10 images per batch, processed one at a time on the server (no parallel speed-up); same per-image rules as the single path, medium and above queued for review, batch CSV export</sub>
</td>
</tr>
<tr>
<td width="50%">
  <img src="docs/assets/readme/console.jpg" width="100%" alt="API console: monthly overview and key list">
  <br><sub><b>API console</b> · <code>/console</code> (internal preview): create a key (plaintext shown once), prefix-only list, revoke and delete, monthly quota progress with indicative cost, export this month's usage as CSV (illustrative, not a bill)</sub>
</td>
<td width="50%">
  <img src="docs/assets/readme/verify.jpg" width="100%" alt="Report verification: uploaded report PDF matches the SHA-256 record">
  <br><sub><b>Report verification</b> · <code>/verify</code>: look up the attestation record by report ID and optionally upload the report PDF to compare SHA-256, returning match / mismatch; it only proves the file is unchanged since hashing, not that the image content is true</sub>
</td>
</tr>
</table>

## Capability and limits

| Setting | Detection rate | Note |
|---|---|---|
| In training distribution | 94% | Historical; not reproducible with current weights |
| Cross-device holdout | 19% | After device change or re-compression |
| Real hand edits | 11 / 12 | Real-device edit samples |

False-positive budget: on 128 unmodified phone screenshots, 12 flagged at medium or above (9.4%).
Clean images peak at 44.0 on the traditional channel; real edits bottom at 45.6, a margin of 1.6 points.

Not claimed:

- No single headline detection rate; every figure is quoted with its applicable scope
- No claim to cover all tampering types; unseen manipulations are reported as unknown
- A hash is not proof of authenticity: SHA-256 only proves the bytes are unchanged since hashing

## Kernels

Four kernels are offered in the intake selector: `ui_unet`, `doc_unet`, `traditional`, `daily_image`. Three more are not listed standalone: `dfst` and `open_vmunet` are the deep channels inside `daily_image`, and `ai_generated` screens whole images for AI generation.

| provider | Domain | Status |
|---|---|---|
| `ui_unet` | UI screenshots | Primary kernel, three-tier rates above |
| `doc_unet` | Documents / receipts | Experimental, always quote with its rate |
| `traditional` | Splicing and compositing | Four-clue weighted; dominant on screenshots |
| `daily_image` | Natural photos | Capability bundle: lab deep model `dfst` first, open `open_vmunet` fallback, plus traditional |
| `dfst` | Natural photos | Lab DFST-UNet deep channel, preferred inside `daily_image`; weights and model code not in repo |
| `open_vmunet` | Natural photos | Open baseline, fallback inside `daily_image` |
| `ai_generated` | Whole image | AI-generated screening, Swin-B whole-image classifier; image-level probability only, no localization |

## Quick start

```bat
git clone https://github.com/YUXIANG-XIAO123/VeriLens-Forensics-dev.git
cd VeriLens-Forensics-dev
pip install -r requirements.txt
scripts\启动_仅本机.bat
```

Weights, sample data and local config are not committed. The repo ships evaluation metrics,
reports and reproducible scripts; build the weights per the docs or ask the maintainer, then
place them under `weights/` at the repo root before launching.

Open `http://127.0.0.1:5000`. The first analysis loads the weights: 20–25 s cold, 3–4 s warm.

Set `VERILENS_PYTHON` to pick a specific interpreter; otherwise the launch scripts use the active conda env, a repo-local `.venv`, then `python` on PATH.

Both launch scripts open the cover page (`/`) first; the workbench lives at `/workbench`. The cover keeps three entries only: the workbench, `/batch` and `/developers` (API platform, internal preview; see also [docs/API接入指南.md](docs/API接入指南.md), Chinese). To issue an internal preview key yourself, open `/console` (API console, internal preview); the console can also export this month's usage as CSV (illustrative, not a bill).

## Layout

```
app/                  Flask app, routes and service orchestration
app/static/revamp/    Workbench front end (general / pro views)
forensics/            Kernels, fusion, evidence reading
tests/                1349 tests and fixtures
docs/                 Acceptance records, evaluations, decisions
scripts/              Launch and maintenance scripts
```

## Documentation

| Document | Content |
|---|---|
| [docs/development-handbook.md](docs/development-handbook.md) | Development and collaboration rules |
| [docs/API接入指南.md](docs/API接入指南.md) | API onboarding guide (auth / keys and monthly quota / error codes / 22 endpoints) |
| [docs/测试记录_20261230.md](docs/测试记录_20261230.md) | Automated test record (430 passed, 1 skipped, 2026-12-30) |
| [docs/测试记录_20270101.md](docs/测试记录_20270101.md) | Automated test record (707 passed, 1 skipped, 2027-01-01) |
| [docs/测试记录_20270102_运营看板.md](docs/测试记录_20270102_运营看板.md) | Automated test record (operations dashboard, 2027-01-02) |
| [docs/测试记录_20270102_全局界面统一.md](docs/测试记录_20270102_全局界面统一.md) | Automated test record (site-wide chrome and copy unification, 2027-01-02) |
| [docs/PhaseA验收记录_20261030.md](docs/PhaseA验收记录_20261030.md) | Phase A acceptance record |
| [docs/STFD全域评测_深度vs传统_20261103.md](docs/STFD全域评测_深度vs传统_20261103.md) | Deep vs traditional comparison |
| [docs/四内核能力矩阵_20260918.md](docs/四内核能力矩阵_20260918.md) | Kernel capability matrix |
| [docs/README_详细版_20261121.md](docs/README_详细版_20261121.md) | Previous README (full technical detail, Chinese) |

## Limitations

- The document-domain kernel is experimental (36–61% detection); not offered as a capability
- The deep kernel saturates on UI screenshots; localization relies mainly on the traditional channel
- The workbench has a separate Batch page (`/batch`): up to 10 images per batch, ≤ 24MB per request, processed one at a time on the server (no parallel speed-up); per-image results match the single-image path, and no combined batch verdict is produced. Video, animated GIF, PDF and audio are not supported; the API (`/api/*`) remains single-image, synchronous
- On the Batch page, `auto` guesses each image's type and follows the suggested detection mode (same as the workbench pre-selection). Each result row links to the report page, which recomputes with the default mode — rows submitted with an explicit kernel may therefore show a different score on the report page
- Runs on Windows locally; no container image yet
- Report verification page (/verify): looks up the attestation record by report ID and can compare an uploaded report PDF by SHA-256; it only shows that the file has not changed since hashing — not that the image content or the conclusion is true — and provides no HMAC or signature.
- Operations dashboard (/dashboard): a read-only summary of local cases, risk distribution, 14-day analysis counts, kernel usage, pending review, reports & attestation, API key usage and batch jobs; data comes only from local storage and logs, and the estimated API cost is indicative only and not a bill.

## Team

| Member | Responsibility |
|---|---|
| Yuxiang Xiao | Contracts, documentation, CI, integration and acceptance |
| Zijian Zhou | Backend and inference pipeline |
| Yangfa Yu | Forensic algorithms and front end |
| Jianhao Zhou | Testing & demo |

## Notice

- This repository is currently public for demonstration and review only. All rights are
  reserved; no open-source license is granted. Do not copy, redistribute or reuse without
  permission
- Every score and band comes from `POST /api/analyze`; the front end does not score. The pro
  view's read-out panel recomputes locally and never alters an archived conclusion
- Third-party models and datasets follow their own licenses; weights are not committed
