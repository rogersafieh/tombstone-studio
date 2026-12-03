# Deploying Tombstone Studio for remote annotators

Status (2026-11-29): **planning document only.** Nothing has been deployed, no external account was created and no
research data was uploaded. Prices and free-tier limits below were checked on 2026-11-29 and change often; confirm
them on the provider's own page before relying on them.

## 1. What has to be hosted

| Part | Size / load | Notes |
|---|---|---|
| FastAPI backend + built React UI | one Python process, < 300 MB RAM | serves the UI, the API and the images |
| SQLite database (WAL) | ~10-50 MB, grows slowly | annotations, accounts, assignments, audit log, legacy, benchmark |
| Original photographs | 486 photos, ≈ 2.3 GB | read-only; HEIC + JPEG |
| Derived image cache | ≈ 0.5-1 GB | `data/cache/`, rebuildable |
| Local VLM (optional) | 3.7 GB model, 6 GB RAM, ~2 min/photo | **do not run on the server**; keep AI work on the research laptop |
| Users | 1 admin, a few researchers, ~5-20 annotators | a few autosaves per minute in total |

Concurrency: autosaves are small, serialised writes with an optimistic version check plus an editing lock per photo.
SQLite in WAL mode (one writer, many readers, 10 s busy timeout) is comfortably sufficient for tens of concurrent
annotators. Run **one** uvicorn process (no `--workers N`): the background backup thread and the inference job queue
live in-process, and several processes would only compete for the same SQLite write lock. A move to PostgreSQL is
unnecessary at this scale; it would be the step if the team grew to hundreds of simultaneous editors.

## 2. Options compared

| Option | Cost | Persistent disk | HTTPS | Fit |
|---|---|---|---|---|
| **A. Oracle Cloud Always Free, Arm (Ampere A1) VM** | $0 | 200 GB block storage (boot + data combined) | Caddy + Let's Encrypt | **Recommended** |
| B. Google Cloud free e2-micro | $0 | 30 GB standard disk | Caddy | 1 GB RAM is tight for HEIC decoding; US regions only |
| C. Research laptop + Cloudflare Tunnel | $0 (+ ≈ $10/yr domain) | the laptop's disk | Cloudflare | only works while the laptop is on |
| D. Render free web service | $0 | no persistent disk on free plan; sleeps when idle | yes | **unsuitable**: SQLite would be lost on restart |
| E. Fly.io | free plan of ≈ $5/month usage (announced Nov 2026); volumes $0.15/GB-month | yes | yes | possible, but a 3 GB volume plus a machine runs close to or above the free amount |
| F. University server / VM | $0 to the project | yes | institutional | best for data governance if IT can provide one; same setup as A |

Notes on the free tiers:
- **Oracle Always Free:** recent reports say the Arm allowance was **reduced to 2 OCPU / 12 GB RAM** in 2026 (previously
  4 OCPU / 24 GB), plus 200 GB block storage and 10 TB outbound traffic a month. That is still far more than this app
  needs. Free Arm capacity is sometimes unavailable in popular regions and sign-ups can be rejected, so keep option F
  or C as a fallback. The account needs a payment card for identity checks. Stay inside the Always Free shapes.
- **Cloudflare Tunnel** is free. **Cloudflare Access** (Zero Trust) is free for up to 50 users and can add an email
  one-time-code check *in front of* the app. A named tunnel needs a domain on Cloudflare (≈ $10/year at cost), so it
  is "almost" zero-cost. TLS ends at Cloudflare, so Cloudflare technically sees the traffic, including photographs and
  transcriptions. Weigh that against your data-protection requirements.
- **Off-site backups:** Cloudflare R2 has 10 GB/month free storage with free egress; Backblaze B2 has 10 GB free. An
  encrypted copy of the database (tens of MB) fits easily. Photographs (2.3 GB) also fit, but they are the same files
  you already hold locally, so they need not be uploaded.

## 3. Recommended architecture (zero cost)

```
 annotator's browser ──HTTPS──▶ Caddy :443 (Let's Encrypt, HSTS)          Oracle Always Free Arm VM (Ubuntu 24.04)
                                   │ reverse_proxy 127.0.0.1:8765          ├─ /srv/tombstone/app        (code, venv)
                                   ▼                                       ├─ /srv/tombstone/photos     (read-only mount)
                          uvicorn app.main:app (1 process, systemd)        ├─ /srv/tombstone/data       (SQLite, cache, backups)
                                   │                                       └─ firewall: 22 (your IP only), 80, 443
                                   └─ nightly: encrypted DB backup ──▶ R2 / B2 (10 GB free) + copy kept on the VM
```

1. **Host:** one Always Free Ampere A1 VM (2 OCPU / 12 GB is plenty; 1 OCPU / 6 GB also works) with Ubuntu,
   automatic security updates (`unattended-upgrades`), SSH by key only, password login disabled. Open only 80/443 to the
   world and 22 to your own address.
