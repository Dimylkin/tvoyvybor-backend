"""Interpret independent sources without changing their numerical indices."""

from src.entities.career_profile import CareerCard, CareerOrientation
from src.logic.career_profile.rules import LEADER_MARGIN, STRONG_PRACTICE, rounded


def interpret_profile(directions, cards, *, all_completed):
    qualified = [
        d
        for d in directions
        if d["sufficient"] and d["score"] is not None and d["score"] >= STRONG_PRACTICE
    ]
    maximum = max((d["score"] for d in qualified), default=None)
    leaders = [d for d in qualified if d["score"] == maximum]
    comparable = all_completed and all(d["sufficient"] for d in directions)
    additional = [d for d in qualified if d not in leaders]
    close = (
        [d for d in additional if rounded(maximum - d["score"]) <= LEADER_MARGIN]
        if leaders
        else []
    )
    if leaders:
        names = ", ".join(d["title"] for d in leaders)
        return CareerOrientation(
            kind="direction",
            codes=[d["code"] for d in leaders],
            title=names if len(leaders) < 3 else "Широкий круг интересов",
            explanation=(
                "Результаты близки; сравни задачи заинтересовавших направлений."
                if close
                else "Ориентир основан на твоих оценках выполненных заданий."
            )
            + (" Полное сравнение пока недоступно." if not comparable else ""),
            preliminary=not comparable,
            additional_directions=[d["code"] for d in additional],
            close_directions=[d["code"] for d in close],
        )

    # A single action is a first impression, not a strong career orientation.
    supported = []
    for card in cards:
        evidence = card["evidence"]
        distinct_actions = {(item["quest_id"], item["code"]) for item in evidence}
        if len(distinct_actions) >= 2:
            supported.append(card)
    if supported:
        activities = list(
            dict.fromkeys(
                item.get("activity", item["code"]).lower()
                for card in supported
                for item in card["evidence"]
            )
        )
        contrast = any(
            o["rating"] <= 2
            for direction in directions
            for trial in direction.get("trials", [])
            for o in trial["observations"]
        )
        return CareerOrientation(
            kind="local",
            codes=[card["code"] for card in supported],
            title="Интерес к отдельным занятиям",
            explanation=(
                f"Тебе понравилось: {', '.join(activities[:3])}. "
                f"Предварительные варианты: {', '.join(c['title'] for c in supported)}."
                + (" Впечатления от других действий различаются." if contrast else "")
            ),
            preliminary=True,
            additional_directions=[],
            close_directions=[],
        )
    survey = [card for card in cards if card["question_evidence"]]
    if survey:
        return CareerOrientation(
            kind="survey",
            codes=[card["code"] for card in survey],
            title="Интересы по результатам опроса",
            explanation=(
                "Это предварительный ориентир по ответам; "
                "впечатления от заданий помогут его уточнить."
            ),
            preliminary=True,
            additional_directions=[],
            close_directions=[],
        )
    return CareerOrientation(
        kind="none",
        codes=[],
        title=(
            "Знакомство с IT завершено!"
            if all_completed and not any(d["score"] is not None for d in directions)
            else "Пока без выраженного интереса"
        ),
        explanation=(
            "Ты познакомился с Backend, Frontend и аналитикой. "
            "Оцени впечатления или пройди опрос, чтобы уточнить интересы."
            if all_completed and not any(d["score"] is not None for d in directions)
            else "Пока не выделился выраженный интерес. "
            "Можно продолжить знакомство с профессиями."
        ),
        preliminary=True,
        additional_directions=[],
        close_directions=[],
    )


def rank_cards(cards: list[CareerCard], orientation, repeat):
    """Rank evidence lexicographically; equal evidence keeps equal priority."""
    direction_codes = (
        set(orientation["codes"]) if orientation["kind"] == "direction" else set()
    )
    direction_match = {
        "backend": "backend",
        "frontend": "frontend",
        "analytics": "analytics",
        "business": "analytics",
    }

    def rank(card):
        evidence = card["evidence"]
        quests = {o["quest_id"] for o in evidence}
        questions = {q["question_id"] for q in card["question_evidence"]}
        return (
            direction_match.get(card["code"]) in direction_codes,
            len({(o["quest_id"], o["code"]) for o in evidence}) >= 2,
            bool(quests and questions),
            min(len(quests) + len(questions), 2),
            not card["preliminary"],
            any(repeat.get(qid) is True for qid in quests),
        )

    ranked = sorted(
        cards, key=lambda card: tuple(-int(v) for v in rank(card)) + (card["code"],)
    )
    previous = None
    group = 0
    for card in ranked:
        current = rank(card)
        if current != previous:
            group += 1
            previous = current
        card["priority"] = "primary" if group == 1 else "additional"
        card["rank_group"] = group
    return ranked
