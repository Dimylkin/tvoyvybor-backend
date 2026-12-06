"""Versioned, explainable career indices from explicit player ratings."""

from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.database.postgres.tables.quests import PlayerQuest, QuestDefinition, QuestEvent
from src.entities.career_profile import (
    ActivityHistory,
    CareerCard,
    CareerDirection,
    CareerProfile,
    Comparison,
    NextStep,
    Observation,
    PracticeDirection,
    PracticeReadiness,
    RatingTrait,
)
from src.entities.questionnaire import Answer, QuestionEvidence, QuestionnaireQuestion
from src.logic.career_profile.activity import LABELS, observed
from src.logic.career_profile.interpretation import (
    contradicts_career,
    interpret_profile,
    positive_traits,
    rank_cards,
)
from src.logic.career_profile.rules import (
    DIRECTION_BY_KIND,
    DIRECTIONS,
    LOW_PRACTICE,
    STRONG_PRACTICE,
    practice,
    quest_weighted_mean,
    rounded,
    survey_contexts,
    valid_rating,
)
from src.logic.questionnaire.interpretation_v2 import interpret
from src.logic.questionnaire.service import CATALOGS, QuestionnaireService, signals
from src.logic.quests.service import QuestService

ANALYTICS_CONTEXTS = {"data": "D", "interview": "R"}
# Each observed action has an action trait and a subject trait in its own context.
TRAITS = {
    "diagnosis": {
        "investigation": ("investigation", "systems"),
        "coding": ("fixing", "code"),
        "verification": ("testing", "systems"),
    },
    "code": {"coding": ("creation", "code"), "verification": ("testing", "code")},
    "responsive": {
        "interface": ("improvement", "interfaces"),
        "verification": ("testing", "interfaces"),
    },
    "ux": {
        "interface": ("improvement", "interfaces"),
        "users": ("needs", "people", "user_research"),
    },
    "interview": {
        "users": ("needs", "people"),
        "requirements": ("structuring", "requirements"),
    },
    "data": {
        "investigation": ("investigation", "data"),
        "data": ("analysis", "data"),
        "verification": ("testing", "data"),
    },
}
CAREER_DETAILS = {
    "backend": (
        "Создаёт правила и сервисы, которые работают за интерфейсом.",
        ["Функции", "API", "Хранение данных"],
        ["Напиши простую функцию.", "Получи данные через API."],
    ),
    "frontend": (
        "Создаёт интерфейсы и проверяет их работу на разных устройствах.",
        ["HTML и CSS", "Состояние интерфейса", "Доступность"],
        ["Сделай форму.", "Проверь её на двух ширинах экрана."],
    ),
    "analytics": (
        "Исследует данные и проверяет предположения о причинах изменений.",
        ["Таблицы", "Сравнение групп", "Гипотезы"],
        ["Сравни две группы данных.", "Проверь одну гипотезу."],
    ),
    "fullstack": (
        "Работает с интерфейсом и серверной частью продукта.",
        ["Интерфейсы", "API", "Данные"],
        ["Создай форму.", "Свяжи её с простым хранилищем."],
    ),
    "qa": (
        "Проверяет поведение продукта и помогает находить ошибки.",
        ["Сценарии проверки", "Граничные случаи", "Описание дефектов"],
        ["Проверь обычный сценарий формы.", "Попробуй пограничный случай."],
    ),
    "business": (
        "Уточняет потребности людей и описывает требования к продукту.",
        ["Интервью", "Требования", "Структурирование"],
        ["Расспроси участника.", "Опиши его потребность."],
    ),
    "system": (
        "Описывает связи и правила взаимодействия компонентов системы.",
        ["Модели систем", "Требования", "API"],
        ["Нарисуй связи сервиса.", "Опиши один обмен данными."],
    ),
    "uxresearch": (
        "Изучает, как люди решают задачи с помощью продукта.",
        ["Наблюдение", "Интервью", "Анализ"],
        ["Попроси человека выполнить задачу.", "Запиши места затруднений."],
    ),
    "design": (
        "Проектирует понятные и удобные интерфейсы.",
        ["Композиция", "Прототипы", "Обратная связь"],
        ["Предложи два варианта формы.", "Попроси человека их попробовать."],
    ),
}


