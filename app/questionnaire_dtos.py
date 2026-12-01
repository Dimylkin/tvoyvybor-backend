"""Results of questionnaire operations, including their stored JSON shape."""

from typing import Literal, NotRequired, TypedDict

QuestionFormat = Literal["scale", "bipolar", "choice"]


class Answer(TypedDict):
    status: Literal["answered", "skipped", "unsure", "neither"]
    value: int | list[str] | None


class AnswerChange(TypedDict):
    question_id: str
    answer: Answer


class AttemptSummary(TypedDict):
    id: int
    number: int
    catalog_version: int
    interpretation_version: int
    started_at: str
    completed_at: str | None


class QuestionnaireAttemptView(AttemptSummary):
    status: Literal["in_progress", "completed"]
    current_question_id: str
    revision: int
    answers: dict[str, Answer]


class QuestionnaireState(TypedDict):
    status: Literal["not_started", "in_progress", "completed"]
    current: QuestionnaireAttemptView | None
    last_completed: QuestionnaireAttemptView | None
    history: NotRequired[list[AttemptSummary]]


class QuestionOption(TypedDict):
    id: str
    label: str
    signals: NotRequired[list[str]]


class QuestionnaireQuestion(TypedDict):
    id: str
    format: QuestionFormat
    text: str
    context: NotRequired[str]
    prompt: NotRequired[str]
    max_choices: NotRequired[int]
    options: NotRequired[list[QuestionOption]]
    alternatives: NotRequired[list[QuestionOption]]
    signals: NotRequired[list[str]]


class ComparativeEvidence(TypedDict):
    question_id: str
    value: float


class ComparativeSignal(TypedDict):
    mean: float
    positive: int
    negative: int
    evidence: list[ComparativeEvidence]


class AbsoluteSignal(TypedDict):
    value: int
    signals: list[str]


class StructuredResults(TypedDict):
    comparative: dict[str, ComparativeSignal]
    neither: dict[str, list[str]]
    choices: dict[str, list[str]]
    absolute: dict[str, AbsoluteSignal]


class QuestionEvidence(TypedDict):
    question_id: str
    title: str
    text: str
    format: QuestionFormat
    response: str


class SurveyContext(TypedDict):
    label: Literal["positive", "weak", "mixed", "relative", "insufficient"]
    positive_questions: NotRequired[list[str]]
    negative_questions: NotRequired[list[str]]
    neither_questions: NotRequired[list[str]]
    absolute_questions: NotRequired[list[str]]
    comparative_questions: NotRequired[list[str]]
    choice_questions: NotRequired[list[str]]
    high_questions: NotRequired[list[str]]
    low_questions: NotRequired[list[str]]
    historical: NotRequired[bool]
    evidence: NotRequired[list[QuestionEvidence]]


class QuestionnaireResult(QuestionnaireAttemptView):
    catalog: list[QuestionnaireQuestion]
    interests: NotRequired[dict[str, float]]
    structured_results: NotRequired[StructuredResults]
    summary: NotRequired[dict[str, SurveyContext]]
