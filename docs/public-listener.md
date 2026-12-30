# Public listener and sanitized feeds

**Role:** listener design and operator contract. Use [Issue #22](https://github.com/yiwssx/rcat-radio-network/issues/22), [Issue #27](https://github.com/yiwssx/rcat-radio-network/issues/27), and [PR #36](https://github.com/yiwssx/rcat-radio-network/pull/36) for exact work disposition and verified evidence. No new infrastructure or host operation is authorized here. See [listener implementation and design system](../listener-web/README.md).

## Architecture

The existing RMS HTTPS 443 static listener is independent from the native Icecast audio endpoint and LibreTime Admin. Never expose raw LibreTime responses, internal URLs, IDs, hashes, file paths, cookies or credentials. Use same-origin static JSON projected from the existing IOT LAN API by the two standard-library Python 2.7/3-compatible exporters on RMS; no new Python package, Apache proxy, container or audio changes.

| Feed | IOT LAN API | Public RMS file | Refresh / freshness |
| --- | --- | --- | --- |
| Track metadata | /api/live-info-v2/ | `/var/www/radio-listener/radio-metadata.json` | every minute; expire at 180s |
| Program schedule | /api/week-info/ | `/var/www/radio-listener/radio-schedule.json` | every 10 minutes; expire at 60min |

## Track metadata contract

- On existing RMS (CentOS 7 Apache TLS 443), the **Python 2.7/3 standard-library-compatible** script `scripts/rrn27-static-metadata-rms.py` reads the IOT LAN LibreTime API; no Python 3 installation, credentials or internal URL in browser JS. Use the existing `/usr/bin/python`, not a new interpreter installation.
- Requires upstream 200, application/json, exactly one valid JSON object, max 256 KiB and no redirects. Outputs only previous/current/next, title, artist, kind and an expiry timestamp.
- Atomic output is /var/www/radio-listener/radio-metadata.json served through the existing HTTPS 443 document root; no Apache proxy, new port, new container or audio changes.
- A stopped scheduler can leave the last snapshot for at most 180 seconds; frontend validates optional rcat_public_feed timestamps and then shows unavailable state.
- Existing Vite client uses build-time VITE_LIBRETIME_LIVE_INFO_URL=/radio-metadata.json after the operator verifies the same-origin file. An old Vite build with blank env remains disconnected.

## Program schedule contract

LibreTime 4.x documents its public, unauthenticated legacy
`/api/week-info/` schedule API. It returns `monday` through `sunday` arrays
of show names and start/end timestamps. This API is separate from the already
accepted `/api/live-info-v2/` track metadata and requires public schedule access
enabled in LibreTime Settings/General (on older UI: System/Preferences).
Reference: https://libretime.org/docs/user-manual/playout-history/#exporting-the-schedule

### Implementation

1. On **RMS** (existing CentOS7, Apache HTTPS 443), the Python-2-compatible
   `scripts/rrn28-public-schedule-rms.py` reads the **existing IOT LAN**
   `http://10.10.1.100:8700/api/week-info/`. Only accept HTTP 200 JSON
   with the documented seven weekday arrays, bounded response size and no redirects.
   Refuse HTML, JSONP, 401, malformed and oversized data without writing anything.
2. Project only show **title**, **starts_at**, **ends_at** and public
   `rcat_public_schedule` schema/timezone/freshness metadata. Remove internal IDs,
   URLs, file paths, cookies, credentials and all other upstream data.
3. Use the station's **Asia/Bangkok (+07:00)** calendar for the rolling seven-day
   window. A show appears **only when scheduled in LibreTime**; an empty schedule
   is a valid empty result. No fabricated AutoDJ entries.
4. Publish atomic `/var/www/radio-listener/radio-schedule.json` through the
   **existing** public `https://radio.rcat.ac.th/` origin. One separate
   ten-minute root cron task refreshes it. The frontend rejects stale data after
   60 minutes and presents a nonmisleading unavailable state.
5. `listener-web/src/lib/ScheduleDialog.svelte` opens via the top navigation
   or the shortcut tile, offers a today/day selector and all seven days, and
   uses native `<dialog>` Escape/focus support. It fetches only the sanitized
   same-origin JSON **on open**, so the audio player is independent.
6. The inactive Station Activities shortcut is hidden; do not populate with filler.
   Existing News, Contact, playback, Icecast, LibreTime Admin, and metadata exporter
   remain unchanged. No Apache reload/Docker restart is needed.

## Operator adoption and release (for separately approved changes only)

Read exact reviewed script and verify SHA-256 before running read-only `--probe` on RMS. Require HTTP 200 valid bounded complete JSON, no redirects; no partial parsing or raw response disclosure. Historical 404/500+trailing HTML evidence is not a diagnosis. A null current track does not establish streaming failure.

- Metadata: [exporter](../scripts/rrn27-static-metadata-rms.py) uses atomic publication of only sanitized previous/current/next title, artist, kind and expiry. Verify live same-origin 443 sanitization and freshness, then retain one root-owned 0644 cron file `/etc/cron.d/rrn27-radio-metadata`, with `* * * * * root /usr/bin/python /usr/local/sbin/rrn27-static-metadata-rms.py --apply >/dev/null 2>&1`.
- Use the exact reviewed release SHA of the [schedule Python script](../scripts/rrn28-public-schedule-rms.py) and verify its
  SHA-256 before running the real RMS `/usr/bin/python script --probe`. It prints
  **only** `RRN28_SCHEDULE_PROBE=PASS COUNT=N`; a zero count means LibreTime has
  no scheduled shows in the next seven days (not an API failure).
- If upstream returns HTTP 401/403, **stop**. Do not alter LibreTime from this script.
  The station operator may enable its documented public schedule/API setting via
  the LibreTime UI. Repeat only the previously blocked schedule probe once.
- Only after the probe, publish once with `--apply` and request
  `https://radio.rcat.ac.th/radio-schedule.json` over the existing TLS 443 to
  verify **only** the expected public keys and freshness. Then install the single
  schedule cron in `/etc/cron.d/rrn28-radio-schedule` (root 0644):
  `*/10 * * * * root /usr/bin/python /usr/local/sbin/rrn28-public-schedule-rms.py --apply >/dev/null 2>&1`
- Reuse the existing Listener CI workflow/build that already builds
  `VITE_LIBRETIME_LIVE_INFO_URL=/radio-metadata.json`. The schedule URL is fixed
  to same-origin `/radio-schedule.json`, so **no extra build-time secret/env var**.

- For the listener asset release, require an exact successful applicable CI archive + SHA-256; back up and copy assets first, replace index last; preserve both static JSON feeds, cron and Apache config. Check one actual browser acceptance for affected functionality, including honest null/empty states, schedule open/switch/close/Escape and unaffected audio. No redundant tests of accepted behavior.

## Scoped rollback

Restore only prior listener assets; no blind sync/delete. Remove only the affected dedicated cron and executable if retiring its feed, and delete the public JSON only after confirming its schema marker (`rcat_public_feed.schema=1` or `rcat_public_schedule.schema=1`). Preserve the other feed, TLS, LibreTime, Icecast, Show Source and shared services. Static file changes do not require Apache reload.

## Historical source references

The following immutable originals preserve dated evidence, detailed rationale, and superseded procedures. They are not a work tracker or instructions to replay host operations.

- [RRN-27-METADATA-443.md](https://github.com/yiwssx/rcat-radio-network/blob/838ed38620602c6ba5c80c825adc0b05e3d558f3/docs/RRN-27-METADATA-443.md)
- [RRN-28-SCHEDULE-DIALOG.md](https://github.com/yiwssx/rcat-radio-network/blob/838ed38620602c6ba5c80c825adc0b05e3d558f3/docs/RRN-28-SCHEDULE-DIALOG.md)