def career_profile(
    session: Session, user_id: int, history: list[ActivityHistory]
) -> CareerProfile:
    questionnaire = QuestionnaireService(session, user_id)
    state = questionnaire.state()
    completed = state["last_completed"]
    survey = (
        signals(completed["answers"])
        if completed and completed["catalog_version"] == 1
        else {}
    )
    questions = CATALOGS[completed["catalog_version"]] if completed else []
    survey_result = (
        interpret(completed["answers"], questions)
        if completed and completed["catalog_version"] > 1
        else None
    )
    contexts = survey_contexts(
        survey_result, completed["interpretation_version"] if completed else 2
    )
    if completed and completed["catalog_version"] == 1:
        # The old catalogue has absolute ratings but no situational context.
        # Retain it as a limited historical source without treating it as practice.
        legacy = {
            "B": ("code", "systems"),
            "F": ("interfaces",),
            "D": ("data", "analysis"),
            "R": ("requirements", "people"),
        }
        contexts = {
            key: {
                "label": "positive"
                if sum(survey.get(t, 0) >= 4 for t in traits) >= 2
                else "insufficient",
                "positive_questions": [
                    q["id"]
                    for q in questions
                    if completed["answers"].get(q["id"], {}).get("status") == "answered"
                    and q["format"] == "scale"
                    and any(trait in q["signals"] for trait in traits)
                    and completed["answers"][q["id"]]["value"] >= 4
                ],
                "negative_questions": [],
                "neither_questions": [],
                "absolute_questions": [],
                "historical": True,
            }
            for key, traits in legacy.items()
        }
    professional = {
        q.id: q
        for q in session.scalars(
            select(QuestDefinition).where(
                QuestDefinition.is_published.is_(True),
                QuestDefinition.category == "professional",
            )
        )
        if q.availability_config.get("engine") == 2
        and q.availability_config.get("kind") in DIRECTION_BY_KIND
    }
    latest = {}
    repeat = {}
    for event in session.scalars(
        select(QuestEvent)
        .where(
            QuestEvent.user_id == user_id,
            QuestEvent.event_type == "activity_reflection_v2",
        )
        .order_by(QuestEvent.id)
    ):
        try:
            quest_id = int(event.target_key.removeprefix("quest:"))
        except ValueError:
            continue
        for change in event.result["changes"]:
            latest[(quest_id, change["code"])] = {
                **change,
                "recorded_at": event.created_at.isoformat(),
            }
        if event.result.get("clear_repeat"):
            repeat.pop(quest_id, None)
        elif event.result.get("repeat") is not None:
            repeat[quest_id] = event.result["repeat"]
    evidence_ids = [
        item["evidence_event_id"]
        for item in latest.values()
        if item.get("evidence_event_id")
    ]
    action_events = (
        {
            event.id: event
            for event in session.scalars(
                select(QuestEvent).where(
                    QuestEvent.user_id == user_id, QuestEvent.id.in_(evidence_ids)
                )
            )
        }
        if evidence_ids
        else {}
    )
    per_quest = defaultdict(lambda: defaultdict(list))
    evidence = defaultdict(list)
    rated_quests = set()
    observations: list[Observation] = []
    survey_time = (
        as_utc(datetime.fromisoformat(completed["completed_at"])) if completed else None
    )
    for (quest_id, code), item in latest.items():
        quest = professional.get(quest_id)
        if not quest or not valid_rating(item["rating"]):
            continue
        kind = quest.availability_config["kind"]
        action = action_events.get(item.get("evidence_event_id"))
        if (
            action is None
            or action.target_key != f"quest:{quest_id}"
            or code not in observed(kind, action)
        ):
            continue
        rated_quests.add(quest_id)
        survey_order = (
            ("before" if survey_time <= as_utc(action.created_at) else "after")
            if survey_time is not None
            else None
        )
        observation: Observation = {
            **item,
            "quest_id": quest_id,
            "kind": kind,
            "title": quest.title,
            "code": code,
            "activity": LABELS[code],
            "action_at": action.created_at.isoformat(),
            "questionnaire_order": survey_order,
        }
        observations.append(observation)
        for trait in TRAITS.get(kind, {}).get(code, ()):
            per_quest[trait][quest_id].append(item["rating"])
            evidence[trait].append(observation)
    game = {
        trait: sum(sum(values) / len(values) for values in groups.values())
        / len(groups)
        for trait, groups in per_quest.items()
    }
    traits: dict[str, RatingTrait] = {}
    for trait in sorted(set(survey) | set(game)):
        q, g = survey.get(trait), game.get(trait)
        value = g if g is not None else q
        traits[trait] = {
            "value": value,
            "questionnaire": q,
            "game": g,
            "divergent": q is not None and g is not None and abs(q - g) >= 1.5,
            "evidence": evidence[trait],
        }
    players = {
        p.quest_id: p
        for p in session.scalars(
            select(PlayerQuest).where(PlayerQuest.user_id == user_id)
        )
    }
    completed_quests = {
        qid
        for qid in professional
        if qid in players and players[qid].status == "completed"
    }
    attempted_kinds = {
        professional[qid].availability_config["kind"]
        for qid in professional.keys() & players.keys()
        if players[qid].status in ("active", "completed")
    }
    all_completed = bool(professional) and professional.keys() == completed_quests
    practice_directions, leaders, conclusion = practice(
        observations, attempted_kinds, contexts, all_completed=all_completed
    )
    readiness: PracticeReadiness = {
        "ready": all_completed
        and all(direction["sufficient"] for direction in practice_directions),
        "total_quests": len(professional),
        "completed_quests": len(completed_quests),
        "rated_quests": len(rated_quests),
    }
    directions: list[CareerDirection] = []
    for direction in practice_directions:
        items = [o for trial in direction["trials"] for o in trial["observations"]]
        comparison = compare_direction(direction)
        directions.append(
            {
                **direction,
                "quests": [
                    {
                        "id": q.id,
                        "title": q.title,
                        "kind": q.availability_config["kind"],
                        "completed": q.id in completed_quests,
                        "rated": q.id in rated_quests,
                    }
                    for q in professional.values()
                    if DIRECTION_BY_KIND[q.availability_config["kind"]]
                    == direction["code"]
                ],
                "repeat_support": any(
                    repeat.get(o["quest_id"]) is True and o["rating"] >= 4
                    for o in items
                ),
                "mixed_repeat": any(
                    (repeat.get(o["quest_id"]) is False and o["rating"] >= 4)
                    or (repeat.get(o["quest_id"]) is True and o["rating"] <= 2)
                    for o in items
                ),
                "comparison": comparison,
                "divergent": "divergent" in comparison.values(),
            }
        )
    question_evidence = survey_evidence(
        questions, completed["answers"] if completed else {}
    )
    for context in contexts.values():
        context["evidence"] = [
            question_evidence[qid]
            for qid in sorted(
                {
                    qid
                    for field in (
                        "positive_questions",
                        "negative_questions",
                        "absolute_questions",
                        "neither_questions",
                    )
                    for qid in context[field]
                }
            )
        ]
    cards = career_cards(
        directions,
        contexts,
        observations,
        survey_result,
        question_evidence,
        completed_quests,
    )
    orientation = interpret_profile(
        directions, cards, all_completed=all_completed, observations=observations
    )
    if readiness["ready"] and orientation["kind"] == "direction":
        leaders = orientation["codes"]
        conclusion = "leaders"
    elif conclusion == "leaders":
        leaders = []
        conclusion = (
            orientation["kind"]
            if orientation["kind"] in ("local", "survey")
            else "no_clear_direction"
        )
    cards = rank_cards(cards, orientation, repeat, observations)
    next_step = (
        recommend_development(directions, leaders, cards, orientation, repeat)
        if all_completed
        else recommend_quest(session, user_id, directions, professional, players)
    )
    return CareerProfile(
        version=4,
        status="empty"
        if conclusion == "empty"
        else "established"
        if readiness["ready"]
        else "preliminary",
        conclusion=conclusion,
        orientation=orientation,
        survey_contexts=contexts,
        survey_available=completed is not None,
        survey_results=survey_result,
        practice_readiness=readiness,
        rated_quests=len(rated_quests),
        questionnaire=state,
        traits=traits,
        highlighted_traits=positive_traits(traits, survey_result),
        directions=directions,
        leaders=leaders,
        careers=cards,
        history=history,
        reflections=[
            {"quest_id": qid, "code": code, **item}
            for (qid, code), item in latest.items()
        ],
        repeat=repeat,
        next_step=next_step
        or {
            "quest_id": None,
            "title": "Продолжи знакомство с IT",
            "explanation": (
                "Сравни, чем занимаются специалисты разных направлений, "
                "и попробуй те занятия, которые тебя заинтересуют."
            ),
        },
    )


