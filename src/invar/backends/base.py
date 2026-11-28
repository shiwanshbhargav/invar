"""Abstract Strategy interface for formal verification backends."""

from __future__ import annotations

from abc import ABC, abstractmethod

from invar.models import VerificationResult


class VerifierBackend(ABC):
    """Abstract base class for formal verification solver backends."""

    name: str

    @abstractmethod
    def verify(
        self,
        func_source: str,
        invariants: list[str],
        *,
        preconditions: list[str] | None = None,
        func_name: str | None = None,
        file_path: str | None = None,
    ) -> VerificationResult:
        """Formally verify all invariants over the domain of ``func_source``."""
