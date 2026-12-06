from dataclasses import asdict
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, RootModel
from sqlalchemy.orm import Session

from src.database.postgres.dao.attempt import AttemptRepository
from src.database.postgres.tables.core import ScenarioState
from src.entities.career_profile import ActivityHistory, CareerProfile
from src.entities.task_strategy import InvalidTaskConfigError, UnsupportedTaskKindError
from src.interfaces.dependencies.auth import UserDep
from src.interfaces.dependencies.database import SessionDep
from src.logic.attempts import (
    AttemptConflictError,
    AttemptNotFoundError,
    AttemptService,
    final_report,
)
from src.logic.career_profile.activity import activity_profile
from src.logic.career_profile.service import career_profile

router = APIRouter(tags=["attempts"])


class AttemptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    answer: str = Field(min_length=1, max_length=2000)


class AttemptOutput(BaseModel):
    # Keep the published OpenAPI component name when disambiguating AttemptOutput.
    __module__ = "app.attempt_api"

    id: int
    task_id: int
    is_correct: bool
    reaction: str
    explanation: str
    scenario_state: ScenarioState


class InterestProfileOutput(BaseModel):
    direction_scores: dict[str, int]
    event_count: int


class InterestEventOutput(BaseModel):
    task_id: int | None
    direction_id: int
    source: str
    weight: int
    explanation: str


class RecommendationOutput(BaseModel):
    direction_id: int
    explanation: str


class AchievementOutput(BaseModel):
    slug: str
    title: str
    description: str


class FinalReportDirectionOutput(BaseModel):
    direction_id: int
    title: str
    score: int
    reason: str


class CareerProfileOutput(RootModel[CareerProfile]):
    pass


class FinalReportOutput(BaseModel):
    career_profile: CareerProfileOutput
    event_count: int
    completed_task_count: int
    directions: list[FinalReportDirectionOutput]
    observations: list[str]
    next_steps: list[str]


class ActivityEvidenceOutput(BaseModel):
    quest_id: int
    title: str
    description: str


class ActivityInsightOutput(BaseModel):
    activity_code: str
    label: str
    status: Literal["hypothesis", "repeated", "mixed"]
    evidence: list[ActivityEvidenceOutput]


class ActivityStepOutput(BaseModel):
    quest_id: int | None
    title: str
    explanation: str


class MainObservationOutput(BaseModel):
    activity_code: str
    status: Literal["hypothesis", "repeated", "mixed"]
    headline: str
    interest: str
    direction: str
    example: str


class ActivityGroupOutput(BaseModel):
    code: str
    name: str
    description: str
    score: int
    evidence_count: int
    evidence: list[str]


class ActivityCareerOutput(BaseModel):
    name: str
    explanation: str


class ActivityLearningOutput(BaseModel):
    title: str
    action: str
    group: str


class ActivityProfileOutput(BaseModel):
    career_profile: CareerProfileOutput
    event_count: int
    performance_score: int
    preliminary: bool
    groups: list[ActivityGroupOutput]
    careers: list[ActivityCareerOutput]
    learning: list[ActivityLearningOutput]
    additional: tuple[str, str] | None
    observations: int
    history: list[ActivityHistory]
    insights: list[ActivityInsightOutput]
    next_step: ActivityStepOutput | None
    main_observation: MainObservationOutput | None


@router.post("/tasks/{task_id}/attempts", response_model=AttemptOutput, status_code=201)
def submit_attempt(
    task_id: int, data: AttemptInput, session: SessionDep, user: UserDep
) -> AttemptOutput:
    try:
        result = AttemptService(session).submit(
            user.id, task_id, str(data.request_id), data.answer
        )
    except AttemptNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    except AttemptConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (InvalidTaskConfigError, UnsupportedTaskKindError) as exc:
        raise HTTPException(status_code=409, detail="Task is not playable") from exc
    return AttemptOutput(
        id=result.id,
        task_id=result.task_id,
        is_correct=result.is_correct,
        reaction="completed" if result.is_correct else "retry",
        explanation=result.explanation,
        scenario_state=result.scenario_state,
    )


@router.get("/interest-profile", response_model=InterestProfileOutput)
def interest_profile(session: SessionDep, user: UserDep) -> InterestProfileOutput:
    profile = AttemptRepository(session).profile(user.id)
    if profile is None:
        return InterestProfileOutput(direction_scores={}, event_count=0)
    return InterestProfileOutput(
        direction_scores=profile.direction_scores, event_count=profile.event_count
    )


@router.get("/interest-events", response_model=list[InterestEventOutput])
def interest_events(session: SessionDep, user: UserDep) -> list[InterestEventOutput]:
    return [
        InterestEventOutput.model_validate(event, from_attributes=True)
        for event in AttemptRepository(session).events(user.id)
    ]


@router.get("/recommendation", response_model=RecommendationOutput | None)
def recommendation(session: SessionDep, user: UserDep) -> RecommendationOutput | None:
    item = AttemptRepository(session).recommendation(user.id)
    if item is None or item.direction_id is None:
        return None
    return RecommendationOutput.model_validate(item, from_attributes=True)


@router.get("/achievements", response_model=list[AchievementOutput])
def achievements(session: SessionDep, user: UserDep) -> list[AchievementOutput]:
    return [
        AchievementOutput.model_validate(item, from_attributes=True)
        for _, item in AttemptRepository(session).user_achievements(user.id)
    ]


@router.get("/final-report", response_model=FinalReportOutput)
def get_final_report(session: SessionDep, user: UserDep) -> FinalReportOutput:
    events = AttemptRepository(session).events_with_directions(user.id)
    report = final_report(events)
    career = load_activity_profile(session, user.id).career_profile
    completed_legacy_tasks = sum(
        event.source == "task_completed" for event, _ in events
    )
    return FinalReportOutput(
        career_profile=career,
        event_count=report.event_count,
        completed_task_count=completed_legacy_tasks
        + career.root.practice_readiness["completed_quests"],
        directions=[
            FinalReportDirectionOutput(
                direction_id=item.direction_id,
                title=item.title,
                score=item.score,
                reason=item.reason,
            )
            for item in report.directions
        ],
        observations=report.observations,
        next_steps=report.next_steps,
    )


def load_activity_profile(session: Session, user_id: int) -> ActivityProfileOutput:
    result = activity_profile(session, user_id)
    career = career_profile(session, user_id, result["history"])
    readiness = career.practice_readiness
    if (
        readiness["total_quests"]
        and readiness["completed_quests"] == readiness["total_quests"]
    ):
        result["next_step"] = career.next_step
    return ActivityProfileOutput(
        **result, career_profile=CareerProfileOutput.model_validate(asdict(career))
    )


@router.get("/activity-profile", response_model=ActivityProfileOutput)
def get_activity_profile(session: SessionDep, user: UserDep) -> ActivityProfileOutput:
    """Return explainable activity interests from both new and legacy gameplay."""
    return load_activity_profile(session, user.id)