def as_utc(value):
    # SQLite returns naive timestamps for UTC columns.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def compare_direction(direction: PracticeDirection) -> dict[str, Comparison]:
    comparisons: dict[str, Comparison] = {}
    for context, survey in direction["questionnaire"].items():
        trials = direction["trials"]
        if context in ANALYTICS_CONTEXTS.values():
            trials = [
                trial
                for trial in trials
                if ANALYTICS_CONTEXTS.get(trial["kind"]) == context
            ]
        ratings = [o["rating"] for trial in trials for o in trial["observations"]]
        sufficient = direction["sufficient"]
        score = direction["score"]
        if context in ANALYTICS_CONTEXTS.values():
            (trial,) = trials
            sufficient = trial["has_main_rating"] and len(ratings) >= 2
            score = trial["score"]
        label = survey["label"]
        if label == "mixed":
            comparison = "mixed"
        elif not sufficient or score is None or label == "insufficient":
            comparison = "insufficient"
        elif (label == "positive" and score <= LOW_PRACTICE) or (
            label in ("weak", "relative") and score >= STRONG_PRACTICE
        ):
            comparison = "divergent"
        elif max(ratings) - min(ratings) >= 2:
            comparison = "mixed"
        elif (label == "positive" and score >= STRONG_PRACTICE) or (
            label == "weak" and score <= LOW_PRACTICE
        ):
            comparison = "aligned"
        else:
            comparison = "insufficient"
        comparisons[context] = comparison
    return comparisons


