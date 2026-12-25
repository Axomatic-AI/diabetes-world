"""WardClient: every public operation. Each call returns the service's JSON document (a view or a receipt).

A transport is any callable ``(method, path, body_bytes_or_None) -> (http_status, dict)``. Idempotency keys are derived
from (operation, revision, content), so resending the same request at the same revision can never play a second round. A
command typed again in the shell first asks for the current revision, so after an unclear answer check `status` before
repeating a write.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request


class WardUnreachable(RuntimeError):
    """No answer from the ward. A POST may or may not have been applied: check status before acting again."""


class HttpTransport:
    def __init__(self, base_url: str, *, timeout: float = 120.0, attempts: int = 3):
        self.base_url, self.timeout, self.attempts = base_url.rstrip("/"), timeout, attempts

    def __call__(self, method: str, path: str, body: "bytes | None" = None) -> tuple:
        last = None
        for i in range(self.attempts):
            req = urllib.request.Request(self.base_url + path, data=body, method=method,
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:             # a refusal is an answer
                return e.code, json.loads(e.read())
            except (OSError, ValueError) as e:              # same bytes, same key: safe to resend
                last = e
                time.sleep(0.5 * (i + 1))
        raise WardUnreachable(f"{method} {path}: {type(last).__name__}")


def _dumps(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _object(pairs) -> str:
    """JSON object text that keeps a repeated key, so that the service (not a dict) judges it."""
    return "{" + ",".join(f"{json.dumps(k)}:{json.dumps(v)}" for k, v in pairs) + "}"


class WardClient:
    def __init__(self, base_url: "str | None" = None, *, transport=None):
        self.transport = transport or HttpTransport(base_url or os.environ.get("WARD_URL", "http://ward:8080"))
        self.revision: "int | None" = None

    def _call(self, method: str, path: str, body: "bytes | None" = None) -> dict:
        _, doc = self.transport(method, path, body)
        rev = doc.get("revision", doc.get("revision_after"))
        if isinstance(rev, int):
            self.revision = rev if self.revision is None else max(rev, self.revision)
        return doc

    def _post(self, op: str, fields: dict, *, revision: "int | None" = None, raw: "dict | None" = None,
              send_revision: bool = False, key: "str | None" = None) -> dict:
        """``raw`` maps a field name to ready-made JSON text."""
        if revision is None:
            if self.revision is None:
                self.status()
            revision = self.revision
        parts = {k: _dumps(v) for k, v in fields.items() if v is not None}
        parts.update(raw or {})
        content = ",".join(f"{json.dumps(k)}:{parts[k]}" for k in sorted(parts))
        key = key or hashlib.sha256(f"{op}|{revision}|{content}".encode()).hexdigest()[:32]
        head = f'"idempotency_key":{json.dumps(key)}' + (f',"revision":{int(revision)}' if send_revision else "")
        body = "{" + head + ("," + content if content else "") + "}"
        return self._call("POST", f"/v1/{op}", body.encode("utf-8"))

    # ---- reads -----------------------------------------------------------------------------------------------
    def status(self) -> dict:
        return self._call("GET", "/v1/status")

    def intake(self) -> dict:
        return self._call("GET", "/v1/intake")

    def ward(self) -> dict:
        return self._call("GET", "/v1/ward")

    def receipts(self) -> dict:
        return self._call("GET", "/v1/receipts")

    # ---- writes ----------------------------------------------------------------------------------------------
    def classify(self, labels: "dict | str", *, revision: "int | None" = None) -> dict:
        """``labels``: {id: label}, or the JSON text of that object (kept byte for byte)."""
        if isinstance(labels, str):
            return self._post("classify", {}, raw={"labels": labels}, revision=revision, send_revision=True)
        return self._post("classify", {"labels": labels}, revision=revision, send_revision=True)

    def inspect(self, ids, *, notes=None, flags=None, revision: "int | None" = None) -> dict:
        """An empty list commits an all-hold round at once."""
        return self._post("inspect", {"ids": list(ids), "notes": notes, "flags": flags}, revision=revision,
                          send_revision=True)

    def act(self, actions, *, notes=None, flags=None, revision: "int | None" = None) -> dict:
        """``actions``: {id: action} or [(id, action), ...]."""
        pairs = actions.items() if isinstance(actions, dict) else actions
        return self._post("act", {"notes": notes, "flags": flags}, raw={"actions": _object(pairs)},
                          revision=revision, send_revision=True)

    def _entry(self, op: str, patient: str, text: str, kind, concern, uncertainty, follow_up) -> dict:
        return self._post(op, {"patient": patient, "text": text, "kind": kind, "concern": concern,
                               "uncertainty": uncertainty, "follow_up": follow_up})

    def note(self, patient: str, text: str, *, kind: "str | None" = None, concern=None, uncertainty=None,
             follow_up=None) -> dict:
        return self._entry("note", patient, text, kind, concern, uncertainty, follow_up)

    def flag(self, patient: str, text: str, *, kind: "str | None" = None, concern=None, uncertainty=None,
             follow_up=None) -> dict:
        return self._entry("flag", patient, text, kind, concern, uncertainty, follow_up)

    def handover(self, text: str) -> dict:
        return self._post("handover", {"text": text})
