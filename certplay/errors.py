"""Refusal reasons.

Every refusal is a *typed*, explainable outcome.  A gallery must be able to
tell the visitor, and the archive reviewer, exactly why a language part was
withheld -- never a silent substitution.
"""
from __future__ import annotations


class Refusal(Exception):
    """Base class: something was not released, with a machine-readable reason."""

    code = "refused"

    def __init__(self, message: str, *, detail: dict | None = None):
        super().__init__(message)
        self.message = message
        self.detail = detail or {}

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "detail": self.detail}


class MissingRecord(Refusal):
    code = "missing_record"


class MigrationMismatch(Refusal):
    """A migration row does not cover the promised issuance / bytes."""

    code = "migration_mismatch"


class MissingPolicy(Refusal):
    """No name grant / rights decision covers this language & name."""

    code = "missing_policy"


class MissingLanguageMaterial(Refusal):
    """The promised content fragment for a language is not in the archive."""

    code = "missing_language_material"


class StaleBytes(Refusal):
    """The loaded fragment's bytes differ from the promised digest."""

    code = "stale_bytes"


class OutOfWindow(Refusal):
    """A grant / ledger row does not apply to the requested issuance window."""

    code = "out_of_window"


class NameNotAllowed(Refusal):
    """The requested public name is not permitted by the applicable grant."""

    code = "name_not_allowed"
