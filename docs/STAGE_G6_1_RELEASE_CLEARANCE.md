# Stage G6.1 — final public release clearance

## Current decision

The owner approved the MIT licence for original application code with copyright holder Chaitya Sapnesh Shah, confirmed the Claude-generated illustration provenance, and authorized the preparation of a clean public repository and a minimized runtime. The original local development history, frozen Stage F evaluation and private research datasets are retained. All artifacts in this checkpoint remain local pending explicit publication authorization.

## Final public runtime and privacy

The public runtime is derived from the checked G5 contact-minimized snapshot. No geography was acquired. The two Mapillary-derived coverage files were omitted, and non-runtime owner sample summaries were removed from the copied remote-sensing configuration. No imagery assets, capture identifiers, credentials or derived coverage records are in the intended public runtime or data offer. The private research configuration and dataset remain intact.

| Verification | Result |
| --- | --- |
| Runtime payload | 55 files, 58,509,713 bytes |
| Named searchable locations | 5,483 |
| Full effective search features | 5,484 |
| Context-eligible mapped venues | 3,075 |
| Walking graph nodes / directed edges | 22,975 / 51,280 |
| Graph SHA-256 | 80a9efc222cf129f33bb531a1b1b9a94580f5d5aaeef1175335706416938f014 |
| Frozen Stage F inventory SHA-256 | e743dccb76fc609cbf1d2d0aa71fdd3106918c5030168292aec8bee55bf877a4 |
| Public inventory SHA-256 | 7b3334dafc112ee5ef3e73379a7b2e0f526444071d8d8f6327453744a666990a |

G5 removed 47,059 populated upstream contact fields, 160 contact-tag occurrences and five embedded address contact strings from copies. The final G6 residual check identified and conservatively removed another 15 contact-like 10-digit strings within 13 raw Overture freeform address rows. The effective inventory differs from the frozen one in only six address texts, with the direct contact substrings deleted. The Foursquare plan's copied baseline digest was recomputed, and all matching/addition actions remained identical. Names, IDs, coordinates, categories, aliases, provenance, hours and contextual eligibility remained identical. The ordinary unpatched backend loader verified the edited copy. The original graph and Stage F source files remained unchanged.

A complete scan of the 55 payload files and structured Parquet text fields found no recognized credential, email, +91 international phone or local user path patterns. Targeted checks of raw Overture address text and effective addresses found zero remaining contact-like mobile-number patterns under the documented regex. This is a pattern and source-provenance review. The public dataset necessarily contains public mapped property names, addresses and source identifiers, and the owner should ratify that release scope. The six redactions are deliberate privacy modifications to the published data, and the unchanged original inventory hash remains the basis of the archived evaluation.

## Scope of licences and artwork

- [LICENSE](../LICENSE) contains the approved MIT text and explicit scope separating original software from third-party data, fonts, libraries and artwork.
- [DATA_LICENSE.md](../DATA_LICENSE.md) records the exact source-specific terms, current ODbL database offer and intentional modifications. OSM-derived database rights remain subject to ODbL, while independent environmental data and upstream content retain their applicable terms. The full licence texts, Foursquare NOTICE and source credits accompany the offer.
- [Artwork provenance](ARTWORK_PROVENANCE.md) documents the four approved WebP files and exact checksums. The owner confirmed that Claude produced the original procedural HTML/SVG artwork from the project's own prompts. Inspection found empty optional image slots, no external image URL or base64 visual payload and only the documented library, font and SVG hosts. Anthropic consumer and commercial output-rights provisions were reviewed. No separately sourced third-party illustration was identified. The original handoff and unused legacy artwork are excluded from the public source and compiled public package.
- The owner-authored Reliance Market road-approach and Star Galaxy use/alias review records refer to public establishments and source IDs. They retain the original approximate access and evidence limitations. Confirm publication of those authored review texts as part of the data offer.

The runtime application now contains an accessible data and licences link in its existing map attribution and homepage credits. No cinematic assets, motion timeline, layout or routing mathematics were changed. The same-origin data page exposes the data download, its actual SHA-256, applicable full source notices and licence files. There is no fabricated remote URL.

## Public package

The source package and matching public deployment and machine-readable data offer are prepared from the verified G6.1 candidate. They contain applicable licence texts, attribution and SHA-256 manifests. The local private development history and acquisition reviews are excluded. The data archive is named `safetynavigation-data.zip` and the application links to its actual download and checksum. The public Release URL awaits the authorized publication.

## Verified application behavior

- The public backend loads expanded Vesu, original Vesu and Vidyavihar. On the verified public runtime all three report four satellite raster overlays and historical imagery unavailable. Requests for the imagery layer return 404. The public download returned the exact prepared SHA-256 over live HTTP.
- Three archived 30% cap routes F037, F111 and F115 reproduced shortest distances 1,522.573720 m, 1,563.760150 m and 1,449.950452 m. In a separate parity run all three pairs were tested at 10%, 20% and 30% detour, together with original Vesu and Vidyavihar journeys. All 11 complete comparison payloads matched the previous runtime exactly, including displayed options and illumination abstention. The Vidyavihar imagery availability changed from true to false without affecting routing.
- Full backend suite: 201 passed, one optional osmium test skipped, existing Starlette deprecation warning. Ruff, uv offline lock check, ESLint, TypeScript and production build passed. The known lazy MapLibre chunk warning remains.
- Twelve focused browser regressions were exercised on the public preview. Eleven passed on the first run. The eastern public-junction route returned the correct comparison but timed out while waiting for the MapLibre render marker on the software-rendered browser. Its isolated retry passed. The data-offer link, expanded default, responsive layout, environmental layers, disabled historical imagery and western/eastern route cases were verified.
- The original Stage F benchmark and its 378 archived result records are preserved. The separate public digest differs only for address privacy changes. The existing frozen evaluation is retained without tuning or replacement.

## Remaining owner confirmations and launch checks

1. Approve publishing this specific clean source snapshot and the corresponding ODbL database offer, including the two authored review records and residual public address/name scope.
2. Select the GitHub owner/account and hosting provider, then approve creation and upload. The data page already has a real local archive download link. The GitHub Release URL must be verified when it exists.
3. Build and run Docker on a supported host, record actual base images and Linux dependency notices, apply HTTPS, public limits and privacy-aware logging, and verify the chosen host's performance. No remote actions have been taken.

The optional Mapillary account terms no longer block this public candidate because its data are excluded. The artwork inspection and applicable Claude terms review identified no separately sourced visual asset requiring additional permission. Actual public publication and hosting are reserved for the next authorized step.
