"""Multilingual (UZ / RU / EN) Client Proof / Approval Sheet Generator Engine."""

from engines.client_proof.proof_engine import (
    PROOF_STRINGS,
    ProofColorEntry,
    ProofSpec,
    build_proof_sheet_doc,
)

__all__ = [
    "PROOF_STRINGS",
    "ProofColorEntry",
    "ProofSpec",
    "build_proof_sheet_doc",
]
