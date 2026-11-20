<p align="center">
  <img src="app/static/revamp/assets/mark_d1_on_dark.svg" width="88" height="88" alt="VeriLens mark">
</p>

<h1 align="center">VeriLens</h1>

[![CI](https://github.com/YUXIANG-XIAO123/VeriLens-Forensics/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/YUXIANG-XIAO123/VeriLens-Forensics/actions/workflows/ci.yml)

[中文](./README.md) | English

> **Tamper evidence screening and forensic archiving across image domains**
> 图像篡改证据筛查与归档系统（Gear 1 demo line, in development）
> Status: **private, in development** — public release requires clearance on the authorization terms

---

## Overview

Tampering leaves different traces in different image domains, and no single model covers all of them. We built a **domain-aware multi-kernel evidence framework**: the input type selects the kernel, the kernel returns a suspected region together with its evidence, the report states the applicable scope and the failure boundary, and the output is an archived PDF bound to a SHA256 evidence chain.

```
upload → determine / confirm the domain → invoke the matching kernel → suspected region + per-channel evidence
       → state applicable scope and caveats → SHA256 + PDF forensic report
```

## Questions the system answers

| # | Question | Current capability | Status |
|---|---|---|---|
| 1 | **Was it modified?** | Screening. UI screenshot domain, three tiers: 94% in training distribution / 19% cross-device / **11/12 real app edits** (after #183; the deep channel alone is 0/12, the decision comes from the traditional channel). STFD full corpus, 3932 images: deep 16.0%, traditional 59.4% above the 45 line. Splicing domain: 12/25 above the line | ✅ Capable, **not a determination** |
| 2 | **Where was it modified?** | **Pixel-level localization mask** (`mask_path` = prob_map ≥ 0.5, contract §12.3.2) plus a heatmap; the block-level union is kept as a cross-reference. The deep mask is not validated on real edits (#186: IoU 0.0003 against the edited region, exactly 0 on 11/12 images), so localization now reads the traditional heatmap (IoU 0.2109) | ✅ Available (pixel level; not a region-level determination) |
| 3 | **How was it modified?** | Descriptive method note: dominant cue / hit location (4×4 grid granularity) / contiguity / compression history. Type classification is not achieved (online 0.206 against a 0.200 five-class baseline, `OPEN_TYPES` empty) | 🟡 Note available; classification not achieved |
| 4 | **What follows from the edit?** | Evidence reading (Q4 v0): score / channel / domain → whether it is usable, what to do next, what cannot be concluded. No inference about loss or liability | ✅ v0 shipped (11 branches) |

> ⚠️ Every detection result is a **lead**. All results require human review, and the final determination is made by a person.

## How it differs from comparable systems

1. **Domain-aware multi-kernel framework** — UI screenshots, documents and receipts, natural photos and splicing each have their own kernel, and each declares its applicable scope and failure boundary.
2. **Reproducible evidence** — per-channel raw scores, localization masks and SHA256 anchoring; every analysis can be traced back.
3. **Transparent boundaries** — the capability statement lives in the repository (`docs/能力声明与定位_20260917.md`) and states explicitly what the system does not claim.
4. **Traceable archiving** — a PDF forensic document (submitted image + SHA256 + evidence images + conclusion + review prompt), rather than a single "suspicion score".
5. **Transferable method** — a paired-degradation augmentation of our own design, where clean and forged images share the same processing history, closes the shortcut of separating them by compression history and forces the model onto the local edit itself.

## Project principles

1. **Modular Design** — localization kernels are pluggable (6 registered, listed below)
2. **Explainability** — deep primary evidence cross-checked against traditional corroboration (ELA / noise / JPEG-ghost / edges)
3. **Fail Gracefully** — any kernel failure leaves the system running with a degraded path
4. **Evidence First** — every analysis keeps a SHA256 and timestamp chain
5. **Honest Boundary** — failure boundaries are neither exaggerated nor hidden, and the capability statement tracks progress

## Kernel inventory (6 registered · 4 with detection capability)

| provider | Domain | Measured status |
|---|---|---|
| `ui_unet` | **UI screenshots** (phone screen captures) | 94% in training distribution (⚠️ **historical, missing weight fingerprint / data manifest / protocol record, not reproducible**; re-run measured 43.5% detection / 3.9% false positives, #106) · 19% cross-device · 0/12 real app edits (#159); **effective detection 11/12 once the domain gate keeps the same-direction safeguard** (#159 ruling, 2026-10-28; of the 12/12 that cross the line, one is a false positive carried by the original image and does not count) · **STFD full corpus 3932 images: 16.0% detection, mask IoU against the edited region 0.0058** (#217) |
| `traditional` | **Splicing** (ELA / noise / ghost / edges; weights 0.35 / 0.30 / 0.30 / 0.05) | Splicing 12/25 above the line; natural photos 0/40 above the line; **known false positives on e-commerce UI screenshots** (#109: 8 of 17 above 25, max 43.5, led by ELA and ghost) · **STFD full corpus 59.4% above the 45 line, 0 of 61 clean images above it, max 44.0** (#217, margin 1.0 point) |
| `doc_unet` | **Documents / receipts** (receipt and invoice text replacement) | Conditionally usable; generalization incomplete |
| `dfst` | Natural photos (deep channel of the pack, **internal**) | Columbia held-out 24 spliced + 24 authentic: F1 0.842 / IoU 0.816 / 1 false positive of 24 at threshold 0.7; weights and model definition are not in the repo and are skipped when absent |
| `open_vmunet` | Natural photos (fallback when `dfst` is unavailable, **internal**) | Used through the `daily_image` wrapper |
| `daily_image` | Natural photos (capability pack) | Equivalent to the `auto` dual channel; adds no capability; deep channel prefers dfst |

> `auto` is the default dual channel (deep: dfst first, open_vmunet as fallback; plus traditional). After an image is selected the system identifies its domain and recommends a kernel, showing both the result and the confidence; the analysis starts only after the user confirms in the domain-confirmation step, and the kernel is never swapped silently.

## Metric citation rules (Issue #166)

Any citation of an **external metric** in documents, issues, pull requests, outreach material or papers must carry all four items:

```
1  Weight fingerprint: file SHA256 (first 12 chars) + source
2  Data manifest: manifest path with per-file SHA256, or an explicit "not in repository"
3  Protocol parameters: threshold / weights / sampling / decision line (nothing that affects the result may be omitted)
4  Re-run command: one line, copy-paste runnable
```

Three hard constraints:

```
· A single good-looking number may not be cited on its own (e.g. "94% on the UI domain")
· Numbers measured inside the training distribution may not be presented as generalization
· Historical numbers missing the four items are marked "missing X, not reproducible; citation must note this"
```

Template and examples: [docs/评测记录模板_20261026.md](docs/评测记录模板_20261026.md)

## Module status

> The kernel inventory covers algorithm kernels; the table below is organized by engineering module.

| Module | Implementation | Status |
|---|---|---|
| Domain identification | MobileNetV3-small, 4 classes (ui / doc / photo / splice) | **Available**: 5/5 correct on real screenshots (95–98%); cross-device untested |
| UI screenshot kernel `ui_unet` | Lightweight UNet of our own (1.08 M parameters) with block-level aggregation (tail99 + T=0.95 / K=2); `mask_path` returns a **pixel-level mask** (prob_map ≥ 0.5, contract §12.3.2), the block union is kept at `meta.mask_block_path` as a cross-reference | **Usable in domain**: 94% in training distribution (historical, not reproducible) · 19% cross-device · 11/12 real app edits (after #183; deep channel alone 0/12) · STFD full corpus 16.0%, mask IoU 0.0058 (#217) |
| Natural photos `daily_image` | `dfst` (when ready) / `open_vmunet` (fallback) deep + `traditional` + fusion layer | **Conditionally usable**: Columbia 24 spliced + 24 authentic gives F1 0.842 / IoU 0.816 / 1 false positive of 24 at threshold 0.7 (that one is a whole-frame 41% false positive, indistinguishable from a large genuine splice); with the traditional channel, AUC 0.869 (@45 acc 79.6%); GRIP ≈ 0.5 (no discrimination on this batch) |
| Documents / receipts `doc_unet` | Standalone deep kernel | **experimental**: detection 36–61%, no threshold satisfies both "false positives ≤10%" and "detection ≥85%"; the domain may not be advertised as usable |
| Traditional corroboration `traditional` | Four cues: ELA / noise / JPEG-ghost / edges (weights 0.35 / 0.30 / 0.30 / 0.05) | **Usable as corroboration**: Columbia AUC 0.800; systematic false positives on natural images (D12 fixed the edge-dominated case); **known false positives remain on e-commerce UI screenshots** (#109: 8/17 above 25, max 43.5, led by ELA and ghost, traced to repeated JPEG compression in product images) |
| Fusion decision | `final = 0.7·deep + 0.3·trad` + conflict override + D13 domain gate | **Available**: Columbia AUC 0.869; parameters confirmed by a 112-configuration sweep |
| Backend API | Flask (Python 3.12): upload / orchestration / cases / reports | **Available** |
| Workbench (frontend) | `app/static/revamp/`, vanilla JS + CSS variables | **Available (default entry `/`)**: the launcher sets `VERILENS_FRONTEND=revamp`; desktop and mobile viewports verified |
| Classic view (frontend) | `app/templates/`, five-step wizard | **Available (`/main`)**, shares the same API surface and weights as the workbench |
| PDF forensic report | ReportLab + SHA256 evidence chain | **Available**: carries the evidence fingerprint, per-channel basis and the scope of the conclusion |
| Evidence archiving | SHA256 anchoring + per-case directories | **Available** |
| Test / CI | pytest + GitHub Actions (full suite) | **Available**: 326 tests pass; CI green (2026-11-05) |

## Evaluation results (updated 2026-11)

Three records together form the current basis for what this system can do. Every number is reproducible; the protocol lives in the linked document.

| Record | Data | Finding |
|---|---|---|
| [STFD full-corpus evaluation](docs/STFD全域评测_深度vs传统_20261103.md) | 3932 tampered + 61 clean, deep and traditional under the same protocol | Deep 16.0%, traditional 59.4% above the 45 line; clean images max 44.0, none above the line. **The discrimination in the UI screenshot domain sits in the traditional channel**, with a margin of 1.0 point |
| [Training line, phase 1](docs/训练线相位1_结论_20261103.md) | five pos_weight settings + 19% clean negatives mixed in | Detection pushed from 15.8% to 55.0% while false positives rose from 3.3% to 32.8%; adding clean negatives brought it back to 24.2% / 9.8%, no better than the old weights at an equal false-positive budget. **The curve never lifted; the operating point moved back along the same line** |
| [External baseline cross-domain probe](docs/Cross_Domain_Probe_External_Baseline_20261105.md) | external diffusion forensic model, 14 images (4 of them originals) | 14/14 saturated (0.9962–1.0000); originals and tampered images are indistinguishable. **Cross-domain failure is the norm here, and domain awareness is a requirement** |

Read together: the deep kernel fails at the **feature level** (it responds to text edges and colour-block boundaries, and does not respond to local pixel inconsistency), and neither tuning, nor more data, nor a stronger backbone moves it. The product claim therefore rests on **the conclusion staying usable when detection is unreliable** — three-tier boundaries, a per-channel evidence chain, and a human review entry point.

## Team

| Role | Member |
|---|---|
| Project Lead & Architect | Xiao Yuxiang |
| Backend & Inference Engineer | Zhou Zijian |
| Forensics & Frontend Engineer | Yu Yangfa |
| Competition Advisor · Test & Demo Engineer | Zhou Jianhao |

## Tech stack

| Layer | Technology |
|---|---|
| Deep kernels | VM-UNetV2 (PyTorch 2.8 + mamba_ssm 2.2.5, GPU inference) |
| Traditional corroboration | OpenCV (ELA / noise / JPEG-ghost / edges) |
| Fusion decision | Fusion layer of our own (deep primary + traditional corroboration + conflict rules) |
| Domain identification | Self-trained 4-class image domain classifier |
| Backend | Flask (Python 3.12) |
| Frontend | **Workbench** (`app/static/revamp/`, default entry `/`) · classic view (`app/templates/`, `/main`) · vanilla JS · CSS variables · ak-ui CSS Core |
| Reporting | ReportLab (PDF forensic document) |
| Archiving | SHA256 + per-case archiving |
| Test / CI | pytest · GitHub Actions |

## Quick start

```
pip install -r requirements.txt            # base environment (CPU is enough)
pip install -r requirements-gpu.txt        # GPU deep kernels (optional, Windows + Python 3.12)

python -m app.app                          # start
(Windows: the launcher scripts under scripts/ also work)
```

Two entries after startup:

```
Workbench (default)   http://127.0.0.1:5000/
                      four tabs: upload / review queue / archive / verdict

Classic view          http://127.0.0.1:5000/main
                      five-step wizard: upload → domain confirm → analysis → review → archive

Report pages          /report (workbench) · /main/report (classic)
```

Both call the **same set of endpoints and the same weights**; scores and conclusions match, only the interface differs.

The entry is controlled by `VERILENS_FRONTEND`: the launcher scripts under `scripts/` set `revamp`, so double-clicking the script opens the workbench; running `python -m app.app` without that variable sends `/` to the classic view. `/main` and `/main/report` are unaffected by the switch and always available.

```
Weights        see Releases (tag weights-20260926); kept out of the repository
Demo samples   examples/demo/ (4 image pairs + notes)
Run guide      docs/运行与演示指南_20260918.md
Demo script    docs/演示脚本.md
```

Environment setup and troubleshooting: `docs/运行与演示指南_20260918.md`. Development workflow: `docs/development-handbook.md`.

## Architecture

The diagram follows the execution order of the code on `main` and shows implemented components only.

```mermaid
flowchart TD
    UI[Detection page / Report page] --> UP[POST /api/upload<br/>SHA256 anchoring]
    UI --> GD[POST /api/guess_domain<br/>MobileNetV3-small · 4 classes]
    GD --> CF{Domain confirm}
    UP --> AN[POST /api/analyze]
    CF --> AN
    AN --> OR[run_analysis<br/>app/services/analysis.py]
    OR --> TR[Traditional channel<br/>ELA / noise / ghost / edges]
    OR --> DP[Deep channel · selected kernel<br/>60s timeout]
    DP -. timeout or exception .-> DF[status = failed]
    TR --> FU[fuse<br/>forensics/fusion.py]
    DP --> FU
    DF --> FU
    FU --> LC{final_channel}
    LC -->|deep / fused| LD[Localization from the deep mask]
    LC -->|traditional| LT[Localization from the traditional heatmap]
    LD --> RD[Interpretation / method note / evidence reading]
    LT --> RD
    RD --> RP[Report page / PDF<br/>same-source evidence images + SHA256]
```

Six places where the code reads backwards:

1. **Domain identification is a separate endpoint, outside the analysis path.** The frontend calls `/api/guess_domain` first; only after the user confirms in the domain step are `guess_domain` and `kernel` submitted together to `/api/analyze`. Editing `analysis.py` does not make domain identification apply by itself, and neither does editing `guess_domain.py`.
2. **The traditional channel always runs.** `run_analysis` runs traditional first, then deep, after a pixel cap (4000×4000). On a deep timeout or exception, `fuse` goes through `traditional_fallback` with `source="fallback"` and the page still produces a conclusion.
3. **`final` has three formulas.** With `kernel="auto"` it is the weighted `round(0.7×deep + 0.3×trad)`; with an explicitly selected kernel, `domain_gate=True` and `final = round(0.7×deep)`, leaving traditional as corroboration; with `traditional` selected the deep channel does not run at all and `final` is the traditional score.
4. **A conflict flag does not mean the traditional score is used.** `evidence_conflict` holds only when deep < 15 and traditional ≥ 40, and additionally requires `TRAD_OVERRIDE_ON_CONFLICT` to be on and the kernel to be in `CONFLICT_OVERRIDE_KERNELS` (currently `ui_unet` only). When another kernel trips the conflict under the gate, `final` still follows deep, and only a human-review note is attached.
5. **Localization follows the same source as the score.** `select_localization` reads `final.final_channel`; `fused` counts as deep, because only the deep channel produces a pixel-level mask. The report page and the PDF both read `final.localization`; do not infer the image from `evidence_conflict`.
6. **Six registered kernels do not mean six produce scores.** `dfst` / `open_vmunet` are internal deep channels of `daily_image` (`selectable=False`, not in the dropdown); `daily_image` wraps the deep channel plus `traditional` into one kernel and adds no capability. Measured status per kernel is in the inventory above.

Field definitions and constraints are governed by [`docs/architecture/内核接口契约_v1.md`](docs/architecture/内核接口契约_v1.md).

## Code tour

| To understand | Code | What to read |
|---|---|---|
| How the four questions are wired | `app/routes/analyze.py` · `app/services/analysis.py` | request entry → dual channel → fusion → localization → interpretation |
| Domain identification | `app/services/domain_guess.py` | 4-class classifier, weight loading, confidence output |
| Deep kernel (VM-UNetV2) | `forensics/kernels/provider_open.py` | inference, heatmap generation, mask post-processing |
| UI screenshot kernel | `forensics/kernels/provider_ui_unet.py` | block tiling (4×4, 20% overlap), tail99 aggregation, T/K connectivity, pixel-level mask artifact (§12.3.2) |
| Traditional corroboration | `forensics/traditional/` (package) | the four cues and their normalization |
| Fusion and decision lines | `forensics/fusion.py` · contract §6 / §12.3 | weighting, conflict override, tier lines, D13 domain gate |
| Reporting and evidence chain | `app/services/report*.py` | SHA256 anchoring, PDF generation, evidence fields |
| Evaluation and re-runs | `scripts/eval_*.py` · `scripts/baseline_compare.py` | metric definitions, manifest-driven runs, the four-item protocol |

## Repository layout

```
├── docs/          design, contracts, outreach material, onboarding guides (decisions land here first)
├── app/           Flask backend: upload, cases, orchestration, PDF reports
├── forensics/     algorithm package: kernels (adapters) / traditional (corroboration) / fusion
├── scripts/       batch runs, evaluation, case generation
├── tests/         pytest
├── data/          test images and case sets (not tracked)
└── outputs/       runtime artifacts (not tracked)
```

## Lifecycle and collaboration

```
Idea/Issue → design (docs) → contract (kernel interface) → implementation (feature/PR) → review → merge (dev → main) → release
```

- Branches: `main` (demo-ready, protected) ← `dev` (integration) ← `feature/*`
- Documentation and development rules live in `docs/` (read the handbook first)
- Write the pull request body yourself before opening it (format in `docs/development-handbook.md`, appendix B)

## First contribution

1. Read `docs/development-handbook.md` (environment setup + Git workflow, about 30 minutes)
2. Pick an issue in `Issues` assigned to you and follow its step-by-step section
3. Branch → code → commit → open a **pull request** → wait for review
4. Stuck for more than 15 minutes: ask in the group or on the issue, with the error output

## Milestones (Gear 1)

- ~~W1–W6: engineering skeleton + traditional corroboration + kernel integration + fusion + web v1 (end-to-end demo)~~ **done**
- **Recently completed**: automatic domain identification (PR #86) · aggregation tuned 72%→94% (PR #85) · capability boundary measurement (PR #100) · five-step frontend flow (PR #101)
- **W7–W12**:
  - Question 3 v0 (coarse tamper-type classification) — shipped as a descriptive method note (`forensics/method_note.py`); online classification 0.206, not achieved
  - Question 4 v0 (field recognition → consequence prompt) — shipped as evidence reading (`forensics/evidence_reading.py`)
  - Cross-source validation (multiple apps / fonts / edit techniques)
  - Per-kernel capability matrix and independent test records
- Later: Gear 2 (DFST-UNet reproduction and fine-tuning, conditional) plus demo and outreach material

## Current limitations

1. **Out-of-distribution capability is limited and quantified**: the UI kernel's three tiers are 94% in training distribution / 19% cross-device holdout / **11/12 real app edits** (after #183: the deep channel alone is 0/12, the decision comes from the same-direction safeguard on the traditional channel, and 1 of the 12/12 that cross the line is a false positive carried by the original image).
   The three tiers must be cited together; none may stand alone.
   A 2026-11-03 re-check over the full STFD corpus of 3932 images gave 16.0% deep detection, matching 15.8% on the 120-image test set — the small sample did not distort the picture, and the deep channel really is at this level.

   > Basis: on the same 12 pairs, the mean `final` of the originals is **5.8** and the mean `final` of the tampered images is **also 5.8**, identical. Lowering the threshold does not separate them, because there is no difference to separate.
2. **Some historical metrics cannot be reproduced**: UI kernel 94%, STFD baseline 58%, daily_image 0917 build 86/64 — none of them left the four items (weight fingerprint / data manifest / protocol parameters / re-run command). The affected documents carry a uniform note; the rule is in `docs/评测记录模板_20261026.md`.
3. **The document domain is below production standard**: detection 36–61%, which does not satisfy both "false positives ≤10%" and "detection ≥85%". The domain **may not be advertised as usable**, and any cited number must carry the detection rate.
4. **The GRIP dataset cannot be used for comparison**: it returns ≈0.5 for ELA / noise / traditional / fusion on this batch, so any ranking is noise.
5. **The server-side deep path is unavailable**: driver and dependency versions are incompatible, so demos run locally with a screen recording as fallback.
6. **The repository is private**: public release requires clearance on the authorization terms; weights and datasets are distributed outside the repository.
7. **What the hash proves and does not prove**: the SHA256 in the report proves only that the file has not changed since the moment of computation. It **cannot prove the image was authentic before capture**, and it does not settle origin, capture process or evidentiary weight. The report therefore claims the integrity of this analysis record, and does not claim the image must be an original.

## References

- Capability boundaries and the "does not claim" list: `docs/能力声明与定位_20260917.md`
- UI domain kernel and measurements: `docs/UI截图域内核_20260917.md`
- Metric provenance: `docs/数字出处对照表_U8_20261105.md` (19 numbers, each with source and reproducibility: 12 reproducible / 3 missing conditions / 4 not reproducible)
- Freeze and regression: `docs/冻结回归清单_20261105.md`
- Sample reports (PDF): `docs/assets/bu6_samples_20261103/`
- Outreach assets (300 dpi figures + protocol page): `docs/assets/bu9_20261103/`
- Risk register: `docs/风险评估_20260916.md`
- Demo script: `docs/演示脚本.md`
- Development handbook (environment + Git workflow): `docs/development-handbook.md`
- Decision and assumption logs: `docs/decisions.md` / `docs/assumptions.md`
