"""Typed results shared by the career profile and final report."""

from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

from src.entities.questionnaire import (
    QuestionEvidence,
    QuestionnaireState,
    StructuredResults,
    SurveyContext,
)

Comparison = Literal["aligned", "divergent", "mixed", "insufficient"]
Conclusion = Literal[
    "leaders", "weak", "no_clear_direction", "local", "survey", "empty"
]
RatingReason = Literal["difficulty", "knowledge", "interface", "activity", "other"]


class ActivityOption(TypedDict):
    code: str
    label: str


class LegacyReflection(TypedDict):
    response: Literal["repeat", "unsure", "not_mine"]
    activity_code: str | None
    barrier: Literal["difficulty", "interface", "activity"] | None
    evidence_event_id: NotRequired[int | None]


class ActivityHistory(TypedDict):
    quest_id: int
    title: str
    status: str
    published: bool
    activities: list[ActivityOption]
    reflection: LegacyReflection | None
    legacy_reaction: str | None


class ReflectionDetails(TypedDict):
    code: str
    reason: RatingReason | None
    evidence_event_id: int
    recorded_at: str


class Reflection(ReflectionDetails):
    quest_id: int
    rating: int | Literal["unable"] | None


class Observation(ReflectionDetails):
    quest_id: int
    kind: str
    title: str
    activity: str
    rating: int
    action_at: str
    questionnaire_order: Literal["before", "after"] | None


class RatingTrait(TypedDict):
    value: float
    questionnaire: float | None
    game: float | None
    divergent: bool
    evidence: list[Observation]


class PracticeReadiness(TypedDict):
    ready: bool
    total_quests: int
    completed_quests: int
    rated_quests: int


class PracticeQuest(TypedDict):
    id: int
    title: str
    kind: str
    completed: bool
    rated: bool


class PracticeTrial(TypedDict):
    kind: str
    score: float | None
    observations: list[Observation]
    has_main_rating: bool
    main_actions: list[str]


class PracticeDirection(TypedDict):
    code: str
    title: str
    score: float | None
    traits: list[str]
    coverage: float
    attempted: int
    rated: int
    action_count: int
    sufficient: bool
    questionnaire: dict[str, SurveyContext]
    trials: list[PracticeTrial]
    uneven: bool


class CareerDirection(PracticeDirection):
    quests: list[PracticeQuest]
    repeat_support: bool
    mixed_repeat: bool
    comparison: dict[str, Comparison]
    divergent: bool


class CareerCard(TypedDict):
    code: str
    title: str
    score: float | None
    traits: list[str]
    coverage: float
    tasks: str
    skills: list[str]
    exercises: list[str]
    represented: bool
    basis: Literal["questionnaire", "practice", "combined", "first_impression"]
    preliminary: bool
    evidence: list[Observation]
    question_evidence: list[QuestionEvidence]
    question_contexts: list[str]
    source_ids: NotRequired[list[str]]
    priority: NotRequired[Literal["primary", "additional", "other"]]
    rank_group: NotRequired[int]


class CareerOrientation(TypedDict):
    kind: Literal["direction", "local", "survey", "none"]
    codes: list[str]
    title: str
    explanation: str
    preliminary: bool
    additional_directions: list[str]
    close_directions: list[str]


class NextStep(TypedDict):
    quest_id: int | None
    title: str
    explanation: str


@dataclass(frozen=True)
class CareerProfile:
    version: int
    status: Literal["empty", "preliminary", "established"]
    conclusion: Conclusion
    orientation: CareerOrientation
    survey_contexts: dict[str, SurveyContext]
    survey_available: bool
    survey_results: StructuredResults | None
    practice_readiness: PracticeReadiness
    rated_quests: int
    questionnaire: QuestionnaireState
    traits: dict[str, RatingTrait]
    highlighted_traits: list[str]
    directions: list[CareerDirection]
    leaders: list[str]
    careers: list[CareerCard]
    history: list[ActivityHistory]
    reflections: list[Reflection]
    repeat: dict[int, bool]
    next_step: NextStep
