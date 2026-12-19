# Data licence and public database offer

Review date 19 December 2026. Original application code is licensed under MIT by Chaitya Sapnesh Shah. Third-party geographic data, map-derived artwork and dependencies retain their source terms. The G6.1 public candidate and matching machine-readable offer are prepared locally for the owner's publication approval.

## Exact runtime sources

The G6.1 runtime has 55 payload files totaling 58,509,713 bytes plus a SHA-256 manifest. It is derived from the verified contact-minimized G5 snapshot. The original frozen inputs and private research data remain local. The [source attribution](ATTRIBUTION.md) covers maps, derived overlays and cinematic geography.

| Data and pinned source | Runtime form and licence | Conditions |
| --- | --- | --- |
| OSM old Vesu Overpass snapshot retrieved 2026-11-28 and the cached Vidyavihar snapshot | Overpass JSON, boundaries, processed graph, mapped places and address records. ODbL 1.0. | Contributor credit, ODbL notice and derivative offer. [OSM](https://www.openstreetmap.org/copyright) |
| OSM expanded Vesu Geofabrik Western Zone, replication 2026-11-26 21:21:01 UTC, pinned PBF SHA-256 in configuration | Selected elements, named-property refresh, nodes/edges, POIs and derived context. ODbL 1.0. | The public Geofabrik extract omits contributor-identifying edit-history fields. Retain source identities and full database-layer share-alike. [Geofabrik](https://download.geofabrik.de/asia/india/western-zone.html) |
| Overture Maps `2026-11-18.0`, retrieved 2026-11-30 | Places, fused entities and source lineage, derived buildings and empty address extract. Places have multiple upstream licences. | Preserve all applicable source notices, copyright and licence texts. [Pinned release](https://docs.overturemaps.org/blog/2026/11/18/release-notes/) and [official per-theme attribution](https://docs.overturemaps.org/attribution/). |
| Standalone Foursquare OS Places `places.datasets.places_os`, retrieved 2026-12-03; 6,294 records in owner export | Reconciled place additions and merges, retained source IDs. Apache 2.0. The original receipt has no Iceberg version identifier. | Preserve Apache 2.0, copyright notices, the complete current Foursquare NOTICE and prominent change disclosure. [Terms](https://docs.foursquare.com/data-products/docs/fsq-places-open-source) and [NOTICE](https://opensource.foursquare.com/places-notice-txt/). |
| AllThePlaces release `2026-11-21-13-32-33` | Three bounded retailer extracts. Receipt declares CC0 1.0. | Retain release provenance and credit. Overture confirms CC0 for AllThePlaces. The ATP site was unavailable during this review. [AllThePlaces project](https://github.com/alltheplaces/alltheplaces), [Overture source listing](https://docs.overturemaps.org/attribution/). |
| Google Open Buildings V3, May 2023 inference | Original local GeoJSON footprints, clipped and processed building polygons, associated contextual features. Dual CC BY 4.0 / ODbL. | Retain Google Research credit, data version, licence and clipping/processing disclosure. CC BY chosen for independent exports; Overture building theme uses ODbL with source credit. [Open Buildings licensing](https://sites.research.google/open-buildings/). |
| Dynamic World V1, May–October 2026 study exports | Land-cover probabilities, classifications, segment summaries and colorized rasters. CC BY 4.0. | Mandatory credit to Google, National Geographic Society and WRI, modified Copernicus Sentinel data notice, and changes. [Catalog terms](https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_DYNAMICWORLD_V1). |
| VIIRS DNB monthly V1 VCMCFG, September 2026 | Native-grid radiance and observation coverage, segment context and colorized raster. Public domain. | Credit the Earth Observation Group, Colorado School of Mines, preserve dates, native resolution and masks. [Catalog terms](https://developers.google.com/earth-engine/datasets/catalog/NOAA_VIIRS_DNB_MONTHLY_V1_VCMCFG). |
| Locally reviewed Reliance Market approach and Star Galaxy use/alias correction | Source-aware review record and config, public establishment identities only. | Owner approval for public sharing of the authored review texts. Preserve approximate access semantics and source acknowledgments. |
| Cinematic route exports and screenshots | Real F037/F115 geometries, graph, footprints, mapped venues and context with source terms. | These are produced works and data extracts. Keep credits and link the applicable database offer. Illustrated city is artistic; see [software and artwork notices](THIRD_PARTY_NOTICES.md). |

### Overture source-level reconciliation

The retained expanded raw Places rectangle has 17,659 rows. Source-array occurrences are 17,659 Overture, 15,345 Meta, 1,645 Microsoft, 407 Foursquare, 170 AllThePlaces, 65 DAC, 38 Uberall and 21 PinMeTo. Multiple assertions may occur on one row. Meta, Microsoft, DAC, Uberall and PinMeTo use CDLA Permissive 2.0, Foursquare uses Apache 2.0 and AllThePlaces uses CC0 1.0. Overture's source wrapper does not override upstream obligations.

The 39,278 retained Overture building rows contain Google Open Buildings (17,531), Microsoft ML Buildings (17,484) and OSM (4,263) source occurrences. The building theme is ODbL. Expanded Overture Address has zero rows. Original Vesu search has 322 entries and Vidyavihar 256; their normalized source tags include OSM, Meta, Microsoft, Foursquare and AllThePlaces with the same corresponding licences. These counts describe overlapping provider records and are distinct from the 5,483 named expanded inventory. [Overture attribution](https://docs.overturemaps.org/attribution/)

## Rights and database offer

The conservative release treatment is to apply ODbL 1.0 to the database rights in the OSM-derived, fused search and graph database. The independent environmental datasets remain separable under their own terms. The ODbL does not replace content-specific copyright and attribution notices. CDLA Permissive 2.0 permits modified data sharing with its full text, Apache 2.0 requires its terms/notice and change markings, and CC BY 4.0 requires attribution, licence and changes. No incompatible upstream licence was identified among the actual listed provider assertions. Optional Mapillary-derived coverage and the owner's non-runtime sample summaries are excluded from the public runtime and offer. The included visual assets and authored reviews are documented in [artwork provenance](docs/ARTWORK_PROVENANCE.md).

Under ODbL §§4.3, 4.4 and 4.6, public use of a derivative database or a produced work from one calls for credit, share-alike for the derivative and a machine-readable copy of the entire derivative or an alteration file/method including all added contents. Internet distribution of that offer must be free. A tile screenshot or a link to original OSM alone is insufficient for the fused outputs. [ODbL full terms](licenses/data/ODbL-1.0.txt)

## Machine-readable offer and privacy modifications

The public release data archive is named **safetynavigation-data.zip**. It includes the exact 55-file public runtime, the effective expanded named-place FeatureCollection, both genuine route geometry exports, source receipts, modification disclosures, licence texts and a checksum manifest. The local application serves the archive at its data and licences page (`/data/`) with the actual SHA-256. The deployment package includes the same archive bytes. The published archive must be freely accessible and carry the included notices. The approved archive is available through the [public data download](https://github.com/chaityasshah/SafetyNavigation/releases/download/v1.0.0-beta/safetynavigation-data.zip) with the matching [SHA-256 release manifest](https://github.com/chaityasshah/SafetyNavigation/releases/download/v1.0.0-beta/release-manifest.json) and [prerelease notes](https://github.com/chaityasshah/SafetyNavigation/releases/tag/v1.0.0-beta).

The original private G4 data contained upstream contact columns. The G5 copy removed 47,059 populated Overture contact attributes, 160 OSM contact-tag occurrences and five embedded contact strings. G6.1 removed another 15 contact-like unprefixed mobile-number tokens from 13 raw address rows. The retained name, geometry, category and source records are unchanged. Six effective address strings have contact-only deletions. Because the inventory checksum includes address text, its public value differs intentionally from the frozen evaluation digest. The copied Foursquare match plan has its minimized baseline checksum recomputed with all integration actions unchanged.

| Identity | Value |
| --- | --- |
| Named locations | 5,483 |
| Eligible mapped venue inputs | 3,075 |
| Graph SHA-256 | 80a9efc222cf129f33bb531a1b1b9a94580f5d5aaeef1175335706416938f014 |
| Frozen inventory SHA-256 | e743dccb76fc609cbf1d2d0aa71fdd3106918c5030168292aec8bee55bf877a4 |
| Public minimized inventory SHA-256 | 7b3334dafc112ee5ef3e73379a7b2e0f526444071d8d8f6327453744a666990a |

The two optional historical imagery coverage files are excluded, and no imagery-derived data is distributed. All three pilots expose imagery as unavailable. The 22,975-node, 51,280-directed-edge walking graph is unchanged. The ordinary runtime reproduced the archived shortest distances and route choices. A separate comparison of the previous and public runtime returned identical complete comparison payloads for 11 public probes, including Vidyavihar.

Mapped property names, public source identifiers and address components are retained for navigation and provenance. The conservative contact removal is documented in the machine-readable alterations receipt. It may leave a less complete address text. No additional restrictions are placed on ODbL reuse. The scope of third-party content rights remains separately defined by the applicable licences. The original private archive and optional imagery data remain outside the public release.

## Included texts and exclusions

[ODbL 1.0](licenses/data/ODbL-1.0.txt), [Apache 2.0](licenses/data/Apache-2.0.txt), [CDLA Permissive 2.0](licenses/data/CDLA-Permissive-2.0.txt), [CC BY 4.0](licenses/data/CC-BY-4.0.txt), [CC0 1.0](licenses/data/CC0-1.0.txt) and [Foursquare full NOTICE](licenses/data/FOURSQUARE-NOTICE.txt).

GujRERA project exports, Geoapify and Nominatim result caches, raw Mapillary media or credentials, private fieldwork, original development reference material and personal route records stay outside the proposed publication packages. No commercial mapping-provider rights are assumed. The [release clearance](docs/STAGE_G6_1_RELEASE_CLEARANCE.md) documents the final verification and remaining owner decisions.
