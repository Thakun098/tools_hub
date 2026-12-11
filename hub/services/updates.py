"""Hub remote release catalog check, manifest validation, and compatibility classification."""

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import PurePosixPath
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urljoin, urlsplit
import uuid
import zipfile

import requests

from hub.plugin_install import PluginInstallError, WINDOWS_DEVICE_NAME, install_plugin_archive
from hub.plugin_loader import PLUGIN_ADAPTER_VERSION, PLUGIN_ID_RE
from hub.version import HUB_VERSION

log = logging.getLogger("hub")

ALLOWED_RELEASE_BASE_URL = "https://github.com/Thakun098/tools_hub/releases/download/"
ALLOWED_RELEASE_NOTES_BASE_URL = "https://github.com/Thakun098/tools_hub/releases/"
DEFAULT_MANIFEST_URL = f"{ALLOWED_RELEASE_BASE_URL}catalog/release-manifest.json"
SUPPORTED_MANIFEST_SCHEMA_VERSION = 1
MANIFEST_FETCH_TIMEOUT_SECONDS = 5.0
DOWNLOAD_TIMEOUT_SECONDS = 30.0
MAX_MANIFEST_BYTES = 1 * 1024 * 1024
MAX_PLUGIN_DOWNLOAD_BYTES = 2 * 1024 ** 3
MAX_CORE_UNPACKED_BYTES = 4 * 1024 ** 3
MAX_CORE_ENTRIES = 50_000
CORE_EXTRACT_CHUNK_BYTES = 64 * 1024
DOWNLOAD_CHUNK_BYTES = 64 * 1024
CACHE_TTL_SECONDS = 300.0
MAX_REDIRECTS = 5
OFFLINE_ENV_VAR = "TOOLS_HUB_OFFLINE"
CORE_UPDATER_SCRIPT_NAME = "core_updater.ps1"
CORE_UPDATER_SCRIPT_REL_PATH = os.path.join("hub", "services", CORE_UPDATER_SCRIPT_NAME)
CORE_UPDATE_RESULT_FILENAME = "ToolsHub-update-result.json"
CORE_STAGING_PREFIX = ".update-staging-"
CORE_BACKUP_PREFIX = ".update-backup-"
CORE_ZIP_PREFIX = ".core-update-"
CORE_ORPHAN_CLEANUP_MIN_AGE_SECONDS = 900.0
CORE_USER_DATA_DIRS = frozenset({
    "plugins",
    "data",
    "models",
    "runtimes",
    "uploads",
    "outputs",
    "external_plugins",
})


def get_core_updater_script_path(resource_root=None):
    """Return the path to the bundled PowerShell core self-replace updater script."""
    if resource_root is not None:
        return os.path.join(os.path.abspath(resource_root), CORE_UPDATER_SCRIPT_REL_PATH)
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return os.path.join(os.path.abspath(sys._MEIPASS), CORE_UPDATER_SCRIPT_REL_PATH)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), CORE_UPDATER_SCRIPT_NAME)


def default_core_update_result_path(runtime_root):
    """Return the default update result JSON path beside the portable Hub runtime directory."""
    resolved = os.path.abspath(runtime_root).rstrip("\\/")
    parent = os.path.dirname(resolved) or resolved
    return os.path.join(parent, CORE_UPDATE_RESULT_FILENAME)

ALLOWED_REDIRECT_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
}

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_ENCODED_TRAVERSAL_RE = re.compile(r"%(?:2e|2f|5c)", re.IGNORECASE)

_HUB_REQUIRED_FIELDS = (
    "version",
    "tag",
    "asset_name",
    "download_url",
    "sha256",
    "size_bytes",
    "release_url",
    "published_at",
)

_PLUGIN_REQUIRED_FIELDS = (
    "id",
    "name",
    "description",
    "icon",
    "version",
    "adapter_version",
    "min_hub_version",
    "tag",
    "asset_name",
    "download_url",
    "sha256",
    "size_bytes",
    "release_url",
    "published_at",
)


class UpdateCheckError(ValueError):
    """Raised when fetching or validating a remote release manifest fails."""


class ManifestValidationError(UpdateCheckError):
    """Raised when a release manifest fails schema or allowlist validation."""


class UpdateAllowlistError(ManifestValidationError):
    """Raised when a release or redirect URL is rejected by the allowlist."""


class UpdateIntegrityError(UpdateCheckError):
    """Raised when SHA-256 verification fails."""


class UpdateConflictError(UpdateCheckError):
    """Raised when an Active Task, concurrent update, or compatibility check blocks the update."""


class UpdateNotFoundError(UpdateCheckError):
    """Raised when the requested component does not exist in the release catalog."""


class UpdateDownloadError(UpdateCheckError):
    """Raised when fetching or downloading a release resource fails over the network."""


class CoreArchiveError(UpdateCheckError):
    """Raised when a Hub core update archive fails layout or safety validation."""


class CoreUpdateLaunchError(UpdateCheckError):
    """Raised when spawning the detached Windows core updater fails."""


def is_offline_mode(environ=None, override=None):
    """Return True when automatic startup update checks are disabled for offline use."""
    if override is not None:
        return bool(override)
    env = os.environ if environ is None else environ
    raw = env.get(OFFLINE_ENV_VAR, "")
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def parse_semver(value):
    """Parse a strict SemVer string into a comparable tuple."""
    if not isinstance(value, str):
        raise ManifestValidationError(f"Invalid semantic version: {value!r}")
    match = _SEMVER_RE.fullmatch(value)
    if not match:
        raise ManifestValidationError(f"Invalid semantic version: {value!r}")
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    raw_pre = match.group(4)
    if raw_pre is None:
        pre = ()
    else:
        parts = []
        for token in raw_pre.split("."):
            if token.isdigit() and (token == "0" or not token.startswith("0")):
                parts.append((0, int(token), ""))
            else:
                parts.append((1, 0, token))
        pre = tuple(parts)
    return (major, minor, patch, pre)


def compare_versions(left, right):
    """Compare two SemVer strings: return -1, 0, or 1."""
    l_major, l_minor, l_patch, l_pre = parse_semver(left)
    r_major, r_minor, r_patch, r_pre = parse_semver(right)
    l_core = (l_major, l_minor, l_patch)
    r_core = (r_major, r_minor, r_patch)
    if l_core != r_core:
        return -1 if l_core < r_core else 1
    if not l_pre and not r_pre:
        return 0
    if not l_pre:
        return 1
    if not r_pre:
        return -1
    if l_pre == r_pre:
        return 0
    return -1 if l_pre < r_pre else 1


def _validate_iso_timestamp(value, field_name):
    if not isinstance(value, str) or not value.strip():
        raise ManifestValidationError(f"Manifest {field_name} must be a non-empty ISO-8601 string")
    candidate = value.strip()
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    try:
        datetime.fromisoformat(candidate)
    except ValueError as error:
        raise ManifestValidationError(f"Manifest {field_name} is not a valid ISO-8601 timestamp: {value!r}") from error
    return value.strip()


def _check_url_hygiene(url, label):
    if not isinstance(url, str) or not url:
        raise UpdateAllowlistError(f"{label} rejected by allowlist: URL must be a non-empty string")
    if any(ord(ch) <= 32 for ch in url):
        raise UpdateAllowlistError(f"{label} rejected by allowlist: URL contains whitespace or control characters")
    if "\\" in url or _ENCODED_TRAVERSAL_RE.search(url):
        raise UpdateAllowlistError(f"{label} rejected by allowlist: unsafe path encoding")
    try:
        parsed = urlsplit(url)
    except ValueError as error:
        raise UpdateAllowlistError(f"{label} rejected by allowlist: malformed URL") from error
    if parsed.username or parsed.password:
        raise UpdateAllowlistError(f"{label} rejected by allowlist: credentials are not allowed in URL")
    return parsed


