"""Cairn error types."""


class CairnError(Exception):
    """Base error for Cairn operations."""


class ValidationError(CairnError):
    """Schema, graph, or lint validation failed."""


class LedgerError(CairnError):
    """Ledger claim, commit, or state transition failed."""


class FenceError(LedgerError):
    """Commit rejected because the claim_epoch no longer owns the claim."""


class QuotaError(CairnError):
    """Cross-run quota would be exceeded."""


class SliceError(CairnError):
    """Context slice compilation or token budget failed."""


class VerifyError(CairnError):
    """Gate verification failed."""


class IntegrityError(LedgerError):
    """Workspace changed outside an approved claim commit."""
