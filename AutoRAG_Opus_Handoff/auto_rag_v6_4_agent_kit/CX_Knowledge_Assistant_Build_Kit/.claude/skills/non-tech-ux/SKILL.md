---
name: non-tech-ux
description: Use when designing or building any screen, message, wizard or help text.
---

# Non-technical UX

**Companion installed skill:** `webapp-testing`.

## Layout & connect→test→build→ask checklist
1. **Layout:** follow PRD App layout (left rail, chats list, knowledge selector bar, chat area, answer details panel) served via local FastAPI/Jinja2/bundled `htmx` on `127.0.0.1` (D-REUSE-05, zero CDN/external fonts).
2. **Connect→test→build→ask checklist:** guide non-technical users through Connect (source/model) → Test connection → Build knowledge → Ask with visible progress, Back button, and green/amber/red Health status.
3. **Plain English:** no technical term without a one-line explanation underneath; every setting shows label, help line, default, Reset to default, and save-time validation.

## Accessibility, error template & human-gate boundary
4. **Keyboard & a11y checks:** verify keyboard navigation, focus order, labels, and contrast via `webapp-testing` on the loopback UI.
5. **Error-card template:** every error shows (a) what happened, (b) why, (c) next step, and (d) `"Copy details for IT"` (no raw stack traces or secrets).
6. **Simulated-vs-real test boundary:** `end-user-advocate` and `webapp-testing` checks are simulated pre-checks only; G8 acceptance requires a real-user task completion/time/error study (`docs/V6_2_GATES_G0_G10.md:15`).