def _validate_base_url(allowed_base_url, allow_test_http=False):
    parsed = _check_url_hygiene(allowed_base_url, "Base URL")
    if not allow_test_http:
        if allowed_base_url != ALLOWED_RELEASE_BASE_URL:
            raise UpdateAllowlistError(
                f"Base URL rejected by allowlist: must be {ALLOWED_RELEASE_BASE_URL}"
            )
        return parsed
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme == "https":
        pass
    elif scheme == "http" and host in _LOOPBACK_HOSTS:
        pass
    else:
        raise UpdateAllowlistError("Test base URL rejected by allowlist: only HTTPS or loopback HTTP is allowed")
    if parsed.query or parsed.fragment:
        raise UpdateAllowlistError("Base URL rejected by allowlist: query and fragment are not allowed")
    return parsed


def validate_release_url(url, *, allowed_base_url=ALLOWED_RELEASE_BASE_URL, allow_test_http=False):
    """Validate that a download or manifest URL stays strictly inside the allowlisted release prefix."""
    base = _validate_base_url(allowed_base_url, allow_test_http=allow_test_http)
    parsed = _check_url_hygiene(url, "Release URL")

    if parsed.query or parsed.fragment:
        raise UpdateAllowlistError("Release URL rejected by allowlist: query and fragment are not allowed")

    expected_scheme = base.scheme.lower()
    if not allow_test_http and expected_scheme != "https":
        raise UpdateAllowlistError("Release URL rejected by allowlist: HTTPS is required")
    if parsed.scheme.lower() != expected_scheme:
        raise UpdateAllowlistError(
            f"Release URL rejected by allowlist: expected {expected_scheme} scheme, got {parsed.scheme!r}"
        )
    if (parsed.hostname or "").lower() != (base.hostname or "").lower() or parsed.port != base.port:
        raise UpdateAllowlistError(
            f"Release URL rejected by allowlist: host {parsed.netloc!r} is not allowlisted"
        )

    base_path = base.path if base.path.endswith("/") else base.path + "/"
    if "//" in parsed.path:
        raise UpdateAllowlistError("Release URL rejected by allowlist: empty path segment")
    segments = parsed.path.split("/")
    if any(seg in {".", ".."} for seg in segments):
        raise UpdateAllowlistError("Release URL rejected by allowlist: path traversal is not allowed")
    if not parsed.path.startswith(base_path) or len(parsed.path) <= len(base_path):
        raise UpdateAllowlistError(
            f"Release URL rejected by allowlist: path must reside under {allowed_base_url}"
        )
    normalized = posixpath.normpath(parsed.path)
    if not normalized.startswith(base_path.rstrip("/") + "/"):
        raise UpdateAllowlistError("Release URL rejected by allowlist: normalized path escapes prefix")
    return url


def validate_release_notes_url(url, *, allowed_base_url=ALLOWED_RELEASE_BASE_URL, allow_test_http=False):
    """Validate a human-facing release notes URL so unsafe schemes cannot reach the UI."""
    base = _validate_base_url(allowed_base_url, allow_test_http=allow_test_http)
    parsed = _check_url_hygiene(url, "Release notes URL")
    if parsed.query or parsed.fragment:
        raise ManifestValidationError("Release notes URL rejected by allowlist: query and fragment are not allowed")
    segments = parsed.path.split("/")
    if "//" in parsed.path or any(seg in {".", ".."} for seg in segments):
        raise ManifestValidationError("Release notes URL rejected by allowlist: unsafe path segment")

    if not allow_test_http or allowed_base_url == ALLOWED_RELEASE_BASE_URL:
        notes_base = urlsplit(ALLOWED_RELEASE_NOTES_BASE_URL)
        if (
            parsed.scheme.lower() != "https"
            or (parsed.hostname or "").lower() != (notes_base.hostname or "").lower()
            or parsed.port != notes_base.port
            or not parsed.path.startswith(notes_base.path)
            or len(parsed.path) <= len(notes_base.path)
        ):
            raise ManifestValidationError(
                f"Release notes URL rejected by allowlist: must start with {ALLOWED_RELEASE_NOTES_BASE_URL}"
            )
        return url

    same_test_origin = (
        parsed.scheme.lower() == base.scheme.lower()
        and (parsed.hostname or "").lower() == (base.hostname or "").lower()
        and parsed.port == base.port
        and parsed.path.startswith("/")
        and len(parsed.path) > 1
    )
    prod_notes_ok = (
        parsed.scheme.lower() == "https"
        and (parsed.hostname or "").lower() == "github.com"
        and parsed.port is None
        and parsed.path.startswith("/Thakun098/tools_hub/releases/")
        and len(parsed.path) > len("/Thakun098/tools_hub/releases/")
    )
    if not (same_test_origin or prod_notes_ok):
        raise ManifestValidationError("Release notes URL rejected by allowlist")
    return url


def _require_non_empty_str(entry, field_name, context):
    value = entry.get(field_name)
    if not isinstance(value, str) or not value.strip():
        raise ManifestValidationError(f"Manifest {context} field '{field_name}' must be a non-empty string")
    return value.strip()


def _require_positive_int(entry, field_name, context):
    value = entry.get(field_name)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ManifestValidationError(f"Manifest {context} field '{field_name}' must be a positive integer")
    return value


def _require_sha256(entry, context):
    value = entry.get("sha256")
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value.strip()):
        raise ManifestValidationError(
            f"Manifest {context} field 'sha256' must be a 64-character hex digest"
        )
    return value.strip().lower()


