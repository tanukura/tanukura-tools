"""API Atlas (`api-atlas`): External API capability scanner, drift detector & lossless translator."""

from .app import DEFAULT_ATLAS_PORT, create_app, create_atlas_router
from .scanner import (
    ATLAS_SCHEMA_VERSION,
    AtlasError,
    RemoteApiAtlas,
    RemoteOperation,
    default_atlas_dir,
    delete_atlas,
    diff_atlases,
    list_atlases,
    load_atlas,
    normalize_api_id,
    parse_openapi_document,
    save_atlas,
    scan_remote_api,
    validate_target_url,
)
from .translator import (
    BRIDGE_ENVELOPE_SCHEMA,
    CANONICAL_TARGET_SCHEMAS,
    invoke_operation,
    translate_payload,
    validate_against_schema,
)

__all__ = [
    "ATLAS_SCHEMA_VERSION",
    "BRIDGE_ENVELOPE_SCHEMA",
    "CANONICAL_TARGET_SCHEMAS",
    "DEFAULT_ATLAS_PORT",
    "AtlasError",
    "RemoteApiAtlas",
    "RemoteOperation",
    "create_app",
    "create_atlas_router",
    "default_atlas_dir",
    "delete_atlas",
    "diff_atlases",
    "invoke_operation",
    "list_atlases",
    "load_atlas",
    "normalize_api_id",
    "parse_openapi_document",
    "save_atlas",
    "scan_remote_api",
    "translate_payload",
    "validate_against_schema",
    "validate_target_url",
]
