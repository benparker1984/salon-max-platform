# App Store privacy disclosure preparation

Use this as the source-code inventory for the final App Store Connect answers,
not as an assertion that the app collects no data. Recheck the signed binary,
live provider configuration and provider practices before submission.

| Data handled by the customer app | Disclosure preparation | Purpose/linkage |
| --- | --- | --- |
| First/last name, email, telephone, postal address | Contact Info: each applicable type | App functionality, linked to account; marketing only with consent |
| Account/customer ID, login identifier | Identifiers: User ID | App functionality, linked to account |
| Courses, purchases and minute ledger | Purchases: Purchase History; review Other Financial Info for account balances | App functionality, linked to account |
| Date of birth | Other Data Types; check current App Store Connect categories | Age checks/account functionality, linked to account |
| Tanning visit dates/durations | Other Usage Data; review Health category if deployment adds health/medical information | Service history/account functionality, linked to account |
| Support request content | Customer Support, where retained | Support/app functionality, linked where applicable |
| Network/security logs and failures | Review provider diagnostics and identifiers actually retained | Security/functionality; do not assume provider logs are anonymous |

The salon's marketing insights use names, account IDs, contact channels, course
minute balances, purchase dates and visit history to identify relevant audiences.
Declare first-party Advertising or Marketing for the applicable name, email,
phone, identifier, purchase-history and service-usage categories, alongside App
Functionality. This is not cross-company advertising tracking. Promotional
delivery remains consent-gated. The source privacy manifest now reflects these
purposes; a new signed build is needed to distribute the updated manifest.

No advertising SDK, advertising ID access, cross-company advertising tracking,
HealthKit, camera, microphone, contacts or location permission has been added to
the current Swift source. No permission usage strings should be invented for
features that are not present. Reassess when adding a QR camera or new SDK.
UserDefaults stores the selected salon code. PrivacyInfo.xcprivacy declares the
CA92.1 reason for that use and the known collected-data categories above. Verify
the built app's aggregated privacy report on the selected Xcode SDK, including
any subsequently added libraries and provider diagnostics.

Ultra Violet has enabled and tested live Stripe checkout; payment availability
is configured separately for every salon. The isolated Apple demo uses pay at
salon. Stripe receives payment information through its external checkout;
orders, amount, status and purchase history remain in Salon Max. Resend handles
transactional account/reset emails using the verified mail.salonmax.co.uk
domain, with replies directed to salonmaxcontrols@gmail.com. Include actual
provider processing and retained delivery/security logs in the final inventory.

Privacy policy URL: https://www.salonmax.co.uk/salon/privacy
Support URL: https://www.salonmax.co.uk/salon/support
Customer deletion: Overview → Delete online account → Account and personal
details across the salon. Rename/review labels with the final native navigation.

On-device release checks must cover account creation/reset, full deletion,
marketing withdrawal, private status receipt, back-navigation after sign-out or
deletion, WebKit data clearing and app-switcher privacy overlay. The iOS changes
compile successfully on the GitHub macOS runner. Physical-iPhone checks remain
outstanding and must be completed through the signed TestFlight build.
