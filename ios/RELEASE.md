# Customer app release preparation

The customer portal is usable in a browser. The Swift iOS project is source only:
no signed archive, physical-iPhone verification, TestFlight upload or App Store
submission has been completed. Navigation/error handling does not by itself
resolve Apple's minimum-functionality requirement for a web-based app.

Initial release scope: account access, linked salon details and minute balance,
course catalogue, pay-at-salon requests, order status, tanning history, marketing
preferences, support/privacy pages and online-login deletion. Card checkout must
not be advertised as live until its provider configuration and complete purchase,
cancellation, webhook retry and refund journeys have been verified.

## Current implementation

- Swift shell has a salon selector, back/refresh controls, loading status and a
  connection-error/retry screen. Navigation stays within the salon portal;
  configured Stripe checkout opens in the browser. Test its return journey on-device.
- Each salon has public Help and Privacy links, including on sign-in screens.
- Software contact supplied by the operator: Salon Max, 148 Wallasey Road, CH44 9AE.
  Public support email supplied by the operator: webuyanysunbed@gmail.com.
  SALONMAX_PUBLIC_SUPPORT_EMAIL can override the address.
- Account deletion requires the signed-in customer's password and CSRF token,
  removes the online account, registration/pairing details and marketing records,
  and invalidates other signed-in sessions. It preserves salon records and minutes.
- This is online-access deletion, not complete personal-data erasure. Before an
  App Store submission, implement and verify an in-app route to initiate deletion
  of all associated data not legally required to be retained. Determine the actual
  retention policy, backup expiry, controller/processor identities and completion
  times; update the notice accordingly. Do not describe the current page as a
  final legal policy or claim Apple compliance.

## Build and TestFlight prerequisites

1. Verify the legal business identity. Finalise the
   privacy notice, data-retention/deletion procedure and App Store privacy labels.
2. Supply the final 1024px app icon, App Store name, description and support URLs.
3. On a Mac, install a supported Xcode and XcodeGen; run `xcodegen generate` in
   `ios/`. Open SalonMax.xcodeproj, choose the Apple Developer team and verify the
   bundle identifier `uk.co.salonmax.portal` in the team's account.
4. Build/run on an iPhone. Check the flows below before archiving and uploading
   through Xcode to App Store Connect. Record the tested device, iOS and build.
5. Supply a dedicated review/demo account containing synthetic data, keep the
   backend available, complete age rating/export compliance and privacy answers,
   and invite a small TestFlight group. Never use a real customer's credentials.

## Physical iPhone acceptance checks

- New install, salon-code validation, salon switching and session isolation.
- Invitation/activation and reset links; password autofill; sign-in/out and revoked
  sessions. Universal links are not configured: test the actual email/browser/app
  activation flow rather than assuming email links launch the native app.
- Account/profile edits and synced balance after staff actions. Test without
  connectivity and when connectivity returns; an unavailable balance must not
  become a fabricated zero. Check safe areas, larger text and VoiceOver labels.
- Request a course twice, confirm one outstanding order; staff confirms payment
  twice, verify one credit on portal, back office and Pi. No credit before payment.
- Back, refresh, connection failure/retry, app background/foreground and returning
  from any external checkout. Check no lost payment or duplicate credit.
- Deletion confirmation, wrong password, cancelled deletion and access revoked in
  another session; retained records and full erasure process as documented above.

Apple references:
- https://developer.apple.com/app-store/review/guidelines/
- https://developer.apple.com/help/app-review/guideline-reference/5-1-1-account-deletion
