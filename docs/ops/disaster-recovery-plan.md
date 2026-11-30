# GDS OS Disaster Recovery Plan

Version: 1.0
Owner: Sidique Jeleel
Effective: 2026-11-30
Review: every 6 months, and after any rehearsal that fails
Frameworks: nis2 Art.21.2.c.4, nist_csf RC.RP-01, RC.RP-02, RC.RP-05, RC.RP-06, RS.MA-05

## 1. Scope and authority

This plan covers loss of the single production host (2.24.141.108), loss or corruption of its PostgreSQL data,
and loss of the object store that holds evidence. The owner is the sole authority to declare a disaster and to
declare recovery complete. There is one production host and no warm standby, so this plan describes restoration
from off-host copies, not failover.

## 2. Recovery targets

- RPO: 24 hours. Backups are nightly, so up to one day of data can be lost. Point-in-time recovery would tighten
  this, and a rehearsal of it is scheduled, but it is NOT yet evidenced and must not be quoted as if it were.
- RTO: 4 hours for a restore from the newest dump onto a rebuilt host. This is a target, not a measurement. The
  only measured figure is a restore into a scratch database (see section 5), which does not include the operating
  system rebuild or the disk encryption step.

## 3. Backup chain

1. Nightly encrypted pg_dump, uploaded off-host to Backblaze B2. This is the authoritative data copy.
2. A nightly host-secrets bundle: the environment file, object store configuration, NATS configuration, public
   SSH keys and a rebuild manifest.
3. Container image archives, held off-host because the object store image can no longer be pulled from any
   public registry.

All three live off the host, so losing the host does not lose the ability to rebuild it.

## 4. Restore order

The order matters, because each step depends on the previous one:

1. Rebuild the host and restore disk encryption, unlocking at boot.
2. Install the host secrets bundle, so the database credentials and tenant identity exist before anything reads.
3. Restore the database dump.
4. Start the containers, then the API, worker and kernel.
5. Verify, as set out in section 5.

Restoring the database before the secrets exist produces a database nothing can authenticate against. That is the
single most common way this restore is done wrongly.

## 5. Integrity verification

A restore is not complete because the command exited zero. It is complete when:

- the sha256 of the restored dump matches the recorded hash of the uploaded dump;
- the restored database contains the expected number of table data entries (107 at the last rehearsal);
- a tenant-bound read returns the expected row counts, and an unbound read returns nothing, which proves row
  level security survived the restore rather than being silently dropped;
- the platform answers healthy on its readiness endpoint.

The most recent rehearsal (2026-11-29) restored the newest off-host ciphertext into a scratch database and passed
all four checks, with a matching hash over 107 table data entries.

## 6. Declaring recovery complete

Recovery is declared complete only when every check in section 5 passes AND the owner confirms service has
resumed. Until that declaration, the platform is treated as still in recovery even if it is answering requests,
because an answering platform with unverified data is more dangerous than an obviously down one.

Recovery is INITIATED when any of the following holds: the host is unreachable and cannot be recovered in place;
the database is corrupted or its data is in doubt; the object store holding evidence is lost; or a scheduled
rehearsal fails.

## 7. Limitations

- Single host, no second site: there is no failover, only restoration.
- The host boots with disk encryption that needs a passphrase, so recovery requires someone able to unlock it.
- Restoration depends on Backblaze B2 being reachable and on the encryption passphrase being available.
- The 4-hour RTO is a target. Only the scratch-database restore has been measured, so treat the full-rebuild time
  as unknown until a full rehearsal is performed end to end.
