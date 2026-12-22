# Demo Script

This runbook gives one reproducible end-to-end flow per standalone server plus one unified `Apple-Tools-MCP` flow.

## Public prompt files

- Unified flow template: [prompts/checklist-template.md](./prompts/checklist-template.md)
- Standalone flow checklist: [prompts/per-server-e2e-checklist.md](./prompts/per-server-e2e-checklist.md)

## Demo rules

- only send mail to your own test inbox
- only text yourself
- only create clearly labeled test reminders, events, notes, and contacts
- use Contacts before Mail or Messages when the target is a person
- when Mail must use a specific sender identity, pass the exact sender email in `from_account`
- run the health tool before the first real action on a fresh install
- set `full_access` for Mail before the send steps, and for Reminders and Contacts before the delete steps; their default, `safe_manage`, blocks those
- do not use shell, `curl`, external APIs, or UI scraping when a native MCP already claims support
- Maps steps only pass when `maps_health` is healthy and the workflow used the native Maps MCP tool surface
- if a native MCP is unavailable, mark the step `blocked` or `failed`, do not silently substitute a different provider

## Unified Apple-Tools flow

Use [prompts/checklist-template.md](./prompts/checklist-template.md) as the main public demo.

Expected coverage:
- Contacts resolution
- duplicate-contact preflight when person matching is ambiguous
- Mail send to self
- Messages send to self
- Reminders test creation
- Calendar read
- digest folder detection or creation in Notes
- Notes daily and weekly digest creation
- Maps lookup and route summary through native Apple Maps MCP only
- System status capture
- Shortcut escalation when native coverage is insufficient
- recent files summary

## Standalone flows

Use [prompts/per-server-e2e-checklist.md](./prompts/per-server-e2e-checklist.md) for per-server launch checks.

Expected coverage:
- Mail, Calendar, Reminders, Messages, Contacts, Notes, Shortcuts, Files, System, and Maps

Pass criteria:
- `pass`, native MCP completed the capability directly
- `blocked`, permission or host setup prevented a supported MCP from running
- `unsupported`, the suite does not claim native support for that capability yet
- `failed`, the MCP should have supported the capability but the workflow did not complete
