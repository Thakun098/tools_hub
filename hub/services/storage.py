"""Disk usage diagnostics, safe cache/output cleanup, and log tail reader."""

import math
import os
import re
import shutil
import time

STORAGE_CATEGORIES = (
    ("models", "models"),
    ("runtimes", "runtimes"),
    ("uploads", "uploads"),
    ("outputs", "outputs"),
    ("data", os.path.join("data", "plugins")),
)

CLEANABLE_CATEGORIES = {
    "uploads": "uploads",
    "outputs": "outputs",
}

ALLOWED_LOG_FILES = frozenset({"hub.log", "hub_startup.log"})
PLUGIN_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _dir_stats(root):
    total_bytes = 0
    file_count = 0
    if not os.path.isdir(root):
        return 0, 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for filename in filenames:
            path = os.path.join(dirpath, filename)
            try:
                if os.path.islink(path):
                    continue
                total_bytes += os.path.getsize(path)
                file_count += 1
            except OSError:
                continue
    return total_bytes, file_count


def get_storage_summary(hub_paths, plugins=None):
    """Return disk-usage breakdown per plugin across runtime storage categories."""
    runtime_root = hub_paths.runtime_root
    plugin_names = {
        plugin["id"]: plugin.get("name", plugin["id"])
        for plugin in (plugins or [])
        if plugin.get("id")
    }
    discovered_ids = set(plugin_names)

    for _label, rel_dir in STORAGE_CATEGORIES:
        category_root = os.path.join(runtime_root, rel_dir)
        if not os.path.isdir(category_root):
            continue
        try:
            for entry in os.listdir(category_root):
                if os.path.isdir(os.path.join(category_root, entry)):
                    discovered_ids.add(entry)
        except OSError:
            continue

    per_plugin = []
    grand_total = 0
    for plugin_id in sorted(discovered_ids):
        categories = {}
        plugin_total = 0
        for label, rel_dir in STORAGE_CATEGORIES:
            path = os.path.join(runtime_root, rel_dir, plugin_id)
            size_bytes, file_count = _dir_stats(path)
            categories[label] = {"bytes": size_bytes, "files": file_count}
            plugin_total += size_bytes
        grand_total += plugin_total
        per_plugin.append({
            "id": plugin_id,
            "name": plugin_names.get(plugin_id, plugin_id),
            "total_bytes": plugin_total,
            "categories": categories,
        })

    disk_free = None
    disk_total = None
    try:
        usage = shutil.disk_usage(runtime_root)
        disk_free = usage.free
        disk_total = usage.total
    except OSError:
        pass

    return {
        "runtime_root": runtime_root,
        "total_bytes": grand_total,
        "disk_free_bytes": disk_free,
        "disk_total_bytes": disk_total,
        "plugins": per_plugin,
    }


def cleanup_storage(
    hub_paths,
    plugin_id=None,
    categories=("outputs", "uploads"),
    max_age_hours=24.0,
    active_plugins=None,
):
    """Delete old files under outputs/ and uploads/, skipping plugins with active tasks."""
    if plugin_id is not None:
        if not isinstance(plugin_id, str) or not PLUGIN_ID_RE.fullmatch(plugin_id):
            raise ValueError("Invalid plugin_id")

    if isinstance(max_age_hours, bool):
        raise ValueError("max_age_hours must be a number")
    try:
        max_age_hours = float(max_age_hours)
    except (TypeError, ValueError) as error:
        raise ValueError("max_age_hours must be a number") from error
    if not math.isfinite(max_age_hours):
        raise ValueError("max_age_hours must be a finite number")
    if max_age_hours < 0:
        raise ValueError("max_age_hours must be >= 0")

    selected = []
    for cat in categories or ():
        if cat not in CLEANABLE_CATEGORIES:
            raise ValueError(f"Unsupported cleanup category: {cat}")
        if cat not in selected:
            selected.append(cat)
    if not selected:
        raise ValueError("At least one cleanup category is required")

    active_set = set(active_plugins or ())
    cutoff = time.time() - (max_age_hours * 3600.0)
    deleted_files = 0
    freed_bytes = 0
    skipped_plugins = set()

    for cat in selected:
        cat_root = os.path.join(hub_paths.runtime_root, CLEANABLE_CATEGORIES[cat])
        if not os.path.isdir(cat_root):
            continue
        if plugin_id is not None:
            targets = [plugin_id]
        else:
            try:
                targets = [
                    entry
                    for entry in os.listdir(cat_root)
                    if os.path.isdir(os.path.join(cat_root, entry))
                ]
            except OSError:
                targets = []

        for pid in targets:
            if pid in active_set:
                skipped_plugins.add(pid)
                continue
            target_dir = os.path.join(cat_root, pid)
            if not os.path.isdir(target_dir):
                continue
            for dirpath, dirnames, filenames in os.walk(target_dir, topdown=False):
                for filename in filenames:
                    file_path = os.path.join(dirpath, filename)
                    try:
                        if os.path.islink(file_path):
                            continue
                        stat = os.stat(file_path)
                        if max_age_hours > 0 and stat.st_mtime > cutoff:
                            continue
                        os.remove(file_path)
                        deleted_files += 1
                        freed_bytes += stat.st_size
                    except OSError:
                        continue
                for dirname in dirnames:
                    sub_path = os.path.join(dirpath, dirname)
                    try:
                        os.rmdir(sub_path)
                    except OSError:
                        pass

    return {
        "deleted_files": deleted_files,
        "freed_bytes": freed_bytes,
        "skipped_plugins": sorted(skipped_plugins),
    }


def read_log_tail(runtime_root, filename="hub.log", max_lines=200, max_bytes=262144):
    """Read the last `max_lines` of hub.log or hub_startup.log safely."""
    if filename not in ALLOWED_LOG_FILES:
        raise ValueError(f"Unsupported log file: {filename}")
    max_lines = max(1, min(2000, int(max_lines)))
    log_path = os.path.join(runtime_root, filename)
    if not os.path.isfile(log_path):
        return {"filename": filename, "exists": False, "lines": [], "truncated": False}
    try:
        file_size = os.path.getsize(log_path)
        truncated = file_size > max_bytes
        with open(log_path, "rb") as handle:
            if truncated:
                handle.seek(-max_bytes, os.SEEK_END)
            raw = handle.read()
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        if truncated and lines:
            lines = lines[1:]
        if len(lines) > max_lines:
            lines = lines[-max_lines:]
            truncated = True
        return {"filename": filename, "exists": True, "lines": lines, "truncated": truncated}
    except OSError:
        return {"filename": filename, "exists": False, "lines": [], "truncated": False}
