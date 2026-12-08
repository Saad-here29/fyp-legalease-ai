"""Contract Drafting & Compliance router — /contracts/* endpoints."""

import uuid

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.ai import prompt_guard
from app.core.rate_limit import limit
from app.db.session import get_db
from app.middlewares.audit import write_audit
from app.middlewares.auth import CurrentUser
from app.models.contract import Contract
from app.schemas.contracts import (
    ClauseSuggestionsResponse,
    ComplianceCheckResponse,
    ContractCheckComplianceRequest,
    ContractDetail,
    ContractDiffResponse,
    ContractDraftRequest,
    ContractEditRequest,
    ContractRead,
    ContractVersionRead,
)
from app.services.contract_service import ContractService

router = APIRouter()


def _audit(db: Session, request: Request, user, action: str, contract_id: uuid.UUID, **values) -> None:
    """One activity-log row per contract action (SEC-04), committed on its own."""
    write_audit(db, user_id=user.id, action=action, entity_type="contract", entity_id=contract_id,
                new_values=values or None, request=request)
    db.commit()


def _to_detail(contract: Contract) -> ContractDetail:
    latest = contract.versions[-1]
    return ContractDetail(
        id=contract.id,
        case_id=contract.case_id,
        contract_type=contract.contract_type,
        title=contract.title,
        created_by_id=contract.created_by_id,
        created_at=contract.created_at,
        updated_at=contract.updated_at,
        fields=contract.fields,
        latest_version=ContractVersionRead.model_validate(latest),
    )


@router.get("", response_model=list[ContractRead], summary="List contracts visible to me")
def list_contracts(user: CurrentUser, db: Session = Depends(get_db)):
    """List the contracts visible to the current user."""
    return ContractService(db).list_for_user(user)


@router.post(
    "/draft",
    response_model=ContractDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Draft a new contract from a template + filled fields — lawyers only",
    dependencies=[limit("ai")],
)
def draft_contract(
    payload: ContractDraftRequest,
    user: CurrentUser,
    request: Request,
    db: Session = Depends(get_db),
):
    """Draft a new contract from a template and the supplied field values."""
    for key, value in payload.fields.items():
        prompt_guard.check_user_input(value, f"contract field {key}")
    prompt_guard.check_user_input(payload.title, "contract title")
    contract = ContractService(db).draft(payload, user)
    _audit(db, request, user, "CONTRACT_DRAFTED", contract.id,
           contract_type=contract.contract_type, case_id=str(contract.case_id) if contract.case_id else None)
    return _to_detail(contract)


@router.get(
    "/{contract_id}",
    response_model=ContractDetail,
    summary="Fetch a contract with its latest version",
)
def get_contract(
    contract_id: uuid.UUID,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    """Fetch a contract together with its latest version."""
    contract = ContractService(db).get(contract_id, user)
    return _to_detail(contract)


@router.get(
    "/{contract_id}/versions",
    response_model=list[ContractVersionRead],
    summary="Full version history for a contract",
)
def list_versions(
    contract_id: uuid.UUID,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    """Return the full version history for a contract."""
    return ContractService(db).list_versions(contract_id, user)


@router.post(
    "/{contract_id}/versions",
    response_model=ContractVersionRead,
    status_code=201,
    summary="Save edited text as a new version, then re-run the compliance and placeholder checks",
)
def edit_contract(
    contract_id: uuid.UUID,
    payload: ContractEditRequest,
    user: CurrentUser,
    request: Request,
    db: Session = Depends(get_db),
):
    """Save edited contract text as a new version and re-run the compliance and placeholder checks."""
    version = ContractService(db).edit(contract_id, payload.content, user)
    _audit(db, request, user, "CONTRACT_EDITED", contract_id, version_number=version.version_number)
    return version


@router.post(
    "/{contract_id}/check-compliance",
    response_model=ComplianceCheckResponse,
    summary="Run the required-clauses checklist against a version's text — deterministic, no LLM call",
)
def check_compliance(
    contract_id: uuid.UUID,
    user: CurrentUser,
    request: Request,
    payload: ContractCheckComplianceRequest | None = None,
    db: Session = Depends(get_db),
):
    """Run the required-clauses compliance checklist against a contract version's text."""
    version = ContractService(db).check_compliance(
        contract_id, user, payload.version_number if payload else None
    )
    _audit(db, request, user, "CONTRACT_COMPLIANCE_CHECKED", contract_id,
           version_number=version.version_number,
           all_passed=bool((version.compliance_result or {}).get("all_passed")))
    result = version.compliance_result
    return ComplianceCheckResponse(
        contract_id=version.contract_id,
        version_number=version.version_number,
        all_passed=result["all_passed"],
        results=result["results"],
        unfilled_placeholders=result.get("unfilled_placeholders"),
        checked_at=result["checked_at"],
    )


@router.get(
    "/{contract_id}/pdf",
    summary="Export a contract version as a PDF",
)
def export_pdf(
    contract_id: uuid.UUID,
    user: CurrentUser,
    request: Request,
    version_number: int | None = Query(default=None),
    db: Session = Depends(get_db),
):
    """Export a contract version as a downloadable PDF."""
    pdf_bytes = ContractService(db).export_pdf(contract_id, user, version_number)
    _audit(db, request, user, "CONTRACT_PDF_EXPORTED", contract_id, version_number=version_number)
    return Response(content=pdf_bytes, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="contract-{contract_id}.pdf"'})


@router.get(
    "/{contract_id}/diff",
    response_model=ContractDiffResponse,
    summary="Line-by-line diff between two saved versions",
)
def diff_versions(
    contract_id: uuid.UUID,
    user: CurrentUser,
    from_version: int = Query(),
    to_version: int = Query(),
    db: Session = Depends(get_db),
):
    """Return a line-by-line diff between two saved contract versions."""
    return ContractService(db).diff_versions(contract_id, user, from_version, to_version)


@router.post(
    "/{contract_id}/suggest-clauses",
    response_model=ClauseSuggestionsResponse,
    summary="Ask the model to draft text for required clauses the compliance check found missing",
    dependencies=[limit("ai")],
)
def suggest_clauses(
    contract_id: uuid.UUID,
    user: CurrentUser,
    request: Request,
    payload: ContractCheckComplianceRequest | None = None,
    db: Session = Depends(get_db),
):
    """Ask the model to draft text for required clauses the compliance check found missing."""
    result = ContractService(db).suggest_clauses(
        contract_id, user, payload.version_number if payload else None
    )
    _audit(db, request, user, "CONTRACT_CLAUSES_SUGGESTED", contract_id,
           version_number=result["version_number"], suggested=len(result["suggestions"]))
    return result
