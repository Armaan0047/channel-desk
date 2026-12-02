# Test Report

## Automated Verification Suites

- **Backend (`pytest -q` — [test_desk.py](test_desk.py))**: `24 passed` covering multi-channel database/script isolation, request header protection, OAuth identity mismatch rejection, keyring token refresh, pause/restart recovery, FFprobe technical QC (`Passed` / `Failed` / `TestOnly`), duplicate hash & wrong-channel upload guards, transient AI/API error handling, temporary skill-folder inspection, no-silent-fallback wrapper enforcement, 12-criterion Creative QC persistence + upload blocking + original MP4 archival, Autopilot controls, `>= 3` mature-upload self-learning threshold, autonomous E2E dry-run scheduling, and upload SEO snippet enrichment.
- **Frontend Unit Tests (`npm test` / Vitest — [navigation.test.ts](navigation.test.ts))**: `2 passed` verifying the 5-destination navigation layout and legacy hash redirect mapping.
- **TypeScript & Production Bundle (`npm run build`)**: `tsc --noEmit && vite build` clean with zero errors.
- **Headless Browser Smoke Test (`node browser-check.mjs`)**: Verifies all 5 destinations (`Overview`, `Channels`, `Autopilot`, `Videos`, `Settings`), dynamic channel switching, light/dark theme toggle, and sidebar collapse with `0` page errors in Microsoft Edge.

## Privacy & Portability Verification

- Sensitive credentials (`Credentials/`, `.env*`), local SQLite databases (`private/*.db`), generated MP4 renders, and personal browser evidence are excluded via [.gitignore](.gitignore).
- Seed data in [migrations/versions/schema.sql](migrations/versions/schema.sql) and skill manifests in [skills/](skills/) use generic portable values with zero hardcoded usernames, local directories, API keys, or personal channel IDs.
