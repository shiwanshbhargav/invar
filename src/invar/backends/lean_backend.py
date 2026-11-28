"""v2 Lean 4 backend stub reserved for future theorem-proving support."""

from __future__ import annotations

from invar.backends.base import VerifierBackend
from invar.models import VerificationResult


class LeanBackend(VerifierBackend):
    """Stub backend reserved for v2 Lean 4 integration."""

    name = "lean4"

    def verify(
        self,
        func_source: str,
        invariants: list[str],
        *,
        preconditions: list[str] | None = None,
        func_name: str | None = None,
        file_path: str | None = None,
    ) -> VerificationResult:
        """Raise NotImplementedError explaining v2 Lean 4 roadmap status."""
        raise NotImplementedError(
            "Lean 4 backend is reserved for v2 (pure mathematical proofs & recursive state machines). "
            "Use the v1 Z3 backend (--backend z3) for now."
        )
