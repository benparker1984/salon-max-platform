# Customer app release preparation

## Latest verification: 22 December 2026

- The operator installed build 4, scanned Ultra Violet's business QR and verified
  the correct account and minutes. Back-office top-ups, salon minute use and
  pay-at-salon course fulfilment have been verified across app/cloud/Pi.
- Ultra Violet live Stripe checkout is enabled against its own merchant account.
  A real GBP1 purchase credited exactly one minute: 145 to 146 in the cloud ledger
  and Pi; the operator also confirmed 146 in the iPhone app. The temporary course
  was then archived. Normal 30/45/60-minute courses remain available.
- Separate sandbox checks passed for decline, checkout cancellation and repeated
  payment notifications without touching real customer minutes.
- Purchase history now displays confirmed purchase dates/times in UK GMT/BST.
- Still to verify before submission: final iPhone accessibility/offline/reset and
  deletion journeys, refund/support handling, final App Store privacy answers,
  screenshots/metadata, age rating and review credentials with synthetic data.
  Confirm the latest processed build and its native features in App Store Connect;
  older build 3 details below are historical, not the current release status.

The customer portal is usable in a browser. The Swift iOS project now compiles
on a GitHub macOS runner. Version 1.0 (3) was signed and successfully uploaded to
App Store Connect on 20 December 2026. Apple processing passed; build 3 is
READY_FOR_BETA_TESTING and assigned to the internal group. The tester invitation
is pending confirmation of its recipient. Physical-iPhone verification and App Store submission
remain outstanding. Navigation/error handling does not by itself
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
  Public support email supplied by the operator: salonmaxcontrols@gmail.com.
  SALONMAX_PUBLIC_SUPPORT_EMAIL can override the address.
- Full deletion now removes personal details across the hosted service and paired
  tills, protects against stale writes/restores, and tracks device, external-copy
  and independent recovery-journal acknowledgements. Financial/minute records
  remain de-identified. See [privacy operations](../PRIVACY.md).
- Managed backups and registered recovery copies expire after 90 calendar days.
  Public policy/support URLs and the source data inventory are in
  [privacy disclosures](PRIVACY-DISCLOSURES.md). Review actual provider contracts,
  locations, safeguards and retention before claiming regulatory compliance.
- PrivacyInfo.xcprivacy declares the known account-linked data/purposes and the
  UserDefaults reason for the selected salon preference. Verify the final archive
  includes it and check Xcode's privacy report against the deployed providers.

## Build and TestFlight prerequisites

### Windows-to-Mac build setup

Apple Developer team: `5VD2FMV94M`. Bundle identifier: `uk.co.salonmax.portal`.
App Store Connect app ID: `6849890199`; SKU: `salonmax-ios-001`;
primary language: English (U.K.). The app and explicit bundle ID are registered.
The manual **iPhone build** GitHub Actions workflow generates the project and
compiles an unsigned simulator app on a standard macOS runner. It does not upload
to Apple or prove that distribution signing or physical-device behaviour works.
Run it from Actions → iPhone build → Run workflow. No signing credentials are
needed for this check, and no build artifacts are stored in GitHub.

Next, verify the bundle identifier belongs to this team and create the Salon Max
app record in App Store Connect. Distribution signing and upload require Apple
credentials, a 1024px icon, and a signed archive; the team identifier is public
configuration, not an authentication credential. Keep certificate private keys
and App Store Connect API keys out of source control and chat. Store CI credentials
as GitHub Actions secrets, and use an ephemeral runner keychain for signing.
An App Store Connect team API key can authenticate headless Xcode provisioning
and upload; an individual key cannot access Apple's provisioning API endpoints.

The separate manual **Upload iPhone app to TestFlight** workflow archives on main
and asks Apple to sign and upload using automatic cloud signing. Its API key is
stored only in GitHub Actions secrets and an operator-restricted local directory;
the runner removes its temporary key even on failure. It does not export keys or
archives as GitHub artifacts. The first run compiled successfully but export was
blocked by Apple's cloud-signing permission check with the Developer-role key.
Do not describe a successful archive as a completed TestFlight upload.

The operator approved a separate Admin-role **Salon Max Cloud Signing** team key
after that failure. Signing uses `APP_STORE_SIGNING_PRIVATE_KEY` and
`APP_STORE_SIGNING_KEY_ID`; the issuer remains `APP_STORE_CONNECT_ISSUER_ID`.
The lower-role `APP_STORE_CONNECT_*` key remains available for API/build-status
operations. Admin access spans the Apple team, so only trusted manually dispatched
main-branch release code should receive signing secrets. No key contents belong
in repository files, build artifacts, issue comments or chat.

Successful release run: https://github.com/benparker1984/salon-max-platform/actions/runs/50652752466
Commit: `4ffdb84`; version 1.0, build 3; Xcode 26.2 / iOS 26.2 SDK. Archive checks
verified the app ID, build number, all orientations, icon catalogue and embedded
privacy manifest. Apple returned `Upload succeeded` and `EXPORT SUCCEEDED`.
The workflow pins Xcode rather than using the runner's older default SDK. Apple
currently warns that uploads will require the iOS 27 SDK from April 2027; update
the runner/Xcode pin and archive SDK assertion before that deadline.

Internal group: **Salon Max Internal Testing** (`dddba770-6628-4194-8e8f-2e1676f2a1a3`).
Automatic distribution is off. The processed build ID is
`e4fd20f1-c824-4f54-b12d-bec86202da29`. It is assigned to the group and carries
English (U.K.) beta testing notes; no tester invitation has been sent yet.
The current native app uses Apple's operating-system HTTPS/WebKit encryption
and no bundled custom encryption library. Its build declaration
`usesNonExemptEncryption` is false. Reassess if native dependencies change. Because
builds up to 5 omitted ITSAppUsesNonExemptEncryption, their declarations were
completed through App Store Connect. Future generated builds include the Boolean
NO key and the archive workflow verifies it is false before upload.
Reference: https://developer.apple.com/documentation/security/complying-with-encryption-export-regulations

Release preparation on 22 December 2026: build 5 is VALID and App Store eligible,
selected in the unpublished 1.0 draft and assigned to the internal TestFlight
group (IN_BETA_TESTING). English UK testing notes are saved. Listing metadata,
age rating, demo review credentials and QR attachment are saved. Free download
and UK initial availability are configured, with MANUAL release. Native
screenshots and App Privacy publication remain pending; do not submit until
those and the remaining physical-device checks are complete.

The 1024px opaque SM app icon is in Assets.xcassets, matching the portal's turquoise
lettering and navy background. It was generated with the built-in image tool from
the existing icon, then normalized to Apple's required dimensions. Generation
brief: preserve the existing SM lettering, spacing, colours and flat composition;
opaque square background, no rounded mask, extra text or objects.

Apple setup references:
- https://developer.apple.com/documentation/appstoreconnectapi/creating-api-keys-for-app-store-connect-api
- https://developer.apple.com/help/app-store-connect/manage-builds/upload-builds

### Remaining release checks

1. Verify each salon's legal contact and provider arrangements; enter the prepared
   privacy disclosures accurately in App Store Connect.
2. Review the supplied 1024px icon, Salon Max app name, description and support URLs.
3. The GitHub workflow handles Mac compilation, signing and upload. To build
   locally on a Mac, install a supported Xcode and XcodeGen; run `xcodegen generate`
   in `ios/` and open SalonMax.xcodeproj. Use the configured team and bundle ID.
4. Install through TestFlight on an iPhone. Check the flows below and record the
   tested device, iOS and build before wider distribution.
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

