"""Contract Drafting & Compliance service.

Two distinct operations, deliberately kept separate:
    - draft(): the only step that touches the LLM. Builds the full contract
      text from a template + filled fields.
    - check_compliance(): pure deterministic keyword/section-presence
      matching against already-generated text, plus a scan for unfilled
      placeholders ("[address]", "[date]"). No AI client call — a required
      clause either has one of its keywords in the text or it doesn't.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.ai import prompt_guard
from app.ai.client import get_ai_client
from app.ai.contract_templates import get_template
from app.core.exceptions import NotAuthorized, NotFound, ValidationFailed
from app.models.case import Case
from app.models.contract import Contract, ContractVersion
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.contracts import ContractDraftRequest
from app.utils.placeholders import find_unfilled_placeholders

_SNIPPET_RADIUS = 60


def _parse_suggestions(raw: str, missing: list[dict]) -> list[dict]:
    """The model's JSON array of {name, suggested_text}, tolerant of a
    ```json fenced reply. Falls back to a generic one-liner per missing
    clause if the model didn't return usable JSON — a suggestion is
    advisory, so it degrades instead of failing the request."""
    import json
    import re

    match = re.search(r"\[.*\]", raw, re.DOTALL)
    candidate = match.group(0) if match else raw
    try:
        parsed = json.loads(candidate)
        out = [
            {"name": str(item["name"]), "suggested_text": str(item["suggested_text"]).strip()}
            for item in parsed
            if isinstance(item, dict) and item.get("name") and item.get("suggested_text")
        ]
        if out:
            return out
    except (json.JSONDecodeError, KeyError, TypeError):
        pass
    return [
        {"name": c["name"], "suggested_text": f"[Add a {c['name'].lower()} covering: {', '.join(c['keywords'])}.]"}
        for c in missing
    ]

_SYSTEM_PROMPT = (
    "You are a legal drafting assistant. Produce a complete, professional "
    "contract in plain prose (not a fill-in-the-blank template) based on the "
    "structure and party details given. Write out every section listed in "
    "the structure in full — do not leave placeholders, do not omit any "
    "listed section, and do not add commentary before or after the contract "
    "text. Use the exact party names, dates, and terms supplied."
)


class ContractService:
    """Contract drafting, compliance checking, editing, PDF export, and diffing."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ----- Draft -----------------------------------------------------------

    def draft(self, payload: ContractDraftRequest, user: User) -> Contract:
        """Generate a contract's first version via the AI client from a template and
        filled fields. Raises NotAuthorized if the user isn't a lawyer, ValidationFailed
        if required template fields are missing."""
        if user.role != UserRole.LAWYER:
            raise NotAuthorized("Only lawyers can draft contracts.")

        template = get_template(payload.contract_type)
        required_keys = {f["key"] for f in template["required_fields"]}
        missing = sorted(required_keys - payload.fields.keys())
        if missing:
            raise ValidationFailed(
                message=f"Missing required field(s) for {template['label']}: {', '.join(missing)}.",
                hint=f"Required fields: {', '.join(sorted(required_keys))}.",
            )

        if payload.case_id is not None:
            # Reuses CaseService's own access check rather than duplicating
            # its RBAC logic here.
            from app.services.case_service import CaseService
            CaseService(self.db).get(payload.case_id, user)

        field_lines = "\n".join(f"- {k}: {v}" for k, v in payload.fields.items())
        clause_names = ", ".join(c["name"] for c in template["required_clauses"])
        prompt = (
            f"Draft a {template['label']}.\n\n"
            f"Structure to follow:\n{template['template_structure']}\n\n"
            f"Party/term details (typed by the lawyer):\n{prompt_guard.user_text(field_lines)}\n\n"
            f"This contract MUST include each of these clauses: {clause_names}."
        )

        ai = get_ai_client()
        content = ai.chat([{"role": "user", "content": prompt}], system=_SYSTEM_PROMPT)

        contract = Contract(
            case_id=payload.case_id,
            created_by_id=user.id,
            contract_type=payload.contract_type,
            title=payload.title or template["label"],
            fields=payload.fields,
        )
        self.db.add(contract)
        self.db.flush()

        version = ContractVersion(
            contract_id=contract.id,
            version_number=1,
            content=content,
        )
        self.db.add(version)
        self.db.commit()
        self.db.refresh(contract)
        return contract

    # ----- Edit ------------------------------------------------------------

    def edit(self, contract_id: uuid.UUID, content: str, user: User) -> ContractVersion:
        """Save edited text as the next version (earlier versions are kept),
        then re-run the compliance and placeholder checks on it. Same access
        rule as the compliance check: a lawyer who created the contract or
        is the assigned lawyer on its case."""
        contract = self._get_for_action(contract_id, user, action="edit this contract")
        latest = contract.versions[-1] if contract.versions else None
        text = content.strip()
        if latest is not None and text == latest.content.strip():
            raise ValidationFailed(
                message="No changes to save.",
                hint="Edit the text, then save it as a new version.",
            )
        version = ContractVersion(
            contract_id=contract.id,
            version_number=(latest.version_number if latest else 0) + 1,
            content=text,
        )
        self.db.add(version)
        contract.updated_at = datetime.now(UTC)
        self.db.commit()
        self.db.refresh(contract)
        return self.check_compliance(contract.id, user, version.version_number)

    # ----- Compliance --------------------------------------------------

    def check_compliance(
        self, contract_id: uuid.UUID, user: User, version_number: int | None = None
    ) -> ContractVersion:
        """Run the deterministic keyword/placeholder checks for a version and store
        the result on it. Defaults to the latest version when version_number is None."""
        contract = self._get_for_action(contract_id, user)
        version = self._get_version(contract, version_number)

        template = get_template(contract.contract_type)
        text_lower = version.content.lower()

        results = []
        for clause in template["required_clauses"]:
            match = None
            for keyword in clause["keywords"]:
                idx = text_lower.find(keyword.lower())
                if idx != -1:
                    start = max(0, idx - _SNIPPET_RADIUS)
                    end = min(len(version.content), idx + len(keyword) + _SNIPPET_RADIUS)
                    match = version.content[start:end].strip()
                    break
            results.append(
                {"name": clause["name"], "passed": match is not None, "matched_snippet": match}
            )

        placeholders = find_unfilled_placeholders(version.content)
        version.compliance_result = {
            "all_passed": all(r["passed"] for r in results) and not placeholders,
            "results": results,
            "unfilled_placeholders": placeholders,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        self.db.commit()
        self.db.refresh(version)
        return version

    # ----- PDF export ------------------------------------------------------

    def export_pdf(self, contract_id: uuid.UUID, user: User, version_number: int | None = None) -> bytes:
        """Render the given (or latest) version's content as a PDF."""
        from app.services.contract_pdf import render_contract_pdf

        contract = self.get(contract_id, user)
        version = self._get_version(contract, version_number)
        template = get_template(contract.contract_type)
        title = contract.title or template["label"]
        meta = [f"Version {version.version_number} — created {version.created_at:%Y-%m-%d}"]
        return render_contract_pdf(title, meta, version.content)

    # ----- Version diff --------------------------------------------------

    def diff_versions(
        self, contract_id: uuid.UUID, user: User, from_version: int, to_version: int
    ) -> dict:
        """Line-by-line diff between two saved versions (stdlib difflib,
        no AI call)."""
        import difflib

        contract = self.get(contract_id, user)
        old = self._get_version(contract, from_version)
        new = self._get_version(contract, to_version)
        lines = []
        for raw in difflib.ndiff(old.content.splitlines(), new.content.splitlines()):
            marker, text = raw[0], raw[2:]
            if marker == "?":
                continue
            op = {" ": "unchanged", "+": "added", "-": "removed"}[marker]
            lines.append({"op": op, "text": text})
        return {
            "contract_id": contract.id,
            "from_version": old.version_number,
            "to_version": new.version_number,
            "lines": lines,
        }

    # ----- Clause suggestions --------------------------------------------

    def suggest_clauses(
        self, contract_id: uuid.UUID, user: User, version_number: int | None = None
    ) -> dict:
        """Clauses the template requires but the deterministic compliance
        check didn't find (see check_compliance) get a short drafted clause
        from the model to fill the gap. No AI call at all when nothing is
        missing."""
        contract = self._get_for_action(contract_id, user, action="get clause suggestions for")
        version = self._get_version(contract, version_number)
        template = get_template(contract.contract_type)
        text_lower = version.content.lower()

        missing = [
            clause for clause in template["required_clauses"]
            if not any(kw.lower() in text_lower for kw in clause["keywords"])
        ]
        if not missing:
            return {"contract_id": contract.id, "version_number": version.version_number, "suggestions": []}

        names = ", ".join(c["name"] for c in missing)
        prompt = (
            f"This {template['label']} is missing the following required clause(s): {names}.\n\n"
            f"Current contract text:\n{prompt_guard.user_text(version.content[:4000])}\n\n"
            "For each missing clause, write one short, professional clause (2-4 sentences) that "
            "could be inserted into this contract to cover it. Respond with ONLY a JSON array, "
            'one object per missing clause, each shaped {"name": "...", "suggested_text": "..."}. '
            "No other text."
        )
        ai = get_ai_client()
        raw = ai.chat(
            [{"role": "user", "content": prompt}],
            system="You are a legal drafting assistant. Respond with JSON only, no commentary.",
        )
        suggestions = _parse_suggestions(raw, missing)
        return {"contract_id": contract.id, "version_number": version.version_number, "suggestions": suggestions}

    # ----- Read --------------------------------------------------------

    def get(self, contract_id: uuid.UUID, user: User) -> Contract:
        """Fetch a contract the user may view. Raises NotFound if missing, NotAuthorized if denied."""
        contract = self.db.get(Contract, contract_id)
        if contract is None:
            raise NotFound("Contract not found.")
        self._assert_can_view(contract, user)
        return contract

    def list_versions(self, contract_id: uuid.UUID, user: User) -> list[ContractVersion]:
        """All saved versions of a contract the user may view, oldest first."""
        contract = self.get(contract_id, user)
        return list(contract.versions)

    def list_for_user(self, user: User) -> list[Contract]:
        """Contracts visible to this user: for lawyers, ones they created; for
        clients, ones linked to their cases. Returns an empty list for any other role."""
        if user.role == UserRole.LAWYER:
            return list(
                self.db.query(Contract)
                .filter(Contract.created_by_id == user.id)
                .order_by(Contract.updated_at.desc())
                .all()
            )
        if user.role == UserRole.CLIENT:
            return list(
                self.db.query(Contract)
                .join(Case, Case.id == Contract.case_id)
                .filter(Case.client_id == user.id)
                .order_by(Contract.updated_at.desc())
                .all()
            )
        return []

    # ----- Internal ------------------------------------------------------

    def _get_version(self, contract: Contract, version_number: int | None) -> ContractVersion:
        if version_number is None:
            if not contract.versions:
                raise NotFound("This contract has no versions yet.")
            return contract.versions[-1]
        for v in contract.versions:
            if v.version_number == version_number:
                return v
        raise NotFound(f"Contract has no version {version_number}.")

    def _get_for_action(
        self, contract_id: uuid.UUID, user: User, action: str = "run a compliance check"
    ) -> Contract:
        """Access check for actions (check-compliance), stricter than plain
        viewing: the acting user must be a lawyer with a real stake in the
        contract (its creator, or the assigned lawyer on its linked case)."""
        contract = self.db.get(Contract, contract_id)
        if contract is None:
            raise NotFound("Contract not found.")
        if user.role != UserRole.LAWYER:
            raise NotAuthorized(f"Only a lawyer can {action}.")
        if contract.created_by_id == user.id:
            return contract
        if contract.case_id is not None:
            case = self.db.get(Case, contract.case_id)
            if case is not None and case.assigned_lawyer_id == user.id:
                return contract
        raise NotAuthorized("You do not have access to this contract.")

    def _assert_can_view(self, contract: Contract, user: User) -> None:
        if contract.created_by_id == user.id:
            return
        if contract.case_id is not None:
            case = self.db.get(Case, contract.case_id)
            if case is not None:
                if user.role == UserRole.LAWYER and case.assigned_lawyer_id == user.id:
                    return
                if user.role == UserRole.CLIENT and case.client_id == user.id:
                    return
        raise NotAuthorized("You do not have access to this contract.")
