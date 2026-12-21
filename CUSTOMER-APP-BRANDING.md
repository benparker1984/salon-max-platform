# Customer app branding and promotions

Open Business Settings → Customer App Branding & Promotions in either back office.
Only the business's hosted owner login can edit or preview these settings. Both
locations open the same canonical editor, which works independently of the Pi.

Upload a business logo and optional cover image, choose three colours and enter a
tagline/welcome message. Images must be PNG, JPEG or WebP, at most 2 MB each, and
suitable for public display. Without an app-specific logo, the existing shared
salon logo is used. Before any app settings are saved, colours inherit the shared
till palette. Once saved, these app colours are independent of till appearance.
Text chooses black or white for contrast; owners cannot inject HTML or CSS.

The editor includes a preview of the saved appearance without customer details or
balances. Choose a featured course and optionally publish up to three promotion
cards, with individual on/off controls, copy, button labels, course destinations
and optional start/end dates. Dates are inclusive and use UTC. Disabled, expired,
future and retired-course cards are omitted. Featured and promoted course prices
and minutes are read from the current business catalogue. Promotion copy does not
change pricing: set any actual sale price under Packages first.

Each card can also contain its own PNG/JPEG/WebP artwork (up to 2 MB). Poster
images retain their full aspect ratio and are never cropped. Artwork-only display
removes the extra title, message and price block; provide a descriptive alternative
text for screen readers. Enable display-only to remove all links/buttons, or let
customers tap the artwork to open the salon's course catalogue/selected course.
Replace or remove individual images without changing other cards. Export PDF or
Canva artwork to PNG/JPEG before uploading. Existing images survive text-only saves.
Unpublished/scheduled artwork is available to its owner for editing; public image
requests are allowed only while the card is eligible for customer display. Poster
responses are not cached, so later requests respect disabling or expiration.

Cards appear on customer overview and top-up pages. Buttons only open that
business's course catalogue; they cannot send customers to another salon or an
external checkout. Publishing sends no email, SMS or push notifications and
creates no payment, order, minute credit, tracking profile or advertising spend.

Records are stored in `customer_app_branding`, keyed by business, with image bytes
in the existing tenant-scoped `shared_assets`. The full database backup includes
both tables. Revision checks reject stale edits from other windows. Public image
URLs only serve the current business's referenced branding images.

This is a web-content update inside the existing iPhone build 4. Refresh the app
once after deployment to load the new stylesheet. Later colours, logos, messages
and promotions refresh with the existing account feed, normally every 15 seconds;
active customer edits continue to be preserved. The shared Salon Max app icon and
native navigation bar keep their platform identity.
