"""Thread-safe background task registry and SSE pub/sub bus for Tools Hub."""

import logging
import queue
import threading
import time

log = logging.getLogger("hub")

TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
RECENT_TERMINAL_TTL_SECONDS = 30.0
MAX_RECENT_TERMINAL = 32
SUBSCRIBER_QUEUE_MAXSIZE = 100
MAX_SUBSCRIBERS = 8


class HubTaskRegistry:
    """Tracks active background tasks across plugins and broadcasts SSE updates."""

    def __init__(self, max_subscribers=MAX_SUBSCRIBERS):
        self._lock = threading.RLock()
        self._tasks = {}
        self._callbacks = {}
        self._subscribers = {}
        self._max_subscribers = max(1, int(max_subscribers))
        self._closed = False

    def _public_copy(self, task):
        return {
            "plugin_id": task["plugin_id"],
            "task_id": task["task_id"],
            "title": task["title"],
            "stage": task["stage"],
            "status": task["status"],
            "progress": task["progress"],
            "eta_seconds": task["eta_seconds"],
            "cancellable": task["cancellable"],
            "created_at": task["created_at"],
            "updated_at": task["updated_at"],
        }

    def _prune_terminal_locked(self, now):
        expired = [
            key
            for key, task in self._tasks.items()
            if task["status"] in TERMINAL_STATUSES
            and (now - task["updated_at"]) > RECENT_TERMINAL_TTL_SECONDS
        ]
        for key in expired:
            self._tasks.pop(key, None)
            self._callbacks.pop(key, None)

        terminal = [
            (task["updated_at"], key)
            for key, task in self._tasks.items()
            if task["status"] in TERMINAL_STATUSES
        ]
        if len(terminal) > MAX_RECENT_TERMINAL:
            terminal.sort()
            for _, key in terminal[: len(terminal) - MAX_RECENT_TERMINAL]:
                self._tasks.pop(key, None)
                self._callbacks.pop(key, None)

    def report(
        self,
        plugin_id,
        task_id,
        title,
        stage="",
        status="running",
        progress=0.0,
        eta_seconds=None,
        cancel_callback=None,
    ):
        """Create or update a task entry and notify SSE subscribers."""
        key = (str(plugin_id), str(task_id))
        now = time.time()
        norm_progress = None
        if progress is not None:
            try:
                norm_progress = max(0.0, min(100.0, float(progress)))
            except (TypeError, ValueError):
                norm_progress = 0.0
        norm_eta = None
        if eta_seconds is not None:
            try:
                norm_eta = max(0.0, float(eta_seconds))
            except (TypeError, ValueError):
                norm_eta = None

        with self._lock:
            existing = self._tasks.get(key)
            created_at = existing["created_at"] if existing else now
            if cancel_callback is not None:
                self._callbacks[key] = cancel_callback
            elif status in TERMINAL_STATUSES:
                self._callbacks.pop(key, None)

            has_callback = callable(self._callbacks.get(key)) and status not in TERMINAL_STATUSES
            entry = {
                "plugin_id": key[0],
                "task_id": key[1],
                "title": str(title),
                "stage": str(stage or ""),
                "status": str(status or "running"),
                "progress": norm_progress,
                "eta_seconds": norm_eta,
                "cancellable": has_callback,
                "created_at": created_at,
                "updated_at": now,
            }
            self._tasks[key] = entry
            self._prune_terminal_locked(now)
            payload = self._public_copy(entry)

        self.publish({"type": "task_update", "task": payload})
        return payload

    def list_active(self):
        """Return active (non-terminal) tasks ordered by creation time."""
        now = time.time()
        with self._lock:
            self._prune_terminal_locked(now)
            active = [
                self._public_copy(task)
                for task in self._tasks.values()
                if task["status"] not in TERMINAL_STATUSES
            ]
        active.sort(key=lambda item: (item["created_at"], item["plugin_id"], item["task_id"]))
        return active

    def has_active_tasks(self, plugin_id=None):
        """Return True if any non-terminal task exists (optionally for one plugin)."""
        with self._lock:
            for task in self._tasks.values():
                if task["status"] in TERMINAL_STATUSES:
                    continue
                if plugin_id is None or task["plugin_id"] == plugin_id:
                    return True
        return False

    def active_plugin_ids(self):
        """Return sorted list of plugin IDs that currently have active tasks."""
        with self._lock:
            return sorted({
                task["plugin_id"]
                for task in self._tasks.values()
                if task["status"] not in TERMINAL_STATUSES
            })

    def cancel(self, plugin_id, task_id):
        """Request cancellation of a task via its registered cancel_callback.

        Returns (ok: bool, message: str, status_code: int).
        """
        key = (str(plugin_id), str(task_id))
        with self._lock:
            task = self._tasks.get(key)
            if task is None:
                return False, "Task not found", 404
            if task["status"] in TERMINAL_STATUSES:
                return False, "Task has already finished", 409
            callback = self._callbacks.get(key)
            if not callable(callback):
                return False, "Task does not support cancellation", 400

        try:
            callback()
        except Exception as error:
            log.exception("Cancel callback failed for %s/%s", plugin_id, task_id)
            return False, f"Could not cancel task: {error}", 500

        with self._lock:
            task = self._tasks.get(key)
            if task is not None and task["status"] not in TERMINAL_STATUSES:
                task["status"] = "cancelling"
                task["updated_at"] = time.time()
                payload = self._public_copy(task)
            else:
                payload = None
        if payload is not None:
            self.publish({"type": "task_update", "task": payload})
        return True, "Cancellation requested", 200

    @staticmethod
    def _signal_close(subscriber):
        while True:
            try:
                subscriber.get_nowait()
            except queue.Empty:
                break
        try:
            subscriber.put_nowait(None)
        except queue.Full:
            try:
                subscriber.get_nowait()
            except queue.Empty:
                pass
            try:
                subscriber.put_nowait(None)
            except queue.Full:
                pass

    def subscribe(self):
        """Create and register a subscriber queue for SSE events, evicting oldest above cap."""
        subscriber = queue.Queue(maxsize=SUBSCRIBER_QUEUE_MAXSIZE)
        evicted = []
        with self._lock:
            if self._closed:
                subscriber.put_nowait(None)
                return subscriber
            while len(self._subscribers) >= self._max_subscribers:
                oldest = next(iter(self._subscribers))
                self._subscribers.pop(oldest, None)
                evicted.append(oldest)
            self._subscribers[subscriber] = None
        for old in evicted:
            self._signal_close(old)
        return subscriber

    def unsubscribe(self, subscriber):
        """Remove a previously registered subscriber queue."""
        with self._lock:
            self._subscribers.pop(subscriber, None)

    def close(self):
        """Signal all active SSE subscribers with a shutdown sentinel."""
        with self._lock:
            self._closed = True
            subscribers = list(self._subscribers)
            self._subscribers.clear()
        for subscriber in subscribers:
            self._signal_close(subscriber)

    def publish(self, event):
        """Broadcast an event dict to all connected SSE subscribers without blocking."""
        if event is None:
            return
        with self._lock:
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                subscriber.put_nowait(event)
            except queue.Full:
                try:
                    subscriber.get_nowait()
                except queue.Empty:
                    pass
                try:
                    subscriber.put_nowait(event)
                except queue.Full:
                    pass
