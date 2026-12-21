# Customer account cards

On the customer overview, My account card shows the current salon account number.
Tap to reveal the private QR card. The black-on-white SVG includes a quiet zone
and scales to the phone width. No new iPhone build is needed; refresh build 4 once.
Linked, active customer accounts only can retrieve their own card. Account/customer
IDs supplied in query strings cannot select somebody else's card. Images and card
responses use no-store/private caching. Signing out blocks further image access.

The versioned QR text is JSON:

    {"type":"salonmax-account","version":1,"business":"business-id","code":"opaque-random-code"}

It contains no customer name, contact details, account number, balance, password or
payment credential. The random locator stays stable across normal visits, balance
changes, app restarts and account-number corrections. Its stored record is tied
to both the business/customer identity and the customer's online account. Deleting
that online account cascades to remove its card; disabled, archived, unlinked or
erasure-requested accounts cannot resolve a card. Full erasure removes the card
while retaining the existing anonymised financial/minute records.

Replace my QR code requires the customer's authenticated session, CSRF token and
explicit confirmation. Previous copies stop resolving. The account number and
minute ledger are not modified. The live overview preserves an open card while
refreshing its image revision after replacement, unless the customer is editing
the replacement form. Existing privacy refresh/sign-out handling remains in force.

Future paired scanners can POST `{"qr":"<scanned JSON text>"}` to
`/v1/customers/account-card/resolve`, with their existing device lease and business
headers. A successful response returns only customer public ID and current account
number, plus `identification_only: true`. A different business's device is rejected,
even if the business field in a copied QR is changed. Unpaired devices and ordinary
customer web sessions cannot call this endpoint. Unknown/replaced/inactive cards
return not found. This online lookup is groundwork for self-service: it grants no
login, payment, minute reservation, tanning start, queue entry or hardware control.
Future self-service must still implement its normal authorization and checks.

`customer_account_cards` is included by the existing full database backup. No card
locator is distributed to unpaired devices or written to the local till database.