def survey_evidence(
    questions: list[QuestionnaireQuestion], answers: dict[str, Answer]
) -> dict[str, QuestionEvidence]:
    evidence: dict[str, QuestionEvidence] = {}
    for question in questions:
        qid = question["id"]
        answer = answers.get(qid)
        if not answer or answer["status"] in ("unsure", "skipped"):
            continue
        value = answer.get("value")
        if answer["status"] == "neither":
            response = "Ни один вариант не близок"
        elif question["format"] == "choice":
            response = ", ".join(
                option["label"]
                for option in question["options"]
                if option["id"] in value
            )
        elif question["format"] == "scale":
            response = f"{value} / 5"
        else:
            response = (
                question["alternatives"][int(value > 0)]["label"]
                if value
                else "Одинаково"
            )
        evidence[qid] = {
            "question_id": qid,
            "title": question.get("context", question["text"]),
            "text": question["text"],
            "format": question["format"],
            "response": response,
        }
    return evidence


def make_card(
    code,
    title,
    questions,
    observations,
    *,
    represented,
    confirmed=False,
    score=None,
    coverage=0,
) -> CareerCard:
    distinct_quests = {o["quest_id"] for o in observations}
    if observations and questions:
        basis = "combined"
    elif len(distinct_quests) >= 2:
        basis = "practice"
    elif observations:
        basis = "first_impression"
    else:
        basis = "questionnaire"
    tasks, skills, exercises = CAREER_DETAILS[code]
    return {
        "code": code,
        "title": title,
        "score": score
        if confirmed or (code in ("analytics", "business") and len(observations) >= 2)
        else None,
        "traits": [],
        "coverage": coverage,
        "tasks": tasks,
        "skills": skills,
        "exercises": exercises,
        "represented": represented,
        "basis": basis,
        "preliminary": not confirmed,
        "evidence": observations,
        "question_evidence": questions,
        "question_contexts": [q["title"] for q in questions],
    }