2. **Name and HTTPS without paying:** a free subdomain (e.g. DuckDNS) pointing at the VM's public IP, and **Caddy**,
   which obtains and renews a Let's Encrypt certificate automatically. With a paid domain, Cloudflare Tunnel + Access
   (option C's front end) can replace the open ports: the VM then needs no inbound ports at all.
3. **App settings** (`/etc/tombstone.env`, read by systemd):

   ```ini
   TOMBSTONE_DATA_DIR=/srv/tombstone/data
   TOMBSTONE_PHOTO_DIR=/srv/tombstone/photos
   TOMBSTONE_COOKIE_SECURE=1                 # session cookie only over HTTPS; also turns on HSTS
   TOMBSTONE_ALLOWED_HOSTS=studio.example.org
   TOMBSTONE_TRUST_PROXY=1                   # take the client address from Caddy (rate limiting, audit log)
   TOMBSTONE_WARM_CACHE=1
   TOMBSTONE_BACKUP_INTERVAL_HOURS=24
   TOMBSTONE_BACKUP_KEEP=14
   TOMBSTONE_API_DOCS=0
   ```

   Bind uvicorn to `127.0.0.1` only, so nothing reaches it except through Caddy:
   `uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8765 --proxy-headers --forwarded-allow-ips 127.0.0.1`.
4. **Caddyfile:**

   ```
   studio.example.org {
       encode zstd gzip
       request_body max_size 60MB
       reverse_proxy 127.0.0.1:8765
   }
   ```

   The app already sets CSP, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`, `no-store` on the API and HSTS
   (with `COOKIE_SECURE`).
5. **Photographs:** copy only the approved library: the 118 photos of `C:\TombstoneAI\photos final` and the 23
   imported cemetery folders. **Never copy the excluded folder** `Muslim cemetry nazareth near english hospital`. Mount
   them read-only (`chmod -R a-w`, or a read-only bind mount). Because the database stores Windows paths, run one
   import per copied folder after the first start. The importer finds each file by SHA-256 and only **relinks** it
   (`relocated`, no new photos), so ids, annotations and benchmark items stay as they are. Then run
   `POST /api/photos/integrity` and expect 486/486.
6. **Database:** move the database with `scripts\manage.ps1 backup --label for_server`, check it with
   `verify-backup` and copy that file. Don't copy the live file, which may have an unflushed WAL. On the server,
   `python -m app.manage restore <file> --yes` installs it with all checks.
7. **Backups (3-2-1):**
   - the automatic daily online backups on the VM (kept 14 days, integrity-checked, with SHA-256 sidecars);
   - a nightly cron job that encrypts the newest backup with `age` (public-key encryption, key kept off the server) and
     uploads it with `rclone` to R2 or B2 (free 10 GB). Never upload unencrypted research data;
   - a weekly download to the research laptop (Backups page → Download, or `scp`).

   Optionally, Litestream can stream WAL changes continuously to the same bucket for a recovery point of seconds.
   It is free and open source. Encrypt the bucket (server-side and with access keys scoped to that bucket) if you
   use it. **Test a restore every month** on a scratch instance (`TOMBSTONE_DATA_DIR` = scratch folder, port 8766).
8. **Operations:** systemd `Restart=on-failure`; logs via `journalctl`; update by `git pull` (or copying the code),
   then `pip install -r requirements.txt`, then `npm run build`, then `systemctl restart tombstone`. The app migrates
   the schema on start and backs up the database first.
9. **AI features stay local:** leave `models/` empty on the server. The AI pages then report the engine as
   unavailable; annotators never see them anyway. Run any model work on the research laptop against a copy, and
   bring results back only through the reviewed, audited paths.

## 4. Going-live checklist (do not start without the research lead's approval)

- [ ] Data-protection review: the photographs show names of deceased persons, and the legacy file and catalogue labels
      carry family names. Check your institution's rules (ethics approval, GDPR, or the Israeli Privacy Protection Law)
      for hosting outside the university, especially for options C and E, where a third party terminates TLS.
- [ ] Create the server admin with `manage create-user`; change the one-time password; disable the default `admin`
      account if it is not used.
- [ ] Create annotator accounts; deliver one-time passwords privately (not in the same email as the URL).
- [ ] `TOMBSTONE_COOKIE_SECURE=1`, `ALLOWED_HOSTS` set, uvicorn bound to `127.0.0.1`, firewall checked from outside
      (`nmap`): only 80/443 (and 22 from your IP).
- [ ] Integrity 486/486; benchmark photos are invisible to a test annotator account; export still defaults to `train`.
- [ ] Off-site encrypted backup uploaded **and restored once** as a test.
- [ ] A short annotator guide: signing in, autosave indicator, submit, what a returned photo means.

## 5. Cost summary

| Item | Option A (recommended) | With Cloudflare Tunnel + Access |
|---|---|---|
| VM | $0 (Oracle Always Free) | $0 |
| Domain / name | $0 (DuckDNS subdomain) | ≈ $10/year (domain) |
| TLS | $0 (Let's Encrypt via Caddy) | $0 (Cloudflare) |
| Off-site backups | $0 (R2/B2 free 10 GB) | $0 |
| **Total** | **$0** | **≈ $10/year** |

Risks of a free host: the provider may reclaim idle free VMs or change the terms (Oracle cut the Arm allowance in
2026). The daily off-site backups and a documented restore keep that risk manageable. The data is never only in the
cloud.

## Sources (checked 2026-11-29)

- Oracle Always Free resources: <https://docs.oracle.com/en-us/iaas/Content/FreeTier/resourceref.htm>;
  report on the 2026 change: <https://terminalbytes.com/oracle-cloud-free-tier-changes-2026/>
- Google Cloud free tier (e2-micro, 30 GB disk): <https://cloud.google.com/free/docs/compute-getting-started>
- Cloudflare Zero Trust free plan (50 users): <https://zerometric.net/research/cloudflare-zero-trust-free-plan-limits-2026/>,
  <https://community.cloudflare.com/t/zero-trust-free-hard-0-cap-or-blocked-at-50-seats/976840>
- Cloudflare R2 pricing: <https://developers.cloudflare.com/r2/pricing/>; Backblaze B2 pricing:
  <https://www.backblaze.com/cloud-storage/pricing>
- Fly.io pricing 2026: <https://www.srvrlss.io/blog/fly-io-pay-as-you-go/>, <https://deploymanage.com/blog/fly-io-pricing>
- Litestream restore: <https://litestream.io/reference/restore/>
