# Customer deletion and privacy operations

Policy selected by the operator: remove personal details, preserve de-identified
financial/minute history, and expire managed backups after 90 calendar days.

## Customer flow

Open the customer's Overview, then Delete online account. The default option is
full account/personal-details deletion across that salon business's locations.
The optional online-login-only action deliberately preserves the salon profile.
Both require the customer's password, a CSRF token and an explicit confirmation.
No installation or migration action deletes existing customers automatically.

Full deletion removes login credentials, invitations/recovery entries, online
registration/pairing details, marketing consent and messages, names, email,
telephone, birthday, postal address, customer notes and linked support notes.
Raw identified sync events are reduced to reconciliation fields; line/free-text
notes are removed. Any later event for the same internal identity is scrubbed
before storage. Profile updates, reactivation and imports cannot resurrect it.
Money, transaction IDs, dates and minutes are not changed by deletion.

Internal IDs/deletion references remain. These records are pseudonymous rather
than a claim of irreversible anonymity. The deleted account cannot be recovered
automatically and the deletion does not issue a refund. The confirmation page
explains unused minutes before the customer commits. Other independent salon
businesses' accounts are separate.

A private, random status URL is displayed after deletion. Keep the URL private.
Only its hash is stored. It survives a supported restore via the independent
journal. The status distinguishes cloud removal from completion on all live
systems; retained recovery copies expire on their own schedule.

## Tills and outstanding copies

The profile companion polls the authenticated /v1/privacy/erasures endpoint.
It removes details from the installation's live till DB and known legacy live
back-office/platform-cache DBs, preserving transaction totals and minute balances.
Pending sales or session authorisations delay acknowledgement rather than being
lost. Unrelated profile updates continue. SQLite guards stop a stale back-office
form reactivating an erased record or writing its old details back afterwards.
Secure-delete and a successful WAL checkpoint precede acknowledgement.
The native client also replaces names in its active/queued display state and
closes affected edit/history dialogs. Its acknowledgement is tied to the current
process and a fresh heartbeat; a database-only scrub cannot satisfy that check.
Bed timing and committed financial values are unchanged. Back-office deletion
revisions override unsaved-form preservation so old details are not left visible
in a dirty form; ordinary profile refreshes still preserve drafts.

A retired or offline device remains outstanding; retirement is not evidence of
a cleared SD card. A suspended device can use only the authenticated privacy
endpoint, not normal trading APIs. Resolve or securely erase inaccessible devices;
do not fabricate acknowledgements. Normal database erasure is not a forensic SD
card wipe. Ground Hog stays disabled.

Owners use Back office → Privacy requests. The software manager has a matching
link on the business record. Review free-text records, CSV exports, manual copies,
email/SMS provider records and payment-provider records. Delete personal details
there or document the actual legal requirement, restrictions and retention period
and inform the customer. Record the review only when it has actually happened.
No emails, texts or vendor deletion requests are sent automatically by this work.

A live-system request is complete only after all registered devices acknowledge,
the external-copy review is recorded, and the backup PC confirms saving the
independent deletion journal. The public privacy notice targets handling without
undue delay and within one month. Monitor outstanding requests; a status page is
not a substitute for timely follow-up when a device or provider is unavailable.

## Backup policy and independent deletion journal

`Salon Max Daily Database Backup` expires .smbak files by the UTC timestamp in
the filename at 90 days, not by number of successful runs. Managed quarantine
copies also expire by their recorded original capture time. Expired recovery
bundles are refused by supported extraction/restore tools. Cleanup is attempted
before a new backup, so a failed download cannot extend old retention forever.
If the PC/Pi is off, physical cleanup runs on its next scheduled opportunity;
expired data stays beyond use in the meantime. Keys are not pruned.

`Salon Max Privacy Journal` runs every five minutes and at sign-in. It saves the
minimal erasure journal under the protected PC backup directory, merges rather
than drops prior entries, flushes and atomically replaces the file, and only then
acknowledges the saved request IDs. It never stores passwords or contact details.
The journal is deliberately independent of dated backups and is not expired with
them. If this PC is off/unreachable, requests cannot be marked complete merely
because the Pi has cleared its own database. Check privacy-journal-status.json.

The 90-day policy covers managed PC backups and registered migration/recovery
copies. Manual exports or files outside these roots require the explicit external
copy review. Provider-operated snapshots/logs must be checked under the actual
provider contracts; do not silently assume a hosting provider uses our PC policy.

## Recovery must not reintroduce erased profiles

1. Keep restored services and tills stopped/quarantined. Retrieve the CURRENT
   `current-erasure-journal.json` from the protected backup PC, or the manager-only
   journal endpoint if the current hosted service remains available. Never rely
   only on the older journal embedded inside a dated backup.
2. Extract through `pc_backup.ps1 -ExtractLatestTo` to a NEW directory immediately
   inside `SalonMaxBackups/privacy-quarantine/`. The tool supplies the current
   journal and quarantine instructions; it does not start a service.
3. Restore cloud JSON only into a new empty PostgreSQL DB:
   `python restore_database_backup.py SNAPSHOT.json --database-url-env NEW_DB_URL --erasure-journal CURRENT-ERASURE-JOURNAL.json`.
   Replay is mandatory and runs in the same transaction as the restore; failure
   leaves the new DB empty. The original database is never overwritten.
4. Replay the same journal on quarantined SQLite copies with
   `python pi/replay_erasure_journal.py --recovery-root ROOT --journal CURRENT-ERASURE-JOURNAL.json --business BUSINESS_ID`.
   The tool refuses live directories, conflicting business identity and expired
   copies. It preserves pending financial writes and writes a reconciliation
   report. It does not authorise trading to resume.
5. Reconcile pending financial events and session authorisations, re-pair if
   necessary, run the shared data audit, and verify current deletion jobs before
   restoring normal service. Do not reconnect an old image without these steps.

## Privacy notice and App Store preparation

Public app-wide URLs: /salon/privacy and /salon/support. Per-salon notices also
show the owner-configured legal controller name, address and contact email.
Owner or software-manager settings: /salon/BUSINESS_ID/privacy-settings.
The operator supplied Salon Max, 148 Wallasey Road, CH44 9AE and
salonmaxcontrols@gmail.com. Other businesses must provide their own controller.

The notice describes purposes/lawful bases, data, access, conditional service
providers, essential cookies, rights, retention, deletion, offline copies and
complaints. Verify legal identities, provider agreements, actual hosting regions,
international-transfer safeguards, any legally required retained records and
provider log/snapshot retention before public release. Code and a notice alone
cannot certify these external arrangements or guarantee Apple acceptance.

Apple disclosure preparation is in ios/PRIVACY-DISCLOSURES.md. Physical-iPhone
checks are in ios/RELEASE.md; Windows does not build/sign the Swift app.

References checked during implementation:
- https://developer.apple.com/help/app-review/guideline-reference/5-1-1-account-deletion
- https://developer.apple.com/app-store/app-privacy-details/
- https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/individual-rights/individual-rights/right-to-erasure/
- https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/lawful-basis/a-guide-to-lawful-basis/