def career_cards(
    directions,
    contexts,
    observations,
    survey_result,
    question_evidence,
    completed_quests,
) -> list[CareerCard]:
    cards = []
    absolute = survey_result["absolute"] if survey_result else {}
    by_direction = {direction["code"]: direction for direction in directions}
    specs = [
        ("backend", "backend", "Backend-разработчик", "B", ("diagnosis", "code")),
        ("frontend", "frontend", "Frontend-разработчик", "F", ("responsive", "ux")),
        ("analytics", "analytics", "Аналитик данных", "D", ("data",)),
        ("business", "analytics", "Бизнес-аналитик", "R", ("interview",)),
    ]
    for code, direction_code, title, key, kinds in specs:
        direction = by_direction[direction_code]
        main_actions = DIRECTIONS[direction_code][1]
        branch = [
            o
            for o in observations
            if o["kind"] in kinds and o["code"] in main_actions[o["kind"]]
        ]
        relevant = [o for o in branch if o["rating"] >= 4]
        context = contexts.get(key, {})
        questions = []
        survey_positive = context.get("label") in ("positive", "mixed")
        if survey_positive:
            questions = [
                q
                for q in context["evidence"]
                if context["label"] == "mixed"
                or q["question_id"] in context["positive_questions"]
                or absolute.get(q["question_id"], {}).get("value", 0) >= 4
            ]
        if not (relevant or survey_positive):
            continue
        branch_mean = quest_weighted_mean(branch)
        score = rounded(branch_mean) if branch_mean is not None else None
        if direction_code != "analytics":
            score = direction["score"]
        confirmed = (
            direction["sufficient"]
            and all(q["completed"] for q in direction["quests"])
            and score is not None
            and score >= STRONG_PRACTICE
            and len({o["quest_id"] for o in relevant} & completed_quests) >= 2
        )
        evidence = relevant
        if confirmed:
            evidence = (
                branch
                if direction_code == "analytics"
                else [o for trial in direction["trials"] for o in trial["observations"]]
            )
        cards.append(
            make_card(
                code,
                title,
                questions,
                evidence,
                represented=True,
                confirmed=confirmed,
                score=score,
                coverage=direction["coverage"],
            )
        )
    cards.extend(adjacent_cards(observations, survey_result, question_evidence))
    return [
        card for card in cards if not contradicts_career(card["code"], observations)
    ]


