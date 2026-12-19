# Third-party notices

The approved MIT licence applies to original application code that Chaitya Sapnesh Shah has the right to license. Third-party libraries and data retain their own terms.

## Exact locked dependencies

The [Python notices](licenses/software/PYTHON-NOTICES.txt) bundle contains complete installed licence and notice files for 30 production Python distributions. The [frontend notices](licenses/software/FRONTEND-NOTICES.txt) bundle contains the notices for 36 non-development npm package entries, including nested versions. The [version and notice inventory](licenses/software/manifest.json) records the installed package versions and notice filenames. The release collector reads the uv and npm lockfiles and installed distributions.

Key licences include MIT (React, FastAPI, Pydantic), BSD family (MapLibre GL JS, GeoPandas, NetworkX, Shapely, Uvicorn), Apache 2.0 (PyArrow), MPL 2.0 (certifi), ISC (Lucide), and their recorded transitive dependency and bundled component terms. Platform-specific binary wheels may include additional library terms, such as GEOS, GDAL, PROJ, NumPy and Arrow notices. The local bundle preserves the installed Windows notices. A Linux image must retain its actual installed wheel and base image licence files and regenerate the dependency notice inventory if versions or binaries differ.

GSAP 3.12.5 and ScrollTrigger declare the GreenSock standard no-charge licence. Their copyright header is retained in the notices and bundled library. Current official terms permit use in a site or application such as this and preserve proprietary notices. The terms restrict certain competing animation-builder products. Use remains subject to the terms applicable to the installed version. [GSAP licence](https://gsap.com/standard-license/)

Inter, Plus Jakarta Sans, Instrument Serif and Bricolage Grotesque use SIL Open Font License 1.1. Their Fontsource-distributed copyright and OFL texts appear in the frontend notice bundle. The murmurhash-js MIT text is reproduced from its installed README.

## Illustrations and geographic exports

The four final illustrated WebPs derive from the owner-confirmed Claude-generated SVG prototype and preserve the approved bytes. The inspected prototype has empty external image slots and no third-party artwork URLs. Applicable Anthropic output-rights terms and the four asset checksums are documented in [artwork provenance](docs/ARTWORK_PROVENANCE.md). The original handoff and unused legacy artwork stay in the private development repository. The illustrations are AI-assisted and excluded from the blanket MIT grant.

The cinematic atlas and actual map screenshots use OSM, Overture, Foursquare, AllThePlaces and environmental data. The geographic contents retain their source-specific terms and ODbL database offer.

## Dataset notices

The complete [Foursquare NOTICE](licenses/data/FOURSQUARE-NOTICE.txt) and [applicable data licence texts](DATA_LICENSE.md#included-texts-and-exclusions) accompany release archives. The [attribution statement](ATTRIBUTION.md) lists the required provider and environmental credits. The public data page provides the machine-readable archive, actual checksum and applicable notices.
