# Switchboard v3 — Approved Design & Scope Decisions (`DECISIONS.md`)

**Date:** 2026-12-04 (IST)  
**Authoritative Spec:** [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf) (SHA-256: `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`)  
**Status:** Confirmed by author at Stage 0.1 gate (with D3 provisional pending Stage 0.1 hardware profiling).

---

| ID | Decision | Approved Choice | Status | Rationale & Constraints |
|---|---|---|---|---|
| **D1** | Headline question | **Step-level (`E`) vs request-level (`F`) routing** | **Confirmed** | Matches identical features, templates, tools, corpus, and validators across `E` and `F` to isolate routing granularity. |
| **D2** | Residency-aware cost | **Include residency-aware cost + residency ablation (`E` vs `E−residency`)** | **Confirmed** | Core thesis: consumer laptops incur non-trivial model load/swap latency; ablating residency isolates this effect cleanly. |
| **D3** | Model pair | **`qwen2.5:1.5b-instruct-q4_K_M` + `qwen2.5:7b-instruct-q4_K_M`** | **Provisional** *(subject to Stage 0.1 GPU feasibility)* | Same family/tokenizer, Q4_K_M quantization, strong structured JSON adherence, expected capability gap, and combined VRAM exceeds 8 GiB so switching penalty is realistic. Existing `qwen3:4b-instruct-2507-q4_K_M` (used by BAFFLE) must be preserved untouched. |
| **D4** | Hardware profiles | **GPU profile (`P1`) mandatory; CPU-only (`P2`) conditional** | **Confirmed** | `P1` runs on the RTX 4060 Laptop GPU (`8188 MiB` VRAM). `P2` is deferred until Stage 0.1 completes and host RAM (`>=8 GiB` free) + schedule feasibility are confirmed; `P2` must not block development. |
| **D5** | Dataset size | **120 benchmark tasks** | **Confirmed** | Sized to fit solo 7–8 week timeline while maintaining statistical power across categories. |
| **D6** | Dataset split | **48 dev / 72 held-out test (`40/60`), grouped by document/scenario family** | **Confirmed** | Prevents policy/template leakage; held-out tasks remain locked until `PREREGISTRATION.md` and `bench-v1` tag are committed. |
| **D7** | Learned router | **Optional ablation only** | **Confirmed** | Evaluates RQ4 (`E-learned` vs `E-rules`) via logistic regression on dev features without making ML training a critical-path dependency. |
| **D8** | Quality margin | **3 percentage points (`-3 pts`) non-inferiority margin** | **Confirmed** *(to be finalized in `PREREGISTRATION.md` before held-out run)* | Pre-registered threshold on task quality score for evaluating whether `E` matches `F` quality while reducing latency. |
| **D9** | Live demo | **Static HTTPS trace-replay website; no mandatory live demo** | **Confirmed** | Guarantees reliable recruiter access without fragile free-tier CPU container dependencies. |
| **D10** | At-rest encryption | **Defer encryption at rest until core completion; use synthetic data & redact published traces** | **Confirmed** | Prioritizes deterministic runtime & reproducibility first; avoids Windows `SQLCipher` native build friction. When implemented later, prefer `cryptography.fernet`. |
| **D11** | Result signing | **SHA-256 integrity manifest mandatory; cryptographic signing optional** | **Confirmed** | Hash manifest covers tasks, corpus, configs, model digests, and raw JSONL results; `minisign`/`Sigstore` optional if time permits. |
| **D12** | UI | **Static HTML/CSS/JS interface; no mandatory Streamlit or Next.js** | **Confirmed** | Zero-backend static site generated from frozen `traces.jsonl` and hosted over HTTPS. |
