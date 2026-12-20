# Salon Max iPhone beta

Install Apple's TestFlight app on the iPhone and accept the Salon Max invitation
using the invited Apple ID. An uploaded build is not installable until Apple has
processed it and it has been assigned to the tester's group.

Choose salon code `biz_ultra_violet_2` for the existing Ultra Violet 2 test salon.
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

Online card payments are not advertised as enabled in this beta. Record the
iPhone model, iOS version, app build and any failed step before a wider rollout.
