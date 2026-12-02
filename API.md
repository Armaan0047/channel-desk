# Local API
Open `/docs` for OpenAPI schemas. Write requests (methods other than `GET` / `HEAD`) require the header `X-Channel-Desk` with value `local`. Read (`GET`/`HEAD`) routes rely on loopback-only binding (`127.0.0.1:8765`), `TrustedHostMiddleware`, and sensitive folders (`Credentials/`, `private/`) not being statically exposed.

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/workspace/{cid}?days=28` | Channel data, portfolio, plateau analysis, timing, readiness, reports |
| POST | `/api/channels/{cid}/actions` | JSON action and fields |
| POST | `/api/credentials` | Multipart desktop OAuth client import |
| POST | `/api/channels/{cid}/media` | Multipart MP4 import (`file` field) with FFprobe QC |
| GET | `/api/channels/{cid}/media/{vid}` | Local media playback |
| POST | `/api/ai/config` | Save active AI provider settings, credentials (OS keyring), model, limits, daily budget |
| GET | `/api/ai/models` | Dynamically list supported models for the configured AI provider |
| POST | `/api/ai/test` | Test live AI provider connectivity |
| POST | `/api/skills/inspect` | Safely inspect a local skill/generator directory and runtime dependencies |
| POST | `/api/settings` | Update background sync interval, quota limit, auto sync toggle |
| GET | `/api/events` | Server-sent refresh events |
| GET | `/openapi.json` | Machine-readable API specification |

Supported channel actions include:
`channel`, `profile`, `health_check`, `scheduler`, `competitors`, `connect`, `disconnect`, `analytics` (supports `days` or `start_date`/`end_date`), `report`, `csv`, `research` (supports `query` or `autonomous: true`), `recommend`, `strategist` (`analyze_channel`, `growth_strategy`, `research_competitors`, `generate_ideas`, `create_content_plan`, `review_latest_upload`, `optimize_next_video`), `apply_idea`, `daily_report`, `decision`, `experiment`, `idea`, `script`, `stage`, `generate`, `media_edit`, `qc_check`, `qc_rules`, `manifest`, `upload`, `pause`, `retry`, `cancel`, and `automation`.