def adjacent_cards(observations, survey_result, question_evidence):
    # A questionnaire source is a question, and a practice source is a quest.
    # Keep the actions behind each trait so unrelated ratings stay out of the card.
    sources = defaultdict(lambda: defaultdict(list))
    if survey_result:
        for trait, data in survey_result["comparative"].items():
            for item in data["evidence"]:
                if item["value"] > 0:
                    sources[trait][f"q:{item['question_id']}"]
        for trait, questions in survey_result["choices"].items():
            for qid in questions:
                sources[trait][f"q:{qid}"]
        for qid, data in survey_result["absolute"].items():
            if data["value"] >= 4:
                for trait in data["signals"]:
                    sources[trait][f"q:{qid}"]
    for o in observations:
        if o["rating"] < 4:
            continue
        kind, action = o["kind"], o["code"]
        traits = list(TRAITS.get(kind, {}).get(action, ()))
        if kind in ("diagnosis", "code") and action in ("coding", "investigation"):
            traits.append("B")
        if kind in ("responsive", "ux") and action == "interface":
            traits.append("F")
        if action == "verification" and kind != "data":
            traits.append("software")
        for trait in traits:
            sources[trait][f"quest:{o['quest_id']}"].append(o)

    specs = [
        ("fullstack", "Fullstack-разработчик", ("B",), ("F",)),
        ("qa", "QA-инженер", ("testing",), ("testing",)),
        ("system", "Системный аналитик", ("systems",), ("R", "requirements")),
        ("uxresearch", "UX-исследователь", ("user_research",), ("needs", "people")),
        (
            "design",
            "UI/UX-дизайнер",
            ("F", "interfaces"),
            ("needs", "people", "user_research"),
        ),
    ]
    for code, title, left, right in specs:
        left_sources = set().union(*(sources[t] for t in left))
        right_sources = set().union(*(sources[t] for t in right))
        if code == "fullstack":
            right_sources &= sources["improvement"].keys() | sources["creation"].keys()
        pairs = [
            (a, b)
            for a in left_sources
            for b in right_sources
            if a != b
            and (code != "qa" or a in sources["software"] or b in sources["software"])
        ]
        if not pairs:
            continue
        # Prefer support from both sources, then from two distinct trials.
        a, b = min(
            pairs,
            key=lambda pair: (
                abs(sum(s.startswith("q:") for s in pair) - 1),
                sum(s.startswith("q:") for s in pair),
                pair,
            ),
        )
        questions = [question_evidence[s[2:]] for s in (a, b) if s.startswith("q:")]
        related = {
            (o["quest_id"], o["code"]): o
            for source, traits in ((a, left), (b, right))
            for trait in traits
            for o in sources[trait].get(source, ())
        }
        card = make_card(
            code, title, questions, list(related.values()), represented=False
        )
        yield {**card, "source_ids": sorted((a, b))}


