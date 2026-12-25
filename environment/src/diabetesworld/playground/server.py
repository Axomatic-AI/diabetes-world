"""The HTTP surface: one origin serves the JSON API and the prebuilt interface. Nothing calls out."""
from __future__ import annotations

import ipaddress
import logging
import mimetypes
import re
import traceback
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException

from diabetesworld import __version__
from diabetesworld.playground import MEMORY
from diabetesworld.playground import library
from diabetesworld.playground.adapter import Adapter
from diabetesworld.playground.errors import ApiError
from diabetesworld.playground.schemas import (AdvanceJobReq, CaseState, CompareReq, Comparison, ContinueReq,
                                              CreateCaseReq, CreateJobReq, DecideReq, DiagnosisReq, DiagnosisResult,
                                              ErrorBody, ErrorEnvelope, Job, LabReq, M, OpId, Patient, Ready, StartReq,
                                              Unit, VerifyReq, Visit)
from diabetesworld.playground.sessions import SessionManager
from diabetesworld.playground.store_sqlite import SqliteStore

log = logging.getLogger("diabetesworld.playground")
STATIC = Path(__file__).resolve().parent / "static"
OWNER = "local"             # one local user; the store is a file in the data folder
CLIENT = "diabetesworld-playground"     # header every write must carry
MAX_BODY = 64 * 1024
_ID = re.compile(r"^[cjm][0-9a-f]{20}$")
_HEADERS = {
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; font-src 'self' data:; "
                               "style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"}
_NOT_BUILT = "The interface files are missing from this installation. The API is running.\n"


for _ext, _type in ((".js", "text/javascript"), (".css", "text/css"), (".svg", "image/svg+xml"), (".woff2", "font/woff2")):
    mimetypes.add_type(_type, _ext)     # Windows takes these from the registry, where .js can be text/plain


class ResetReq(M):
    op_id: str = OpId
    confirm: Literal[True]


def _error(e: ApiError) -> JSONResponse:
    body = ErrorEnvelope(error=ErrorBody(code=e.code, message=e.message, revision=e.revision))
    return JSONResponse(body.model_dump(), status_code=e.status)


def _check_write(request: Request) -> None:
    origin = request.headers.get("origin", "")
    if not origin or urlsplit(origin).netloc != request.headers.get("host") \
            or request.headers.get("x-requested-with") != CLIENT:
        raise ApiError("bad_origin")
    length = request.headers.get("content-length", "")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json" \
            or not length.isdigit() or int(length) > MAX_BODY:
        raise ApiError("invalid_request")


def _allowed_host(name: Optional[str], bound: str) -> bool:
    """DNS-rebinding guard. A rebinding page needs a domain name, so loopback names and the address the server was
    asked to listen on are enough; when it listens on every address, a literal IP address is accepted too."""
    if name in ("127.0.0.1", "localhost", "::1", bound):
        return True
    if bound in ("0.0.0.0", "::"):
        try:
            ipaddress.ip_address(name or "")
            return True
        except ValueError:
            return False
    return False


