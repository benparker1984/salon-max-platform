# Shared salon data

A salon has one shared customer identity, financial balance and configuration.
Connected tills exchange changes about every 15 seconds. Customer and back-office
pages refresh their data while open and retain unsaved form input. Offline devices
retain pending writes and show a warning; they cannot promise a current balance.

## Data paths

* Customer registration allocates account numbers centrally and retries with the
  same creation identity. Existing local row IDs are not business-wide identity.
* Customer balances use `/v1/sync/customer-state`. The native client does not also
  apply the old correction-delta feed. Pending sales, an intervening local sale,
  and unfinished course authorisations prevent applying a balance snapshot.
* A sale, its local financial/stock changes and its outbox entry commit together.
  The cloud serialises each salon's receipt and ledger changes together.
* Course-minute sessions require online authorisation before the till records the
  session. Two devices cannot authorise the same available minutes. Lost replies
  retry the same request. Owners/managers can cancel unstarted authorisations;
  completed sessions cannot be refunded through that cancellation control.
* Profiles use version checks and durable acknowledgements. Owners can review
  pending detail edits without changing minutes or money.
* Staff names/PINs/operational roles/archive status, courses, retail products,
  stock, groups, prices, business settings, site names and bed configuration use
  `/v1/sync/shared-state`. Site/bed records retain their site scope. Web account
  passwords and account activation remain separate from operational staff PINs.
* Independent field edits merge; conflicting scalar edits stop for owner review.
  Stock changes are deltas and remain intact when resolving a settings conflict.
  The server rejects negative resulting stock instead of inventing inventory.
* Logos and bed images transfer as verified image content, not another Pi's file
  path. Missing original catalogue images retain their filenames and show an
  upload option. SVG/HTML uploads are not accepted.
* The software-manager site registry participates in the site feed. First use
  verifies the paired site's identity and aligns its local code/name without
  changing the site's local numeric ID or transaction references.
* Fresh installations load the existing salon roster/catalogue before trading.
  Re-pairing refuses unsent sales/unfinished authorisations and clears previous
  replica queues. A database bound to another salon cannot publish its data.

Pairing tokens, operating-system settings, physical GPIO wiring, local cash
sessions and per-device update state are device-specific. They are not copied
over another till by this feed. Historical duplicate cash sessions from the
November audit remain available for cash reconciliation; this change does not
close or delete financial history.

## Rollout

1. Back up the Pi and hosted database; verify customer/profile/financial parity.
2. Deploy the hosted schema/API and a signed native release. The managed updater
   still waits for sign-out, idle beds and empty queues before installing.
3. Stage `profile_sync.py` and `static/customer-live.js` under
   `~/Salon-Max/deploy-sync/`, then run `install_shared_sync.py --version VERSION`.
   The installer backs up changed files and does not restart the till service.
4. Run `enrol_shared_sync.py --version VERSION --reconciled` using the existing
   manager backup credentials. This disables the superseded course writer.
5. Compare every shared record and all customer financial/profile values again.
   Confirm both the managed version and a fresh successful replica health row.

The manager-only `/platform/business/<tenant>/shared-sync` endpoint requires its
session CSRF token. `enabled:false` disables enrolment for a controlled rollback;
resolve outstanding authorisations before downgrading a till.

## Validation

Automated checks cover independent replicas, retry after lost responses, concurrent
minute authorisation, tenant boundaries, central numbering, atomic sale rollback,
snapshot barriers, profile versions, owner conflict review, stock preservation,
fresh-till bootstrap and image checks. Separate offscreen Qt checks mock every
hardware output and verify that network work leaves Qt timers running and that
refreshes preserve product/course/session selections. Browser checks cover live
account updates, unsaved input, offline state and revoked access.

These checks establish the exercised data paths, not uninterrupted connectivity
or physical multi-site hardware certification. Future shared settings must join
this contract rather than add a second independent configuration store.
