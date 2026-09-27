"""Smart gating decision — Advisory Mode (Refactor).

Decides, from the INPUT ANALYSIS alone, intensity scales for tone-shaping
modules of the mastering chain. Instead of blocking modules (gate = 0.0),
it now returns advisory intensity_scales (0.3–1.0) per module so the engine
can proportionally reduce corrective processing while preserving character.

Policy
------
The advisory gate is evidence-based but never blocks:

* It evaluates THREE metric conditions (conjunction) with COMMERCIAL thresholds:
  1. ``|input LUFS − target LUFS| ≤ COMMERCIAL_LUFS_TOLERANCE_DB`` (0.8 dB);
  2. ``input crest ≥ COMMERCIAL_CREST_MINIMUM_DB`` (4.5 dB — lower floor for
     commercial material which is denser by design);
  3. ``input true peak ≤ effective ceiling + COMMERCIAL_TRUE_PEAK_MARGIN_DB``
     (0.3 dB — tighter margin for commercial delivery).

* When ALL THREE hold, the source is "commercial-ready" and intensity scales
  are reduced toward 0.3–0.5 for corrective modules. When ANY fails, scales
  stay at 1.0 (full processing).

* Character safety: explicit creative signatures (knobs moved from pristine
  defaults) protect their modules — those modules never drop below 0.7 scale.

* Bypass mode: env var ``SMART_GATE_BYPASS=true`` forces advisory mode OFF,
  returning all scales at 1.0 with ``applied=False``.
"""
from __future__ import annotations

import os
from typing import Literal, TypedDict

from audiomind.models.audio import AnalysisResult, MasteringParameters

# ── Commercial Advisory Thresholds ───────────────────────────────────
COMMERCIAL_LUFS_TOLERANCE_DB = 0.8
COMMERCIAL_CREST_MINIMUM_DB = 4.5
COMMERCIAL_TRUE_PEAK_MARGIN_DB = 0.3

#: Bypass the advisory gate entirely (for A/B comparison or debugging).
SMART_GATE_BYPASS = os.getenv("SMART_GATE_BYPASS", "false").lower() == "true"

#: Effective-neutral value of the clarity brilliance shelf (module off).
_BRIGHTNESS_OFF = 0.0
#: Pristine-default value of the clarity brilliance shelf (product baseline).
_BRIGHTNESS_DEFAULT = 1.0
#: Pristine-default clarity wet/dry (product baseline reverb tail).
_CLARITY_WET_DEFAULT = 0.15
#: Pristine-default compression ratio (product baseline squeeze).
_COMP_RATIO_DEFAULT = 2.0

#: Modules that receive advisory intensity scales (never blocked to 0.0).
#: The engine uses these keys to look up intensity_scales.
ADVISORY_MODULES = [
    "match_eq",
    "clarity_shelf",
    "warmth_tilt",
    "compressor",
    "deesser",
    "multiband",
    "dyn_eq",
    "exciter",
    "saturation",
    "spatial",
]

#: Default limiter ceiling used when the smart gate resolves targets.
_DEFAULT_CEILING_DB = -1.0


def _resolve_target_lufs(params: MasteringParameters) -> float:
    """Resolve the loudness target exactly as the engine does.

    Explicit ``target_lufs_db`` wins; otherwise the automatic platform target
    derived from the limiter ceiling (``-14 + (1 − ceiling/−0.3) · 6``,
    clamped to [-14, -9] for commercial range) applies.
    """
    if params.target_lufs_db is not None:
        return params.target_lufs_db
    target = -14.0 + (1.0 - params.limiter_ceiling_db / -0.3) * 6.0
    return max(-14.0, min(-9.0, target))


def _signature_engaged(params: MasteringParameters) -> list[str]:
    """Which creative character groups the user explicitly engaged.

    A group is "engaged" when any of its knobs sits away from the pristine
    default value — the user lifted it, so gating that group could silently
    change the character they chose. ``clarity_brightness_db`` and
    ``clarity_wet`` are special: the product's pristine defaults (1.0 dB /
    0.15) are the baseline character, not an explicit choice, so those exact
    values do not count as engaged; ``0.0`` (module off) neither.
    """
    engaged: list[str] = []
    if (
        params.saturation_drive_db != 0.0
        or params.tape_enabled
        or params.saturation_warmth_db != 0.0
    ):
        engaged.append("saturation")
    if params.clarity_brightness_db not in (_BRIGHTNESS_OFF, _BRIGHTNESS_DEFAULT):
        engaged.append("clarity_shelf")
    if (
        params.clarity_wet != _CLARITY_WET_DEFAULT
        or params.stereo_width != 1.0
        or params.haas_delay_ms != 0.0
        or params.stereo_imaging_enabled
    ):
        engaged.append("spatial")
    if (
        params.compression_ratio != _COMP_RATIO_DEFAULT
        or params.transient_boost_db != 0.0
        or params.adaptive_comp_enabled
    ):
        engaged.append("compression")
    for name, flag in (
        ("multiband", params.multiband_enabled),
        ("dyn_eq", params.dyn_eq_enabled),
        ("exciter", params.exciter_enabled),
        ("delay", params.delay_enabled),
        ("echo", params.echo_enabled),
        ("reverb", params.reverb_enabled),
    ):
        if flag:
            engaged.append(name)
    return engaged


