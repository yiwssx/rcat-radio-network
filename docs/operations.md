# Station operations, certificate maintenance and recovery

**Role:** technical procedures for separately authorized operations. Status and evidence belong in [Master #1](https://github.com/yiwssx/rcat-radio-network/issues/1), [Live DJ #6](https://github.com/yiwssx/rcat-radio-network/issues/6), [HTTPS #7](https://github.com/yiwssx/rcat-radio-network/issues/7), and [Backup #8](https://github.com/yiwssx/rcat-radio-network/issues/8). Do not reopen accepted work or treat this runbook as authority. Use the current [station architecture](station-architecture.md) and [access design](deployment-and-access.md).

## Routine operation and security

Manage authorized audio, playlists and scheduled shows using LibreTime. Maintain distinct strong non-default Admin, Icecast and DJ source credentials, monitor existing renewal and logs, and confirm broadcast/redistribution rights (a filename claiming copyright-free is not proof). Icecast native TLS includes authenticated Icecast /admin; DJ TCP 8605 is not inherently encrypted. Use a suitable encrypted tunnel or supported source TLS for remote credentials. Do not use host-wide Docker operations or modify other RCAT services.

## Live DJ / AutoDJ handoff

### Priority and credentials

1. **Before new user provisioning**, change the built-in LibreTime `admin` default password via the username at top right, **if not already changed**. Official LibreTime 4.x recommends avoiding default `admin` in production. Never paste credentials into GitHub, screenshots or chat.
2. Create one dedicated **DJ** account with its own password in LibreTime's user-management UI, not the built-in `admin` or the Icecast source/admin password. See the LibreTime *Managing users* documentation.
3. In **Calendar**, edit the show that will be live. Assign the DJ under **Who**, enable the **Show Source / Live Stream Input** option and choose **LibreTime authentication** for that show. The Show Source credentials are those of the assigned DJ; connection may be rejected outside the DJ's assigned on-air window. Do **not** use Master Source as a shortcut.
4. In **Settings → Streams**, enable and save **Auto Switch On** and **Auto Switch Off** for input-source handoff. If a manual switch is necessary, check the Show Source toggle in the Source Streams panel. Master Source has higher priority and should remain unused for this test.

### DJ encoder from the same Windows client (private SSH tunnel)

Leave the existing browser tunnels for local LibreTime UI `127.0.0.1:8700` and listener `127.0.0.1:8600` intact. Open a **separate Windows PowerShell session**:

```powershell
ssh -N -L 127.0.0.1:8605:127.0.0.1:8605 rcat_iot_admin@10.10.1.100
```

The SSH session is a **private local connection** only; do not open TCP 8605 in the firewall and do not modify public ingress. Use B.U.T.T. or Mixxx (free) to feed **LibreTime Liquidsoap Show Source**, not Icecast directly.

**BUTT → Settings → Main → Server → Add:**

| Field | Value |
| --- | --- |
| Name | RCAT LibreTime Show |
| Type | Icecast |
| Address / Host | `127.0.0.1` |
| Port | `8605` (SSH tunnel forwards to host-loopback `8605`, mapped to Liquidsoap internal `8002`) |
| Icecast mountpoint | `/show` |
| User | Dedicated LibreTime DJ username assigned to active show |
| Password | That DJ account password only; never the admin/Icecast-source password |

In **Audio**, select the intended microphone/mixer interface. Avoid microphone feedback: headphones for monitoring, and do not route the browser's Icecast monitor back into the encoder microphone input.

### Conditional acceptance for changed functionality

1. Keep an **authorized audio track scheduled** within an active Show, so scheduled fallback has actual content. Use the already observed `/main.mp3` monitor: **do not re-test the existing AutoDJ setup from scratch**.
2. Only when a separately approved change affects source handoff, during that DJ's assigned on-air time, begin the microphone/live encoder stream in BUTT to `/show` on local port 8605. Confirm one live source is connected and source priority changes to **Show Source** (automatically if Auto Switch On is enabled).
3. Listen to the **same** browser stream `http://127.0.0.1:8600/main.mp3`; confirm audible **Live DJ** input, not the scheduled track.
4. Stop/disconnect BUTT **once**. With Auto Switch Off enabled, verify the **same** listener automatically returns to the already scheduled AutoDJ audio without manually restarting a container, rescheduling music or refreshing network routing.
5. Record a simple result in existing [RRN-04 #6](https://github.com/yiwssx/rcat-radio-network/issues/6): `LIVE_DJ_HANDOFF=PASS|FAIL`, `AUTO_DJ_RETURN=PASS|FAIL`. Include only nonsecret observations; reuse already accepted RRN-02/RRN-03 audio proof.

**Failure handling:** If encoder authentication fails, check the DJ's show assignment, **Who**, Show Source authentication and show time first; if connected but not on-air, check Stream Settings and Show Source switch. A Live DJ input is **not** the Icecast listener output. Do not open more ports, try admin/Master Source credentials, restart the radio project or touch unrelated RCAT services merely to bypass a failed DJ login.

### Official DJ references

- [LibreTime 4.x — Broadcasting live](https://libretime.org/docs/user-manual/live-broadcast/)
- [LibreTime 4.x — Stream settings and source priority](https://libretime.org/docs/user-manual/settings/)
- [LibreTime 4.x — Scheduling shows](https://libretime.org/docs/user-manual/scheduling-shows/)
- [LibreTime 4.x — Managing users](https://libretime.org/docs/user-manual/users/)

## Certificate renewal relay

### Components

- IOT `scripts/rrn05-cert-receiver-iot.sh`: dedicated forced-command SSH receiver, only from RMS SSH key, receives cert + private key via encrypted SSH stdin (never through chat/repo).
- IOT `scripts/rrn05-rotate-icecast-cert.py`: checks domain, certificate/key match, private on-disk backup, recreates **only Icecast** if new cert, accepts native TLS and attempts scoped rollback. If unchanged, prints `RRN05_CERT_REFRESH=UNCHANGED`.
- RMS `scripts/rrn05-certbot-deploy-hook-rms.sh`: executes only for renewed lineage `/etc/letsencrypt/live/radio.rcat.ac.th`, or for explicit one-time `RRN05_FORCE=1`. Verifies inputs, reloads Apache after config syntax validation for both 443 and 8700 certificate, sends bundle via pinned SSH host key and dedicated key to IOT. Other cert lineages exit with no change.

Important: **GitHub merging does not install certificate renewal on either host.** For a separately authorized installation, perform these steps once and report Host evidence in the applicable Issue. The operator must independently verify the IOT SSH host ED25519 fingerprint before trusting the RMS candidate. Do not paste private keys, session cookies, certificate bundles or passwords into issues/chat.

### A. On IOT as existing rcat_iot_admin with sudo

1. Install the two **pinned and verified** IOT scripts as root to:
   - `/usr/local/sbin/rrn05-cert-receiver-iot.sh` (0755)
   - `/usr/local/sbin/rrn05-rotate-icecast-cert.py` (0755)
2. Install the exact narrowly scoped sudoers line, mode 0440:
   `rcat_iot_admin ALL=(root) NOPASSWD: /usr/bin/python3 /usr/local/sbin/rrn05-rotate-icecast-cert.py --apply`
   Validate with `visudo -cf` before applying it.
3. Obtain IOT's true host key fingerprint independently on its own console:
   `sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256`.
   No SSH host private key should leave IOT.

### B. On RMS as root — restricted SSH bootstrap

1. `install -d -m 700 /root/.ssh` and generate a **new dedicated** ED25519 key at `/root/.ssh/rrn05-radio-cert-ed25519` if not already present (0600).
2. Use `ssh-keyscan -T 5 -t ed25519 10.10.1.100` to collect a *candidate* IOT SSH host public key, and inspect its SHA256 fingerprint with `ssh-keygen -lf ... -E sha256`.
3. Verify that fingerprint **matches** the trusted fingerprint read directly on IOT in section A. Only then pin the candidate in `/root/.ssh/known_hosts` on RMS (0600). Do NOT use `StrictHostKeyChecking=no`.
4. Add RMS's **public** key (never private key) as a new, append-only entry to `/home/rcat_iot_admin/.ssh/authorized_keys` (directory 0700, file 0600, owned by rcat_iot_admin), prefixed exactly:
   `from="10.10.2.100",restrict,command="/usr/local/sbin/rrn05-cert-receiver-iot.sh" `
   followed by the `ssh-ed25519 AAAA...` contents of `/root/.ssh/rrn05-radio-cert-ed25519.pub`.
   If the operator has an already trusted RMS→IOT interactive SSH session, a strictly append-only one-shot remote command can be used. Never replace other authorized keys.
5. Install the pinned, verified RMS hook at
   `/etc/letsencrypt/renewal-hooks/deploy/rrn05-certbot-deploy-hook-rms.sh` (root 0755).
6. One initial sync (only after SSH trust and sudoers bootstrap):
   `RRN05_FORCE=1 bash /etc/letsencrypt/renewal-hooks/deploy/rrn05-certbot-deploy-hook-rms.sh`.
   Expected:
   ```
   RRN05_RMS_HTTPD_CERT_RELOAD=PASS
   RRN05_CERT_REFRESH=UNCHANGED     # or PASS if IOT bundle differs
   RRN05_CERT_PUSH=APPLIED_BY_IOT_RECEIVER
   ```
   A new cert may briefly reconnect Icecast only; no radio-wide restart.
7. Verify the **existing** automatic Certbot renewal scheduler is enabled (systemd timer or cron). Do not add a duplicate scheduler. If none exists, stop and configure exactly one scheduler before closing RRN-05. The deploy hook only runs on successful renewal of Radio's certificate, not merely by time passing.

References: https://certbot.eff.org/docs/using.html#renewing-certificates and https://man.openbsd.org/sshd.8

For a separately authorized changed relay, require a successful forced sync and existing scheduled Certbot renewal mechanism, not additional unrelated playback or router tests. Preserve scoped authority and existing scheduler.

## Backup, restore and recovery

### Backup boundary and data coverage

| Component | Source | Backup archive member |
| --- | --- | --- |
| Radio PostgreSQL database | `rcat_radio_network_postgres_data` | `volumes/postgres_data/` |
| Media library | `rcat_radio_network_libretime_storage` | `volumes/libretime_storage/` |
| Playout cache/state | `rcat_radio_network_libretime_playout` | `volumes/libretime_playout/` |
| Unique passwords, application/session keys and LibreTime config | `/etc/rcat-radio-network/` | `private/rcat-radio-network/` |
| Exact installed Compose and radio override | `/opt/rcat-libretime-runtime/*.yml` | `runtime/` |
| Non-secret snapshot description | Generated by script | `manifest.json` |

The archive contains **live credentials**. Treat it as **highly sensitive**: root-owned backup directory 0700, archive/checksum 0600, no GitHub/chat attachment, and encrypted offsite storage if moved. A same-host backup is **not** offsite disaster recovery. Retention and offsite destination remain an owner release decision.

### Cold backup operator procedure

The versioned [RRN-06 radio-only cold backup script](../scripts/rrn06-radio-backup.py) has two explicit modes:

1. **Read-only plan:** `sudo python3 scripts/rrn06-radio-backup.py --plan`. Requires exactly the ten running radio containers, the three **project-labeled local** Docker volumes, and private files. Shows a non-secret summary only. This does not stop or restart containers and does not create backup files.
2. **Backup with explicit radio-only downtime authorization:** `sudo python3 scripts/rrn06-radio-backup.py --backup --approve-radio-outage`. This is **not** a default or unattended step. Stop **only** Compose project `rcat_radio_network`; archive its frozen volumes/config into `/var/backups/rcat-radio-network`; calculate SHA-256; restart **only** existing radio project containers in a `finally` handler. It neither creates new containers nor touches PDF HUB/AnyFlip.
3. Record only `RRN06_BACKUP=PASS`, archive filename and SHA-256 verification outcome. **Do not claim backup success based on script source alone.** If stop/archive/start fails, record exactly what happened, inspect only the radio project and **do not rerun blindly**. No `down -v`, unscoped Docker prune, global daemon restart or removal of live volumes.
4. Because a cold snapshot **interrupts radio** for the time required to archive data, obtain explicit approval for a planned station outage (duration depends on the size of the media library and compression speed) before invoking `--backup`. Plan-only review needs no outage approval.

**Frequency:** do not enable a timer or schedule automatically. Once the owner chooses a frequency and secure offsite destination, use the existing operating workflow; avoid introducing a new backup service.

### Restore and recovery — intentionally manual and isolated

1. On an isolated recovery machine or new radio-only project, first ensure **the destination is empty and isolated**. Never restore onto live `rcat_radio_network` volumes or extract the archive with `-C /`.
2. Keep the archive private. Verify its adjacent `.sha256` sidecar with `sha256sum --check` and review relative archive paths using `tar -tzf` (do not display any private file contents). Extract **into a newly created root-only staging directory**, never over a working application.
3. Restore the private config/Compose versions and three archived datasets into **new, correctly owned radio-only volumes** under the matching pinned LibreTime/Icecast images. Do not restore unrelated Docker applications or alter the historical `/opt/rcat-radio-network` checkout.
4. Only then, through an independently authorized recovery change, start the isolated radio project and check **one relevant recovery outcome**: the restored media/database can be used and the existing audio mount becomes usable. Confirm secrets, timestamps and operator access; do not repeat the already accepted Live DJ/fallback test unless this restore changed that subsystem.
5. Record the restore result and the exact recovery target. A saved archive and checksum without a restore exercise establish **backup creation/integrity**, not full recoverability.

**Failure boundary:** If a restore would touch current data, shared Docker Engine, public DNS/HTTPS, or any other RCAT system, STOP. Restoration to Production and the first intentional radio outage require their own explicit authorization.

A local archive with verified checksum proves backup integrity only; a waived isolated restore does not establish recoverability. RAID mirroring does not protect against mirrored deletion, corruption or whole-host loss. Offsite location, retention, outage and production recovery remain separate owner decisions; no automatically enabled timer.

## Historical source references

Immutable originals retain full dated evidence and past acceptance details; do not interpret them as outstanding work or replay instructions.

- [RRN-04-LIVE-DJ-SOP.md](https://github.com/yiwssx/rcat-radio-network/blob/838ed38620602c6ba5c80c825adc0b05e3d558f3/docs/RRN-04-LIVE-DJ-SOP.md)
- [RRN-05-FINAL-HANDOFF.md](https://github.com/yiwssx/rcat-radio-network/blob/838ed38620602c6ba5c80c825adc0b05e3d558f3/docs/RRN-05-FINAL-HANDOFF.md)
- [RRN-06-BACKUP-RECOVERY-SOP.md](https://github.com/yiwssx/rcat-radio-network/blob/838ed38620602c6ba5c80c825adc0b05e3d558f3/docs/RRN-06-BACKUP-RECOVERY-SOP.md)
