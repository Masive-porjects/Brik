"""Brik IA routes (Bloque 5): "Brik IA recomienda, tú apruebas".

* ``GET  /api/brik/features`` — the two feature flags, so the studio shows the
  recommendation (``BRIK_AI_RECOMMEND``) and the chat (``BRIK_AI_LLM``) only
  where they are on. No auth: the flags are not secrets.
* ``POST /api/projects/{id}/brik/recommendation`` — measure the project's
  open session and keep a new proposal in the project document (``pending``).
  Nothing runs: the studio applies a proposal only after the user approves it,
  through the existing mix and master endpoints.
* ``GET  /api/projects/{id}/brik/recommendation`` — the latest kept proposal.
* ``PATCH /api/projects/{id}/brik/recommendation/{rid}`` — the user's decision
  (approved / adjusted / discarded) and, after the DSP ran, its result.

While ``BRIK_AI_RECOMMEND`` is off the project routes answer 404.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict

from audiomind.analysis.genre_choice import apply_genre_choice
from audiomind.api.admin_gate import require_full_access
from audiomind.api.auth import UserContext, get_user_context
from audiomind.api.project_dsp import ProjectDspState, _dsp_session, project_dsp_state
from audiomind.api.projects import (
    _client_for,
    _get_owned_project,
    mutate_document,
    read_document,
)
from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.models.audio import SessionData
from audiomind.models.brik import (
    BrikRecommendationRecord,
    Destination,
    GenreId,
    MixState,
    RecommendationResult,
)
from audiomind.models.project_document import BRIK_RECOMMENDATIONS_KEPT, ProjectDocument
from audiomind.services import brik_recommendation, brik_undo
from audiomind.session_store import save_sessions

router = APIRouter(tags=["brik-ai"])

FEATURE_OFF = "Brik IA no está activo en este entorno."
NO_ANALYSIS = "El audio todavía no tiene análisis; espera a que termine y vuelve a intentarlo."
NOT_FOUND = "No existe esa propuesta en este proyecto."


class BrikFeaturesOut(BaseModel):
    brik_ai_recommend: bool
    brik_ai_llm: bool
    #: Bloque 6 Q3: the card offers destination and the louder option.
    master_genre_targets: bool = False
    #: preview-30s: the studio offers the 30 s preset preview.
    preview_30s: bool = False


class LatestRecommendationOut(BaseModel):
    record: BrikRecommendationRecord | None = None


class CreateIn(BaseModel):
    """Optional body of the create route: the genre the user picked (IA3)."""

    model_config = ConfigDict(extra="forbid")

    #: A genre, or ``"auto"`` to forget a genre picked before and follow the
    #: detected one again.
    genre: GenreId | Literal["auto"] | None = None
    #: "Corregir" (Bloque 5C, C1): the track's state, or ``"auto"`` to follow
    #: the analysis again. Kept on the project like the genre.
    mix_state: MixState | Literal["auto"] | None = None
    #: Bloque 6 Q3 (MASTER_GENRE_TARGETS): where the master goes and the
    #: "más fuerte" option for urban genres. For this proposal only.
    destination: Destination | None = None
    louder: bool = False
    #: The user confirmed "Lo que escuché" with these values.
    confirmed: bool = False


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "adjusted", "discarded"] | None = None
    result: RecommendationResult | None = None
    #: "Es correcto" in "Lo que escuché" (Bloque 5C, C1).
    confirm_heard: bool | None = None


def _require_feature() -> None:
    if not brik_recommendation.recommend_enabled():
        raise HTTPException(status.HTTP_404_NOT_FOUND, FEATURE_OFF)


@router.get("/brik/features", response_model=BrikFeaturesOut)
def brik_features() -> BrikFeaturesOut:
    return BrikFeaturesOut(
        brik_ai_recommend=brik_recommendation.recommend_enabled(),
        brik_ai_llm=brik_recommendation.llm_enabled(),
        master_genre_targets=bool(settings.master_genre_targets),
        preview_30s=bool(settings.preview_30s),
    )


def _now() -> datetime:
    return datetime.now(UTC)


@router.post(
    "/projects/{project_id}/brik/recommendation",
    dependencies=[Depends(_require_feature), Depends(require_full_access)],
    response_model=BrikRecommendationRecord,
    status_code=status.HTTP_201_CREATED,
)
async def create_recommendation(
    project_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[SessionData, Depends(_dsp_session)],
    payload: CreateIn | None = None,
) -> BrikRecommendationRecord:
    """Measure the project's audio, build the proposal and keep it (pending).

    With ``{"genre": ...}`` (the card's genre picker, IA3) the proposal is
    recalculated for that genre and the choice is kept on the project; without
    a body a genre picked before is reused; ``"auto"`` forgets it.
    """
    asked: str | None = payload.genre if payload is not None else None
    forget = asked == "auto"
    picked: str | None = None if forget else asked
    asked_state = payload.mix_state if payload is not None else None
    forget_state = asked_state == "auto"
    marked: MixState | None = None if forget_state else asked_state
    if (picked is None and not forget) or (marked is None and not forget_state):
        saved = read_document(_client_for(ctx), project_id, ctx.user_id)
        if picked is None and not forget:
            picked = saved.brik_genre
        if marked is None and not forget_state:
            marked = saved.brik_mix_state
    try:
        recommendation = await asyncio.to_thread(
            brik_recommendation.recommend_for_session,
            session,
            genre=picked,
            mix_state=marked,
            destination=payload.destination if payload is not None else None,
            louder=payload.louder if payload is not None else False,
        )
    except brik_recommendation.AnalysisMissingError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, NO_ANALYSIS) from exc

    now = _now()
    record = BrikRecommendationRecord(
        id=uuid.uuid4().hex,
        created_at=now,
        recommendation=recommendation,
        heard_confirmed_at=now if payload is not None and payload.confirmed else None,
    )

    def add(document: ProjectDocument) -> ProjectDocument:
        kept = [*document.brik_recommendations, record][-BRIK_RECOMMENDATIONS_KEPT:]
        document.brik_recommendations = kept
        if forget:
            document.brik_genre = None
        elif picked is not None:
            document.brik_genre = picked
        if forget_state:
            document.brik_mix_state = None
        elif asked_state is not None:
            document.brik_mix_state = marked
        document.updated_by = "intelligence"
        return document

    mutate_document(_client_for(ctx), project_id, ctx.user_id, add)
    if forget or picked is not None:
        # One choice for the project: the console's genre picker and the
        # DSP follow the genre the card picked (see ``set_project_genre``).
        session.user_genre = picked
        session.analysis = apply_genre_choice(session.analysis, picked)
        save_sessions(sessions)
    return record


@router.get(
    "/projects/{project_id}/brik/recommendation",
    dependencies=[Depends(_require_feature), Depends(require_full_access)],
    response_model=LatestRecommendationOut,
)
async def latest_recommendation(
    project_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
) -> LatestRecommendationOut:
    """The project's most recent proposal, or ``record: null``."""
    client = _client_for(ctx)
    _get_owned_project(client, project_id, ctx.user_id)
    document = read_document(client, project_id, ctx.user_id)
    records = document.brik_recommendations
    return LatestRecommendationOut(record=records[-1] if records else None)


@router.patch(
    "/projects/{project_id}/brik/recommendation/{record_id}",
    dependencies=[Depends(_require_feature), Depends(require_full_access)],
    response_model=BrikRecommendationRecord,
)
async def decide_recommendation(
    project_id: str,
    record_id: str,
    payload: DecisionIn,
    ctx: Annotated[UserContext, Depends(get_user_context)],
) -> BrikRecommendationRecord:
    """Keep the user's decision and, once the DSP finished, its result.

    A result belongs to an approved or adjusted proposal only: a discarded or
    still pending one never ran anything, so it cannot have a result.
    """
    if payload.decision is None and payload.result is None and not payload.confirm_heard:
        raise HTTPException(422, "Nada que guardar.")
    client = _client_for(ctx)
    _get_owned_project(client, project_id, ctx.user_id)
    updated: list[BrikRecommendationRecord] = []

    def decide(document: ProjectDocument) -> ProjectDocument:
        updated.clear()
        for index, record in enumerate(document.brik_recommendations):
            if record.id != record_id:
                continue
            changed = record.model_copy()
            if payload.confirm_heard and changed.heard_confirmed_at is None:
                changed.heard_confirmed_at = _now()
            if payload.decision is not None and payload.decision != record.decision:
                if record.result is not None:
                    # The result belongs to the decision that produced it.
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        "La propuesta ya tiene un resultado; pide una nueva.",
                    )
                changed.decision = payload.decision
                changed.decided_at = _now()
            if payload.result is not None:
                if changed.decision not in ("approved", "adjusted"):
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        "Solo una propuesta aprobada o ajustada tiene resultado.",
                    )
                changed.result = payload.result
            document.brik_recommendations[index] = changed
            updated.append(changed)
            return document
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)

    mutate_document(client, project_id, ctx.user_id, decide)
    return updated[0]


