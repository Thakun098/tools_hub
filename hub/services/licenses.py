"""Collect and safely read third-party notices and license files from installed plugins."""

import os


NOTICES_FILENAME = "THIRD_PARTY_NOTICES.md"
LICENSES_DIRNAME = "licenses"
ALLOWED_LICENSE_EXTENSIONS = (".txt", ".md")


def _is_safe_license_filename(filename):
    if not isinstance(filename, str) or not filename:
        return False
    if "\x00" in filename or "/" in filename or "\\" in filename or ".." in filename:
        return False
    if filename in (".", ".."):
        return False
    return os.path.basename(filename) == filename


def _is_direct_child(parent_dir, candidate_path):
    try:
        real_parent = os.path.normcase(os.path.realpath(parent_dir))
        real_candidate = os.path.normcase(os.path.realpath(candidate_path))
    except OSError:
        return False
    return os.path.dirname(real_candidate) == real_parent


def _list_license_files(licenses_dir):
    if not os.path.isdir(licenses_dir):
        return []
    try:
        entries = sorted(os.listdir(licenses_dir))
    except OSError:
        return []
    result = []
    for entry in entries:
        if not entry.lower().endswith(ALLOWED_LICENSE_EXTENSIONS):
            continue
        candidate = os.path.join(licenses_dir, entry)
        if not os.path.isfile(candidate):
            continue
        if not _is_direct_child(licenses_dir, candidate):
            continue
        result.append(entry)
    return result


def collect_plugin_licenses(plugins):
    """Return license metadata for plugins that ship notices or license text files."""
    collected = []
    for plugin in plugins or ():
        plugin_dir = plugin.get("_dir")
        if not isinstance(plugin_dir, (str, os.PathLike)) or not os.path.isdir(plugin_dir):
            continue

        notices_markdown = None
        notices_path = os.path.join(plugin_dir, NOTICES_FILENAME)
        if os.path.isfile(notices_path) and _is_direct_child(plugin_dir, notices_path):
            try:
                with open(notices_path, "r", encoding="utf-8", errors="replace") as handle:
                    notices_markdown = handle.read()
            except OSError:
                notices_markdown = None

        license_files = _list_license_files(os.path.join(plugin_dir, LICENSES_DIRNAME))
        if notices_markdown is None and not license_files:
            continue

        plugin_id = plugin.get("id", "")
        collected.append(
            {
                "id": plugin_id,
                "name": plugin.get("name", plugin_id or "unknown"),
                "version": plugin.get("version", "0.0.0"),
                "notices_markdown": notices_markdown,
                "license_files": license_files,
            }
        )
    return collected


def read_plugin_license_file(plugins, plugin_id, filename):
    """Safely read a single license file directly inside <plugin_dir>/licenses/."""
    if not _is_safe_license_filename(filename):
        return None, "invalid_filename"

    target_plugin = None
    for plugin in plugins or ():
        if plugin.get("id") == plugin_id:
            target_plugin = plugin
            break
    if target_plugin is None:
        return None, "not_found"

    plugin_dir = target_plugin.get("_dir")
    if not isinstance(plugin_dir, (str, os.PathLike)) or not os.path.isdir(plugin_dir):
        return None, "not_found"

    licenses_dir = os.path.join(plugin_dir, LICENSES_DIRNAME)
    if filename not in _list_license_files(licenses_dir):
        return None, "not_found"

    candidate = os.path.join(licenses_dir, filename)
    if not _is_direct_child(licenses_dir, candidate):
        return None, "not_found"

    try:
        with open(candidate, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read(), None
    except OSError:
        return None, "not_found"