def create_app(data_dir: Path, host: str = "127.0.0.1") -> FastAPI:
    patients = library.patients()
    persistent = str(data_dir) != MEMORY
    store = SqliteStore(Path(data_dir) / "playground.sqlite3" if persistent else Path(MEMORY))
    sessions = SessionManager(Adapter(), store, patients)
    app = FastAPI(title="Diabetes World by Axomatic AI", version=__version__, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.sessions = sessions

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        api = request.url.path.startswith("/api/")
        try:
            if not _allowed_host(request.url.hostname, host):
                raise ApiError("bad_origin")
            if api and request.method not in ("GET", "HEAD"):
                _check_write(request)
            response = await call_next(request)
        except ApiError as e:
            response = _error(e)
        except Exception as e:      # never the exception text: it can carry private values
            at = traceback.extract_tb(e.__traceback__)[-1]
            log.error("unhandled %s at %s:%s", type(e).__name__, Path(at.filename).name, at.lineno)
            response = _error(ApiError("internal"))
        response.headers.update(_HEADERS)
        if api:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ApiError)
    async def on_api_error(request: Request, e: ApiError):
        return _error(e)

    @app.exception_handler(RequestValidationError)
    async def on_invalid(request: Request, e: RequestValidationError):
        return _error(ApiError("invalid_request"))

    @app.exception_handler(HTTPException)
    async def on_http(request: Request, e: HTTPException):
        return _error(ApiError("not_found" if e.status_code in (404, 405) else "invalid_request"))

    def owner(request: Request) -> str:
        return OWNER

    def known(id: str) -> str:
        if not _ID.match(id):
            raise ApiError("not_found")
        return id

    @app.get("/api/ready")
    def ready() -> Ready:
        return Ready(version=__version__, patients=len(patients), persistent=persistent)

    @app.get("/api/patients")
    def library_list() -> dict:
        return {"patients": [Patient(**{k: p[k] for k in Patient.model_fields if k in p}).model_dump()
                             for p in patients]}

    @app.get("/api/cases")
    def cases(request: Request) -> dict:
        return {"cases": sessions.cases(owner(request))}

    @app.post("/api/cases")
    def create_case(request: Request, req: CreateCaseReq) -> Visit:
        return sessions.create(owner(request), req)

    @app.get("/api/cases/{id}")
    def get_case(request: Request, id: str) -> Visit:
        return sessions.visit(owner(request), known(id))

    @app.post("/api/cases/{id}/labs")
    def labs(request: Request, id: str, req: LabReq) -> Visit:
        return sessions.labs(owner(request), known(id), req)

    @app.post("/api/cases/{id}/diagnosis")
    def diagnosis(request: Request, id: str, req: DiagnosisReq) -> DiagnosisResult:
        return sessions.diagnose(owner(request), known(id), req)

    @app.post("/api/cases/{id}/start")
    def start(request: Request, id: str, req: StartReq) -> Visit:
        return sessions.start(owner(request), known(id), req)

    @app.post("/api/cases/{id}/decisions")
    def decide(request: Request, id: str, req: DecideReq) -> CaseState:
        return sessions.decide(owner(request), known(id), req)

    @app.post("/api/cases/{id}/continue")
    def continue_(request: Request, id: str, req: ContinueReq) -> CaseState:
        return sessions.continue_(owner(request), known(id), req)

    @app.post("/api/cases/{id}/compare")
    def compare(request: Request, id: str, req: CompareReq) -> Comparison:
        return sessions.compare(owner(request), known(id), req)

    @app.get("/api/cases/{id}/comparisons")
    def comparisons(request: Request, id: str) -> dict:
        return {"comparisons": sessions.comparisons(owner(request), known(id))}

    @app.get("/api/comparisons/{id}")
    def comparison(request: Request, id: str) -> Comparison:
        return sessions.comparison(owner(request), known(id))

    @app.post("/api/cases/{id}/verify")
    def verify(request: Request, id: str, req: VerifyReq) -> CaseState:
        return sessions.verify(owner(request), known(id), req)

    @app.get("/api/cases/{id}/summary")
    def summary(request: Request, id: str) -> JSONResponse:
        body = sessions.summary(owner(request), known(id))
        return JSONResponse(body, headers={
            "Content-Disposition": f'attachment; filename="diabetes-world-{body["display_id"]}-summary.json"'})

    @app.get("/api/cases/{id}/trajectory")
    def trajectory(request: Request, id: str) -> JSONResponse:
        name, body = sessions.trajectory(owner(request), known(id))
        return JSONResponse(body, headers={
            "Content-Disposition": f'attachment; filename="diabetes-world-{name}-trajectory.json"'})

    @app.post("/api/jobs")
    def create_job(request: Request, req: CreateJobReq) -> Job:
        return sessions.create_job(owner(request), req)

    @app.get("/api/jobs")
    def jobs(request: Request) -> dict:
        return {"jobs": sessions.jobs(owner(request))}

    @app.get("/api/jobs/{id}")
    def job(request: Request, id: str) -> Job:
        return sessions.job(owner(request), known(id))

    @app.post("/api/jobs/{id}/advance")
    def advance_job(request: Request, id: str, req: AdvanceJobReq) -> Job:
        return sessions.advance_job(owner(request), known(id), req)

    @app.get("/api/jobs/{id}/units/{index}")
    def unit(request: Request, id: str, index: int) -> Unit:
        return sessions.unit(owner(request), known(id), index)

    @app.post("/api/reset")
    def reset(request: Request, req: ResetReq) -> dict:
        return {"removed": sessions.reset(owner(request))}

    @app.get("/{path:path}", include_in_schema=False)
    def interface(path: str):
        if path == "api" or path.startswith("api/"):
            raise ApiError("not_found")
        if "\\" in path or ":" in path or path.startswith("/"):
            raise ApiError("not_found")         # on Windows such a path can name another host's share
        dist = STATIC
        if not (dist / "index.html").is_file():
            return PlainTextResponse(_NOT_BUILT, status_code=503)
        file = (dist / path).resolve()
        if path and file.is_file() and file.is_relative_to(dist.resolve()):
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        if "." in path.rsplit("/", 1)[-1]:      # a missing file, not an application route
            raise ApiError("not_found")
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app