def validate_release_manifest(
    payload,
    *,
    allowed_base_url=ALLOWED_RELEASE_BASE_URL,
    allow_test_http=False,
):
    """Validate and normalize a decoded release-manifest.json payload."""
    if not isinstance(payload, dict):
        raise ManifestValidationError("Manifest root must be a JSON object")

    schema_version = payload.get("schema_version")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        raise ManifestValidationError("Manifest field 'schema_version' must be an integer")
    if schema_version != SUPPORTED_MANIFEST_SCHEMA_VERSION:
        raise ManifestValidationError(
            f"Unsupported manifest schema_version: {schema_version} (expected {SUPPORTED_MANIFEST_SCHEMA_VERSION})"
        )

    generated_at = _validate_iso_timestamp(payload.get("generated_at"), "generated_at")

    raw_hub = payload.get("hub")
    if not isinstance(raw_hub, dict):
        raise ManifestValidationError("Manifest field 'hub' must be an object")
    missing_hub = [field for field in _HUB_REQUIRED_FIELDS if field not in raw_hub]
    if missing_hub:
        raise ManifestValidationError(f"Manifest hub entry missing required field(s): {', '.join(missing_hub)}")

    hub_version = _require_non_empty_str(raw_hub, "version", "hub")
    parse_semver(hub_version)
    hub_entry = {
        "version": hub_version,
        "tag": _require_non_empty_str(raw_hub, "tag", "hub"),
        "asset_name": _require_non_empty_str(raw_hub, "asset_name", "hub"),
        "download_url": validate_release_url(
            raw_hub["download_url"],
            allowed_base_url=allowed_base_url,
            allow_test_http=allow_test_http,
        ),
        "sha256": _require_sha256(raw_hub, "hub"),
        "size_bytes": _require_positive_int(raw_hub, "size_bytes", "hub"),
        "release_url": validate_release_notes_url(
            raw_hub["release_url"],
            allowed_base_url=allowed_base_url,
            allow_test_http=allow_test_http,
        ),
        "published_at": _validate_iso_timestamp(raw_hub.get("published_at"), "hub.published_at"),
    }

    raw_plugins = payload.get("plugins")
    if isinstance(raw_plugins, dict):
        plugin_items = list(raw_plugins.items())
    elif isinstance(raw_plugins, list):
        plugin_items = [(None, item) for item in raw_plugins]
    else:
        raise ManifestValidationError("Manifest field 'plugins' must be an object or array")

    normalized_plugins = {}
    for map_key, raw_entry in plugin_items:
        if not isinstance(raw_entry, dict):
            raise ManifestValidationError("Each manifest plugin entry must be an object")
        missing_fields = [field for field in _PLUGIN_REQUIRED_FIELDS if field not in raw_entry]
        if missing_fields:
            label = raw_entry.get("id") or map_key or "unknown"
            raise ManifestValidationError(
                f"Manifest plugin '{label}' missing required field(s): {', '.join(missing_fields)}"
            )
        plugin_id = _require_non_empty_str(raw_entry, "id", "plugin")
        if not PLUGIN_ID_RE.fullmatch(plugin_id):
            raise ManifestValidationError(f"Manifest plugin id is invalid: {plugin_id!r}")
        if map_key is not None and map_key != plugin_id:
            raise ManifestValidationError(
                f"Manifest plugin key {map_key!r} does not match entry id {plugin_id!r}"
            )
        if plugin_id in normalized_plugins:
            raise ManifestValidationError(f"Manifest contains duplicate plugin id: {plugin_id}")

        context = f"plugin '{plugin_id}'"
        plugin_version = _require_non_empty_str(raw_entry, "version", context)
        parse_semver(plugin_version)
        min_hub_version = _require_non_empty_str(raw_entry, "min_hub_version", context)
        parse_semver(min_hub_version)

        description = raw_entry.get("description")
        icon = raw_entry.get("icon")
        if not isinstance(description, str):
            raise ManifestValidationError(f"Manifest {context} field 'description' must be a string")
        if not isinstance(icon, str):
            raise ManifestValidationError(f"Manifest {context} field 'icon' must be a string")

        normalized_plugins[plugin_id] = {
            "id": plugin_id,
            "name": _require_non_empty_str(raw_entry, "name", context),
            "description": description,
            "icon": icon,
            "version": plugin_version,
            "adapter_version": _require_non_empty_str(raw_entry, "adapter_version", context),
            "min_hub_version": min_hub_version,
            "tag": _require_non_empty_str(raw_entry, "tag", context),
            "asset_name": _require_non_empty_str(raw_entry, "asset_name", context),
            "download_url": validate_release_url(
                raw_entry["download_url"],
                allowed_base_url=allowed_base_url,
                allow_test_http=allow_test_http,
            ),
            "sha256": _require_sha256(raw_entry, context),
            "size_bytes": _require_positive_int(raw_entry, "size_bytes", context),
            "release_url": validate_release_notes_url(
                raw_entry["release_url"],
                allowed_base_url=allowed_base_url,
                allow_test_http=allow_test_http,
            ),
            "published_at": _validate_iso_timestamp(raw_entry.get("published_at"), f"{context}.published_at"),
        }

    return {
        "schema_version": schema_version,
        "generated_at": generated_at,
        "hub": hub_entry,
        "plugins": normalized_plugins,
    }


def _validate_redirect_target(
    target_url,
    *,
    initial_scheme,
    allowed_base_url,
    allow_test_http,
):
    parsed = _check_url_hygiene(target_url, "Redirect URL")
    scheme = parsed.scheme.lower()
    if initial_scheme == "https" and scheme != "https":
        raise UpdateAllowlistError("Redirect rejected by allowlist: HTTPS downgrade is not allowed")

    if not allow_test_http or allowed_base_url == ALLOWED_RELEASE_BASE_URL:
        host = (parsed.hostname or "").lower()
        if scheme != "https" or host not in ALLOWED_REDIRECT_HOSTS:
            raise UpdateAllowlistError(f"Redirect rejected by allowlist: host {parsed.netloc!r} is not allowlisted")
        if host == "github.com":
            validate_release_url(
                target_url,
                allowed_base_url=ALLOWED_RELEASE_BASE_URL,
                allow_test_http=False,
            )
        return target_url

    base = urlsplit(allowed_base_url)
    if (
        scheme != base.scheme.lower()
        or (parsed.hostname or "").lower() != (base.hostname or "").lower()
        or parsed.port != base.port
    ):
        raise UpdateAllowlistError(f"Redirect rejected by allowlist: host {parsed.netloc!r} is not allowlisted")
    return target_url


def _stream_release_url(
    url,
    *,
    on_chunk,
    on_headers=None,
    allowed_base_url=ALLOWED_RELEASE_BASE_URL,
    allow_test_http=False,
    timeout=MANIFEST_FETCH_TIMEOUT_SECONDS,
    max_bytes=MAX_MANIFEST_BYTES,
    chunk_size=16384,
    accept="application/json",
    resource_label="release manifest",
):
    """Stream an allowlisted release URL with checked redirects and bounded size."""
    current_url = validate_release_url(
        url,
        allowed_base_url=allowed_base_url,
        allow_test_http=allow_test_http,
    )
    initial_scheme = urlsplit(current_url).scheme.lower()

    for _ in range(MAX_REDIRECTS + 1):
        parsed = urlsplit(current_url)
        proxies = {"http": None, "https": None} if (parsed.hostname or "").lower() in _LOOPBACK_HOSTS else None
        try:
            response = requests.get(
                current_url,
                stream=True,
                timeout=timeout,
                allow_redirects=False,
                proxies=proxies,
                headers={"Accept": accept, "User-Agent": f"ToolsHub/{HUB_VERSION}"},
            )
        except requests.Timeout as error:
            raise UpdateDownloadError(f"Timed out fetching {resource_label}: {error}") from error
        except requests.RequestException as error:
            raise UpdateDownloadError(f"Could not reach {resource_label}: {error}") from error

        try:
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location")
                if not location:
                    raise UpdateDownloadError(f"Redirect response ({response.status_code}) missing Location header")
                next_url = urljoin(current_url, location)
                current_url = _validate_redirect_target(
                    next_url,
                    initial_scheme=initial_scheme,
                    allowed_base_url=allowed_base_url,
                    allow_test_http=allow_test_http,
                )
                continue

            if response.status_code != 200:
                raise UpdateDownloadError(f"Remote server returned HTTP {response.status_code} for {resource_label}")

            content_length = None
            raw_len = response.headers.get("Content-Length")
            if raw_len is not None:
                try:
                    content_length = int(raw_len)
                except ValueError:
                    content_length = None
                if content_length is not None and content_length > max_bytes:
                    raise UpdateDownloadError(
                        f"{resource_label.capitalize()} exceeds maximum response size ({max_bytes} bytes)"
                    )

            if on_headers is not None:
                on_headers(content_length)

            total = 0
            for chunk in response.iter_content(chunk_size=chunk_size):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise UpdateDownloadError(
                        f"{resource_label.capitalize()} exceeds maximum response size ({max_bytes} bytes)"
                    )
                on_chunk(chunk)
            return total
        finally:
            response.close()

    raise UpdateDownloadError(f"Too many redirects while fetching {resource_label}")


