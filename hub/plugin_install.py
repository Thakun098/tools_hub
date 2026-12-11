"""Install and uninstall plugin ZIPs built by hub.plugin_package in the external plugins folder."""

import json
import logging
import os
import re
import shutil
import threading
import uuid
import zipfile
from pathlib import PurePosixPath

from hub.plugin_loader import PLUGIN_ID_RE, discover_plugins, entry_point_path, validate_manifest

log = logging.getLogger("hub")

MAX_UNPACKED_BYTES = 4 * 1024 ** 3
MAX_ENTRIES = 20_000
MAX_MANIFEST_BYTES = 1024 * 1024
EXTRACT_CHUNK_BYTES = 64 * 1024
WINDOWS_DEVICE_NAME = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$", re.IGNORECASE)
_install_lock = threading.Lock()


class PluginInstallError(ValueError):
    pass


def _check_entry_name(name):
    path = PurePosixPath(name)
    if not path.parts or "\\" in name or name.startswith("/") or ":" in name:
        raise PluginInstallError(f"unsafe path in ZIP: {name}")
    for part in path.parts:
        if part in (".", "..") or part != part.rstrip(". ") or WINDOWS_DEVICE_NAME.match(part):
            raise PluginInstallError(f"unsafe path in ZIP: {name}")
    return path


def _archive_root(archive):
    infos = archive.infolist()
    if not infos:
        raise PluginInstallError("ZIP is empty")
    if len(infos) > MAX_ENTRIES:
        raise PluginInstallError("ZIP has too many entries")
    roots = set()
    seen = set()
    unpacked = 0
    for info in infos:
        path = _check_entry_name(info.filename)
        if info.external_attr >> 16 & 0o170000 == 0o120000:
            raise PluginInstallError(f"symbolic link in ZIP: {info.filename}")
        folded = path.as_posix().casefold()
        if folded in seen:
            raise PluginInstallError(f"ZIP has two entries that are the same file on Windows: {info.filename}")
        seen.add(folded)
        roots.add(path.parts[0])
        unpacked += info.file_size
    if unpacked > MAX_UNPACKED_BYTES:
        raise PluginInstallError("ZIP unpacks to more than 4 GB")
    if len(roots) != 1:
        raise PluginInstallError("ZIP must contain exactly one top-level plugin folder")
    return roots.pop()