class SmartGateReport(TypedDict):
    """Decision report of ``decide_smart_gate`` (engine result conventions)."""

    applied: bool
    tier: Literal["advisory", "none"]
    gated_modules: list[str]
    intensity_scales: dict[str, float]
    evidence: dict[str, object]


def decide_smart_gate(
    params: MasteringParameters,
    analysis: AnalysisResult | None,
    effective_ceiling_db: float = _DEFAULT_CEILING_DB,
) -> SmartGateReport:
    """Decide advisory intensity scales for tone-shaping modules.

    Returns a report-dict with advisory intensity_scales (0.3–1.0 per module):

    ``{"applied": bool, "tier": "advisory"|"none",
       "gated_modules": list[str], "intensity_scales": dict[str, float],
       "evidence": dict}``

    ``applied`` is True when the advisory mode is active (conditions met);
    ``tier`` is "advisory" when active, "none" when bypassed or conditions
    not met. ``intensity_scales`` provides per-module factors between 0.3
    and 1.0. Modules with explicit creative signatures engaged never drop
    below 0.7. ``evidence`` carries the measured-vs-target values.
    """
    # Bypass mode: env var forces all scales to 1.0 (full processing)
    if SMART_GATE_BYPASS:
        return {
            "applied": False,
            "tier": "none",
            "gated_modules": [],
            "intensity_scales": {m: 1.0 for m in ADVISORY_MODULES},
            "evidence": {"reason": "SMART_GATE_BYPASS=true"},
        }

    if analysis is None:
        return {
            "applied": False,
            "tier": "none",
            "gated_modules": [],
            "intensity_scales": {m: 1.0 for m in ADVISORY_MODULES},
            "evidence": {"reason": "no analysis available"},
        }

    target_lufs = _resolve_target_lufs(params)
    lufs_delta_db = analysis.integrated_lufs - target_lufs
    evidence: dict[str, object] = {
        "input_lufs": round(analysis.integrated_lufs, 2),
        "target_lufs": round(target_lufs, 2),
        "lufs_delta_db": round(lufs_delta_db, 2),
        "input_crest_db": round(analysis.crest_factor_db, 2),
        "input_true_peak_db": round(analysis.true_peak_db, 2),
        "effective_ceiling_db": round(effective_ceiling_db, 2),
        "lufs_within_tolerance": abs(lufs_delta_db) <= COMMERCIAL_LUFS_TOLERANCE_DB,
        "crest_healthy": analysis.crest_factor_db >= COMMERCIAL_CREST_MINIMUM_DB,
        "peak_deliverable": (
            analysis.true_peak_db <= effective_ceiling_db + COMMERCIAL_TRUE_PEAK_MARGIN_DB
        ),
        "genre_confidence": round(analysis.genre_confidence, 2),
        "mastering_confidence": round(analysis.mastering_confidence, 2),
        "is_already_mastered": analysis.is_already_mastered,
    }

    # Check commercial readiness (all three conditions)
    commercial_ready = (
        evidence["lufs_within_tolerance"]
        and evidence["crest_healthy"]
        and evidence["peak_deliverable"]
    )

    # Determine which modules have explicit creative signatures engaged
    engaged = _signature_engaged(params)

    # Base intensity scales: 1.0 = full processing, reduced when commercial_ready
    intensity_scales: dict[str, float] = {}
    gated_modules: list[str] = []

    for module in ADVISORY_MODULES:
        # Check if this module has an engaged creative signature
        module_engaged = _is_module_engaged(module, engaged)

        if commercial_ready:
            # Commercial-ready: reduce corrective modules to 0.3–0.5
            # Signature-engaged modules protected at minimum 0.7
            if module_engaged:
                scale = 0.7
            else:
                # Corrective modules get more reduction
                if module in ("match_eq", "clarity_shelf", "warmth_tilt", "compressor", "deesser"):
                    scale = 0.4
                elif module in ("multiband", "dyn_eq", "exciter"):
                    scale = 0.5
                else:
                    scale = 0.6
            gated_modules.append(module)
        else:
            # Not commercial-ready: full processing
            scale = 1.0

        intensity_scales[module] = round(scale, 2)

    return {
        "applied": commercial_ready,
        "tier": "advisory" if commercial_ready else "none",
        "gated_modules": gated_modules,
        "intensity_scales": intensity_scales,
        "evidence": evidence,
    }


def _is_module_engaged(module: str, engaged_signatures: list[str]) -> bool:
    """Check if a module has an explicit creative signature engaged."""
    # Map modules to signature groups
    module_to_signature = {
        "match_eq": [],  # Always corrective, never a signature
        "clarity_shelf": ["clarity_shelf"],
        "warmth_tilt": ["saturation"],
        "compressor": ["compression"],
        "deesser": [],  # Corrective only
        "multiband": ["multiband"],
        "dyn_eq": ["dyn_eq"],
        "exciter": ["exciter"],
        "saturation": ["saturation"],
        "spatial": ["spatial", "delay", "echo", "reverb"],
    }
    signatures = module_to_signature.get(module, [])
    return any(sig in engaged_signatures for sig in signatures)