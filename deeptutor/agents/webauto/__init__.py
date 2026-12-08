"""Web-automation agent: page exploration + Playwright script generation."""

from deeptutor.agents.webauto.models import (
    BROWSER_BACKENDS,
    DEFAULT_SCRIPT_LANGUAGE,
    EXPLORATION_RUN_STATUSES,
    SCRIPT_LANGUAGES,
    SCRIPT_RUN_STATUSES,
    SCRIPT_STATUSES,
    ElementInfo,
    ExplorationRecord,
    ExploredFlow,
    FlowStep,
    GeneratedScript,
    PageObservation,
    ScriptBlueprint,
    normalize_backend,
    normalize_script_language,
)

__all__ = [
    "BROWSER_BACKENDS",
    "DEFAULT_SCRIPT_LANGUAGE",
    "EXPLORATION_RUN_STATUSES",
    "SCRIPT_LANGUAGES",
    "SCRIPT_RUN_STATUSES",
    "SCRIPT_STATUSES",
    "ElementInfo",
    "ExplorationRecord",
    "ExploredFlow",
    "FlowStep",
    "GeneratedScript",
    "PageObservation",
    "ScriptBlueprint",
    "normalize_backend",
    "normalize_script_language",
]
