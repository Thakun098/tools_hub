"""Install a plugin ZIP built by hub.plugin_package into the external plugins folder."""

import json
import os
import re
import shutil
import threading
import uuid
import zipfile
from pathlib import PurePosixPath

from hub.plugin_loader import discover_plugins, entry_point_path, validate_manifest

MAX_UNPACKED_BYTES = 4 * 1024 ** 3
MAX_ENTRIES = 20_000
MAX_MANIFEST_BYTES = 1024 * 1024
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


def recover_interrupted_installs(plugins_root):
    """Put back plugins whose update was interrupted between the two renames, and drop leftover work folders."""
    if not os.path.isdir(plugins_root):
        return
    for entry in os.listdir(plugins_root):
        path = os.path.join(plugins_root, entry)
        if entry.startswith(".install-"):
            _remove_tree(path)
        elif entry.startswith(".backup-"):
            plugin_id = entry[len(".backup-"):].rsplit("-", 1)[0]
            target = os.path.join(plugins_root, plugin_id)
            if os.path.exists(target):
                _remove_tree(path)
            else:
                os.replace(path, target)


def install_plugin_archive(zip_path, plugins_root, bundled_root):
    """Validate and install a plugin ZIP; return its manifest. The Hub must restart to load it."""
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as error:
        raise PluginInstallError("file is not a valid ZIP") from error
    with archive, _install_lock:
        plugin_id = _archive_root(archive)
        installed = discover_plugins([bundled_root, plugins_root])
        bundled = os.path.normcase(os.path.abspath(bundled_root))
        if any(p.get("id") == plugin_id and os.path.normcase(os.path.dirname(p["_dir"])) == bundled for p in installed):
            raise PluginInstallError(f"'{plugin_id}' is built into Tools Hub and cannot be replaced")
        os.makedirs(plugins_root, exist_ok=True)
        token = uuid.uuid4().hex[:8]
        staging = os.path.join(plugins_root, f".install-{plugin_id}-{token}")
        try:
            try:
                archive.extractall(staging)
            except OSError as error:
                raise PluginInstallError(f"could not unpack the ZIP: {error}") from error
            staged_plugin = os.path.join(staging, plugin_id)
            manifest = _read_staged_manifest(staged_plugin, plugin_id)
            _check_conflicts(manifest, installed)
            _swap_into_place(staged_plugin, plugins_root, plugin_id, token)
        finally:
            _remove_tree(staging)
    return manifest


def _swap_into_place(staged_plugin, plugins_root, plugin_id, token):
    target = os.path.join(plugins_root, plugin_id)
    backup = None
    if os.path.exists(target):
        backup = os.path.join(plugins_root, f".backup-{plugin_id}-{token}")
        try:
            os.replace(target, backup)
        except OSError as error:
            raise PluginInstallError(
                f"the installed {plugin_id} is in use; stop its running jobs or restart Tools Hub, then try again"
            ) from error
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
