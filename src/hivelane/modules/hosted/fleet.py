"""Operator-selected loopback Fleet. Never accept a destination or worker from a buyer."""

import http.client
import json
import re
from urllib.parse import urlsplit

from hivelane.errors import DomainError
from hivelane.modules.hosted.package import is_script


def _call(settings, operation, data, timeout):
    if not settings.hosted_fleet_url:
        raise ValueError("Fleet is not configured")
    conn = http.client.HTTPConnection(
        "127.0.0.1", urlsplit(settings.hosted_fleet_url).port, timeout=timeout
    )
    try:
        conn.request(
            "POST",
            "/v1/hosted/" + operation,
            json.dumps(data, ensure_ascii=False).encode(),
            {
                "Authorization": "Bearer " + settings.hosted_fleet_key,
                "Content-Type": "application/json",
            },
        )
        response = conn.getresponse()
        raw = response.read(65537)
        if response.status != 200 or len(raw) > 65536:
            raise ValueError("Fleet operation failed")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError("Invalid Fleet response")
        return result
    finally:
        conn.close()


def assign(settings, skill_id, *, files=None):
    if not settings.hosted_fleet_url:
        if files:
            raise DomainError(422, "Multi-file Skills require Kiro Fleet. Upload SKILL.md alone.")
        return None
    required = []
    if files:
        required.append("files")
        if any(is_script(name) for name in files):
            required.append("python")
    capabilities = {"require_" + name: True for name in required}
    try:
        data = _call(settings, "assign", dict(skill_id=skill_id, **capabilities), 5)
        if (
            set(data) == {"worker_id", "runtime", *required}
            and all(data[name] is True for name in required)
            and data["runtime"] == "kiro"
            and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", data["worker_id"])
        ):
            return data["worker_id"]
    except (OSError, ValueError, TypeError, http.client.HTTPException):
        pass
    if "python" in required:
        raise DomainError(503, "Kiro with Python sandbox support is unavailable. Try again later.")
    if "files" in required:
        raise DomainError(503, "Kiro with multi-file support is unavailable. Try again later.")
    raise DomainError(503, "Kiro assignment unavailable. Please try again.")


def turn(settings, row, skill, history, files):
    data = _call(
        settings,
        "turn",
        dict(
            skill_id=row["service_id"],
            worker_id=row["worker_id"],
            turn_id=row["turn_id"],
            skill=skill,
            history=[dict(item) for item in history],
            **({"files": files} if files else {}),
        ),
        90,
    )
    if data.pop("worker_id", None) != row["worker_id"]:
        raise ValueError("Wrong Fleet assignment")
    return json.dumps(data)
