# Back-office consolidation

The existing Pi back-office layout is the visual baseline. Its complete source
and template navigation are preserved by the course-order installer: the only
application-source change is an extension import/install call. Existing hrefs
must remain a subset of the installed navigation. An original-source rollback
copy and installed-file checksums are recorded before the web service reloads.
The native till, beds, open sessions and trading databases are not restarted or
edited by installation.

## Course orders and awaiting payments

Both are explicit navigation entries in the Pi and hosted back offices. The
awaiting view exists even with zero orders. All, awaiting and paid views read
the same tenant-scoped web_orders records. Pay-at-salon confirmation commits one
central minute credit and its staff/device/payment-method audit in one transaction.
Concurrent or uncertain-response retries cannot credit the order twice. The
existing customer-state feed distributes the resulting balance; the Pi web page
never adds a second local credit.

Pi confirmation requires cash/card selection, an explicit received-payment
checkbox, browser CSRF and an active owner/manager PIN verified centrally against
the synced staff roster. Customer, ordinary staff and archived staff credentials
cannot confirm. Offline or failed fetches show unavailable, not an invented empty
queue. New requests are not cached with customer details on the Pi.

## Preserved feature inventory

The deployment checks the existing Dashboard, Business Settings, Sunbed Settings,
Customers, Staff, Pricing, Packages, Store, Transactions, Till Sessions and Reports
routes before and after installation. Existing profile edits, account status,
customer invitations, customer import, minute adjustments, staff role/PIN/archive
controls, stock/groups, catalogue/images, retube reset, cash-session controls,
report dates/comparisons/email and privacy links remain in the original application.
No template or controller for these functions is replaced by this extension.

Hosted shared settings retain their record editors and gain the main back-office
navigation, including Course Orders and Awaiting Payments, instead of stranding
the owner in a separate settings-only menu.

## Independent cloud back office

Normal owner navigation and old `/office/` bookmarks now open `/cloud/` screens.
They use copies of the full Pi templates and the canonical tenant-scoped cloud
customer, minute, balance, shared-settings and order records. They do not contact
or wait for a Pi. The previous live HTML relay is not a dependency.

Existing read-only report queries run against a disposable, single-tenant,
in-memory projection. This connection is closed at request teardown and is never
a write authority. All cloud mutations use the original shared replication or
central ledgers, under the same tenant transaction lock. Forms have CSRF,
optimistic concurrency checks and actor-scoped idempotency receipts. Minute
adjustments and order credits cannot be duplicated by retrying a submission.
The projection includes archived customers; active dashboard totals exclude them.

Business Settings retains its full Pi form, including branding, timing, SMTP,
report switches, till colours and logo uploads. Customer create/edit/archive,
invitation status/links, Ivy import, signed minute adjustments, staff names/PINs/
roles/archive, pricing, course creation/edit/archive, stock/groups, report dates,
comparisons/email, order confirmation, privacy, busyness and marketing remain
available. The duplicate global settings row is removed. Sites/Bed Devices stay
under Business Settings, and Product Groups under Store. Synced staff deletion
retains an archived historical reference, matching the existing replication
protocol rather than erasing another till's references.

Cloud records remain usable when a Pi is offline. Native activity is necessarily
limited to its last successful sync, and the UI says so. Shared writes are saved
centrally for the normal replication feed. They are not stale HTML or unsafely
replayed local form posts. Physical-till actions (cash open/close and retube reset)
are explicit pending requests, with observed-record preconditions and a fresh
signed-out/idle check. They expire after 15 minutes. Their outcome is visible in
Till Support. Cached usage counters say Not reported until a real report arrives.

Cash-session observations are persisted separately from the current health
snapshot, so a later DB fault, a shorter report or a device restart does not delete
financial history. Observation records contain bounded, whitelisted operational
fields rather than contact details, PINs or arbitrary local database tables.

## Independent owner maintenance

`install_independent_maintenance.py` installs `salonmax-maintenance.service` as a
separate user service. It authenticates outbound over HTTPS with the existing
paired device lease. A mode-0600 connection cache is separate from the trading DB,
so a database read failure does not also remove maintenance authentication. The
server still checks the current lease; revoked pairing is never bypassed.

Till Support requires an active salon-owner session, CSRF, an explicit action and
confirmation. Ordinary staff and managers cannot request maintenance. Actions
are a fixed allowlist: diagnostics, restart the owned local back-office service,
cooperative native-till restart, check the approved update, and request a previous
approved release. There is no arbitrary shell, path, code upload, GPIO command,
forced kill, wipe or SD-card operation. The independent service can report while
the till/back-office application has stopped.

A native restart uses the existing Qt safe-boundary request. Its own application
thread rechecks beds, queues and sign-out before exiting. Missing/stale safety
signals block the action; maintenance never force-restarts the hardware. Rollback
uses the existing approved-release manifest and managed update mechanism and its
idle boundary. A Pi without power, internet or a working OS still needs on-site
help (or separately installed remote power/network equipment).

Commands are tenant/device-scoped, claimed once, checked against the owner's
current role/password, audited, and recorded in a durable local execution receipt.
A lost reply retries the result, not the action. Interrupted actions are labelled
uncertain for review. Pending/running commands are excluded from backups, so a
restore cannot replay old restarts or financial actions. Non-sensitive request
metadata remains in the cloud operation audit; financial cash observations remain
in normal backups. Customer erasure removes free-text notes from cloud operation
audits while retaining amounts and anonymous references.

Installation records rollback copies/checksums, preserves existing local
navigation, and reloads only the back-office web service plus the independent
maintenance service. The native till and tanning sessions are left running. The
old relay service can be disabled after the independent cloud UI is verified.