def fetch_url_bytes(
    url,
    *,
    allowed_base_url=ALLOWED_RELEASE_BASE_URL,
    allow_test_http=False,
    timeout=MANIFEST_FETCH_TIMEOUT_SECONDS,
    max_bytes=MAX_MANIFEST_BYTES,
):
    """Fetch a bounded payload from an allowlisted release URL with checked redirects."""
    buf = bytearray()
    _stream_release_url(
        url,
        on_chunk=buf.extend,
        allowed_base_url=allowed_base_url,
        allow_test_http=allow_test_http,
        timeout=timeout,
        max_bytes=max_bytes,
        chunk_size=16384,
        accept="application/json",
        resource_label="release manifest",
    )
    return bytes(buf)


def download_release_archive(
    url,
    dest_path,
    *,
    expected_sha256,
    allowed_base_url=ALLOWED_RELEASE_BASE_URL,
    allow_test_http=False,
    timeout=DOWNLOAD_TIMEOUT_SECONDS,
    max_bytes=MAX_PLUGIN_DOWNLOAD_BYTES,
    on_progress=None,
    label="release archive",
):
    """Stream an allowlisted release archive to dest_path and verify its SHA-256 digest fail-closed."""
    if not isinstance(expected_sha256, str) or not _SHA256_RE.fullmatch(expected_sha256.strip()):
        raise UpdateIntegrityError(f"Missing or malformed SHA-256 digest for {label}")
    normalized_expected = expected_sha256.strip().lower()

    hasher = hashlib.sha256()
    state = {"total_bytes": None, "downloaded": 0}

    def handle_headers(content_length):
        state["total_bytes"] = content_length

    with open(dest_path, "wb") as handle:
        def handle_chunk(chunk):
            handle.write(chunk)
            hasher.update(chunk)
            state["downloaded"] += len(chunk)
            if on_progress is not None:
                on_progress(state["downloaded"], state["total_bytes"])

        _stream_release_url(
            url,
            on_chunk=handle_chunk,
            on_headers=handle_headers,
            allowed_base_url=allowed_base_url,
            allow_test_http=allow_test_http,
            timeout=timeout,
            max_bytes=max_bytes,
            chunk_size=DOWNLOAD_CHUNK_BYTES,
            accept="application/octet-stream, */*",
            resource_label=label,
        )

    actual_sha256 = hasher.hexdigest().lower()
    if actual_sha256 != normalized_expected:
        raise UpdateIntegrityError(
            f"SHA-256 verification failed for {label}: expected {normalized_expected}, got {actual_sha256}"
        )
    return actual_sha256


def _utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _validate_core_entry_name(name):
    path = PurePosixPath(name)
    if not path.parts or "\\" in name or name.startswith("/") or ":" in name:
        raise CoreArchiveError(f"Unsafe path in core ZIP: {name}")
    for part in path.parts:
        if part in (".", "..") or part != part.rstrip(". ") or WINDOWS_DEVICE_NAME.match(part):
            raise CoreArchiveError(f"Unsafe path in core ZIP: {name}")
    return path


def _inspect_core_archive(archive):
    infos = archive.infolist()
    if not infos:
        raise CoreArchiveError("Core ZIP is empty")
    if len(infos) > MAX_CORE_ENTRIES:
        raise CoreArchiveError(f"Core ZIP has too many entries (limit {MAX_CORE_ENTRIES})")

    parsed_entries = []
    seen = set()
    declared_total = 0
    has_root_exe = False
    has_root_internal = False
    first_parts = set()

    for info in infos:
        rel_path = _validate_core_entry_name(info.filename)
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise CoreArchiveError(f"Symbolic link in core ZIP: {info.filename}")
        folded = rel_path.as_posix().casefold()
        if folded in seen:
            raise CoreArchiveError(f"Core ZIP has duplicate case-insensitive path: {info.filename}")
        seen.add(folded)
        declared_total += info.file_size
        if declared_total > MAX_CORE_UNPACKED_BYTES:
            raise CoreArchiveError("Core ZIP unpacks to more than maximum allowed size")

        parts = rel_path.parts
        first_parts.add(parts[0])
        if parts == ("ToolsHub.exe",) and not info.is_dir():
            has_root_exe = True
        if parts[0] == "_internal":
            has_root_internal = True
        parsed_entries.append((info, rel_path))

    strip_prefix = False
    if not has_root_exe and not has_root_internal and len(first_parts) == 1:
        wrapper = next(iter(first_parts))
        if wrapper.casefold() in CORE_USER_DATA_DIRS:
            raise CoreArchiveError(f"Core ZIP must not contain user data directory '{wrapper}/'")
        strip_prefix = True

    final_entries = []
    has_exe = False
    has_internal_entry = False
    for info, rel_path in parsed_entries:
        parts = rel_path.parts[1:] if strip_prefix else rel_path.parts
        if not parts:
            continue
        top = parts[0]
        if top.casefold() in CORE_USER_DATA_DIRS:
            raise CoreArchiveError(f"Core ZIP must not contain user data directory '{top}/'")
        if parts == ("ToolsHub.exe",):
            if info.is_dir():
                raise CoreArchiveError("Core ZIP ToolsHub.exe entry must be a file, not a directory")
            has_exe = True
        elif top == "_internal":
            has_internal_entry = True
        final_entries.append((info, PurePosixPath(*parts)))

    if not has_exe:
        raise CoreArchiveError("Core ZIP is missing required ToolsHub.exe")
    if not has_internal_entry:
        raise CoreArchiveError("Core ZIP is missing required _internal/ directory")
    return final_entries


def _resolve_existing_core_updater_script_path(resource_root=None):
    candidate = get_core_updater_script_path(resource_root=resource_root)
    if os.path.isfile(candidate):
        return candidate
    fallback = get_core_updater_script_path()
    if os.path.isfile(fallback):
        return fallback
    raise CoreArchiveError(f"Bundled updater script not found: {candidate}")


def stage_core_update_archive(zip_path, staging_dir, *, resource_root=None):
    """Validate and safely unpack a Hub core ZIP into staging_dir, then copy core_updater.ps1."""
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as error:
        raise CoreArchiveError("Core update file is not a valid ZIP") from error

    staging_abs = os.path.abspath(staging_dir)
    os.makedirs(staging_abs, exist_ok=True)
    total_written = 0
    with archive:
        entries = _inspect_core_archive(archive)
        for info, rel_path in entries:
            dest_path = os.path.abspath(os.path.join(staging_abs, *rel_path.parts))
            if os.path.commonpath([staging_abs, dest_path]) != staging_abs:
                raise CoreArchiveError(f"Unsafe path in core ZIP: {info.filename}")
            if info.is_dir():
                os.makedirs(dest_path, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(dest_path), exist_ok=True)
            with archive.open(info, "r") as src, open(dest_path, "wb") as dst:
                while True:
                    chunk = src.read(CORE_EXTRACT_CHUNK_BYTES)
                    if not chunk:
                        break
                    total_written += len(chunk)
                    if total_written > MAX_CORE_UNPACKED_BYTES:
                        raise CoreArchiveError("Core ZIP unpacks to more than maximum allowed size")
                    dst.write(chunk)

    staged_exe = os.path.join(staging_abs, "ToolsHub.exe")
    staged_internal = os.path.join(staging_abs, "_internal")
    if not os.path.isfile(staged_exe):
        raise CoreArchiveError("Staged core update is missing ToolsHub.exe")
    if not os.path.isdir(staged_internal):
        raise CoreArchiveError("Staged core update is missing _internal/ directory")

    script_src = _resolve_existing_core_updater_script_path(resource_root=resource_root)
    script_dst = os.path.join(staging_abs, CORE_UPDATER_SCRIPT_NAME)
    shutil.copy2(script_src, script_dst)

    return {
        "staging_dir": staging_abs,
        "staged_exe": staged_exe,
        "staged_internal": staged_internal,
        "updater_script": script_dst,
    }


