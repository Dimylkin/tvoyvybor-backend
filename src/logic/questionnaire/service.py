"""Persistence and concurrency rules for questionnaire attempts."""

from collections import defaultdict
from collections.abc import Callable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.database.postgres.tables.core import User
from src.database.postgres.tables.questionnaire import (
    QuestionnaireAnswer,
    QuestionnaireAttempt,
    QuestionnaireOperation,
    now,
)
from src.entities.catalogs.questionnaire_v1 import (
    CATALOG_VERSION,
    QUESTION_BY_ID,
    QUESTIONS,
)
from src.entities.catalogs.questionnaire_v2 import QUESTIONS_V2
from src.entities.catalogs.questionnaire_v3 import QUESTIONS_V3
from src.entities.catalogs.questionnaire_v4 import QUESTIONS_V4, QUESTIONS_V5
from src.entities.questionnaire import (
    Answer,
    AnswerChange,
    AttemptSummary,
    QuestionnaireAttemptView,
    QuestionnaireQuestion,
    QuestionnaireResult,
    QuestionnaireState,
)
from src.logic.career_profile.rules import survey_contexts
from src.logic.questionnaire.interpretation_v2 import interpret

CATALOGS = {
    1: QUESTIONS,
    2: QUESTIONS_V2,
    3: QUESTIONS_V3,
    4: QUESTIONS_V4,
    5: QUESTIONS_V5,
}
INTERPRETATION_VERSIONS = {1: 1, 2: 2, 3: 2, 4: 3, 5: 4}
LATEST_CATALOG_VERSION = max(CATALOGS)


def validate_answer(question_id: str, answer: dict, version: int = 1) -> Answer:
    question = next((q for q in CATALOGS[version] if q["id"] == question_id), None)
    if (
        not question
        or not isinstance(answer, dict)
        or set(answer) - {"status", "value"}
    ):
        raise HTTPException(422, "Некорректный ответ")
    status = answer.get("status")
    value = answer.get("value")
    if version >= 3 and status in ("neither", "unsure"):
        raise HTTPException(422, "Выберите ответ или пропустите вопрос")
    if status in ("skipped", "unsure") or (
        status == "neither" and question["format"] == "bipolar"
    ):
        if value is not None:
            raise HTTPException(422, "Для пропуска значение не требуется")
        return {"status": status, "value": None}
    if status != "answered":
        raise HTTPException(422, "Некорректное состояние ответа")
    if question["format"] == "bipolar":
        if type(value) is not int or not -2 <= value <= 2:
            raise HTTPException(422, "Выберите позицию от −2 до 2")
    elif question["format"] == "scale":
        if type(value) is not int or not 1 <= value <= 5:
            raise HTTPException(422, "Выберите оценку от 1 до 5")
    else:
        options = {option["id"] for option in question["options"]}
        if (
            not isinstance(value, list)
            or not all(isinstance(v, str) for v in value)
            or not 1 <= len(value) <= question["max_choices"]
            or len(set(value)) != len(value)
            or not set(value) <= options
        ):
            raise HTTPException(422, "Выберите допустимые варианты")
        value = sorted(value)
    return {"status": status, "value": value}


def signals(answers: dict[str, Answer]) -> dict[str, float]:
    values = defaultdict(list)
    for question_id, answer in answers.items():
        if answer["status"] != "answered":
            continue
        question = QUESTION_BY_ID[question_id]
        if question["format"] == "scale":
            for signal in set(question["signals"]):
                values[signal].append(answer["value"])
        else:
            selected = set(answer["value"])
            traits = {
                signal
                for option in question["options"]
                if option["id"] in selected
                for signal in option["signals"]
            }
            for signal in traits:
                values[signal].append(4)
    return {key: sum(items) / len(items) for key, items in values.items()}


