"""Job-store availability and durability policy (P0-3.4.6 / P0-3.4.7).

Why this module exists
----------------------
``get_job_store()`` falls back to ``InMemoryJobStore`` when Supabase is not
usable. That fallback is correct for a laptop and a test harness, and wrong for
a production deployment: accepting a job whose row dies with the process is a
promise the system cannot keep. The fail-close gate (P0-3.4.5) already refuses
to dispatch such a job, but "we refuse every job" has to be *visible* and
*explicit*, not an accident.

Two rules are pinned here:

* Durability is a property of the implementation (``SupabaseJobStore.durable``
  vs ``InMemoryJobStore.durable``), never of a successful probe. A ``SELECT``
  that worked proves the table exists, not that a later ``INSERT`` survives.
* The policy is per environment (P0-3.4.7): ``production`` requires durability,
  ``development`` and ``test`` permit the in-memory store explicitly.

Nothing here touches Supabase, R2 or a network: the fallback path is exercised
with the credentials blanked, and a durable store is simulated with a double.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest
from pydantic import ValidationError

from audiomind.config import Settings, settings
from audiomind.services import job_store as job_store_mod
from audiomind.services.job_store import (
    InMemoryJobStore,
    JobStoreBackend,
    SupabaseJobStore,
)


@pytest.fixture(autouse=True)
def _blank_supabase(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force the fallback path: no URL, no key, no cached selection."""
    monkeypatch.setattr(job_store_mod, "_store", None)
    monkeypatch.setattr(settings, "supabase_url", "")
    monkeypatch.setattr(settings, "supabase_service_role_key", "")
    monkeypatch.setattr(settings, "supabase_anon_key", "")


class _DurableStore:
    """A store that claims durability without touching a database."""

    durable = True


def test_durability_belongs_to_the_implementation() -> None:
    assert SupabaseJobStore.durable is True
    assert InMemoryJobStore.durable is False


def test_status_without_a_selection_does_not_guess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Readiness may call this before/without a selection: no backend, no claim."""
    monkeypatch.setattr(settings, "environment", "test")
    status = job_store_mod.job_store_status()

    assert status.backend is JobStoreBackend.UNRESOLVED
    assert status.durable is False
    assert status.accepts_new_jobs is False


def test_memory_store_accepts_jobs_in_development(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """InMemory permitido en development (entorno no productivo)."""
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(job_store_mod, "_store", InMemoryJobStore())

    status = job_store_mod.job_store_status()

    assert status.backend is JobStoreBackend.MEMORY
    assert status.durable is False
    assert status.durable_required is False
    assert status.accepts_new_jobs is True


def test_memory_store_cannot_accept_jobs_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """InMemory rechazado para creación durable en production."""
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(job_store_mod, "_store", InMemoryJobStore())

    status = job_store_mod.job_store_status()

    assert status.backend is JobStoreBackend.MEMORY
    assert status.durable_required is True
    assert status.accepts_new_jobs is False


def test_a_durable_store_accepts_jobs_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(job_store_mod, "_store", _DurableStore())

    status = job_store_mod.job_store_status()

    assert status.backend is JobStoreBackend.SUPABASE
    assert status.durable is True
    assert status.accepts_new_jobs is True


def test_resolve_forces_the_selection_then_reports_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Readiness needs the probe and the identity from one call, in order."""
    selected = InMemoryJobStore()
    monkeypatch.setattr(settings, "environment", "test")

    def fake_get() -> Any:
        job_store_mod._store = selected
        return selected

    monkeypatch.setattr(job_store_mod, "get_job_store", fake_get)

    status = job_store_mod.resolve_job_store_status()

    assert status.backend is JobStoreBackend.MEMORY
    assert status.durable is False


def test_fallback_in_production_is_an_error_and_keeps_the_process_alive(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The policy must be loud but must not stop routes that need no jobs."""
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "job_store_require_durable", None)

    with caplog.at_level(logging.ERROR, logger="audiomind.services.job_store"):
        store = job_store_mod.get_job_store()

    assert isinstance(store, InMemoryJobStore)
    violations = [
        record
        for record in caplog.records
        if record.levelno == logging.ERROR
        and "DURABILITY POLICY VIOLATED" in record.getMessage()
    ]
    assert len(violations) == 1


def test_fallback_in_development_does_not_raise_the_alarm(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(settings, "environment", "development")

    with caplog.at_level(logging.ERROR, logger="audiomind.services.job_store"):
        store = job_store_mod.get_job_store()

    assert isinstance(store, InMemoryJobStore)
    assert not any(
        "DURABILITY POLICY VIOLATED" in record.getMessage()
        for record in caplog.records
    )


def test_the_policy_itself_never_leaks_into_a_public_status_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The status is data for readiness, so it must stay secret-free."""
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(job_store_mod, "_store", InMemoryJobStore())

    flat = str(job_store_mod.job_store_status().model_dump()).lower()

    for forbidden in ("http", "key", "password", "token", "supabase.co"):
        assert forbidden not in flat


# ── Entorno explícito (P0-3.4.7): contrato AUDIOMIND_ENVIRONMENT ────────────


def test_environment_defaults_to_production_fail_safe() -> None:
    """Ausente la variable → production → durabilidad requerida (fail-safe)."""
    assert Settings.model_fields["environment"].default == "production"


def test_invalid_environment_fails_validation() -> None:
    """Valor fuera del dominio {development,test,production} → ValidationError."""
    with pytest.raises(ValidationError):
        Settings.model_validate({"AUDIOMIND_ENVIRONMENT": "staging"})


def test_environment_override_beats_the_environment_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Override explícito gana sobre el derivado del entorno."""
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "job_store_require_durable", True)
    assert job_store_mod.durability_required() is True

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "job_store_require_durable", False)
    assert job_store_mod.durability_required() is False