def spawn_detached_core_updater(handoff):
    """Spawn the detached PowerShell core updater outside the Hub's Win32 Job Object."""
    if sys.platform != "win32":
        raise CoreUpdateLaunchError("Hub core self-update is only supported on Windows")

    staged_script = handoff["updater_script"]
    if not os.path.isfile(staged_script):
        raise CoreUpdateLaunchError(f"Staged updater script not found: {staged_script}")

    powershell_exe = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
    cmd = [
        powershell_exe,
        "-NoProfile",
        "-NonInteractive",
        "-WindowStyle", "Hidden",
        "-ExecutionPolicy", "Bypass",
        "-File", staged_script,
        "-StagingDir", handoff["staging_dir"],
        "-RuntimeDir", handoff["runtime_dir"],
        "-ExitingPid", str(handoff["exiting_pid"]),
        "-Port", str(handoff["port"]),
        "-FromVersion", str(handoff.get("from_version") or ""),
        "-ToVersion", str(handoff.get("to_version") or ""),
    ]
    if handoff.get("result_path"):
        cmd.extend(["-ResultPath", handoff["result_path"]])
    launch_args = handoff.get("launch_args") or []
    if launch_args:
        cmd.extend(["-LaunchArgsJson", json.dumps(list(launch_args))])

    base_flags = (
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    )
    breakaway_flag = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
    popen_kwargs = {
        "cwd": handoff["staging_dir"],
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }

    try:
        proc = subprocess.Popen(cmd, creationflags=base_flags | breakaway_flag, **popen_kwargs)
    except OSError as error:
        if getattr(error, "winerror", None) == 5:
            # Parent process may live in an external Job Object that forbids breakaway.
            log.warning("Spawning core updater without CREATE_BREAKAWAY_FROM_JOB after access denied: %s", error)
            try:
                proc = subprocess.Popen(cmd, creationflags=base_flags, **popen_kwargs)
            except OSError as retry_error:
                raise CoreUpdateLaunchError(f"Failed to launch core updater: {retry_error}") from retry_error
        else:
            raise CoreUpdateLaunchError(f"Failed to launch core updater: {error}") from error
    return proc.pid


def _is_older_than(path, min_age_seconds, *, now=None):
    if min_age_seconds is None or min_age_seconds <= 0:
        return True
    try:
        mtime = os.lstat(path).st_mtime
    except OSError:
        return False
    current = time.time() if now is None else now
    return (current - mtime) >= min_age_seconds


def _safe_remove_core_temp_dir(
    path,
    *,
    allowed_parents,
    allowed_prefixes,
    runtime_abs,
    min_age_seconds=None,
    now=None,
):
    if not isinstance(path, str) or not path.strip():
        return False
    abs_path = os.path.abspath(path.strip())
    if os.path.normcase(abs_path) == os.path.normcase(runtime_abs):
        return False
    if os.path.islink(abs_path) or not os.path.isdir(abs_path):
        return False
    parent_norm = os.path.normcase(os.path.dirname(abs_path))
    if parent_norm not in allowed_parents:
        return False
    leaf = os.path.basename(abs_path)
    if not any(leaf.startswith(prefix) for prefix in allowed_prefixes):
        return False
    if leaf.casefold() in CORE_USER_DATA_DIRS:
        return False
    if not _is_older_than(abs_path, min_age_seconds, now=now):
        return False
    try:
        shutil.rmtree(abs_path)
        return True
    except OSError as error:
        log.warning("Could not remove leftover core update directory %s: %s", abs_path, error)
        return False


def recover_core_updates(
    runtime_root,
    result_path=None,
    *,
    orphan_min_age_seconds=CORE_ORPHAN_CLEANUP_MIN_AGE_SECONDS,
):
    """Read any ToolsHub-update-result.json record and safely clean up core staging/backup folders."""
    runtime_abs = os.path.abspath(runtime_root)
    parent_dir = os.path.dirname(runtime_abs) or runtime_abs
    runtime_leaf = os.path.basename(runtime_abs.rstrip("\\/"))
    resolved_result_path = os.path.abspath(result_path) if result_path else default_core_update_result_path(runtime_abs)

    allowed_parents = {os.path.normcase(runtime_abs)}
    allowed_prefixes = [CORE_STAGING_PREFIX, CORE_BACKUP_PREFIX]
    if runtime_leaf and os.path.normcase(parent_dir) != os.path.normcase(runtime_abs):
        allowed_parents.add(os.path.normcase(parent_dir))
        allowed_prefixes.extend([f"{runtime_leaf}.update-staging-", f"{runtime_leaf}.update-backup-"])

    last_core_update = None
    extra_cleanup_dirs = []

    if os.path.isfile(resolved_result_path):
        matches_runtime = True
        try:
            if os.path.getsize(resolved_result_path) > MAX_MANIFEST_BYTES:
                raise ValueError("Update result file exceeds maximum size")
            with open(resolved_result_path, encoding="utf-8-sig") as handle:
                record = json.load(handle)
            if not isinstance(record, dict):
                raise ValueError("Update result root must be a JSON object")
            rec_runtime = record.get("runtime_dir")
            if isinstance(rec_runtime, str) and rec_runtime.strip():
                if os.path.normcase(os.path.abspath(rec_runtime.strip())) != os.path.normcase(runtime_abs):
                    matches_runtime = False
            if matches_runtime:
                status_val = str(record.get("status") or "").strip() or "unknown"
                last_core_update = {
                    "schema_version": record.get("schema_version"),
                    "status": status_val,
                    "error": record.get("error"),
                    "from_version": record.get("from_version"),
                    "to_version": record.get("to_version"),
                    "started_at": record.get("started_at"),
                    "finished_at": record.get("finished_at"),
                    "port": record.get("port"),
                    "pid": record.get("pid"),
                    "rollback_relaunched": bool(record.get("rollback_relaunched")),
                    "rollback_relaunch_healthy": bool(record.get("rollback_relaunch_healthy")),
                    "rollback_error": record.get("rollback_error"),
                }
                for key in ("staging_dir", "backup_dir"):
                    val = record.get(key)
                    if isinstance(val, str) and val.strip():
                        extra_cleanup_dirs.append(val.strip())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            log.warning("Could not read core update result %s: %s", resolved_result_path, error)

        if matches_runtime:
            try:
                os.remove(resolved_result_path)
            except OSError as error:
                log.warning("Could not remove consumed update result %s: %s", resolved_result_path, error)

    cleaned_paths = []
    for candidate in extra_cleanup_dirs:
        if _safe_remove_core_temp_dir(
            candidate,
            allowed_parents=allowed_parents,
            allowed_prefixes=allowed_prefixes,
            runtime_abs=runtime_abs,
        ):
            cleaned_paths.append(os.path.abspath(candidate))

    now = time.time()
    if os.path.isdir(runtime_abs):
        try:
            runtime_entries = sorted(os.listdir(runtime_abs))
        except OSError as error:
            log.warning("Could not inspect runtime directory %s for update cleanup: %s", runtime_abs, error)
            runtime_entries = []
        for entry in runtime_entries:
            full = os.path.join(runtime_abs, entry)
            if entry.startswith((CORE_STAGING_PREFIX, CORE_BACKUP_PREFIX)):
                if _safe_remove_core_temp_dir(
                    full,
                    allowed_parents={os.path.normcase(runtime_abs)},
                    allowed_prefixes=[CORE_STAGING_PREFIX, CORE_BACKUP_PREFIX],
                    runtime_abs=runtime_abs,
                    min_age_seconds=orphan_min_age_seconds,
                    now=now,
                ):
                    cleaned_paths.append(os.path.abspath(full))
            elif entry.startswith(CORE_ZIP_PREFIX) and entry.endswith(".zip") and os.path.isfile(full):
                try:
                    os.remove(full)
                    cleaned_paths.append(os.path.abspath(full))
                except OSError as error:
                    log.warning("Could not remove leftover core update zip %s: %s", full, error)

    if runtime_leaf and os.path.normcase(parent_dir) != os.path.normcase(runtime_abs) and os.path.isdir(parent_dir):
        sibling_prefixes = (f"{runtime_leaf}.update-staging-", f"{runtime_leaf}.update-backup-")
        try:
            parent_entries = sorted(os.listdir(parent_dir))
        except OSError as error:
            log.warning("Could not inspect parent directory %s for update cleanup: %s", parent_dir, error)
            parent_entries = []
        for entry in parent_entries:
            if entry.startswith(sibling_prefixes):
                full = os.path.join(parent_dir, entry)
                if _safe_remove_core_temp_dir(
                    full,
                    allowed_parents={os.path.normcase(parent_dir)},
                    allowed_prefixes=sibling_prefixes,
                    runtime_abs=runtime_abs,
                    min_age_seconds=orphan_min_age_seconds,
                    now=now,
                ):
                    cleaned_paths.append(os.path.abspath(full))

    if last_core_update is not None:
        last_core_update["cleaned_paths"] = cleaned_paths
    return last_core_update


