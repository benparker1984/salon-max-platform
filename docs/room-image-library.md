# Room image library

Sunbed Settings filters reusable pictures by manufacturer and model. Uploads are resized to WebP, stripped of metadata, and saved privately per salon. Contributions require explicit permission for reuse by all salons and platform-owner approval. Approval never shares customer or business records. Withdrawal removes future shared access; rooms that already saved a copy retain their assigned picture.

The initial catalogue includes the three distinct pictures supplied by the owner (K7, 7900 Alpha Deluxe and smartSun tower), the existing K9S website asset, and 28 selected manufacturer product photographs from https://media.kbl.de/europe-rest-of-world/ . The two supplied URLs were identical. The tracked `static/bed-library/kbl-catalogue.json` records the exact page, source image, filename and original checksum for each manufacturer download. Product views were selected instead of logos, adverts, lifestyle photos, brochures or component close-ups. The filenames identify variants; models are never inferred from an unrelated series image.

Manufacturer source attribution identifies the supplier of the downloaded promotional assets; it does not imply an exclusive licence or endorsement. Source files are optimised copies for this software's room picker and retain the original product appearance. The catalogue is curated and versioned, not a runtime crawler. Platform review is at `/platform/room-image-library`; a salon's own collection is at `/salon/<tenant>/room-library`.

Pi uploads use the device's existing paired tenant credentials. Failed uploads remain in the local durable outbox and retry when Sunbed Settings is opened. No native-till restart is needed for this web UI installation.


Ergoline additions: 20 selectable entries covering 19 manufacturer models, sourced from the official Ergoline product pages at https://ergoline.de/en/products/ . `static/bed-library/ergoline-catalogue.json` retains the source page, image URL, filename and original checksum. Vitality UV and Hybrid size variants use the manufacturer's explicitly shared 50 / 46 family overview and are labelled as family views. Current verified models have pictures; no different-model picture is substituted for unverified older units. The picker and server validate both manufacturer and model for every built-in selection.
