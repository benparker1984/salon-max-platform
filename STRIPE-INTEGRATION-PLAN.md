# Salon Max online course payments

## Planning result

Stripe CLI's implementation planner returned **accepted** for guide
`iguide_61VyYLYKS6ds4d1YW41DXnxK2wbH1`. The final blueprint is
`one-time-payment-with-checkout`, with hosted Checkout and web origin. The
customer iOS app opens that web checkout externally; packages buy physical
in-salon services, not digital content. No Stripe Terminal hardware is in scope.

The planner's draft also supplied the Connect decision trees. Its accepted
response supplied a Checkout blueprint rather than a complete Connect linking
implementation. The Connect recommendations below combine the selected SaaS
decision path with current Stripe Connect documentation. In particular, linking
an existing merchant account needs separate OAuth guidance; the draft's generic
new-account onboarding guidance does not meet that requirement by itself.

This is a plan, not a configured payment integration. No connected account was
created, no platform settings were changed and no payment was made. Existing
uncommitted software changes have not been deployed or enabled for real payments.

## Account separation and money flow

- Salon Max has a separate Stripe Connect platform identity.
- The authenticated UV Wirral Ltd account is Ultra Violet's merchant account
  only. Never use its credential as the Salon Max platform credential or map
  that merchant to another Salon Max business.
- Each business owner optionally chooses **Connect Stripe** from that business's
  back office. The owner selects and authorises their existing merchant account
  at Stripe. Staff and managers cannot connect, replace or disconnect accounts.
- Store the authenticated connection against the business, with separate test
  and live records. Derive the business from the owner's session, not a submitted
  tenant ID or Stripe account ID. Reject mapping one account to unrelated
  businesses and reject mapping the platform account as a salon merchant.
- Use direct charges on the connected merchant account. Each salon is the
  merchant selling its services; its customer payments and processing fees belong
  to its own account. Merchants retain their own full Stripe Dashboard access.
  Use the Stripe-owned pricing model; do not choose a model where Salon Max
  purchases processing and becomes responsible for collecting fees from salons.
- No application fee or new recurring charge is introduced in this phase.
  Platform software subscription billing, if wanted later, is a separate scope.

With direct charges, payment reporting and refunds are account-scoped. Every
Stripe API operation must include the correct stored merchant context. Never
resolve an order by a customer-provided account ID or use the platform's balance
as a holding account for salon payments.

## Back-office connection flow

1. Add an owner-only Payments page in the existing Pi-style back-office layout,
   available locally and in the independent cloud office. Show connection and
   readiness states, plus **Connect Stripe** / **Manage connection** controls.
2. After normal owner authentication and CSRF validation, initiate Stripe's
   existing-account OAuth connection flow. Use short-lived, one-time state bound
   to that owner, business, browser session and mode, with a fixed registered
   HTTPS callback. Don't put credentials in URL query strings or browser storage.
3. On callback, recheck owner access, consume the exact state once and exchange
   the code server-side. Verify the returned account and mode, reject the platform
   account and cross-business reuse, then persist the connection atomically.
   Treat cancellation or an uncertain exchange as incomplete, never connected.
4. Check the connected merchant's charge/payment capability readiness before
   offering checkout. Handle requirement changes, deauthorisation and disconnection
   without silently routing payments elsewhere. Pending historical orders keep
   their original merchant binding so verified payments can be reconciled.
5. Link to the merchant's Stripe Dashboard for payment and payout management.
   Do not collect bank or identity documents in Salon Max.

Stripe currently recommends Connect Onboarding rather than OAuth for new
platform onboarding. OAuth remains documented for authorising an existing
independent merchant account, which is the user's explicit requirement here.
Confirm that the separate Salon Max platform is eligible and has OAuth enabled
before deployment. Do not silently create duplicate accounts if linking is
unavailable. Accounts v2 onboarding is a separate option for future merchants
who need a new account; no account creation is authorised by this plan alone.

## Course purchase and minute credit

1. The customer signs in to one salon, selects its active package and submits a
   purchase attempt key. Server-side catalogue data supplies price and minutes.
