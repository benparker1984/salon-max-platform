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

## One operational back office

`install_unified_backoffice.py` installs an outbound-only worker on the paired Pi.
Once registered, the hosted owner back office serves the original Pi screens
through this authenticated connection. Dashboard, settings, customers, staff,
pricing, packages, stock, transactions, cash sessions, detailed reports, sunbed
images/retube controls and course orders use the same controllers and templates.
The separate reduced hosted screens are no longer used for a configured Pi.

Business Settings keeps its complete original form and gains till colours, theme
and logo upload. Existing SMTP passwords are never rendered into the form and a
blank password preserves the saved value. The repeated global settings navigation
is removed; Sites/Bed Devices remain under Business Settings, and Product Groups
under Store. Privacy, busyness and marketing retain their shared hosted workflows
and are reachable from the common navigation/settings screens.

Hosted access requires an active salon-owner session and an active paired device
licence. The worker only reaches fixed loopback port 5001 and an explicit salon
route allowlist; it cannot run commands or access platform/hardware routes. Each
browser/owner/tenant has an isolated Pi cookie jar. Both the cloud CSRF wrapper
and original Pi form tokens are retained, including multipart uploads. Claimed
operations are never automatically re-executed after an uncertain response.

The hosted connection requires the Pi to be online. Offline access shows a clear
unavailable message; the local Pi back office remains usable for local work.
Multiple connected tills can be selected in the hosted menu. Private relay jobs
expire after 75 seconds and are excluded from logical backups. Customer erasure
clears tenant jobs and rejects responses from an older privacy revision.

Installation records rollback copies/checksums and verifies existing form controls
and navigation survive. Only the back-office web service and new relay service
are reloaded; the native till and tanning sessions are left running.