def recommend_quest(
    session: Session,
    user_id: int,
    directions: list[CareerDirection],
    professional: dict[int, QuestDefinition],
    players: dict[int, PlayerQuest],
) -> NextStep | None:
    service = QuestService(session, user_id)
    busy_mentors = {
        quest.giver_npc_id for quest in service.repo.active_professional_quests(user_id)
    }
    candidates: list[tuple[tuple[int, bool, bool, int, int], NextStep]] = []
    alternatives: list[tuple[tuple[int, int, str], NextStep]] = []
    for direction in directions:
        for trial in direction["trials"]:
            kind = trial["kind"]
            # Each of these actions can meet the type's coverage requirement.
            actions = DIRECTIONS[direction["code"]][1][kind]
            context = ANALYTICS_CONTEXTS.get(
                kind, next(iter(direction["questionnaire"]))
            )
            label = direction["questionnaire"][context]["label"]
            comparison = direction["comparison"][context]
            ratings = trial["observations"]
            missing_main = not trial["has_main_rating"]
            if comparison in ("divergent", "mixed"):
                priority, explanation = (
                    0,
                    "Сравни ответ в опросе с впечатлением от этого действия.",
                )
                if any(o["questionnaire_order"] == "after" for o in ratings):
                    explanation += " Опрос был позже части наблюдений."
            elif label == "positive" and not direction["sufficient"]:
                priority, explanation = (
                    1,
                    "Проверь, повторится ли интерес из опроса в этой пробе.",
                )
            elif missing_main:
                priority, explanation = (
                    2,
                    "Оцени основное действие, чтобы дополнить профиль.",
                )
            elif not direction["sufficient"]:
                priority, explanation = (
                    3,
                    "Отметь впечатление от ещё одного действия в этом направлении.",
                )
            else:
                priority, explanation = (
                    4,
                    "Проверь, повторится ли впечатление в ещё одной ситуации.",
                )
            action = min(
                actions,
                key=lambda code: (
                    not any(o["code"] == code and o["rating"] <= 2 for o in ratings),
                    code,
                ),
            )
            if any(
                o["rating"] <= 2
                and o.get("reason") in ("difficulty", "knowledge", "interface")
                for o in ratings
            ):
                explanation += (
                    " Начни с простого примера, чтобы отдельно оценить само действие."
                )
            needs_reflection = not direction["sufficient"] and any(
                q["kind"] == kind and q["completed"] for q in direction["quests"]
            )
            if needs_reflection:
                alternatives.append(
                    (
                        (priority, direction["action_count"], kind),
                        {
                            "quest_id": None,
                            "title": "Дополнить впечатления",
                            "explanation": (
                                "Открой историю проб и отметь, какие действия "
                                "тебе понравились. Это поможет выбрать следующую пробу."
                            ),
                        },
                    )
                )
            for entry in direction["quests"]:
                if entry["kind"] != kind:
                    continue
                quest = professional[entry["id"]]
                active = quest.id in players and players[quest.id].status == "active"
                if (
                    entry["completed"]
                    or (not active and quest.giver_npc_id in busy_mentors)
                    or not service.available(quest)
                ):
                    continue
                candidates.append(
                    (
                        (
                            priority,
                            not active,
                            entry["rated"],
                            direction["action_count"],
                            quest.id,
                        ),
                        {
                            "quest_id": quest.id,
                            "title": quest.title,
                            "explanation": (
                                f"{explanation} Основное действие — "
                                f"{LABELS[action].lower()}."
                            ),
                        },
                    )
                )
    if candidates:
        return min(candidates, key=lambda candidate: candidate[0])[1]
    return (
        min(alternatives, key=lambda candidate: candidate[0])[1]
        if alternatives
        else None
    )


DEVELOPMENT_GUIDANCE = {
    "backend": (
        "Познакомься ближе с Backend-разработкой",
        "Изучи, как серверы обрабатывают запросы и работают с данными. "
        "Сравни вводные курсы по Backend и посмотри, какие навыки они помогут освоить.",
    ),
    "frontend": (
        "Познакомься ближе с Frontend-разработкой",
        "Узнай, как разработчики превращают макеты в удобные интерфейсы. "
        "Посмотри, какие вводные курсы охватывают вёрстку и работу в браузере.",
    ),
    "data": (
        "Познакомься с профессией аналитика данных",
        "Узнай, как аналитики находят закономерности и проверяют предположения. "
        "Сравни вводные программы по SQL, визуализации и статистике.",
    ),
    "business": (
        "Познакомься с профессией бизнес-аналитика",
        "Узнай, как аналитики выясняют потребности людей и описывают требования. "
        "Посмотри вводные программы по работе с требованиями и процессами.",
    ),
    "analytics": (
        "Разберись, чем отличаются профессии в аналитике",
        "Сравни, как аналитик данных отвечает на вопросы с помощью данных, "
        "а бизнес-аналитик уточняет, чего ждут от продукта. "
        "Посмотри, с каких навыков начинается обучение в каждой профессии.",
    ),
}