def _record(document: ProjectDocument, record_id: str) -> tuple[int, BrikRecommendationRecord]:
    for index, record in enumerate(document.brik_recommendations):
        if record.id == record_id:
            return index, record
    raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)


@router.post(
    "/projects/{project_id}/brik/recommendation/{record_id}/checkpoint",
    dependencies=[Depends(_require_feature), Depends(require_full_access)],
    status_code=status.HTTP_204_NO_CONTENT,
)
async def checkpoint_recommendation(
    project_id: str,
    record_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[SessionData, Depends(_dsp_session)],
) -> None:
    """Keep the project's mix and master as they are, before the approved plan
    runs, so "Deshacer" can put them back (Bloque 5C, C2)."""
    _, record = _record(read_document(_client_for(ctx), project_id, ctx.user_id), record_id)
    if record.result is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ese plan ya terminó.")
    await asyncio.to_thread(brik_undo.take_checkpoint, session, record_id)


class UndoOut(BaseModel):
    record: BrikRecommendationRecord
    state: ProjectDspState


NOTHING_TO_UNDO = "No hay nada que deshacer para esta propuesta."
NOT_RESTORABLE = (
    "No podemos volver a la versión anterior: su audio ya no existe en ningún lado."
)


@router.post(
    "/projects/{project_id}/brik/recommendation/{record_id}/undo",
    dependencies=[Depends(_require_feature), Depends(require_full_access)],
    response_model=UndoOut,
)
async def undo_recommendation(
    project_id: str,
    record_id: str,
    ctx: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[SessionData, Depends(_dsp_session)],
) -> UndoOut:
    """"Deshacer": the project goes back to the version before this plan ran.

    Only once, only after the plan finished, and only when its checkpoint was
    taken. The proposal is marked undone; its result stays as history.
    """
    client = _client_for(ctx)
    _, record = _record(read_document(client, project_id, ctx.user_id), record_id)
    if record.result is None or record.undone_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, NOTHING_TO_UNDO)
    try:
        await asyncio.to_thread(brik_undo.restore_checkpoint, session, record_id)
    except brik_undo.NotRestorableError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_RESTORABLE) from exc
    except brik_undo.NoCheckpointError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, NOTHING_TO_UNDO) from exc
    updated: list[BrikRecommendationRecord] = []

    def mark(document: ProjectDocument) -> ProjectDocument:
        index, current = _record(document, record_id)
        changed = current.model_copy(update={"undone_at": _now()})
        document.brik_recommendations[index] = changed
        updated[:] = [changed]
        return document

    mutate_document(client, project_id, ctx.user_id, mark)
    return UndoOut(record=updated[0], state=project_dsp_state(session))