class QuestionnaireService:
    def __init__(self, session: Session, user_id: int):
        self.session = session
        self.user_id = user_id

    def attempts(self) -> list[QuestionnaireAttempt]:
        return list(
            self.session.scalars(
                select(QuestionnaireAttempt)
                .where(QuestionnaireAttempt.user_id == self.user_id)
                .order_by(QuestionnaireAttempt.number.desc())
            )
        )

    def get(self, attempt_id: int) -> QuestionnaireAttempt:
        attempt = self.session.scalar(
            select(QuestionnaireAttempt).where(
                QuestionnaireAttempt.id == attempt_id,
                QuestionnaireAttempt.user_id == self.user_id,
            )
        )
        if attempt is None:
            raise HTTPException(404, "Попытка не найдена")
        return attempt

    def answers(self, attempt: QuestionnaireAttempt) -> dict[str, Answer]:
        return {
            row.question_id: row.answer
            for row in self.session.scalars(
                select(QuestionnaireAnswer).where(
                    QuestionnaireAnswer.attempt_id == attempt.id
                )
            )
        }

    @staticmethod
    def attempt_summary(attempt: QuestionnaireAttempt) -> AttemptSummary:
        return {
            "id": attempt.id,
            "number": attempt.number,
            "catalog_version": attempt.catalog_version,
            "interpretation_version": attempt.interpretation_version,
            "started_at": attempt.started_at.isoformat(),
            "completed_at": attempt.completed_at.isoformat()
            if attempt.completed_at
            else None,
        }

    def view(self, attempt: QuestionnaireAttempt) -> QuestionnaireAttemptView:
        return {
            **self.attempt_summary(attempt),
            "status": attempt.status,
            "current_question_id": attempt.current_question_id,
            "revision": attempt.revision,
            "answers": self.answers(attempt),
        }

    def state(self, history: bool = False) -> QuestionnaireState:
        attempts = self.attempts()
        current = next((a for a in attempts if a.status == "in_progress"), None)
        completed = next((a for a in attempts if a.status == "completed"), None)
        result: QuestionnaireState = {
            "status": "in_progress"
            if current
            else "completed"
            if completed
            else "not_started",
            "current": self.view(current) if current else None,
            "last_completed": self.view(completed) if completed else None,
        }
        if history:
            result["history"] = [
                self.attempt_summary(a) for a in attempts if a.status == "completed"
            ]
        return result

    def execute(
        self,
        request_id: str,
        operation: str,
        request: dict,
        callback: Callable[[], tuple[QuestionnaireAttemptView, int]],
    ) -> tuple[QuestionnaireAttemptView, int]:
        self.session.execute(
            select(User.id).where(User.id == self.user_id).with_for_update()
        ).scalar_one()
        previous = self.session.scalar(
            select(QuestionnaireOperation).where(
                QuestionnaireOperation.user_id == self.user_id,
                QuestionnaireOperation.request_id == request_id,
            )
        )
        if previous:
            saved_request = previous.request
            if (
                previous.operation == operation == "start"
                and "catalog_version" not in saved_request
                and "catalog_version" in request
            ):
                # Old start records omitted both the default and explicit V1.
                version = request["catalog_version"]
                if version is None or (
                    version == previous.result["catalog_version"] == CATALOG_VERSION
                ):
                    saved_request = {**saved_request, "catalog_version": version}
            if previous.operation != operation or saved_request != request:
                raise HTTPException(409, "Request ID has different content")
            return previous.result, previous.status_code
        result, code = callback()
        self.session.add(
            QuestionnaireOperation(
                user_id=self.user_id,
                request_id=request_id,
                operation=operation,
                request=request,
                result=result,
                status_code=code,
            )
        )
        self.session.commit()
        return result, code

    def start(
        self, retake: bool, client_version: int | None = None
    ) -> tuple[QuestionnaireAttemptView, int]:
        if client_version is not None and client_version not in CATALOGS:
            raise HTTPException(404, "Каталог не найден")
        attempts = self.attempts()
        current = next((a for a in attempts if a.status == "in_progress"), None)
        if current:
            if client_version is not None and current.catalog_version > client_version:
                raise HTTPException(409, "Обновите приложение, чтобы продолжить опрос")
            return self.view(current), 200
        if attempts and not retake:
            raise HTTPException(409, "Для повторного прохождения подтвердите начало")
        version = LATEST_CATALOG_VERSION
        if client_version is not None and client_version < version:
            raise HTTPException(409, "Обновите приложение, чтобы начать опрос")
        attempt = QuestionnaireAttempt(
            user_id=self.user_id,
            number=(attempts[0].number + 1 if attempts else 1),
            catalog_version=version,
            interpretation_version=INTERPRETATION_VERSIONS[version],
            status="in_progress",
            current_question_id=CATALOGS[version][0]["id"],
            revision=0,
        )
        self.session.add(attempt)
        self.session.flush()
        return self.view(attempt), 201

    def progress(
        self,
        attempt_id: int,
        revision: int,
        current_question_id: str,
        update: AnswerChange | None,
    ) -> tuple[QuestionnaireAttemptView, int]:
        attempt = self.get(attempt_id)
        self.check_revision(attempt, revision)
        questions = CATALOGS[attempt.catalog_version]
        if current_question_id not in {q["id"] for q in questions}:
            raise HTTPException(422, "Неизвестный вопрос")
        if update is not None:
            question_id = update["question_id"]
            answer = validate_answer(
                question_id, update["answer"], attempt.catalog_version
            )
            row = self.session.scalar(
                select(QuestionnaireAnswer).where(
                    QuestionnaireAnswer.attempt_id == attempt.id,
                    QuestionnaireAnswer.question_id == question_id,
                )
            )
            if row is None:
                row = QuestionnaireAnswer(
                    attempt_id=attempt.id, question_id=question_id, answer=answer
                )
                self.session.add(row)
            else:
                row.answer = answer
        attempt.current_question_id = current_question_id
        attempt.revision += 1
        self.session.flush()
        return self.view(attempt), 200

    def complete(
        self, attempt_id: int, revision: int
    ) -> tuple[QuestionnaireAttemptView, int]:
        attempt = self.get(attempt_id)
        self.check_revision(attempt, revision)
        if set(self.answers(attempt)) != {
            q["id"] for q in CATALOGS[attempt.catalog_version]
        }:
            raise HTTPException(409, "Ответьте или пропустите каждый вопрос")
        attempt.status = "completed"
        attempt.completed_at = now()
        attempt.revision += 1
        self.session.flush()
        return self.view(attempt), 200

    @staticmethod
    def check_revision(attempt, revision):
        if attempt.status != "in_progress" or attempt.revision != revision:
            raise HTTPException(409, "Состояние опроса изменилось; обновите страницу")

    def results(self, attempt_id: int) -> QuestionnaireResult:
        attempt = self.get(attempt_id)
        if attempt.status != "completed":
            raise HTTPException(409, "Опрос ещё не завершён")
        view = self.view(attempt)
        answers = view["answers"]
        result: QuestionnaireResult = {
            **view,
            "catalog": public_catalog(attempt.catalog_version),
        }
        if attempt.catalog_version == 1:
            result["interests"] = signals(answers)
        else:
            result["structured_results"] = interpret(
                answers, CATALOGS[attempt.catalog_version]
            )
            result["summary"] = survey_contexts(
                result["structured_results"], attempt.interpretation_version
            )
        return result


def public_catalog(version: int) -> list[QuestionnaireQuestion]:
    def public(value):
        if isinstance(value, dict):
            return {k: public(v) for k, v in value.items() if k != "signals"}
        if isinstance(value, list):
            return [public(v) for v in value]
        return value

    return public(CATALOGS[version])
