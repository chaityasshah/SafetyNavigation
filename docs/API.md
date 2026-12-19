# HTTP API

The versioned API uses FastAPI and Pydantic. Same-origin production serves the application at `/`, `/map`, the checked data offer at `/data/`, and the API under `/api/v1`. Source-specific data credits and [full Foursquare NOTICE](../licenses/data/FOURSQUARE-NOTICE.txt) accompany the [database offer](../DATA_LICENSE.md).

| Endpoint | Purpose |
| --- | --- |
| GET /health | Readiness and loaded areas |
| GET /areas | Available pilot areas |
| GET /areas/{area_id} | Boundary, centre and area metadata |
| GET /areas/{area_id}/context | Context availability and attribution |
| GET /areas/{area_id}/map | Local map assets for existing pilot areas |
| GET /areas/{area_id}/places | Mapped local place inventory where available |
| POST /areas/{area_id}/place-search | Expanded area-wide search |
| GET /areas/{area_id}/place-access | Source-aware endpoint access |
| GET /areas/{area_id}/viewport | Bounded expanded geographical context |
| GET /areas/{area_id}/layers | Available environmental layers and legends |
| GET /areas/{area_id}/layers/{layer}.png | Environmental display rasters |
| GET /areas/{area_id}/segments/{layer} | Derived segment environmental context |
| GET /policies | Current comparison policies and evidence thresholds |
| POST /routes/compare | Exact shortest and qualifying walking alternatives |

The [OpenAPI specification](openapi.json) defines the typed requests and responses. Historic imagery schema fields remain optional for backward compatibility. The public snapshot exposes imagery as false and returns an explicit unavailable response for that optional segment layer.

The routing service retains exact shortest-distance correctness, bounded search, detour/overlap screening and the approved Pareto model. The API returns nullable verified illumination and separate mapped context. Stale and invalid inputs are handled explicitly. Route and search requests use bounded JSON bodies and no-store responses. The service never persists personal user journeys or sends endpoints to an external routing or geocoding provider. See [technical overview](TECHNICAL_OVERVIEW.md), [live contextual comparison](STAGE_E_LIVE_CONTEXT.md) and [deployment](DEPLOYMENT.md).