2. Persist a durable order and the complete Stripe request snapshot before the
   API call. Use a stable Stripe idempotency key for the operation. Double taps,
   timeouts and retries reuse that order and identical request parameters.
3. Create a one-time Checkout Session under that order's connected merchant
   account, then redirect to Stripe. Persist the returned IDs promptly. Allow
   appropriate Stripe payment methods without building a card-data form.
4. Validate webhooks against the raw body using the official Stripe SDK. Check
   the account and live/test mode. Retrieve the current Stripe object within the
   same merchant context; match the saved session, order metadata, amount and GBP
   currency. If local state is not ready, return a retryable error.
5. Credit only confirmed successful payment. Claim the order and record the
   payment event/audit and minute ledger entry in one transaction, using the
   existing tenant balance lock and exactly-once order claim. Duplicate or late
   events must not add minutes twice or overwrite a newer confirmed state.
6. The app and cloud office read the resulting shared balance. Online tills
   receive it through the existing authoritative customer-state sync. Offline
   tills catch up after reconnect; offline devices cannot update instantly.
7. Show pending, processing, paid, failed and expired status in the app and both
   back offices. A browser return URL is not proof of payment. Online orders
   cannot also be manually marked paid at the salon.
8. Refunds and disputes need a recorded review state and an explicit minute
   reversal policy. The current work flags refund review; it does not implement
   automatic refunds or silently deduct previously purchased/used minutes.

## Existing code review and remaining work

The uncommitted checkout changes already add durable session/order snapshots,
duplicate-tap reuse, stable request retries, account/mode/amount matching,
transactional minute-credit deduplication and online order visibility. All 189
local tests passed (one existing historic test excluded), including 11 new mocked
payment integration tests. These are not real Stripe sandbox payment tests.

The owner-only Payments page and existing-account OAuth flow are now implemented
for the cloud and Pi back offices. Stored, verified business links replace the
legacy environment map. Account readiness refresh, revocation webhooks,
single-use owner access from the Pi and disconnection are covered by integration
tests. The official Stripe SDK now verifies payment and Connect signatures.
All new connections leave checkout disabled.

Before enabling online purchases:

- Configure and test the separate platform, owner connection flow and webhook
  destinations. Recheck merchant readiness immediately before a new purchase.
- Current Stripe Checkout/PaymentIntent retrieval, processed-event records and
  recovery for notifications preceding the checkout-save response are implemented.
  Signed notifications trigger retrieval in the original connected account;
  they cannot themselves override the current provider payment state. Keep live
  checkout disabled until real sandbox validation and restricted key checks pass.
- Keep app return handling within the original salon scope and test on iPhone.
- Test real Stripe sandbox success, authentication-required and declined cards,
  cancellation, expiry, uncertain outcomes, duplicate/late events, cross-business
  access, disconnect/reconnect, refund review and till reconnection. Never credit
  trading balances from sandbox purchases.
- Review payment privacy disclosures and retention alongside the existing
  deletion/anonymisation policy and 90-day backup retention.
- Configure separate platform credentials, registered callbacks and connected
  account webhooks securely on the server; keep live checkout disabled until the
  complete journey has passed. Never request secret keys through chat.

The next external prerequisite is the **separate Salon Max Connect platform
account/configuration**. Ultra Violet's existing merchant account must remain
unchanged while that is established. Account setup, legal details, Stripe terms
and risk/responsibility choices must be verified with the platform owner; this
planning run does not accept those on the owner's behalf.

## Sources

- Stripe CLI accepted planning result, saved locally outside the repository as
  `../stripe-plan-final.json`; draft decision trees are `../stripe-plan-draft.json`.
- [SaaS platform model and pricing responsibilities](https://docs.stripe.com/connect/saas)
- [Direct merchant payments using Checkout](https://docs.stripe.com/connect/saas/tasks/accept-payment)
- [Existing-account OAuth connection flow and limitations](https://docs.stripe.com/connect/oauth-standard-accounts)
- [OAuth parameters and callback requirements](https://docs.stripe.com/connect/oauth-reference)
