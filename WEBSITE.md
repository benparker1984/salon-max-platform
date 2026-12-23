# Public website

The root homepage renders website.html without querying customer or salon data. Existing /platform, /platform-login, /salon/ and all tenant account routes remain unchanged. Public homepage login links are platform management access only; customer access is through each salon’s own QR, invitation or app. No external analytics, fonts or marketing cookies are introduced.

Demo/contact links open the visitor's email app addressed to salonmaxcontrols@gmail.com. The page explicitly explains this; it does not pretend a web form has delivered an enquiry. No new customer-data collection endpoint is introduced.

Images: K7 and tower artwork supplied by the owner from matty windows; customer app is a real native screenshot of the isolated synthetic Apple review account. K9S product imagery is from KBL's public marketing library at https://media.kbl.de/europe-rest-of-world/aktuelle-solarien-und-collarien/k9s-serie/ (03-k9s-silver-infinite-hybrid-34front-korr.png). WebP copies are compressed for delivery. Product images are illustrative and do not assert manufacturer endorsement or a verified installation for every bed.

T-Max wording requires a per-installation interface check; no claim that all T-Max integrations are tested. Customer app copy states Apple review is pending; no premature App Store badge. No invented prices, testimonials or customer counts.

Hero update: real synthetic-account phone screen and an AI-generated illustrative till product image (not a photograph of supplied hardware). Public copy uses custom-built Salon Max hardware and owner-supplied 20+ years tanning experience; underlying computer model is not advertised. Queue marketing reflects native session, wait/cooldown and emergency relay-stop controls, qualified by installed configuration.

## Real software screenshots

The screenshot gallery uses the actual native SunbedBoardPage and independent/dashboard.html template, rendered in isolated capture harnesses with synthetic demo fixtures. No live database, uploaded bed artwork or GPIO calls are used. Neutral type placeholders replace bed pictures through empty demo image paths. Scripts are in scripts/capture_website_till.py and capture_website_backoffice.py; local-only capture dependencies are PySide6 Essentials, Addons and WebEngine. Do not install these into the production web runtime. Full-size PNGs are linked from the gallery.

## Search visibility

The homepage has its own tanning-software title/description, canonical URL and Organization/WebSite/SoftwareApplication JSON-LD. /sitemap.xml lists only the three public information pages. /robots.txt advertises the sitemap while leaving login URLs crawlable so crawlers can read noindex. Private application, account, API and platform responses use X-Robots-Tag: noindex, nofollow; the platform login also has a meta noindex fallback. Search engines choose final snippets and need to recrawl to replace the old login result. No rankings or instant indexing are promised.
