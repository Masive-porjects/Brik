"""Coordinated local cleanup for managed scratch workspaces.

This module centralizes the safety decisions for cleaning local temporary
files. It never makes independent deletion decisions — it evaluates
conditions and defers/protects when any check fails. All ownership, lock,
process and directory containment checks are delegated to ScratchManager.

The coordinator receives paths that are already known to belong to a
managed ScratchExecution; it does NOT accept arbitrary paths or perform
glob-based cleanup.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_OWNER_FILE = ".scratch-owner.json"

#: Owner states that prove a directory still holds temporary processing data.
#: Anything else — a permanent state, an unknown spelling, a missing or
#: non-string value — is not proof, and missing proof protects.
_TEMPORARY_STATES = frozenset(
    {"active", "cleanup_deferred", "cleanup_deferred_active_child"}
)

#: Explicit, recorded reasons an execution's outputs need no further
#: persistence: every result durably registered, or none worth keeping.
_CLEANUP_BASES = frozenset({"persisted", "discardable"})


def _read_owner(execution_path: Path) -> dict[str, Any] | None:
    """Parse the owner record, or ``None`` when it cannot be trusted.

    A missing file, a symlink, an unreadable file, invalid JSON and any root
    that is not a JSON object are all unknown metadata. Callers treat
    ``None`` as "cannot prove" and protect.
    """
    owner_path = execution_path / _OWNER_FILE
    try:
        if owner_path.is_symlink() or not owner_path.is_file():
            return None
        owner = json.loads(owner_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return owner if isinstance(owner, dict) else None


def _is_removal_scope(local_path: Path, execution: Any) -> bool:
    """Whether ``local_path`` is exactly the directory a removal would delete.

    ``ScratchManager._remove_owned_directory`` deletes the whole execution
    directory, so only an evaluation of that directory itself may lead to it.
    Errors resolving either path are not proof → ``False``.
    """
    try:
        return bool(local_path.resolve() == Path(execution.path).resolve())
    except (OSError, ValueError, TypeError, AttributeError):
        return False


@dataclass
class CleanupEvaluation:
    """Result of evaluating whether a local copy can be safely cleaned."""

    authorized: bool = False
    protect_reason: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def mark_protected(self, reason: str, **extra: Any) -> None:
        self.authorized = False
        self.protect_reason = reason
        self.details.update(extra)

    def mark_authorized(self, **extra: Any) -> None:
        self.authorized = True
        self.details.update(extra)


class LocalCleanupCoordinator:
    """Coordinates safe cleanup of local scratch workspaces.

    This coordinator does NOT decide deletion independently. It evaluates
    nine cumulative conditions, and authorizes cleanup only when EVERY
    condition passes. Any failure → PROTECT/DEFER.

    All ownership, lock, process and containment checks are delegated to
    ScratchManager. The coordinator itself only orchestrates the evaluation
    and returns the decision.
    """

    def __init__(self, scratch_manager: Any) -> None:
        """Initialize with a ScratchManager instance.

        Args:
            scratch_manager: An initialized ScratchManager instance that
                provides ownership/_children_stopped/_has_ownership checks.
        """
        self.scratch = scratch_manager

    # -----------------------------------------------------------------
    # Core evaluation: 9 cumulative conditions
    # -----------------------------------------------------------------

    def evaluate_cleanup(
        self,
        local_path: Path,
        execution_id: str = "",
        execution: Any | None = None,
    ) -> CleanupEvaluation:
        """Evaluate whether a local copy can be safely cleaned.

        The path must belong to a managed ScratchExecution. Callers that
        already hold the execution object (the ``with ScratchManager...job()``
        scope) must pass it as ``execution``: that is the contract the real
        manager offers. ``execution_id`` is only a fallback for managers that
        implement ``get_execution``; when neither resolves, the copy is
        protected — never deleted.

        Returns an evaluation that is authorized ONLY when all nine
        cumulative conditions pass. Any failure → authorized=False,
        protect_reason set, details filled in.
        """
        evaluation = CleanupEvaluation()

        # 1. Ruta dentro de un workspace administrado y autorizado
        if not self._within_authorized_workspace(local_path):
            evaluation.mark_protected(
                "Ruta fuera de workspace administrado y autorizado"
            )
            return evaluation

        # 2. Ownership verificable
        resolved = execution
        if resolved is None and execution_id:
            lookup = getattr(self.scratch, "get_execution", None)
            if callable(lookup):
                resolved = lookup(execution_id)
        if resolved is None or not self.scratch._has_ownership(resolved):
            evaluation.mark_protected(
                "Propietario no verificable para la ejecución especificada"
            )
            return evaluation

        execution = resolved

        # 3. Temporalidad inequívoca
        if not self._is_temporary(local_path, execution):
            evaluation.mark_protected(
                "No se determina temporalidad inequívoca para esta copia local "
                "(estado o propietario no verificable)"
            )
            return evaluation

        # 4. Ningún consumidor activo (desconocido ⇒ activo)
        if self._has_active_consumers(local_path, execution):
            evaluation.mark_protected(
                "Consumidores activos o no verificables en la ruta"
            )
            return evaluation

        # 5. Ningún proceso o hijo activo
        if not self.scratch._children_stopped(execution):
            evaluation.mark_protected(
                "Procesos hijos activos; la limpieza está diferida"
            )
            return evaluation

        # 6. Estado terminal válido
        if not self._is_terminal_state(execution):
            evaluation.mark_protected(
                "El estado de la ejecución no es terminal; no se puede limpiar"
            )
            return evaluation

        # 7. Persistencia durable confirmada cuando el archivo sea un
        # entregable que deba conservarse remotamente
        if not self._persistence_durable_confirmed(local_path, execution):
            evaluation.mark_protected(
                "Persistencia durable no confirmada; el archivo puede ser "
                "un entregable que requiere conservación remota"
            )
            return evaluation

        # 8. Autorización específica para limpiar la copia local
        if not execution.cleanup_authorized:
            evaluation.mark_protected(
                "Limpiadora no autorizada; cleanup_authorized no está "
                "establecido en la execution"
            )
            return evaluation

        # 9. Ausencia de incertidumbre
        # (Si todas las anteriores pasaron, la incertidumbre ya está
        #  descartada por la evaluación cumulativa)
        evaluation.mark_authorized(
            execution_id=execution_id or getattr(execution, "fingerprint", ""),
            path=str(local_path),
        )

        return evaluation

    # -----------------------------------------------------------------
    # Helper checks (each is a separate gate; all must pass)
    # -----------------------------------------------------------------

    def _within_authorized_workspace(self, local_path: Path) -> bool:
        """Check that the path is inside a managed scratch workspace.

        The path must be contained within the ScratchManager's root directory
        and not inside any protected root (uploads, outputs, projects, etc.).
        """
        root = self.scratch.root
        try:
            resolved = local_path.resolve()
            # Must be inside scratch root. ``relative_to`` compares components,
            # so a sibling directory that merely shares the prefix is rejected.
            try:
                resolved.relative_to(root.resolve())
            except ValueError:
                return False
            # Must not be inside protected roots
            for protected in self.scratch.protected_roots:
                protected_resolved = Path(protected).resolve()
                try:
                    resolved.relative_to(protected_resolved)
                    # Path is inside a protected root → not authorized
                    return False
                except ValueError:
                    # Path is not inside this protected root, continue checking
                    pass
            return True
        except (OSError, ValueError):
            return False

    def _is_temporary(
        self, local_path: Path, execution: Any
    ) -> bool:
        """Check that the file is a temporary processing copy, not a permanent asset.

        Fails closed on its own, without relying on later gates: the path must
        resolve inside the execution's owned directory, and the owner record
        must be a readable JSON object that carries this execution's token and
        a state from ``_TEMPORARY_STATES``. A missing, unreadable or malformed
        record, a foreign token, or an unknown state is not proof → protect.
        """
        exec_path = Path(execution.path) if execution else None
        if exec_path is None:
            return False
        try:
            resolved_path = local_path.resolve()
            resolved_exec = exec_path.resolve()
            # ``relative_to`` compares path components, so it holds on every
            # platform and cannot be fooled by a sibling sharing the prefix.
            resolved_path.relative_to(resolved_exec)
        except (OSError, ValueError):
            return False
        owner = _read_owner(exec_path)
        if owner is None:
            return False
        token = getattr(execution, "token", None)
        recorded = owner.get("token")
        if not isinstance(token, str) or not token or recorded != token:
            return False
        state = owner.get("state")
        return isinstance(state, str) and state in _TEMPORARY_STATES

    def _has_active_consumers(self, local_path: Path, execution: Any) -> bool:
        """Whether something other than the execution itself may use the path.

        Unknown consumers count as active. The only case this predicate can
        prove "no unknown consumer" is a path that resolves inside the
        execution's own directory while the execution still holds its live
        reservation lease (``reservation_lock.held``) in this process. That
        directory has a random name, is guarded by a token only this process
        knows, and is referenced by no session or job store; its remaining
        consumers are the execution's registered processes, which gate 5
        checks. Anything else — no lease, a released lease, a path outside the
        execution, an error — cannot be proven free and is protected.
        """
        try:
            lease = getattr(execution, "reservation_lock", None)
            if getattr(lease, "held", False) is not True:
                return True
            exec_path = Path(execution.path).resolve()
            local_path.resolve().relative_to(exec_path)
        except (OSError, ValueError, TypeError, AttributeError):
            return True
        return False

    def _is_terminal_state(self, execution: Any) -> bool:
        """Check that the execution is in a terminal state where cleanup makes sense.

        Only ``cleaned`` and ``cleanup_deferred`` are terminal. Any other
        state, a missing state, or an unreadable / non-object owner record →
        protect.
        """
        if execution is None:
            return False
        try:
            owner = _read_owner(Path(execution.path))
        except (TypeError, AttributeError):
            return False
        if owner is None:
            return False
        state = owner.get("state")
        return isinstance(state, str) and state in {"cleaned", "cleanup_deferred"}

    def _persistence_durable_confirmed(
        self, local_path: Path, execution: Any
    ) -> bool:
        """Check that no deliverable still needs durable persistence.

        This gate needs its own evidence and does NOT accept
        ``cleanup_authorized`` (gate 8's flag) as that evidence. It passes only
        when the execution recorded an explicit basis through
        ``mark_persisted()`` / ``mark_discardable()`` (``cleanup_basis``), or
        the owner record carries ``durable_referenced: true``. Both are caller
        assertions: this module cannot inspect R2 or the database, so verifying
        the durable reference itself is out of its reach (see
        docs/engineering/master-remediation/03_SCRATCH_LOCAL_CLEANUP.md).
        """
        if execution is None:
            return False
        basis = getattr(execution, "cleanup_basis", None)
        if isinstance(basis, str) and basis in _CLEANUP_BASES:
            return True
        try:
            owner = _read_owner(Path(execution.path))
        except (TypeError, AttributeError):
            return False
        return owner is not None and owner.get("durable_referenced") is True

# ---------------------------------------------------------------------------
# Module-level convenience function
# ---------------------------------------------------------------------------


def evaluate_and_clean(
    scratch_manager: Any,
    local_path: Path,
    execution: Any | None = None,
    execution_id: str | None = None,
) -> dict[str, Any]:
    """Evaluate cleanup and perform it if authorized.

    This is a convenience wrapper that evaluates the 9 conditions and, if
    authorized, removes the owned directory via ScratchManager._remove_owned_directory.
    That removal is directory-wide, so it only happens when ``local_path`` is
    the execution directory itself; evaluating one file inside it never
    deletes its siblings.

    Pass the ``execution`` object yielded by ``ScratchManager.job()`` — that is
    the only contract the real manager offers. ``execution_id`` is a fallback
    for managers that implement ``get_execution``; when neither resolves, the
    copy is protected. This function never raises: an unusable manager or a
    broken safety check protects the local copy instead of failing the caller,
    and a real persistence failure must be reported by the caller, not here.

    Returns a dict with the evaluation result and action taken.
    """
    try:
        coordinator = LocalCleanupCoordinator(scratch_manager)
        evaluation = coordinator.evaluate_cleanup(
            local_path,
            execution_id or "",
            execution=execution,
        )
    except Exception:  # noqa: BLE001 — cleanup never fails the caller
        logger.exception(
            "local_cleanup evaluation unavailable code=LOCAL_CLEANUP_EVAL_UNAVAILABLE"
        )
        evaluation = CleanupEvaluation()
        evaluation.mark_protected(
            "La evaluación de limpieza no está disponible; se conserva la copia local"
        )

    result: dict[str, Any] = {
        "authorized": evaluation.authorized,
        "protect_reason": evaluation.protect_reason,
        "details": evaluation.details,
        "action": "none",
    }

    if evaluation.authorized:
        # Prefer the execution object the caller already holds; the ID lookup
        # is a fallback that only works on managers exposing get_execution.
        exec_to_clean = execution
        if exec_to_clean is None and execution_id:
            lookup = getattr(scratch_manager, "get_execution", None)
            exec_to_clean = lookup(execution_id) if callable(lookup) else None

        if exec_to_clean is not None and not _is_removal_scope(
            local_path, exec_to_clean
        ):
            # Removal is directory-wide; an evaluation of one file inside it
            # proves nothing about its siblings. Leave the directory to
            # ScratchManager's own exit-time decision.
            result["authorized"] = False
            result["action"] = "protected"
            result["protect_reason"] = (
                "La ruta evaluada no es el directorio completo de la "
                "ejecución; la limpieza del directorio queda en ScratchManager"
            )
        elif exec_to_clean is not None:
            try:
                removed = scratch_manager._remove_owned_directory(exec_to_clean)
            except Exception:  # noqa: BLE001 — never fail a persisted result
                logger.exception(
                    "local_cleanup removal failed code=LOCAL_CLEANUP_FAILED"
                )
                removed = False
            result["action"] = "cleaned" if removed else "cleanup_deferred"
            if removed:
                result["details"]["path_removed"] = str(local_path)
        else:
            result["action"] = "execution_not_found"
            result["protect_reason"] = (
                "Execution not found; cannot perform cleanup even though "
                "evaluation authorized it"
            )
    else:
        result["action"] = "protected"

    logger.info(
        "local_cleanup evaluate result code=LOCAL_CLEANUP_EVAL result=%s "
        "reason=%s",
        result["authorized"],
        result["protect_reason"],
    )

    return result