class HubUpdateService:
    """Manages release manifest fetching, caching, and Hub/Plugin update classification."""

    def __init__(
        self,
        *,
        hub_version=HUB_VERSION,
        adapter_version=PLUGIN_ADAPTER_VERSION,
        plugins_provider=None,
        active_tasks_provider=None,
        manifest_url=None,
        allowed_base_url=None,
        allow_test_http=False,
        offline_mode=None,
        timeout_seconds=MANIFEST_FETCH_TIMEOUT_SECONDS,
        download_timeout_seconds=DOWNLOAD_TIMEOUT_SECONDS,
        max_manifest_bytes=MAX_MANIFEST_BYTES,
        max_download_bytes=MAX_PLUGIN_DOWNLOAD_BYTES,
        cache_ttl_seconds=CACHE_TTL_SECONDS,
        is_frozen=None,
        last_core_update=None,
        runtime_root=None,
        core_update_result_path=None,
    ):
        self.hub_version = str(hub_version or HUB_VERSION)
        self.adapter_version = str(adapter_version or PLUGIN_ADAPTER_VERSION)
        self._plugins_provider = plugins_provider or (lambda: [])
        self._active_tasks_provider = active_tasks_provider or (lambda: [])
        self.allow_test_http = bool(allow_test_http)
        self.allowed_base_url = (
            allowed_base_url if (self.allow_test_http and allowed_base_url) else ALLOWED_RELEASE_BASE_URL
        )
        self.manifest_url = manifest_url or DEFAULT_MANIFEST_URL
        self.offline_mode = is_offline_mode(override=offline_mode)
        self.timeout_seconds = float(timeout_seconds)
        self.download_timeout_seconds = float(download_timeout_seconds)
        self.max_manifest_bytes = int(max_manifest_bytes)
        self.max_download_bytes = int(max_download_bytes)
        self.cache_ttl_seconds = float(cache_ttl_seconds)
        self.is_frozen = bool(getattr(sys, "frozen", False)) if is_frozen is None else bool(is_frozen)
        self.runtime_root = os.path.abspath(runtime_root) if runtime_root else None
        self.core_update_result_path = (
            os.path.abspath(core_update_result_path) if core_update_result_path else None
        )

        self._lock = threading.Lock()
        self._apply_lock = threading.Lock()
        self._cached_manifest = None
        self._last_checked_at = None
        self._last_success_at = None
        self._last_checked_monotonic = None
        self._last_error = None
        self._checking = False
        self._active_operation = None
        self._pending_plugins = {}
        self._last_core_update = dict(last_core_update) if last_core_update else None

    def _check_plugin_compatibility(self, catalog_entry):
        req_adapter = catalog_entry["adapter_version"]
        if req_adapter != self.adapter_version:
            return (
                False,
                f"Requires adapter_version {req_adapter} (running Hub supports {self.adapter_version}). Update Tools Hub first.",
            )
        min_hub = catalog_entry["min_hub_version"]
        if compare_versions(self.hub_version, min_hub) < 0:
            return (
                False,
                f"Requires Tools Hub v{min_hub} or newer (running v{self.hub_version}). Update Tools Hub first.",
            )
        return True, None

    def _self_update_capability(self):
        if not self.is_frozen:
            return (
                False,
                "Hub core self-update only applies to packaged portable builds (cannot self-update when running from source).",
            )
        return True, None

    def _build_hub_status(self, manifest):
        self_update_supported, self_update_reason = self._self_update_capability()
        base = {
            "current_version": self.hub_version,
            "adapter_version": self.adapter_version,
            "is_frozen": self.is_frozen,
            "frozen": self.is_frozen,
            "self_update_supported": self_update_supported,
            "self_update_reason": self_update_reason,
            "status": "unchecked" if self._last_checked_at is None else "unknown",
            "update_available": False,
            "can_update": False,
            "latest_version": None,
            "tag": None,
            "asset_name": None,
            "download_url": None,
            "sha256": None,
            "size_bytes": None,
            "release_url": None,
            "published_at": None,
        }
        if not manifest:
            return base
        hub_entry = manifest["hub"]
        update_available = compare_versions(hub_entry["version"], self.hub_version) > 0
        base.update(
            status="update_available" if update_available else "up_to_date",
            update_available=update_available,
            can_update=bool(update_available and self_update_supported),
            latest_version=hub_entry["version"],
            tag=hub_entry["tag"],
            asset_name=hub_entry["asset_name"],
            download_url=hub_entry["download_url"],
            sha256=hub_entry["sha256"],
            size_bytes=hub_entry["size_bytes"],
            release_url=hub_entry["release_url"],
            published_at=hub_entry["published_at"],
        )
        return base

    def _build_plugin_statuses(self, manifest):
        local_plugins = {p["id"]: p for p in self._plugins_provider() if p.get("id")}
        catalog_plugins = manifest["plugins"] if manifest else {}
        ordered_ids = sorted(set(local_plugins) | set(catalog_plugins))
        results = []

        for plugin_id in ordered_ids:
            local = local_plugins.get(plugin_id)
            catalog = catalog_plugins.get(plugin_id)
            pending_info = self._pending_plugins.get(plugin_id)
            installed = local is not None
            in_catalog = catalog is not None

            current_version = local.get("version") if local else None
            name = (local.get("name") if local else None) or (catalog.get("name") if catalog else plugin_id)
            description = (catalog.get("description") if catalog else None) or (local.get("description", "") if local else "")
            icon = (catalog.get("icon") if catalog else None) or (local.get("icon", "🔧") if local else "🔧")

            compatible = True
            compatibility_reason = None
            update_available = False
            can_update = False
            can_install = False

            if not in_catalog:
                status = "pending_restart" if pending_info else ("local_only" if manifest is not None else "unchecked")
            else:
                compatible, compatibility_reason = self._check_plugin_compatibility(catalog)
                if not compatible:
                    status = "incompatible"
                elif pending_info and compare_versions(pending_info["version"], catalog["version"]) >= 0:
                    status = "pending_restart"
                elif installed:
                    try:
                        has_newer = bool(current_version) and compare_versions(catalog["version"], current_version) > 0
                    except ManifestValidationError:
                        has_newer = False
                    if has_newer:
                        status = "update_available"
                        update_available = True
                        can_update = not bool(local.get("bundled", False))
                    else:
                        status = "up_to_date"
                else:
                    status = "available_to_install"
                    can_install = True

            results.append(
                {
                    "id": plugin_id,
                    "name": name,
                    "description": description,
                    "icon": icon,
                    "installed": installed,
                    "bundled": bool(local.get("bundled", False)) if local else False,
                    "loaded": bool(local.get("_loaded", False)) if local else False,
                    "in_catalog": in_catalog,
                    "current_version": current_version,
                    "latest_version": catalog["version"] if catalog else None,
                    "adapter_version": catalog["adapter_version"] if catalog else (local.get("adapter_version") if local else None),
                    "min_hub_version": catalog["min_hub_version"] if catalog else None,
                    "compatible": compatible,
                    "compatibility_reason": compatibility_reason,
                    "status": status,
                    "update_available": update_available,
                    "can_update": can_update,
                    "can_install": can_install,
                    "pending_restart": bool(pending_info),
                    "pending_version": pending_info["version"] if pending_info else None,
                    "staged": bool(pending_info["staged"]) if pending_info else False,
                    "tag": catalog["tag"] if catalog else None,
                    "asset_name": catalog["asset_name"] if catalog else None,
                    "download_url": catalog["download_url"] if catalog else None,
                    "sha256": catalog["sha256"] if catalog else None,
                    "size_bytes": catalog["size_bytes"] if catalog else None,
                    "release_url": catalog["release_url"] if catalog else None,
                    "published_at": catalog["published_at"] if catalog else None,
                }
            )
        return results

    def _snapshot_locked(self):
        manifest = self._cached_manifest
        hub_status = self._build_hub_status(manifest)
        plugin_statuses = self._build_plugin_statuses(manifest)

        installed_updates = sum(
            1 for item in plugin_statuses if item["installed"] and item["status"] == "update_available"
        )
        update_count = (1 if hub_status["update_available"] else 0) + installed_updates
        has_updates = update_count > 0

        if self._last_error is not None:
            overall_status = "error"
        elif self._last_checked_at is None:
            overall_status = "offline" if self.offline_mode else "unchecked"
        else:
            overall_status = "ok"

        return {
            "status": overall_status,
            "checking": self._checking,
            "offline_mode": self.offline_mode,
            "auto_check_enabled": not self.offline_mode,
            "manifest_url": self.manifest_url,
            "last_checked_at": self._last_checked_at,
            "last_success_at": self._last_success_at,
            "error": self._last_error,
            "schema_version": manifest["schema_version"] if manifest else None,
            "manifest_generated_at": manifest["generated_at"] if manifest else None,
            "has_updates": has_updates,
            "update_count": update_count,
            "hub": hub_status,
            "plugins": plugin_statuses,
            "active_operation": dict(self._active_operation) if self._active_operation else None,
            "last_core_update": dict(self._last_core_update) if self._last_core_update else None,
        }

    def _maybe_recover_core_update_locked(self):
        if self._last_core_update is not None or not self.runtime_root:
            return
        result_path = self.core_update_result_path or default_core_update_result_path(self.runtime_root)
        if not os.path.isfile(result_path):
            return
        recovered = recover_core_updates(self.runtime_root, result_path=result_path)
        if recovered is not None:
            self._last_core_update = recovered

    def get_status(self):
        """Return the cached update check status without making network requests."""
        with self._lock:
            self._maybe_recover_core_update_locked()
            return self._snapshot_locked()

    def check_for_updates(self, force=True):
        """Fetch and validate release-manifest.json, updating the cached update status."""
        with self._lock:
            if (
                not force
                and self._cached_manifest is not None
                and self._last_checked_monotonic is not None
                and (time.monotonic() - self._last_checked_monotonic) < self.cache_ttl_seconds
            ):
                return self._snapshot_locked()
            self._checking = True

        checked_at = _utc_now_iso()
        checked_ts = time.monotonic()
        parsed_manifest = None
        error_message = None

        try:
            raw_bytes = fetch_url_bytes(
                self.manifest_url,
                allowed_base_url=self.allowed_base_url,
                allow_test_http=self.allow_test_http,
                timeout=self.timeout_seconds,
                max_bytes=self.max_manifest_bytes,
            )
            try:
                decoded = raw_bytes.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ManifestValidationError(f"Release manifest is not valid UTF-8: {error}") from error
            try:
                payload = json.loads(decoded)
            except json.JSONDecodeError as error:
                raise ManifestValidationError(f"Release manifest is not valid JSON: {error}") from error

            parsed_manifest = validate_release_manifest(
                payload,
                allowed_base_url=self.allowed_base_url,
                allow_test_http=self.allow_test_http,
            )
        except UpdateCheckError as error:
            error_message = str(error)
        except Exception as error:
            error_message = f"Unexpected error checking for updates: {error}"

        with self._lock:
            self._checking = False
            self._last_checked_at = checked_at
            self._last_checked_monotonic = checked_ts
            if parsed_manifest is not None:
                self._cached_manifest = parsed_manifest
                self._last_success_at = checked_at
                self._last_error = None
            else:
                self._last_error = error_message
            return self._snapshot_locked()

    def get_manifest_entry_for_plugin(self, plugin_id):
        """Return the validated catalog entry for a plugin ID, if cached."""
        with self._lock:
            if not self._cached_manifest:
                return None
            entry = self._cached_manifest["plugins"].get(plugin_id)
            return dict(entry) if entry else None

    def get_hub_manifest_entry(self):
        """Return the validated catalog entry for Hub core, if cached."""
        with self._lock:
            if not self._cached_manifest:
                return None
            return dict(self._cached_manifest["hub"])

    def mark_plugin_pending(self, plugin_id, version, staged=False):
        """Record a plugin install/upgrade awaiting Hub restart."""
        with self._lock:
            self._pending_plugins[plugin_id] = {
                "version": str(version),
                "staged": bool(staged),
            }

    def _set_active_operation(self, operation):
        with self._lock:
            self._active_operation = dict(operation) if operation else None

    def _update_active_operation(self, **fields):
        with self._lock:
            if self._active_operation is not None:
                self._active_operation.update(fields)

    def _assert_no_active_tasks(self):
        active = list(self._active_tasks_provider() or [])
        if active:
            raise UpdateConflictError(
                f"{', '.join(active)} is still working. Let it finish or cancel it before updating."
            )

    def _ensure_manifest_loaded(self):
        with self._lock:
            has_manifest = self._cached_manifest is not None
        if not has_manifest:
            status = self.check_for_updates(force=False)
            if status.get("error"):
                raise UpdateDownloadError(status["error"])

    def _validate_entry_download(self, entry, context):
        raw_sha256 = entry.get("sha256")
        if not isinstance(raw_sha256, str) or not _SHA256_RE.fullmatch(raw_sha256.strip()):
            raise UpdateIntegrityError(
                f"Manifest {context} field 'sha256' must be a 64-character hex digest"
            )
        expected_sha256 = raw_sha256.strip().lower()
        download_url = validate_release_url(
            entry.get("download_url"),
            allowed_base_url=self.allowed_base_url,
            allow_test_http=self.allow_test_http,
        )
        return download_url, expected_sha256

    def _download_entry_to_file(
        self,
        *,
        entry,
        dest_path,
        download_url,
        expected_sha256,
        kind,
        target_id,
        display_name,
        label,
    ):
        expected_size = entry.get("size_bytes")
        self._set_active_operation(
            {
                "kind": kind,
                "target_id": target_id,
                "name": display_name,
                "version": entry.get("version"),
                "stage": "downloading",
                "progress": 0.0,
                "downloaded_bytes": 0,
                "total_bytes": expected_size,
                "message": f"Downloading {display_name}...",
            }
        )

        def on_progress(downloaded_bytes, header_total):
            total = header_total if (header_total and header_total > 0) else expected_size
            pct = min(100.0, round((downloaded_bytes * 100.0) / total, 1)) if (total and total > 0) else None
            self._update_active_operation(
                stage="downloading",
                downloaded_bytes=downloaded_bytes,
                total_bytes=total,
                progress=pct,
            )

        actual_sha256 = download_release_archive(
            download_url,
            dest_path,
            expected_sha256=expected_sha256,
            allowed_base_url=self.allowed_base_url,
            allow_test_http=self.allow_test_http,
            timeout=self.download_timeout_seconds,
            max_bytes=self.max_download_bytes,
            on_progress=on_progress,
            label=label,
        )
        self._update_active_operation(
            stage="verifying",
            progress=100.0,
            message=f"Verifying {display_name}...",
        )
        return actual_sha256

    def install_plugin_from_catalog(
        self,
        plugin_id,
        *,
        external_plugins_dir,
        bundled_plugins_dir,
        runtime_root=None,
    ):
        """Download, verify SHA-256 fail-closed, and install/upgrade a plugin from the catalog."""
        if not isinstance(plugin_id, str) or not PLUGIN_ID_RE.fullmatch(plugin_id):
            raise ManifestValidationError("Invalid plugin id")

        self._assert_no_active_tasks()
        if not self._apply_lock.acquire(blocking=False):
            raise UpdateConflictError("Another update operation is already in progress.")

        try:
            self._assert_no_active_tasks()
            self._ensure_manifest_loaded()

            catalog_entry = self.get_manifest_entry_for_plugin(plugin_id)
            if catalog_entry is None:
                raise UpdateNotFoundError(f"Plugin '{plugin_id}' was not found in the release catalog")

            compatible, reason = self._check_plugin_compatibility(catalog_entry)
            if not compatible:
                raise UpdateConflictError(reason)

            local_plugins = {p["id"]: p for p in self._plugins_provider() if p.get("id")}
            local_entry = local_plugins.get(plugin_id)
            if (local_entry and local_entry.get("bundled")) or (
                bundled_plugins_dir and os.path.isdir(os.path.join(bundled_plugins_dir, plugin_id))
            ):
                raise PluginInstallError(f"'{plugin_id}' is built into Tools Hub and cannot be replaced")

            download_url, expected_sha256 = self._validate_entry_download(catalog_entry, f"plugin '{plugin_id}'")
            display_name = catalog_entry.get("name") or plugin_id

            download_dir = (
                external_plugins_dir
                if os.path.isdir(external_plugins_dir)
                else (runtime_root or tempfile.gettempdir())
            )
            os.makedirs(download_dir, exist_ok=True)
            fd, zip_path = tempfile.mkstemp(prefix=".remote-", suffix=".zip", dir=download_dir)
            os.close(fd)
            try:
                self._download_entry_to_file(
                    entry=catalog_entry,
                    dest_path=zip_path,
                    download_url=download_url,
                    expected_sha256=expected_sha256,
                    kind="plugin",
                    target_id=plugin_id,
                    display_name=display_name,
                    label=f"plugin '{plugin_id}'",
                )
                self._update_active_operation(
                    stage="installing",
                    progress=100.0,
                    message=f"Installing {display_name}...",
                )
                manifest = install_plugin_archive(
                    zip_path,
                    external_plugins_dir,
                    bundled_plugins_dir,
                    expected_plugin_id=plugin_id,
                )
            finally:
                try:
                    os.remove(zip_path)
                except OSError:
                    pass

            self.mark_plugin_pending(
                manifest["id"],
                manifest["version"],
                staged=bool(manifest.get("_staged")),
            )
            return manifest
        finally:
            self._set_active_operation(None)
            self._apply_lock.release()

    def apply_core_update(
        self,
        *,
        runtime_root,
        resource_root=None,
        port,
        launch_args=None,
        result_path=None,
        handoff_executor=None,
    ):
        """Download, verify, stage, and hand off a Hub core self-update."""
        self._assert_no_active_tasks()
        supported, reason = self._self_update_capability()
        if not supported:
            raise UpdateConflictError(reason)

        if not self._apply_lock.acquire(blocking=False):
            raise UpdateConflictError("Another update operation is already in progress.")

        staging_dir = None
        handoff_succeeded = False
        try:
            self._assert_no_active_tasks()
            self._ensure_manifest_loaded()

            hub_entry = self.get_hub_manifest_entry()
            if hub_entry is None:
                raise UpdateNotFoundError("Hub core release entry was not found in the release catalog")
            if compare_versions(hub_entry["version"], self.hub_version) <= 0:
                raise UpdateConflictError(
                    f"Tools Hub is already up to date (running v{self.hub_version}, catalog v{hub_entry['version']})."
                )

            download_url, expected_sha256 = self._validate_entry_download(hub_entry, "hub")
            runtime_abs = os.path.abspath(runtime_root)
            os.makedirs(runtime_abs, exist_ok=True)

            token = uuid.uuid4().hex[:8]
            fd, zip_path = tempfile.mkstemp(prefix=CORE_ZIP_PREFIX, suffix=".zip", dir=runtime_abs)
            os.close(fd)
            staging_dir = os.path.join(runtime_abs, f"{CORE_STAGING_PREFIX}{token}")

            try:
                actual_sha256 = self._download_entry_to_file(
                    entry=hub_entry,
                    dest_path=zip_path,
                    download_url=download_url,
                    expected_sha256=expected_sha256,
                    kind="hub",
                    target_id="hub",
                    display_name="Tools Hub Core",
                    label="Hub core",
                )
                self._update_active_operation(
                    stage="staging",
                    progress=100.0,
                    message="Staging Tools Hub Core...",
                )
                staged = stage_core_update_archive(
                    zip_path,
                    staging_dir,
                    resource_root=resource_root,
                )
            finally:
                try:
                    os.remove(zip_path)
                except OSError:
                    pass

            resolved_result_path = (
                os.path.abspath(result_path) if result_path else default_core_update_result_path(runtime_abs)
            )
            handoff_context = {
                "from_version": self.hub_version,
                "to_version": hub_entry["version"],
                "tag": hub_entry["tag"],
                "asset_name": hub_entry["asset_name"],
                "sha256": actual_sha256,
                "staging_dir": staged["staging_dir"],
                "runtime_dir": runtime_abs,
                "staged_exe": staged["staged_exe"],
                "staged_internal": staged["staged_internal"],
                "updater_script": staged["updater_script"],
                "result_path": resolved_result_path,
                "exiting_pid": os.getpid(),
                "port": int(port),
                "launch_args": list(launch_args or []),
            }

            if handoff_executor is not None:
                result = handoff_executor(handoff_context)
                handoff_succeeded = True
                return handoff_context, result

            spawn_detached_core_updater(handoff_context)
            handoff_succeeded = True
            return handoff_context, None
        finally:
            if not handoff_succeeded and staging_dir and os.path.isdir(staging_dir):
                shutil.rmtree(staging_dir, ignore_errors=True)
            self._set_active_operation(None)
            self._apply_lock.release()
