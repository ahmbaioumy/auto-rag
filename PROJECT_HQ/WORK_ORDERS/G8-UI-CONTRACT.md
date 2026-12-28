# G8 UI contract — early slice draft (UNTESTED)

Status: DRAFT. This document records only the early rendering contract; it does not freeze the full G8 route or authorization contract.

## Boundary

- Input is a plain metadata dictionary supplied by the caller. Rendering does not read YAML, invoke `ConfigService`, contact services, or access the network.
- `render_app_shell` wraps already-rendered content in local navigation and a system-font layout. `render_settings_page` renders groups and settings from the supplied metadata.
- Values and metadata text are HTML escaped. Secret values are not displayed. Locked settings are disabled and show their supplied lock reason.
- Static assets are local. No script, remote font, CDN, network link, or browser-side setting save behavior is provided.
- This slice has no HTTP routes, authentication, CSRF, Host/Origin checks, persistence, or save/apply behavior. These require the full G8 entry condition and coordinated service interfaces.

## Metadata shape used by this draft

- Page: `app_title`, `settings_title`, `navigation` (label and local href), and `groups`.
- Each group: `label` and `settings`.
- Each setting: `key`, `admin_label`, `description`, `help`, `value`, `default`, `recommended`, `range_or_allowed`, `tier`, `locked`, `locked_reason`, and `secret`.
- The renderer consumes supplied metadata only. It does not claim schema completeness or validation; a future integration must source this object from the approved read-only metadata API.

## Open items

- Full route/action authorization matrix, session and CSRF design, request/response shapes, audit behavior, and settings save/apply/restart behavior.
- Mapping from every real schema key to complete metadata and manual entries.
- Approved user-facing strings and message IDs, including warnings and error states.
- Approved server/framework dependency versions, licences, wheel sizes and hashes.
- Full S-A preconditions and post-merge service review remain applicable.
