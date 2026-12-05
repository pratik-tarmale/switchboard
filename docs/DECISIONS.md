# Switchboard v3 — Approved Design & Scope Decisions (`DECISIONS.md`)

**Date:** 2026-12-04 (IST)  
**Authoritative Spec:** [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf) (SHA-256: `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`)  
**Status:** Confirmed at Stage 0.1 gate (D3 confirmed for GPU Profile `P1` after R1–R4 profiling; `P2` CPU-only remains conditional/deferred).

---

| ID | Decision | Approved Choice | Status | Rationale & Constraints |
|---|---|---|---|---|
| **D1** | Headline question | **Step-level (`E`) vs request-level (`F`) routing** | **Confirmed** | Matches identical features, templates, tools, corpus, and validators across `E` and `F` to isolate routing granularity. |
| **D2** | Residency-aware cost | **Include residency-aware cost + residency ablation (`E` vs `E−residency`)** | **Confirmed** | Core thesis: consumer laptops incur non-trivial model load/swap latency (`~1.96 s` small, `~4.50 s` large). **Stage 0.1 R4 & Stage 1A Caveat:** Both models coexist in 8 GiB VRAM at `num_ctx=2048` (`6079 / 8188 MiB`). Therefore `P1-A` defines **single-slot residency** (`max_resident_models=1`, `keep_alive="5m"` so consecutive same-model requests reuse residency, while cross-model switches explicitly evict the prior model and verify its absence before loading the target — enforced in live execution by the later residency controller; `R3` measured this single-slot switching penalty via explicit `keep_alive=0` unloads before each switch). `P1-B` defines **simultaneous residency** (`max_resident_models=2`, `keep_alive="5m"`). |
| **D3** | Model pair | **`qwen2.5:1.5b-instruct-q4_K_M` (`65ec06548149...`) + `qwen2.5:7b-instruct-q4_K_M` (`845dbda0ea48...`)** | **Confirmed (GPU P1)** | Verified in Stage 0.1 R1–R4: `100%` GPU offload (`gpu_offload_ratio=1.0`), `3.5x` decode speedup (`186.65` vs `52.94 tok/s`), `4.0x` prefill speedup (`10767.0` vs `2708.3 tok/s`), zero failures. Existing `qwen3:4b-instruct-2507-q4_K_M` (BAFFLE) preserved untouched. |
| **D4** | Hardware profiles | **GPU profile (`P1`) mandatory; CPU-only (`P2`) conditional & deferred** | **Confirmed** | `P1` verified feasible on RTX 4060 Laptop GPU (`8188 MiB`). `P2` deferred until host RAM (`~3.4–3.9 GiB` free at audit) is freed (`>=8 GiB`) and must not block Stage 1+ development. |
| **D5** | Dataset size | **120 benchmark tasks** | **Confirmed** | Fits solo 7–8 week budget; projected `~2.5–3.6 h` for 72 held-out × 6 strategies × 3 repeats on `P1`. |
| **D6** | Dataset split | **48 dev / 72 held-out test (`40/60`), grouped by document/scenario family** | **Confirmed** | Prevents policy/template leakage; group sub-types into 4 major categories to keep `>=15` test tasks/major category; lock held-out tasks until `PREREGISTRATION.md` + `bench-v1`. |
| **D7** | Learned router | **Optional ablation only** | **Confirmed** | Evaluates RQ4 (`E-learned` vs `E-rules`) via logistic regression on dev features without blocking core path. |
| **D8** | Quality margin | **3 percentage points (`-3 pts`) non-inferiority margin** | **Confirmed** *(to be finalized in `PREREGISTRATION.md` before held-out run)* | Pre-registered threshold on task quality score for evaluating whether `E` matches `F` quality while reducing latency. |
| **D9** | Live demo | **Static HTTPS trace-replay website; no mandatory live demo** | **Confirmed** | Guarantees reliable recruiter access without fragile free-tier CPU container dependencies. |
| **D10** | At-rest encryption | **Defer encryption at rest until core completion; use synthetic data & redact published traces** | **Confirmed** | Prioritizes deterministic runtime & reproducibility first; avoids Windows `SQLCipher` native build friction. Prefer `cryptography.fernet` if implemented later. |
| **D11** | Result signing | **SHA-256 integrity manifest mandatory; cryptographic signing optional** | **Confirmed** | Hash manifest covers tasks, corpus, configs, model digests, and raw JSONL results; `minisign`/`Sigstore` optional. |
| **D12** | UI | **Static HTML/CSS/JS interface; no mandatory Streamlit or Next.js** | **Confirmed** | Zero-backend static site generated from frozen `traces.jsonl` and hosted over HTTPS. |
