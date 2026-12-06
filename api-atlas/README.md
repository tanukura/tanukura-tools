# API Atlas (`api-atlas`)

FastAPI external API capability scanner (OpenAPI 3.0/3.1, Swagger 2.0, OAuth/OIDC RFC 8414, and MCP Streamable HTTP), upstream drift detector, and lossless schema-validated payload translator for the **Tanukura · Bento** ecosystem.

## Quick Start

```bash
api-atlas scan https://api.example.com --name example --json
api-atlas list
api-atlas show example
api-atlas serve --port 8776
```

Also exposed across Tanukura via `/t api`, Bento Hub `:8760/api/hub/atlas/*`, and `tanukura-mcp` (`bento://atlas/apis`, `tanukura_bento_loadout(action="api_scan"|"api_list")`).
