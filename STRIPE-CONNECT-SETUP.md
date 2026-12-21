# Separate Salon Max Connect platform

## Account setup

Create a separate Stripe account for the Salon Max software platform from the
Stripe Dashboard account switcher. Use the actual operator's legal business
details; a separate Stripe account does not by itself create a new legal company.
The owner supplies verification details and accepts Stripe's terms in Stripe.
Do not convert UV Wirral Ltd's Ultra Violet merchant account into this platform.
The application explicitly rejects that known merchant ID as its platform.

In the **Salon Max account**, configure Connect as a SaaS platform enabling
merchants to take payments directly from their own customers. Use direct charges,
full Stripe Dashboard access for the independent merchants and Stripe-owned
processing pricing. No software subscriptions, platform processing markups or
application fees are added by this release. Review Stripe's responsibility and
agreement choices before accepting them; this code does not accept agreements.

For existing independent Stripe merchants, enable Connect OAuth in platform
onboarding settings and register this exact redirect URI:

    https://www.salonmax.co.uk/salon/stripe-connect/callback

Stripe generally recommends onboarding for new platforms, but the explicit
requirement here is to link businesses' **existing** accounts. OAuth support and
platform eligibility must be confirmed in Stripe. An account controlled by a
different platform might not be eligible. Never work around this by creating a
duplicate merchant account without its owner's knowledge. New account creation
via Accounts v2 is not implemented by this existing-account linking feature.

## Server configuration

Use the host's secret configuration, never the repository, iOS app, Pi or chat.
Use separate credentials and separate sandbox accounts for development and CI.
Configuration names (no real values belong in this document):

- `SALONMAX_STRIPE_PLATFORM_ACCOUNT_ID`: the separate Salon Max platform's account ID.
- `SALONMAX_STRIPE_MODE`: `test` or `live` (defaults to `test`).
- `SALONMAX_STRIPE_CONNECT_CLIENT_ID`: matching-mode platform OAuth client ID.
- `SALONMAX_STRIPE_SECRET_KEY`: matching-mode platform credential with the
  minimum Stripe permissions needed for account verification, OAuth and Checkout.
  Prefer restricted credentials where the required API supports them; verify
  permissions in the sandbox instead of assuming a full-access key is necessary.
- `SALONMAX_STRIPE_CONNECT_WEBHOOK_SECRET`: signature secret for the Connect
  account-event destination below.
- `SALONMAX_STRIPE_WEBHOOK_SECRET`: payment-event destination signature secret.

Payments remains available as a back-office page if these are absent, with a
disabled **Connect Stripe** button and a clear setup-pending message. Credentials
belonging to Ultra Violet do not pass the platform identity check.

Connect account events:

    https://www.salonmax.co.uk/salon/stripe-connect/webhook

Subscribe to `account.application.deauthorized` and `account.updated` for connected
accounts. Deauthorisation disables new checkout immediately. Account updates
retrieve current Accounts v2 merchant capability status; old updates cannot
reactivate revoked/disconnected connections. Stripe signature verification is
performed using the official SDK. No API key is saved in the connection table.

Payment events:

    https://www.salonmax.co.uk/salon/payments/webhook

The purchase flow covers `checkout.session.completed`,
`checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`,
`checkout.session.expired`, and `charge.refunded`. Follow
STRIPE-INTEGRATION-PLAN.md's remaining purchase-launch work before activation,
including real sandbox tests. The handler retrieves the current Checkout Session
and expanded PaymentIntent/latest charge in the original connected merchant
context before crediting. It validates paid status, amount, currency, mode and
order metadata, records processed event IDs transactionally, and recovers a
webhook that arrives before the create response is saved. Refunds are retrieved
and flagged for review; they do not silently deduct minutes.

## Owner experience

Cloud back office: **Payments → Connect Stripe**. The owner authorises their
existing merchant on Stripe. The callback is bound to the business, owner,
browser, platform identity, mode and a one-time 10-minute state token. No owner
can connect a merchant already assigned to a different business. Test and live
links are separate. Ultra Violet's known account is reserved to its business.

Pi back office: the same **Payments** menu shows connection status. Connecting or
managing requires an active **owner** PIN; staff and manager PINs are rejected.
A paired till issues a single-use 5-minute link to a limited Payments session,
not a full cloud back-office login. Owner access expires after 15 minutes and
is rechecked against the current owner role, PIN and device licence. The
**Finish and end owner access** button revokes that temporary session.

Owners can refresh status or disconnect. Disconnect disables new local checkout
first, then asks Stripe to revoke the link. A failed revoke displays instructions
to remove the platform in Stripe. Existing orders, customer identities and minute
records are retained. Connecting/reconnecting itself never adds minutes and
always leaves checkout disabled. Pending purchases retain their original merchant.

The platform's Gunicorn access log format excludes query strings so OAuth codes
and owner-link tokens do not appear there. Apply the same redaction in any
upstream proxy/CDN request logs; standard application error messages do not
include provider response bodies, API keys, PINs or OAuth credentials.

## Feature gate and installation

This release exposes owner account connection and payment activation controls.
It does **not** automatically turn on live purchases. A connection's `enabled` flag starts at zero; new checkout also
requires valid readiness and platform/mode binding. Existing legacy
`SALONMAX_STRIPE_ACCOUNTS` JSON maps are not used to authorise a charge.

Live checkout additionally requires `SALONMAX_STRIPE_LIVE_ENABLED=1` and both
webhook secrets. An owner can then explicitly enable or pause payments from the
Payments page; each change records the owner, merchant, mode and time. Every new
checkout rechecks current merchant card-payment capability. Sandbox checkout
requires explicit `SALONMAX_STRIPE_TEST_TENANTS` JSON
allowlisting. These are launch gates, not instructions to bypass the outstanding
purchase tests. A separate sandbox deployment must also set
`SALONMAX_STRIPE_SANDBOX=1` (local disposable integration tests use Flask TESTING).
Do not point sandbox purchases at trading customer balances.
Do not directly change database flags to go live without completing
the reviewed launch procedure and owner authorisation.

Deploy hosted code normally. For the existing paired Pi, stage
`pi/install_course_orders.py`, `pi/course_orders_web.py`, `pi/course_orders.html`
and `pi/stripe_payments_local.html`, then run the installer with `--stage-root`.
It backs up the existing application and templates, preserves existing controls,
adds Payments and reloads only the back-office service. It does not restart the
native till, beds or queue controller.
