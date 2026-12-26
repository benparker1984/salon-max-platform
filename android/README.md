# Android customer app — first test build

This native Android WebView client uses the same HTTPS customer portal and backend as iOS. There is no customer-data migration or separate Android balance. Existing salon codes, invitations and logins remain valid. A fresh installation needs a customer to sign in again.

Implemented: verified salon-code binding, permanent single-business selection, restricted same-salon navigation, branded customer portal, account/minutes/history/orders, course checkout in external browser, personal QR card, email links, profile/consent controls, password reset and deletion portal flows, retry screen, back/refresh, adaptive insets and TalkBack-native setup controls. Screenshots and recents capture are blocked using FLAG_SECURE. No camera, location, contacts or storage permission is requested; use the phone Camera app for the business QR.

Build: JDK 17, Gradle 8.13, Android SDK 36. In android/: `gradle :app:assembleDebug :app:bundleRelease :app:lintDebug`. The Android workflow builds a debug APK and unsigned release AAB; neither is published. Debug signing keys are disposable CI keys and are not a production update identity. Release signing / Play App Signing must be configured separately; never commit keys.

Release gates still open:
- Physical Android phone and emulator checks: TalkBack, larger text, rotation/keyboard, background privacy, offline/reconnect, own-salon QR, invitation, login/logout, reset email return, deletion on a disposable account, course catalogue, cancelled/sandbox checkout and balance sync. Never use real customer minutes for these tests.
- Server business/customer isolation suite plus Android boundary tests.
- Add `.well-known/assetlinks.json` using the final Play app-signing SHA-256 fingerprint for `uk.co.salonmax.customer`. No placeholder fingerprint is deployed. Until verification, camera QR URLs may open the browser; entering the salon code works. Verify app links on a device after signing.
- Confirm final application ID before first Play upload; configure stable upload signing and store backups securely.
- Google Play business registration, verification and fee; developer distribution agreement is the account owner's approval step.
- Store listing, actual Android screenshots, content rating, data safety, privacy and account deletion URL, demo reviewer credentials and internal/closed testing. Do not copy Apple disclosures without checking Android behavior and backend processing.

Use Ultra Violet code `biz_ultra_violet_2` only with an authorised test account. A foreign business QR must not switch an existing installation. Customer QR is an account identifier, not an authorisation to spend minutes or start a bed.