def _extract_archive_checked(archive, staging):
    """Stream-extract archive while enforcing MAX_UNPACKED_BYTES on actual decompressed bytes."""
    total_written = 0
    staging_abs = os.path.abspath(staging)
    os.makedirs(staging_abs, exist_ok=True)
    for info in archive.infolist():
        rel_path = _check_entry_name(info.filename)
        dest_path = os.path.abspath(os.path.join(staging_abs, *rel_path.parts))
        if os.path.commonpath([staging_abs, dest_path]) != staging_abs:
            raise PluginInstallError(f"unsafe path in ZIP: {info.filename}")
        if info.is_dir():
            os.makedirs(dest_path, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        with archive.open(info, "r") as src, open(dest_path, "wb") as dst:
            while True:
                chunk = src.read(EXTRACT_CHUNK_BYTES)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > MAX_UNPACKED_BYTES:
                    raise PluginInstallError("ZIP unpacks to more than 4 GB")
                dst.write(chunk)


def _read_staged_manifest(plugin_dir, plugin_id):
    manifest_path = os.path.join(plugin_dir, "plugin.json")
    try:
        if os.path.getsize(manifest_path) > MAX_MANIFEST_BYTES:
            raise PluginInstallError("plugin.json is larger than 1 MB")
        with open(manifest_path, encoding="utf-8") as manifest_file:
            manifest = json.load(manifest_file)
    except FileNotFoundError as error:
        raise PluginInstallError(f"ZIP is missing {plugin_id}/plugin.json") from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PluginInstallError(f"plugin.json is not valid JSON: {error}") from error
    if not isinstance(manifest, dict) or manifest.get("id") != plugin_id:
        raise PluginInstallError("plugin.json id must match the ZIP's top-level folder")
    try:
        validate_manifest(manifest, plugin_dir)
    except ValueError as error:
        raise PluginInstallError(f"invalid plugin: {error}") from error
    if not os.path.isfile(entry_point_path(plugin_dir, manifest["entry_point"])):
        raise PluginInstallError(f"invalid plugin: entry point file for {manifest['entry_point']} is missing")
    return manifest


def _check_conflicts(manifest, other_plugins):
    for other in other_plugins:
        if other.get("id") == manifest["id"]:
            continue
        for field in ("python_package", "url_prefix"):
            if other.get(field) == manifest[field]:
                raise PluginInstallError(
                    f"{field} {manifest[field]} is already used by the {other.get('name', other.get('id'))} plugin"
                )


def _remove_tree(path):
    shutil.rmtree(path, ignore_errors=True)


def _remove_marker(path):
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.exists(path):
            os.remove(path)
    except OSError as error:
        log.warning("Could not remove marker %s: %s", path, error)


def _apply_pending_upgrade(plugins_root, pending_path, plugin_id):
    target = os.path.join(plugins_root, plugin_id)
    backup = None
    token = uuid.uuid4().hex[:8]
    if os.path.exists(target):
        backup = os.path.join(plugins_root, f".backup-{plugin_id}-{token}")
        try:
            os.replace(target, backup)
        except OSError as error:
            log.warning("Could not apply staged upgrade for %s (target still locked): %s", plugin_id, error)
            return
    try:
        os.replace(pending_path, target)
    except OSError as error:
        log.warning("Could not move staged upgrade %s into place: %s", plugin_id, error)
        if backup:
            try:
                os.replace(backup, target)
            except OSError as restore_error:
                log.warning("Could not restore backup %s for %s: %s", backup, plugin_id, restore_error)
        return
    if backup:
        _remove_tree(backup)
    log.info("Applied staged upgrade for plugin %s", plugin_id)


def _apply_pending_delete(plugins_root, marker_path, plugin_id):
    target = os.path.join(plugins_root, plugin_id)
    if os.path.exists(target):
        try:
            shutil.rmtree(target)
        except OSError as error:
            log.warning("Could not complete staged uninstall for %s: %s", plugin_id, error)
            return
    _remove_marker(marker_path)
    log.info("Completed staged uninstall for plugin %s", plugin_id)


def recover_interrupted_installs(plugins_root):
    """Recover interrupted installs and apply staged Windows upgrades/uninstalls before plugin load."""
    if not os.path.isdir(plugins_root):
        return
    try:
        entries = sorted(os.listdir(plugins_root))
    except OSError as error:
        log.warning("Could not inspect external plugins folder %s: %s", plugins_root, error)
        return

    # 1. Clean leftover temp install dirs and restore interrupted backups first.
    for entry in entries:
        path = os.path.join(plugins_root, entry)
        if entry.startswith(".install-"):
            _remove_tree(path)
        elif entry.startswith((".upload-", ".remote-")):
            _remove_marker(path)
        elif entry.startswith(".backup-"):
            plugin_id = entry[len(".backup-"):].rsplit("-", 1)[0]
            target = os.path.join(plugins_root, plugin_id)
            if os.path.exists(target):
                _remove_tree(path)
            else:
                try:
                    os.replace(path, target)
                except OSError as error:
                    log.warning("Could not restore backup %s to %s: %s", path, target, error)

    # 2. Apply staged deletes, then staged upgrades.
    for entry in entries:
        path = os.path.join(plugins_root, entry)
        if entry.startswith(".pending-delete-"):
            plugin_id = entry[len(".pending-delete-"):]
            if PLUGIN_ID_RE.fullmatch(plugin_id):
                _apply_pending_delete(plugins_root, path, plugin_id)
            else:
                _remove_marker(path)
    for entry in entries:
        path = os.path.join(plugins_root, entry)
        if entry.startswith(".pending-") and not entry.startswith(".pending-delete-"):
            plugin_id = entry[len(".pending-"):]
            if PLUGIN_ID_RE.fullmatch(plugin_id) and os.path.isdir(path):
                _apply_pending_upgrade(plugins_root, path, plugin_id)
            else:
                _remove_marker(path)


def install_plugin_archive(zip_path, plugins_root, bundled_root, expected_plugin_id=None):
    """Validate and install a plugin ZIP; return its manifest. The Hub must restart to load it."""
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as error:
        raise PluginInstallError("file is not a valid ZIP") from error
    with archive, _install_lock:
        plugin_id = _archive_root(archive)
        if expected_plugin_id is not None and plugin_id != expected_plugin_id:
            raise PluginInstallError(
                f"archive plugin id '{plugin_id}' does not match expected '{expected_plugin_id}'"
            )
        installed = discover_plugins([bundled_root, plugins_root])
        bundled = os.path.normcase(os.path.abspath(bundled_root))
        if any(p.get("id") == plugin_id and os.path.normcase(os.path.dirname(p["_dir"])) == bundled for p in installed):
            raise PluginInstallError(f"'{plugin_id}' is built into Tools Hub and cannot be replaced")
        os.makedirs(plugins_root, exist_ok=True)
        token = uuid.uuid4().hex[:8]
        staging = os.path.join(plugins_root, f".install-{plugin_id}-{token}")
        try:
            try:
                _extract_archive_checked(archive, staging)
            except PluginInstallError:
                raise
            except (OSError, zipfile.BadZipFile, RuntimeError) as error:
                raise PluginInstallError(f"could not unpack the ZIP: {error}") from error
            staged_plugin = os.path.join(staging, plugin_id)
            manifest = _read_staged_manifest(staged_plugin, plugin_id)
            _check_conflicts(manifest, installed)
            staged_for_restart = _swap_into_place(staged_plugin, plugins_root, plugin_id, token)
            if staged_for_restart:
                manifest["_staged"] = True
        finally:
            _remove_tree(staging)
    return manifest


def _swap_into_place(staged_plugin, plugins_root, plugin_id, token):
    """Move staged plugin into place; stage as .pending-<id> if locked on Windows.

    Returns True if the upgrade was staged for the next restart, False if swapped immediately.
    """
    target = os.path.join(plugins_root, plugin_id)
    pending_delete = os.path.join(plugins_root, f".pending-delete-{plugin_id}")
    if os.path.exists(pending_delete):
        _remove_marker(pending_delete)

    backup = None
    if os.path.exists(target):
        backup = os.path.join(plugins_root, f".backup-{plugin_id}-{token}")
        try:
            os.replace(target, backup)
        except OSError as error:
            pending = os.path.join(plugins_root, f".pending-{plugin_id}")
            if os.path.exists(pending):
                _remove_tree(pending)
            try:
                os.replace(staged_plugin, pending)
            except OSError as stage_error:
                raise PluginInstallError(
                    f"the installed {plugin_id} is in use and could not be staged for restart: {stage_error}"
                ) from error
            log.info("Plugin %s is in use; staged upgrade at %s for next restart", plugin_id, pending)
            return True
    try:
        os.replace(staged_plugin, target)
    except OSError as error:
        if backup:
            try:
                os.replace(backup, target)
            except OSError:
                raise PluginInstallError(
                    f"could not install {plugin_id} ({error}); the previous version is kept at {backup} "
                    "and is restored the next time Tools Hub starts"
                ) from error
        raise PluginInstallError(f"could not install {plugin_id}: {error}") from error
    if backup:
        _remove_tree(backup)
    return False


def uninstall_plugin(plugin_id, external_plugins, bundled_root=None):
    """Uninstall an external plugin, falling back to .pending-delete-<id> if files are locked."""
    if not isinstance(plugin_id, str) or not PLUGIN_ID_RE.fullmatch(plugin_id):
        raise PluginInstallError("invalid plugin id")

    with _install_lock:
        if bundled_root and os.path.isdir(os.path.join(bundled_root, plugin_id)):
            raise PluginInstallError(f"'{plugin_id}' is built into Tools Hub and cannot be uninstalled")

        target = os.path.join(external_plugins, plugin_id)
        pending = os.path.join(external_plugins, f".pending-{plugin_id}")
        has_target = os.path.isdir(target)
        has_pending = os.path.isdir(pending)
        if not has_target and not has_pending:
            raise PluginInstallError(f"Plugin '{plugin_id}' is not installed")

        if has_pending:
            _remove_tree(pending)

        pending_delete = False
        if has_target:
            try:
                shutil.rmtree(target)
            except OSError as error:
                marker = os.path.join(external_plugins, f".pending-delete-{plugin_id}")
                os.makedirs(external_plugins, exist_ok=True)
                try:
                    with open(marker, "w", encoding="utf-8") as handle:
                        handle.write(plugin_id)
                except OSError as marker_error:
                    raise PluginInstallError(f"could not uninstall {plugin_id}: {marker_error}") from error
                log.info("Plugin %s is in use; scheduled uninstall for next restart (%s)", plugin_id, error)
                pending_delete = True

        return {
            "id": plugin_id,
            "removed": not pending_delete,
            "pending_delete": pending_delete,
            "restart_required": True,
        }
