# Course-use notifications: 1.0.3 TestFlight preparation

Build 11 / version 1.0.2 must remain selected in its existing App Store review.
This source is version 1.0.3. Uploading a later TestFlight build must not change
the selected App Store build, cancel review, create a public release or publish
privacy-label changes for build 11.

## Trigger and privacy

The server reads new `minutes_redeemed` ledger entries with a negative delta.
Pending reservations, cancelled requests, purchases and manual adjustments do
not trigger an alert. Notification code never writes financial or minute data.
The timestamp is the recorded deduction time in Europe/London, not an assertion
that the bed has started. Offline sync can delay delivery. Mixed payments report
only the number of course minutes actually deducted.

Customer notification consent is in `course_push_settings`, independent of
email/SMS marketing preferences. Permission is requested only after tapping
Enable on Course-use notifications. Declining permission does not block the app.
Tokens are encrypted with a key derived from the hosted application secret.
An installation/token has one authenticated customer binding. Sign-out revokes
that installation; changed passwords, disabled accounts and erasure prevent
delivery. Deletion scrubs notification settings, jobs and tokens. Alerts contain
no customer name, account number, staff name or payment details. iOS controls
lock-screen previews. Taps permit only that salon's authenticated history page.

## Rollout and provider setup

`SALONMAX_COURSE_PUSH_MODE` defaults to `test`. In that mode, no customer can
receive alerts unless explicitly present in `course_push_tests`. The owner-only
test action is limited to account 1004, TILLQR DISPOSABLE, requires explicit
confirmation, and creates a labelled synthetic 9-minute alert without a sale,
deduction or balance adjustment. Never enable `live` during the disposable test.

Enable Push Notifications on the existing `uk.co.salonmax.portal` App ID.
Create a dedicated, production, topic-specific APNs key for that bundle only.
Store its private key encrypted in the hosted service, never in the repository,
logs, app or till. Required variables:

- `SALONMAX_APNS_PRIVATE_KEY`: Apple .p8 private key.
- `SALONMAX_APNS_KEY_ID`: that APNs key's identifier.
- `SALONMAX_APNS_TEAM_ID`: `5VD2FMV94M`.

TestFlight uses the production APNs environment. Development/simulator APNs
registrations use sandbox; they require suitable sandbox credentials before a
real sandbox delivery test. The production test must use a Release/TestFlight
build and the production key. The existing App Store Connect signing key is
not an APNs key and must not be reused as one.

The existing hosted worker dispatches alerts with per-job/installation claims.
Provider acceptance does not prove display on the handset. Timeouts and provider
failures need review and are not blindly retried. Invalid APNs tokens are removed.
Historic ledger rows are excluded by the initial ledger baseline. Expired jobs
do not send; new sign-ins/registrations cannot replay an older alert.

## Physical test (still requires Apple configuration and new installation)

1. Complete unsigned Mac compilation and signed TestFlight upload of 1.0.3.
2. Leave version 1.0.2/build 11 Waiting for Review, with automatic release unchanged.
3. Install the new TestFlight build. Sign into disposable account 1004 only.
4. Open Course-use notifications, tap Enable and allow iPhone notifications.
5. In the back-office disposable record, confirm a registered device. Send the
   synthetic test using its dedicated button. Do not sell a session or edit minutes.
6. Verify foreground and locked/background banners, timestamp and history tap.
7. Turn course alerts off; verify a queued/synthetic alert cannot send. Marketing
   settings must remain unchanged throughout. Check sign-out and relinking safety.
8. Confirm account 1004 remains at 120 minutes and all other balances are unchanged.

The source privacy manifest adds account-linked Device ID for app functionality.
Review the future 1.0.3 public privacy label before public release, without
altering build 11's submission during this work.
