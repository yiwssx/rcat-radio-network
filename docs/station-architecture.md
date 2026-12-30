# Station architecture and shared-host boundary

**Role:** normative technical reference for one RCAT station; current work status and acceptance belong in [Master Issue #1](https://github.com/yiwssx/rcat-radio-network/issues/1) and its scoped issues. No execution is authorized by this document.

## Product and service architecture

Use **LibreTime 4.5.0 with Icecast 2.5.0**, the owner-accepted runtime override of the installer’s original bundled 2.4.4 image ([upgrade evidence](https://github.com/yiwssx/rcat-radio-network/issues/1#issuecomment-6879975214)). Keep the official ten-service stack: `postgres`, `rabbitmq`, `playout`, `liquidsoap`, `analyzer`, `worker`, `api`, `legacy`, `nginx`, `icecast`. Reuse LibreTime for media uploads, scheduling, playlists, AutoDJ and authenticated Show Source; BUTT or Mixxx is a free encoder for Live DJ. No paid control panel, hosted subscription, separate DNAS, SHOUTcast, AzuraCast, custom streaming gateway or replacement operations platform. Incremental software and hosting subscription fees remain zero; infrastructure and broadcast rights are separate obligations. Do not download unsupported proprietary DNAS or change the approved stack without owner decision.

## Runtime ownership and interfaces

| Function | Boundary |
| --- | --- |
| Isolated runtime | `/opt/rcat-libretime-runtime/`; do not alter historical `/opt/rcat-radio-network/` checkout |
| Private config/credentials | `/etc/rcat-radio-network/`; outside Git, permission restricted |
| Compose project | `rcat_radio_network`; distinct from obsolete pilot and shared RCAT services |
| Persistent data | Project-prefixed `postgres_data`, `libretime_storage`, `libretime_playout`; preserve on stop and rollback |
| Local backup | `/var/backups/rcat-radio-network/`; see [operations](operations.md) |
| Internal output | Compose DNS `icecast:8000`, not container localhost |
| Isolated initial Admin / Show / stream mappings | `127.0.0.1:8700 -> nginx:8080`, `127.0.0.1:8605 -> liquidsoap:8002`, `127.0.0.1:8600 -> icecast:8000`; historical initial-install boundaries, not a live ingress inventory |
| Unpublished | Liquidsoap Master Source `8001`, PostgreSQL, RabbitMQ, API/worker internal services |

Published access was separately authorized; see [deployment and access](deployment-and-access.md) for the accepted ingress design. Keep public access isolated from database, credential and private configuration paths.

## Safe Compose implementation

- Pin **LibreTime images to `4.5.0`**, retain the installer's historical bundled **Icecast `2.4.4`** pin for reproducibility; the accepted runtime override is **2.5.0**. No automatic upgrades or downgrades.
- Use [testing override](../testing/compose.feasibility.override.yml) only alongside the official upstream Compose and a **private, fully configured** LibreTime file.
- Upstream published port lists must be **replaced**, not merged. Docker Compose `!override` requires **Compose v2.24.4+**; verify current host Compose capability during preflight. Do not claim a rendered model was validated without actually running that check.
- Reject default example passwords. PostgreSQL, RabbitMQ, Icecast source/admin/relay, LibreTime API and session secrets must be unique and managed outside Git. Use permission-restricted files and avoid dumping substituted secrets to GitHub or logs.
- Do not remove a service merely because it appears unused: the upstream composition is the supported baseline.
- Avoid Docker Engine restarts/upgrades, host-wide package installers, global container/network/volume pruning and unrelated proxy edits.

## Single read-only preflight before authorized installation

1. Confirm current host OS/CPU architecture, disk/memory headroom, active Docker/Compose version, and intended path ownership.
2. Check **only** proposed host ports `8600`, `8605`, and `8700`, plus any specifically requested DJ/ingress changes. Stop and select an approved radio-only port if occupied; never evict the incumbent service.
3. Render and inspect the merged radio-only Compose model **without exposing secrets**; for the initial-install feasibility profile, confirm exactly three loopback mappings, no host ports 8000/8001/8002/8080, and the private Icecast source target `icecast:8000`.
4. Confirm no connection to PDF HUB or AnyFlip Docker networks, volumes, paths, shared reverse proxy or app credentials.
5. Obtain explicit runtime authorization before pulling images, creating containers, migrating DBs, starting streams, editing public ingress or modifying firewall settings.

**No need to perform this preflight repeatedly.** Run once directly before the approved action; repeat only the specific fact that changes.

## Stop and rollback

Stop if host resources or ports conflict; any secret is unsafe; the upstream or override config introduces unintended host exposure; shared infrastructure would be altered; or the owner has not approved runtime installation.

After an approved installation, stop **only** project `rcat_radio_network`, leaving all three data volumes intact. Never use `docker compose down -v` or host-wide `docker system prune`. Restore radio-only config or backup if necessary; do not assume downgrading an image reverses DB migrations. Revert **only** any explicitly approved radio ingress changes, preserving the rest of the shared proxy. Perform one minimal PDF HUB/AnyFlip regression check after a radio change **only when** there is a plausible interaction.

## Official upstream compatibility evidence

1. The [LibreTime 4.5.0 Compose file](https://github.com/libretime/libretime/blob/4.5.0/docker-compose.yml) explicitly includes `icecast: ghcr.io/libretime/icecast:2.4.4`, plus PostgreSQL, RabbitMQ, Liquidsoap, playout, API, legacy, worker, analyzer, and nginx.
2. The [LibreTime 4.5.0 configuration template](https://github.com/libretime/libretime/blob/4.5.0/docker/config.template.yml) has a **bundled Icecast output enabled by default**, using internal service host `icecast` on port `8000`.
3. The [official LibreTime Docker installation guide](https://libretime.org/docs/admin-manual/install/install-using-docker/) describes the packaged installation with pinned version `4.5.0`.
4. The [LibreTime streaming documentation](https://libretime.org/docs/admin-manual/stream-configuration/) expressly supports Icecast output and MP3 (and other compatible formats).
5. The [LibreTime Stream Settings manual](https://libretime.org/docs/user-manual/settings/) documents **Auto Switch On** and **Auto Switch Off** for a live input's connection/disconnection. This establishes **documented product capability**, not observed runtime behavior in RCAT.
6. [Icecast's official site](https://icecast.org/) confirms its GPL-based open-source licensing; it separately advertises Icecast 2.5.0, which is **not** the bundled 2.4.4 image in LibreTime 4.5.0.

Original product/host decisions and scoped acceptance: [#2](https://github.com/yiwssx/rcat-radio-network/issues/2), [#3](https://github.com/yiwssx/rcat-radio-network/issues/3), [#4](https://github.com/yiwssx/rcat-radio-network/issues/4). Reuse exact evidence; no historical snapshot proves today’s resource availability.

## Historical source references

The following immutable originals preserve dated evidence, detailed rationale, and superseded procedures. They are not a work tracker or instructions to replay host operations.

- [RRN-00-STACK-DECISION.md](https://github.com/yiwssx/rcat-radio-network/blob/838ed38620602c6ba5c80c825adc0b05e3d558f3/docs/RRN-00-STACK-DECISION.md)
- [RRN-01-HOST-BOUNDARIES.md](https://github.com/yiwssx/rcat-radio-network/blob/838ed38620602c6ba5c80c825adc0b05e3d558f3/docs/RRN-01-HOST-BOUNDARIES.md)
