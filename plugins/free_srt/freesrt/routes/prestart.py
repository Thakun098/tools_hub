"""Request-side lifecycle shared by routes that start a reserved job.

A ``Prestart`` owns one claimed job between its reservation and its worker
thread: the temp files the request created, and the terminal state and cleanup
of every way the request can end early. Routes supply only their own checks
and the id key of their JSON responses.
"""

import threading

from flask import jsonify
from werkzeug.exceptions import BadRequest, ClientDisconnected

from ..diagnostics import redact_diagnostic
from ..files import safe_remove
from ..jobs import JobCancelled, ReservationError, check_cancelled


class Prestart:
    def __init__(self, jobs, job, id_key, identifier, default_code):
        self.jobs = jobs
        self.job = job
        self.id_key = id_key
        self.identifier = identifier
        self.default_code = default_code
        self._owned = []

    @classmethod
    def claim(cls, jobs, kind, identifier, *, id_key, default_code, parent_task_id=None):
        """Return ``(prestart, None)``, or ``(None, error_response)`` when the claim fails."""
        try:
            job = jobs.claim(kind, identifier, parent_task_id=parent_task_id)
        except ReservationError as error:
            return None, (jsonify(error={"code": error.code, "message": str(error)}), error.http_status)
        return cls(jobs, job, id_key, identifier, default_code), None

    def own(self, path):
        """Remove ``path`` if the request ends before the worker takes over."""
        self._owned.append(path)

    def check(self):
        check_cancelled(self.job)

    def preflighting(self):
        check_cancelled(self.job)
        self.jobs.set_prestart_status(self.job, "preflighting")

    def _release(self):
        for path in self._owned:
            safe_remove(path)

    def fail(self, message, code=None, http_status=400):
        self._release()
        safe_message = redact_diagnostic(message, self.job)
        self.jobs.finish_prestart(self.job, "failed", safe_message)
        return jsonify(
            {"error": safe_message, "code": code or self.default_code, self.id_key: self.identifier},
        ), http_status

    def cancelled(self):
        self._release()
        self.jobs.finish_prestart(self.job, "cancelled")
        return jsonify({self.id_key: self.identifier, "status": "cancelled"}), 409

    def launch(self, target, args, kwargs=None, *, log=None, **fields):
        """Commit ``queued`` (failing if cancelled) and hand the job to its worker."""
        self.jobs.commit(self.job, status="queued", log=log, **fields)
        threading.Thread(target=target, args=args, kwargs=kwargs or {}, daemon=True).start()
        return jsonify({self.id_key: self.identifier, "status": "queued"})

    def run(self, body, classify):
        """Run ``body()`` and turn every early exit into a terminal state.

        ``classify(error)`` maps a route-specific exception to
        ``(code, http_status)``; it returns None to let the error propagate.
        """
        try:
            return body()
        except (JobCancelled, ClientDisconnected):
            return self.cancelled()
        except BadRequest as error:
            return self.fail(error, "request_parse_failed", 400)
        except Exception as error:
            mapped = classify(error)
            if mapped is None:
                raise
            code, http_status = mapped
            return self.fail(error, code, http_status)