def recommend_development(
    directions: list[CareerDirection],
    leaders: list[str],
    cards: list[CareerCard],
    orientation=None,
    repeat=None,
) -> NextStep:
    """Suggest learning paths using the existing results after all campus trials."""
    if orientation:
        leaders = orientation["codes"] if orientation["kind"] == "direction" else []
    if not leaders and orientation and orientation["kind"] in ("local", "survey"):
        names = [c["title"] for c in cards if c["code"] in orientation["codes"]]
        title = "Познакомься с заинтересовавшими профессиями"
        explanation = (
            f"Предварительные варианты: {', '.join(names)}. "
            "Узнай об их повседневных задачах и вводных программах обучения."
        )
        if orientation["kind"] == "survey":
            explanation += (
                " Оцени выполненные задания, чтобы уточнить результат опроса."
            )
    elif not leaders:
        title = "Продолжи знакомство с IT-профессиями"
        explanation = (
            "Пока сложно выделить одно направление. "
            "Сравни повседневные задачи разных специалистов "
            "и посмотри, какие вводные программы тебе интересны."
        )
    elif len(leaders) > 1:
        names = ", ".join(d["title"] for d in directions if d["code"] in leaders)
        title = "Сравни заинтересовавшие профессии"
        explanation = (
            f"Тебя заинтересовали несколько направлений: {names}. "
            "Сравни их задачи и программы обучения. Определяться сразу необязательно."
        )
    else:
        lead = leaders[0]
        if lead == "analytics":
            branch_by_kind = {"data": "data", "interview": "business"}
            supported = {
                card["code"]
                for card in cards
                if card["represented"] and card["evidence"]
            }
            scores = {
                branch: trial["score"]
                for direction in directions
                if direction["code"] == "analytics"
                for trial in direction["trials"]
                if (branch := branch_by_kind.get(trial["kind"])) is not None
                and ("analytics" if branch == "data" else branch) in supported
                and trial["score"] is not None
            }
            best_score = max(scores.values(), default=None)
            strongest = [
                branch for branch, score in scores.items() if score == best_score
            ]
            if len(strongest) == 1:
                lead = strongest[0]
        title, explanation = DEVELOPMENT_GUIDANCE[lead]

    if leaders and repeat:
        declined = []
        for direction in directions:
            if direction["code"] not in leaders:
                continue
            quests = [q for q in direction["quests"] if q["completed"]]
            ratings = defaultdict(list)
            for trial in direction["trials"]:
                for observation in trial["observations"]:
                    ratings[observation["quest_id"]].append(observation["rating"])
            if len(quests) >= 2 and all(
                repeat.get(q["id"]) is False
                and ratings[q["id"]]
                and sum(ratings[q["id"]]) / len(ratings[q["id"]]) >= 4
                for q in quests
            ):
                declined.append(direction["title"])
        if declined:
            explanation += (
                f" Задания по направлениям {', '.join(declined)} понравились, "
                "но повторять похожие задачи не захотелось."
                " Познакомься и с другими видами этой деятельности."
            )

    if not leaders and orientation and orientation["kind"] == "local" and repeat:
        declined = []
        for card in cards:
            if card["code"] not in orientation["codes"]:
                continue
            quests = {o["quest_id"] for o in card["evidence"] if o["rating"] >= 4}
            if quests and all(repeat.get(qid) is False for qid in quests):
                declined.append(card["title"])
        if declined:
            explanation += (
                " Понравившиеся задания не захотелось повторять; "
                "познакомься с другими задачами этих профессий."
            )

    if any(d.get("divergent") for d in directions):
        explanation += (
            " Ответы опроса и практические впечатления различаются; сравни их."
        )

    reason_advice = {
        "knowledge": "попробуй изучить основы и затем оценить впечатления ещё раз",
        "difficulty": "попробуй более доступный формат знакомства с заданиями",
        "interface": "неудобство интерфейса могло повлиять на впечатление",
    }
    for direction in sorted(directions, key=lambda item: item["code"]):
        reasons = {
            o["reason"]
            for trial in direction["trials"]
            for o in trial["observations"]
            if o["rating"] <= 2 and o.get("reason") in reason_advice
        }
        if reasons:
            advice = next(
                reason_advice[reason] for reason in reason_advice if reason in reasons
            )
            explanation += f" В направлении {direction['title']}: {advice}."
            break

    return {"quest_id": None, "title": title, "explanation": explanation}
