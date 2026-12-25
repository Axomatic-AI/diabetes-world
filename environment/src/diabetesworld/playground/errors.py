"""Fixed public error codes. The message is chosen here by code, never taken from an exception."""
from __future__ import annotations

from typing import Optional

CODES: dict[str, tuple[int, str]] = {
    "invalid_request": (400, "The request is not valid."),
    "no_match": (409, "No stored patient matches these filters. Clear a filter and try again."),
    "unknown_patient": (404, "That patient is not in the library."),
    "no_management": (409, "This case ends after the assessment. It has no treatment episode."),
    "wrong_stage": (409, "This step is not available for this case yet."),
    "lab_service_unavailable": (503, "The lab service is unavailable. Nothing was recorded. Try again."),
    "bad_origin": (403, "The request did not come from this application."),
    "not_found": (404, "Not found."),
    "stale_revision": (409, "This run has moved on. Reload it and try again."),
    "op_conflict": (409, "This operation id was already used for a different request."),
    "episode_over": (409, "The 14 days are complete. No further decision is possible."),
    "episode_truncated": (409, "The simulator stopped this run early. It cannot be continued."),
    "restore_mismatch": (500, "The saved run could not be reproduced exactly, so it was not changed."),
    "internal": (500, "Something went wrong. The saved run was not changed."),
}


class ApiError(Exception):
    def __init__(self, code: str, revision: Optional[int] = None):
        super().__init__(code)
        self.code, self.revision = code, revision
        self.status, self.message = CODES[code]
