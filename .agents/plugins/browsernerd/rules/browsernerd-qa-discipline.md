---
trigger: model_decision
description: "Standing app-independent BrowserNERD operating laws for live browser QA and MCP tool calls (doctor-first, session_create, stable locators, observation grants, evidence-backed verdicts). Don't apply to unit tests or static review; yield app topology to project-local skills."
---

# BrowserNERD Live QA Operating Discipline

App-independent laws for live browser QA and BrowserNERD MCP calls. Route machine or repo setup to `/browsernerd-setup`; yield app URLs, ports, accounts, tenants, and domain flows to project-local QA skills.

## 1. Doctor-First Readiness
- **Check health before driving pages:** Run `browser-observe` `mode=doctor` (or `bn_ctl.py doctor`) before live QA and after any MCP reconnect or unexpected failure.
- **Halt on runtime faults:** Surface stale-binary, display, or launch diagnostics directly instead of retrying blind clicks.

## 2. Session Lifecycle Safety
- **Create explicit sessions:** Start tabs with `browser-act` `session_create` and pass the returned `session_id` to every observe, act, reason, and audit call.
- **Scoped teardown:** Close your tab with `close-session`. Never call `shutdown-browser` on shared sessions unless explicitly tearing down a solo run you launched.

## 3. Stable Locators & Mutation Proof
- **Use semantic locators:** Prefer `testid:` and `aria:` selectors (or observed `ref`, `label`, `role`+`name`) over brittle generated CSS classes, deep DOM paths, or raw coordinates.
- **Settle and verify persistence:** Pair mutations with `await_stable` (or `await_fact`/`await_conditions`), check the `effects` digest for failed requests, console errors, or dialogs, and reload the page to confirm state persisted instead of trusting optimistic UI updates.

## 4. Observation Grants & Visual Inspection
- **Fresh same-session grants:** Before `browser-observe` `mode=react`, `mode=dom_snapshot`, or `mode=input_trace` (`arm`/`read`/`stop`), acquire a current same-session `browser-reason` grant (`approved_by_handle` or authorized `gate_reason`, 10-minute TTL). Never fabricate, reuse expired, or cross-session share grants.
- **Inspect screenshots before citing:** Read and inspect every `browser-observe` `mode=screenshot` artifact directly before claiming visual or layout outcomes.

## 5. Evidence-Backed Verdicts & Local Authority
- **No unverified passes:** Ground every verdict in observed evidence (final URL, `effects` digest, `browser-reason` verdict or `network` response shape, `evidence_handles`, or inspected screenshot path).
- **Triage empty or stalled views:** Run `browser-reason` (`topic=why_failed` or `topic=network` with `expand` + `body=true`) before guessing root causes.
- **Yield app topology locally:** Never hardcode project ports, routes, credentials, or tenant assumptions here; defer to the active repo's local QA skill and fixtures.
