# One app, one selected business

Salon Max is one bundle (`uk.co.salonmax.portal`). First setup validates a supplied
business code against its manifest; there is no business directory. The selection
persists across launches and upgrades. An incoming QR for a different business
cannot replace it. Web navigation is restricted to the selected business's
customer routes, with shared Salon Max privacy/support pages allowed.

Business Settings provides an owner-only QR page and downloadable SVG, encoded
locally on the server without an external QR service. Its fixed-origin HTTPS URL
is `/salon/<business>/customer-entry`. It contains no customer ID, password, token
or device-pairing secret. It selects a business; authentication remains required.
Customer invitations and account setup are always scoped to the selected business.

The server independently authorizes every customer read/write using the session
account's business and customer ID, rather than trusting form or URL customer IDs.
Authenticated customer navigation to another business's customer portal is denied.
Owner sessions and paired device leases are separately business scoped. Identical
account numbers or emails in two businesses do not merge their balances or records.
The public entry page can naturally be visited by anyone with its URL, but exposes
no customer records. Clearing/reinstalling an app is not an authorization boundary.

Universal links use `applinks:www.salonmax.co.uk` and the narrow association path
`/salon/*/customer-entry`, excluding owner, back-office and platform URLs. Both the
app entitlement and HTTPS association file are required, as described in
[Apple's associated-domain documentation](https://developer.apple.com/documentation/xcode/supporting-associated-domains).
The previously installed TestFlight binary cannot acquire these native changes
without an app update. Verify scanning on a real device after distribution.
