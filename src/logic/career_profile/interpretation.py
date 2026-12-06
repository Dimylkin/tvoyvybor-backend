"""Interpret independent sources without changing their numerical indices."""

from src.entities.career_profile import CareerCard, CareerOrientation
from src.logic.career_profile.rules import LEADER_MARGIN, STRONG_PRACTICE, rounded

ORIENTATION_TITLES = {
    "analytics": "Аналитика данных",
    "business": "Бизнес-анализ",
    "qa": "Тестирование и QA",
    "backend": "Программирование",
    "frontend": "Frontend-разработка",
}


def interpret_profile(directions, cards, *, all_completed, observations=()):
    qualified = [
        d
        for d in directions
        if d["sufficient"]
        and d["score"] is not None
        and d["score"] >= STRONG_PRACTICE
        and not (
            all(contradicts_career(code, observations) for code in codes)
            if (codes := {"analytics": ("analytics", "business")}.get(d["code"]))
            else contradicts_career(d["code"], observations)
        )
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
        supported.sort(key=lambda card: card["code"])
        activities = sorted(
            {
                item.get("activity", item["code"]).lower()
                for card in supported
                for item in card["evidence"]
            }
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
            title=ORIENTATION_TITLES.get(
                supported[0]["code"], "Интерес к отдельным занятиям"
            )
            if len(supported) == 1
            else "Интерес к отдельным занятиям",
            explanation=(
                f"Тебе понравилось: {', '.join(activities[:3])}. "
                f"Предварительные варианты: {', '.join(c['title'] for c in supported)}."
                + (" Впечатления от других действий различаются." if contrast else "")
            ),
            preliminary=True,
            additional_directions=[],
            close_directions=[],
        )
    survey = sorted(
        (card for card in cards if card["question_evidence"]),
        key=lambda card: card["code"],
    )
    if survey:
        survey_topics = sorted(
            {
                q.get("title", "")
                for card in survey
                for q in card["question_evidence"]
                if q.get("title")
            }
        )
        return CareerOrientation(
            kind="survey",
            codes=[card["code"] for card in survey],
            title=(
                f"{ORIENTATION_TITLES.get(survey[0]['code'], survey[0]['title'])}"
                " — предварительный ориентир"
            )
            if len(survey) == 1
            else "Интересы по результатам опроса",
            explanation=(
                (
                    f"По ответам о темах: {', '.join(survey_topics[:2])}. "
                    if survey_topics
                    else ""
                )
                + "Это предварительный ориентир по ответам; "
                "впечатления от заданий помогут его уточнить."
            ),
            preliminary=True,
            additional_directions=[],
            close_directions=[],
        )
    has_scores = any(d["score"] is not None for d in directions)
    fully_rated = bool(directions) and all(d["sufficient"] for d in directions)
    max_score = max(
        (d["score"] for d in directions if d["score"] is not None), default=None
    )
    title = (
        "Знакомство с IT завершено!"
        if all_completed and not has_scores
        else "Пока недостаточно данных"
        if not has_scores
        else "Первые впечатления"
        if not fully_rated
        else "Пока ни одно направление не заинтересовало"
        if max_score <= 2.5
        else "Пока нет выраженного предпочтения"
    )
    return CareerOrientation(
        kind="none",
        codes=[],
        title=title,
        explanation=(
            "Ты познакомился с Backend, Frontend и аналитикой. "
            "Оцени впечатления или пройди опрос, чтобы уточнить интересы."
            if all_completed and not has_scores
            else "Пройди задания или опрос, чтобы узнать больше о своих интересах."
            if not has_scores
            else "Оцени другие действия, чтобы точнее понять свои интересы."
            if not fully_rated
            else "Пока не выделился выраженный интерес. "
            "Можно продолжить знакомство с профессиями."
        ),
        preliminary=True,
        additional_directions=[],
        close_directions=[],
    )


CAREER_ACTIONS = {
    "backend": {
        ("diagnosis", "coding"),
        ("diagnosis", "investigation"),
        ("code", "coding"),
    },
    "frontend": {("responsive", "interface"), ("ux", "interface")},
    "analytics": {("data", "data"), ("data", "investigation")},
    "business": {("interview", "users"), ("interview", "requirements")},
    "qa": {
        (kind, "verification") for kind in ("diagnosis", "code", "responsive", "data")
    },
    "fullstack": {
        ("diagnosis", "coding"),
        ("code", "coding"),
        ("responsive", "interface"),
        ("ux", "interface"),
    },
    "system": {("diagnosis", "investigation"), ("interview", "requirements")},
    "uxresearch": {("ux", "users"), ("interview", "users")},
    "design": {("responsive", "interface"), ("ux", "interface"), ("ux", "users")},
}

CAREER_REQUIRED_GROUPS = {
    "fullstack": [
        {("diagnosis", "coding"), ("code", "coding")},
        {("responsive", "interface"), ("ux", "interface")},
    ],
    "design": [
        {("responsive", "interface"), ("ux", "interface")},
        {("ux", "users")},
    ],
    "system": [
        {("diagnosis", "investigation")},
        {("interview", "requirements")},
    ],
}


def contradicts_career(code, observations):
    groups = CAREER_REQUIRED_GROUPS.get(code, [CAREER_ACTIONS.get(code, set())])
    for group in groups:
        ratings = [o["rating"] for o in observations if (o["kind"], o["code"]) in group]
        if len(ratings) >= 2 and sum(ratings) / len(ratings) <= 2.5:
            return True
    return False


def rank_cards(cards: list[CareerCard], orientation, repeat, observations=None):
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

    def strength(card):
        evidence = card["evidence"]
        relevant = [
            o
            for o in (observations if observations is not None else evidence)
            if (o.get("kind"), o["code"]) in CAREER_ACTIONS.get(card["code"], set())
        ]
        by_quest = {}
        for o in relevant:
            by_quest.setdefault(o["quest_id"], []).append(o["rating"])
        means = [sum(values) / len(values) for values in by_quest.values()]
        return rounded(sum(means) / len(means)) if means else None

    strengths = {card["code"]: strength(card) for card in cards}
    comparable_strengths = all(value is not None for value in strengths.values())

    def rank(card):
        evidence = card["evidence"]
        quests = {o["quest_id"] for o in evidence}
        questions = {q["question_id"] for q in card["question_evidence"]}
        return (
            direction_match.get(card["code"]) in direction_codes,
            strengths[card["code"]] if comparable_strengths else 0,
            len({(o["quest_id"], o["code"]) for o in evidence}) >= 2,
            bool(quests and questions),
            min(len(quests) + len(questions), 2),
            not card["preliminary"],
            any(repeat.get(qid) is True for qid in quests),
        )

    ranked = sorted(
        cards, key=lambda card: tuple(-v for v in rank(card)) + (card["code"],)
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


def positive_traits(traits, survey_result):
    """Keep disagreement in details, not as an unqualified positive interest."""
    candidates = set(traits)
    if survey_result:
        candidates |= set(survey_result["comparative"]) | set(survey_result["choices"])
        candidates |= {
            signal
            for item in survey_result["absolute"].values()
            for signal in item["signals"]
        }
    selected = []
    for trait in candidates:
        value = traits.get(trait, {})
        game = value.get("game")
        evidence = value.get("evidence", [])
        if (
            trait in {"code", "systems", "interfaces", "data"}
            and evidence
            and all(item["code"] == "verification" for item in evidence)
        ):
            game = None
        comparative = (
            survey_result["comparative"].get(trait, {}) if survey_result else {}
        )
        questions = {
            x["question_id"] for x in comparative.get("evidence", []) if x["value"] > 0
        }
        if survey_result:
            questions.update(survey_result["choices"].get(trait, []))
        absolute = bool(
            survey_result
            and any(
                trait in x["signals"] and x["value"] >= 4
                for x in survey_result["absolute"].values()
            )
        )
        absolute_negative = bool(
            survey_result
            and any(
                trait in x["signals"] and x["value"] <= 2
                for x in survey_result["absolute"].values()
            )
        )
        survey_positive = (
            absolute or len(questions) >= 2 or (value.get("questionnaire") or 0) >= 4
        )
        if (game is not None and game < 4) or absolute_negative:
            continue
        if (game is not None and game >= 4) or survey_positive:
            selected.append(
                (
                    trait,
                    bool(game is not None and game >= 4 and survey_positive),
                    game or 0,
                    survey_positive,
                )
            )
    selected.sort(key=lambda x: (-int(x[1]), -x[2], -int(x[3]), x[0]))
    return [item[0] for item in selected]
