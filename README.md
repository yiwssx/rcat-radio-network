# RCAT Radio Network

A single online radio station for Roi-Et College of Agriculture and Technology (RCAT), using **LibreTime 4.5.0** with **Icecast 2.5.0** (upgraded from the original bundled Icecast 2.4.4 on 14 November 2026).

This repository contains RCAT deployment scripts, configuration examples and operating documentation. Media uploads, scheduling, playlists, AutoDJ and authenticated Live DJ use the existing LibreTime interface and services.

## Project evidence and work tracking

GitHub Issues are the **sole work tracker**. [Master #1](https://github.com/yiwssx/rcat-radio-network/issues/1) records the approved Radio delivery scope; [#22](https://github.com/yiwssx/rcat-radio-network/issues/22) records Listener UI/UX acceptance and [#27](https://github.com/yiwssx/rcat-radio-network/issues/27) the later metadata/schedule work. Read their current dispositions and linked evidence rather than inferring outstanding work from old specifications, SOPs or source checkouts. The [Icecast upgrade record](https://github.com/yiwssx/rcat-radio-network/issues/1#issuecomment-6879975214) contains the owner-reported 4G/5G playback outcome; no continuous health or untested mobile behavior is inferred. The pre-reconciliation README and acceptance table are preserved at [exact historical revision](https://github.com/yiwssx/rcat-radio-network/blob/30c4c1a668cae401d6f8ef70434687083416a9ac/README.md).

## Station access

| Purpose | Recorded endpoint |
| --- | --- |
| Public listener page | [radio.rcat.ac.th](https://radio.rcat.ac.th/) |
| Icecast MP3 stream | [HTTPS stream](https://radio.rcat.ac.th:8600/main.mp3) |
| LibreTime administration | [HTTPS Admin login](https://radio.rcat.ac.th:8700/login) |

Listening does not require an administrator account. Admin access uses authorized LibreTime credentials. DJs use the authenticated LibreTime **Show Source**, documented in the [Live DJ SOP](docs/operations/RRN-04-LIVE-DJ-SOP.md).

The deployed access arrangement uses the existing RMS Apache for the static listener page and HTTPS Admin proxy, with native Icecast TLS on IOT for the stream. The radio runtime retains the vendor's ten-service Compose stack, including PostgreSQL and RabbitMQ.

## Runtime and backup locations

| Item | Location on IOT |
| --- | --- |
| Isolated Compose runtime | `/opt/rcat-libretime-runtime/` |
| Private application configuration and credentials | `/etc/rcat-radio-network/` |
| Compose project | `rcat_radio_network` |
| Radio-only local backups | `/var/backups/rcat-radio-network/` |

The accepted first archive is `rcat_radio_network-20261113T021024Z.tar.gz`, with an adjacent `.sha256` sidecar. It covers three radio data volumes (database, media storage and playout), private configuration/credentials and Compose files **as they existed at backup time**.

The archive contains sensitive credentials and must stay private. No isolated restore was performed; it was waived as a closeout requirement. The owner reports RAID 1 on IOT; mirroring does not establish restore usability or protect against mirrored deletion/corruption or whole-host loss.

## Documentation and operation

| Area | References |
| --- | --- |
| Architecture and boundaries | [Stack decision](docs/architecture/RRN-00-STACK-DECISION.md), [host boundaries](docs/architecture/RRN-01-HOST-BOUNDARIES.md), [listener metadata](docs/architecture/RRN-27-METADATA-443.md) |
| Listener design | [Schedule dialog](docs/design/RRN-28-SCHEDULE-DIALOG.md), [listener implementation and design system](listener-web/README.md) |
| Deployment contracts | [HTTPS access V2](docs/deployment/RRN-05-HTTPS-ACCESS-V2.md), [HDA-08 Staging contract](docs/deployment/HDA08-RADIO-LISTENER-STAGING.md) |
| Operations | [Live DJ / AutoDJ](docs/operations/RRN-04-LIVE-DJ-SOP.md), [certificate-renewal handoff](docs/operations/RRN-05-FINAL-HANDOFF.md), [backup and recovery](docs/operations/RRN-06-BACKUP-RECOVERY-SOP.md) |
| Historical evidence only | [2026 Icecast upgrade](docs/archive/2026/ICECAST-250-UPGRADE.md), [superseded installation plan](docs/archive/2026/RRN-05-FINAL-INSTALLATION.md) |

Files are grouped by purpose, not by current task status. The archive is preserved evidence and must not be used as an active installation plan.

The scripts in `scripts/` are operation-specific guarded tools, not a command sequence to rerun on a working installation. Preserve existing data volumes and the historical checkout; use the relevant procedure for a specifically requested change.

Routine station operation includes scheduling audio, managing users, monitoring the existing renewal scheduler, maintaining distinct strong credentials, holding the required broadcast rights, and using protected remote-DJ transport. The existing Show Source TCP path is not TLS by default. These responsibilities are described in the handoff; no extra implementation work is opened here.

## Manual signed source candidate

The existing [manual workflow](.github/workflows/signed-source-release.yml) can package the exact reviewed `main` commit. Only the `yiwssx` account on `main` can invoke its signing job. It archives Git-tracked source, generates SHA-256, and uses `actions/attest@v4` to attest the actual archive bytes. The Actions artifact retention is 14 days.

A consumer must verify the downloaded checksum and independently run:

```bash
gh attestation verify <archive> --repo yiwssx/rcat-radio-network
```

The manual workflow attests **two separate subjects**: the exact committed source archive and a registry-byte-verified vendor-image-set receipt (10 services, 9 distinct image tags). The receipt keeps the original RRN-02 installer pin unchanged, but uses the **owner-accepted Icecast 2.5.0 runtime override** instead of the installer's historical 2.4.4. A signed registry receipt does **not** establish the upstream image publisher's signature or that the signed tags match images already running on RCAT IOT. For PostgreSQL, the receipt now deliberately resolves the historical installer tag `postgres:15` through the **immutable official PostgreSQL 15.19 OCI index** `postgres@sha256:1aac5b49cefd627f02816141ca4ad012d6cc19460dfe02a9b5168a105be3fc53` rather than querying the moving `postgres:15` tag: [Docker Hub official tag record](https://hub.docker.com/v2/repositories/library/postgres/tags/15.19). This exact index digest was previously reported in the operator's running Postgres `RepoDigests` and container Image ID. The index's `linux/amd64` child is `sha256:61a5b377afa2f8604cf6f3e6d7b17b7bcee2ac3cc0245a7b698a43a29e9896c6`. An earlier comparison against a **newer** PostgreSQL index's image-config digest was not the correct way to decide equivalence with this 15.19 root index. Immutable registry digest matching supports the recorded Host image reference but is not an independent cryptographic Host container attestation; the maintainer should assess database security updates separately from this provenance closeout. Never restart/downgrade a live service merely to match a receipt. No Host deployment, SSH, DNS change, GHCR push, GitHub Release publication, private config, media rights or backup recovery is authorized or proven by this workflow.

## License

The original RCAT-authored scripts, configuration examples and documentation in this repository are licensed under the [MIT License](LICENSE).

Copyright (c) 2026 Roi-Et College of Agriculture and Technology.

MIT applies to original material for which the college holds licensing rights. It does not relicense third-party software or material copied or adapted from upstream projects. Those materials remain subject to their applicable licenses and notices.

| Component or material | License scope |
| --- | --- |
| Original RCAT-authored repository material | [MIT](LICENSE) |
| LibreTime 4.5.0 | [GNU AGPL version 3](https://github.com/libretime/libretime/blob/4.5.0/LICENSE) |
| Icecast | [GNU GPL version 2](https://www.icecast.org/) |
| Other third-party dependencies or adapted material | Respective upstream licenses and notices |

Software licensing does not grant rights to broadcast music or use institutional logos, names or other separately controlled content.
