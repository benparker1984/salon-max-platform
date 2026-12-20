# Salon Max iPhone beta

Install Apple's TestFlight app on the iPhone and accept the Salon Max invitation
using the invited Apple ID. An uploaded build is not installable until Apple has
processed it and it has been assigned to the tester's group.

On first setup, scan the business QR from Back office → Business Settings →
Customer app QR code, or enter `biz_ultra_violet_2` for the existing test salon.
The app retains that business and no longer offers a salon switcher or directory.
Use an existing synthetic customer login or a salon invitation. The Apple ID used
for TestFlight is separate from the customer's Salon Max login.

For the first device check:

1. Sign in and compare the customer's details and minutes against back office.
2. Change a harmless test profile detail in back office and verify it updates in
   the app. Restore the detail and check that change too.
3. Request a course using pay at salon. Verify it remains unpaid and credits no
   minutes until staff confirms payment. Confirm once and compare app, back
   office and till; a repeated confirmation must not credit twice.
4. Check course names/prices, visit history, support and privacy links, larger
   text, landscape layout, background privacy screen and sign-out.
5. Turn off connectivity, refresh, reconnect and retry. A failed request must not
   invent a zero balance or create duplicate purchases.
6. Test deletion only with a disposable synthetic account. Confirm the access
   revocation and privacy workflow in the privacy operations runbook.
7. Scan the current salon's QR with the Camera app and open the link. With this
   build installed it should open Salon Max for that business; without the app,
   the same HTTPS link opens only that business's customer sign-in in Safari.
8. Scan another synthetic business's QR after setup. The app must keep the
   original salon, show the boundary message and retain the original minutes.
9. Sign in as two synthetic customers of the same business in separate browsers.
   Each must see only their own details, minutes, history and orders.

Automated server isolation tests use two disposable businesses with identical
account numbers, owner/customer login names and course IDs. They verify reads,
profile writes, purchases, minute reservations, device headers, owner controls
and QR destinations. The Mac workflows compile and run `SalonScope` navigation
tests before the full iPhone build. Actual Camera/iOS universal-link routing still
requires the device checks above after installing the new TestFlight build.

Online card payments are not advertised as enabled in this beta. Record the
iPhone model, iOS version, app build and any failed step before a wider rollout.
