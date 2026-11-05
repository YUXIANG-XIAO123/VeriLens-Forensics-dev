# Cross-Domain Probe: An External Diffusion-Based Forgery Localizer on Smartphone UI Screenshots

> Owner: VeriLens project (Owner) ｜ Date: 2026-11-05
> Scope: one-off evaluation of an external baseline on our target domain.
> Companion records: `训练线相位1_结论_20261103.md` (in-domain training line), `STFD全域评测_深度vs传统_20261103.md` (channel comparison)

## 1. Question

Our screenshot-domain deep kernel (`ui_unet`, 1.08M parameters) failed phase 1: 16.0% detection over the full STFD corpus, mask IoU 0.0058, and a binary output distribution with no usable middle range. A stronger, more recent backbone is the obvious next candidate. This probe asks one narrow question:

> Does a current forgery-localization model, competent on natural and AIGC imagery, transfer to smartphone UI screenshots well enough to serve as the screenshot-domain kernel?

## 2. Model under test

Referred to below as **Model-D**. It is an external collaborator's unpublished work; its name, repository and implementation details are withheld here. The characteristics relevant to reading the results are:

| Item | Value |
|---|---|
| Backbone | Stable Diffusion 2.1 base, LoRA fine-tuning |
| Extra branches | SRM rich-model high-frequency stream, spatial conditioning, response calibration |
| Training corpus | eight public forgery benchmarks, joint training |
| Reported in-domain | best macro-F1 0.5396, AUC 0.8802 |
| Caveat on that number | checkpoint selected on its own test split; not an independent validation |

The in-domain figures are not the subject of this document. They are recorded only to establish that Model-D is not a weak model in its own domain.

## 3. Data

Fourteen images. The sample is deliberately small: the probe ran on a shared machine and had to stay negligible in footprint.

| Group | Count | Resolution | Note |
|---|---|---|---|
| STFD tampered | 10 | 750×1334 – 1080×2376 | two per category: copy-move, splicing, removal, insertion, replacement |
| Demo screenshots | 4 | 1260×2844 | two original/tampered pairs from our own capture set |

The four originals are the control. They carry no edit, so any high response on them is a false positive by construction, with no ground-truth annotation needed.

## 4. Protocol

- Checkpoint: Model-D's best in-domain weights.
- Output: one probability map per image.
- Environment: single GPU, batch size 4, no mixed precision changes, no test-time augmentation.
- Recorded per image: max probability, mean probability, fraction of pixels above the 0.5 decision threshold, image size.
- No threshold tuning, no per-image adaptation, no post-processing.
- Model-D's configuration file was copied to a temporary directory and its paths remapped there. The host working tree was not modified.

## 5. Results

| Image | Max prob | Mean prob | Area above 0.5 |
|---|---|---|---|
| demo case01 — original | 0.9995 | 0.0188 | 1.69% |
| demo case01 — tampered | 0.9996 | 0.0190 | 1.72% |
| demo case02 — original | 0.9998 | 0.0177 | 1.60% |
| demo case02 — tampered | 0.9998 | 0.0180 | 1.66% |
| STFD copy-move #1 | 0.9999 | 0.0283 | 2.01% |
| STFD copy-move #2 | 0.9991 | 0.0418 | 3.69% |
| STFD splicing #1 | 0.9996 | 0.0337 | 2.49% |
| STFD splicing #2 | 0.9999 | 0.1271 | 12.59% |
| STFD removal #1 | 0.9962 | 0.0233 | 2.20% |
| STFD removal #2 | 0.9998 | 0.0252 | 2.06% |
| STFD insertion #1 | 0.9995 | 0.1121 | 10.30% |
| STFD insertion #2 | 1.0000 | 0.0399 | 3.67% |
| STFD replacement #1 | 0.9997 | 0.0625 | 5.86% |
| STFD replacement #2 | 0.9990 | 0.0293 | 1.60% |

Aggregates: max probability spans 0.9962 – 1.0000 across all fourteen images; positive area spans 1.60% – 12.59%.

## 6. Findings

**1. The output does not separate edited from unedited images.**

For case01 the two images differ by 0.0001 in max probability and 0.03 percentage points in positive area. For case02 the max probabilities are identical to four decimals. A detector that returns the same value for an edited image and its untouched source carries no information on this domain, at any threshold.

**2. The failure is saturation, not sensitivity.**

Every image sits against the ceiling. This is the same shape we measured on `ui_unet` in #185 and #186: high response on text edges and colour-block boundaries, which every screenshot contains, and no response on the local pixel inconsistency that an edit leaves behind. Raising or lowering a threshold cannot recover a signal that was never produced.

**3. The two results are consistent with each other.**

Model-D reaches macro-F1 0.5396 on its own eight benchmarks and a constant 0.999 on our screenshots. Nothing is contradictory: it was never trained on UI renders, and the domain shift is total rather than partial.

## 7. What this establishes, and what it does not

Establishes:

- This checkpoint cannot serve as a screenshot-domain kernel. The failure is not marginal and not a threshold choice.
- Domain gating is a requirement, not a design preference. A model that is competent in its own domain can return a constant on ours, and the output gives no warning that it has done so.

Does not establish:

- That diffusion-based forensic models are unsuitable for screenshots in general. One checkpoint, one training corpus, fourteen images, no fine-tuning attempted.
- Anything about Model-D's in-domain quality. Our protocol is not its benchmark protocol.
- A quantified false-positive rate. Four originals can indicate a direction; they cannot support a rate.

## 8. Cost and footprint

One GPU, batch size 4, roughly two minutes wall clock. All devices were released immediately afterwards. Temporary directories were removed and the host working tree was left unchanged.

## 9. Implication for VeriLens

The probe removes an option we would otherwise have kept open. A stronger backbone was the cheapest remaining hope for the screenshot domain, and on this evidence it is not available: capacity was never the binding constraint. This matches the conclusion of phase 1 from the other direction — the failure lives in what the model responds to, not in how much it can learn.

Three consequences:

1. The screenshot domain stays with the `traditional` channel, which carries the discrimination there (59.4% above the 45 line over the full STFD corpus, zero clean images above it, with a 1.0-point margin).
2. The product claim stays where it is: the conclusion remains usable when detection is unreliable, carried by the three-tier boundary, the evidence chain and the review design.
3. Any future attempt in this domain has to change the task or the supervision, not the backbone. Adding parameters is the option this probe rules out.

## 10. Artefacts

Per-image numbers in section 5 are the complete output of the run. The raw JSON is held locally (`_codsr_probe_result.json`) and is reproducible from the protocol in section 4; it is left out of the repository because it contains third-party material.
