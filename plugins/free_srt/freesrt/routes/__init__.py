"""Flask route registration grouped by application concern."""

from flask import request


def json_object_body():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    return payload
