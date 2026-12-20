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

## Remaining parity work

Matching navigation and the new order workflow do not yet make the two complete
back-office implementations identical. The hosted linked-office dashboard still
links to the original Pi for its richer cash-session, retube/history and detailed
report controls. Pi privacy management still opens the hosted privacy workflow.
These must be ported or served through one authenticated application before
claiming full functional parity at either address. Do not remove the original Pi
functions or hide these gaps behind cloud-only replacement screens.
