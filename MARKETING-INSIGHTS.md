# Marketing Insights

Open Marketing Insights in the Pi or cloud back office using the salon owner login.
Both locations use the same tenant-scoped cloud view. It is independent of the Pi
being online, but the page warns that offline tills may have newer activity.

The default is customers who used up their minutes at least 30 days ago without a
later recorded paid course. Change the period (7–365 days) or low-minute threshold
(1–120). Other groups show inactive customers, unused minutes with no recent visit,
low balances, unknown run-out dates, no recorded visits, and repeat visitors.
The table shows account number, current minutes, last paid course, confirmed zero
date, last known visit, and separate current email/SMS marketing eligibility.
Counts apply to the whole group; the table is paginated in blocks of 50.

The used-up clock starts at a confirmed `minutes_redeemed` ledger entry reaching
zero from a positive balance. Pending reservations, staff deductions, cancelled
reservations and unknown starting dates are not treated as confirmed run-outs.
Positive credits restart the balance episode. Paid app orders and paid till course
ledger entries update the purchase date; unpaid requests and management credits
are not paid purchases. If a later purchase exists without enough consumption
history to explain the current zero balance, the run-out date is unknown.

Last visits use matched tanning events and confirmed course-use records. Matching
prefers a valid customer public ID, then an unambiguous account/customer number,
then a matching legacy identity; it never guesses between duplicate numbers.
Unmatched/future/invalid histories are not assigned to another customer. No recorded
visit means missing synced visit history, not proof the customer never attended.
Missing minute snapshots are shown as not synced, rather than classed as zero.
Archived and erasure-requested customers are excluded. No health-based targeting
or new inferred customer attributes are stored.

Create a campaign for a group opens the existing composer with that audience and
thresholds selected; opening or previewing sends nothing. Owners review the group
and current eligible counts before composing and explicitly queueing a campaign.
Only current channel-specific consent matching the customer's present destination
qualifies. The dispatcher rechecks membership, consent, active account and business
status before each delivery, suppressing a lapsed-customer message if the account
has since been replenished. The per-message audience rule is stored in
`web_marketing_audiences`, linked to the existing outbox with delete cascade, and
is included in the existing full database backup. No campaign has been sent as
part of installation; tests use synthetic customers and a mocked delivery function.
