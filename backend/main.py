"""CloudPilot's local control API."""

import asyncio
import logging
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from . import db
from .config import load_settings
from .diagnosis import DIAGNOSIS_TIMEOUT_SECONDS as _INVESTIGATION_TIMEOUT_SECONDS
from .diagnosis import diagnose as diagnose_stub
from .diagnosis import diagnose_with_ollama, fallback_diagnosis, validate_diagnosis
from .schemas import (
    Diagnosis,
    EvidenceItem,
    HealthResponse,
    Incident,
    IncidentList,
    IncidentReport,
    InvestigateRequest,
    ProposalDecisionRequest,
    ServiceId,
    ServiceList,
)


_FRONTEND_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")
_LOGGER = logging.getLogger(__name__)

DiagnosisFunction = Callable[[Sequence[EvidenceItem], ServiceId], Awaitable[Diagnosis]]


async def _diagnose_with_stub(evidence: Sequence[EvidenceItem], service_id: ServiceId) -> Diagnosis:
    return diagnose_stub(evidence)


def get_diagnosis_function(request: Request) -> DiagnosisFunction:
    settings = request.app.state.settings
    if settings.diag_provider == "ollama":
        return partial(diagnose_with_ollama, settings=settings)
    return _diagnose_with_stub


async def _run_investigation(
    path: Path, incident: Incident, diagnose: DiagnosisFunction
) -> None:
    try:
        evidence = tuple(item.model_copy(deep=True) for item in incident.evidence)
        result = await asyncio.wait_for(
            diagnose(evidence, incident.service_id), timeout=_INVESTIGATION_TIMEOUT_SECONDS
        )
        diagnosis = validate_diagnosis(
            result.model_dump_json(exclude={"source"}), incident.evidence, source=result.source
        )
    except Exception:
        diagnosis = fallback_diagnosis("Investigation could not complete. Review the collected evidence.")

    try:
        await run_in_threadpool(
            db.finish_investigation, path, incident.id, diagnosis, apply_recovery_policy=True
        )
    except sqlite3.Error:
        # The claim is durable and startup reconciliation can move it to review.
        _LOGGER.error("Could not persist the investigation outcome")


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    path = settings.db_path
    db.init_db(path)
    db.resolve_interrupted_jobs(path, job="investigation")
    application.state.db_path = path
    application.state.settings = settings
    application.state.investigation_lock = asyncio.Lock()
    application.state.investigation_task = None
    try:
        yield
    finally:
        task = application.state.investigation_task
        if task is not None:
            await task


app = FastAPI(title="CloudPilot", version="1", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_FRONTEND_ORIGINS,
    allow_methods=["GET", "POST"],
)
router = APIRouter(prefix="/api/v1", responses={503: {"description": "Database unavailable"}})


@app.exception_handler(sqlite3.Error)
async def database_unavailable(request: Request, error: sqlite3.Error) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Database unavailable"})


@app.get("/health")
def health() -> HealthResponse:
    return HealthResponse(status="healthy")


@router.get("/services")
def services(request: Request) -> ServiceList:
    return ServiceList(items=db.list_service_statuses(request.app.state.db_path))


@router.get("/incidents")
def incidents(request: Request) -> IncidentList:
    return IncidentList(items=db.list_recent_incidents(request.app.state.db_path))


@router.get("/incidents/{id}", responses={404: {"description": "Incident not found"}})
def incident(id: str, request: Request) -> Incident:
    result = db.get_incident(request.app.state.db_path, id)
    if result is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return result


@router.get("/incidents/{id}/report", responses={404: {"description": "Incident not found"}})
def incident_report(id: str, request: Request) -> IncidentReport:
    report = db.get_incident_report(request.app.state.db_path, id)
    if report is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return report


def _require_mutation_headers(request: Request) -> None:
    origins = request.headers.getlist("origin")
    allowed_origins = set(_FRONTEND_ORIGINS)
    if request.url.hostname in {"127.0.0.1", "localhost", "::1"}:
        allowed_origins.add(str(request.base_url).rstrip("/"))
    if (origins and (len(origins) != 1 or origins[0] not in allowed_origins)) or (
        not origins and request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(status_code=403, detail="Origin not allowed")

    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(status_code=422, detail="Expected Content-Type application/json")


async def _validate_investigation_request(request: Request) -> None:
    _require_mutation_headers(request)
    try:
        InvestigateRequest.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(status_code=422, detail="Expected an empty JSON object") from None


@router.post(
    "/incidents/{id}/investigate",
    status_code=202,
    responses={
        403: {"description": "Origin not allowed"},
        404: {"description": "Incident not found"},
        409: {"description": "Incident is not in the detected state"},
        422: {"description": "Expected an empty JSON object"},
        503: {"description": "Investigation worker or database unavailable"},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": InvestigateRequest.model_json_schema()}},
        },
    },
)
async def investigate(
    id: str,
    request: Request,
    diagnose: Annotated[DiagnosisFunction, Depends(get_diagnosis_function)],
) -> Incident:
    await _validate_investigation_request(request)
    state = request.app.state
    async with state.investigation_lock:
        task = state.investigation_task
        busy = task is not None and not task.done()
        if not busy:
            claimed = await run_in_threadpool(db.claim_investigation, state.db_path, id)
            if claimed is not None:
                state.investigation_task = asyncio.create_task(
                    _run_investigation(state.db_path, claimed, diagnose)
                )
                return claimed

        saved = await run_in_threadpool(db.get_incident, state.db_path, id)
        if saved is None:
            raise HTTPException(status_code=404, detail="Incident not found")
        if busy and saved.state == "detected":
            raise HTTPException(status_code=503, detail="Investigation worker busy")
        raise HTTPException(status_code=409, detail="Incident is not in the detected state")


_PROPOSAL_RESPONSES = {
    403: {"description": "Origin not allowed"},
    404: {"description": "Incident not found"},
    409: {"description": "Proposal is no longer valid for this operation"},
    422: {"description": "Expected a JSON object with proposal_id"},
}
_PROPOSAL_BODY = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": ProposalDecisionRequest.model_json_schema()}},
    },
}


async def _read_proposal_decision(request: Request) -> ProposalDecisionRequest:
    _require_mutation_headers(request)
    try:
        return ProposalDecisionRequest.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(status_code=422, detail="Expected a JSON object with proposal_id") from None


async def _proposal_result(result: Incident | None, path: Path, incident_id: str) -> Incident:
    if result is not None:
        return result
    if await run_in_threadpool(db.get_incident, path, incident_id) is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    raise HTTPException(status_code=409, detail="Proposal is no longer valid for this operation")


@router.post(
    "/incidents/{id}/approve", status_code=202,
    responses=_PROPOSAL_RESPONSES, openapi_extra=_PROPOSAL_BODY,
)
async def approve(id: str, request: Request) -> Incident:
    decision = await _read_proposal_decision(request)
    path = request.app.state.db_path
    result = await run_in_threadpool(db.approve_action, path, id, decision.proposal_id)
    return await _proposal_result(result, path, id)


@router.post(
    "/incidents/{id}/reject", status_code=200,
    responses=_PROPOSAL_RESPONSES, openapi_extra=_PROPOSAL_BODY,
)
async def reject(id: str, request: Request) -> Incident:
    decision = await _read_proposal_decision(request)
    path = request.app.state.db_path
    result = await run_in_threadpool(db.dismiss_proposal, path, id, decision.proposal_id, reason="rejected")
    return await _proposal_result(result, path, id)


app.include_router(router)
