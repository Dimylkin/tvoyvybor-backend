"""Version 3 rules for independent questionnaire and practice observations."""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from src.entities.career_profile import Conclusion, Observation, PracticeDirection
from src.entities.questionnaire import StructuredResults, SurveyContext

DIRECTIONS = {
    "backend": (
        "Backend",
        {"diagnosis": {"investigation", "coding"}, "code": {"coding"}},
    ),
    "frontend": ("Frontend", {"responsive": {"interface"}, "ux": {"interface"}}),
    "analytics": (
        "Аналитика",
        {"data": {"data", "investigation"}, "interview": {"requirements", "users"}},
    ),
}
CONTEXTS = {"backend": ("B",), "frontend": ("F",), "analytics": ("D", "R")}
DIRECTION_BY_KIND = {
    kind: code for code, (_, kinds) in DIRECTIONS.items() for kind in kinds
}
STRONG_PRACTICE = 3.5
LOW_PRACTICE = 2.5
LEADER_MARGIN = 0.4


def rounded(value):
    return float(Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def survey_contexts(
    result: StructuredResults | None, interpretation_version: int = 2
) -> dict[str, SurveyContext]:
    if not result:
        return {}
    contexts: dict[str, SurveyContext] = {}
    for context in "BFDR":
        comparative = result["comparative"].get(context, {})
        comparative_positive = {
            x["question_id"] for x in comparative.get("evidence", []) if x["value"] > 0
        }
        choices = set(result["choices"].get(context, []))
        positives = comparative_positive | choices
        negatives = {
            x["question_id"] for x in comparative.get("evidence", []) if x["value"] < 0
        }
        neither = set(result["neither"].get(context, []))
        high = {
            qid
            for qid, item in result["absolute"].items()
            if context in item["signals"] and item["value"] >= 4
        }
        low = {
            qid
            for qid, item in result["absolute"].items()
            if context in item["signals"] and item["value"] <= 2
        }
        positive = len(positives) >= 2 or bool(positives and high - positives)
        if interpretation_version >= 4:
            positive = positive or bool(high)
        weak = len(neither) >= 2 or bool(neither and low - neither)
        contradictory = (
            interpretation_version >= 3
            and positive
            and (bool(low) or len(negatives) >= 2)
        )
        label = (
            "mixed"
            if positive and (weak or contradictory)
            else "positive"
            if positive
            else "weak"
            if weak
            else "relative"
            if len(negatives) >= 2
            else "insufficient"
        )
        contexts[context] = {
            "label": label,
            "positive_questions": sorted(positives),
            "negative_questions": sorted(negatives),
            "neither_questions": sorted(neither),
            "absolute_questions": sorted(high | low),
        }
        if interpretation_version >= 4:
            contexts[context].update(
                comparative_questions=sorted(comparative_positive),
                choice_questions=sorted(choices),
                high_questions=sorted(high),
                low_questions=sorted(low),
            )
    return contexts


def valid_rating(rating):
    return type(rating) is int and 1 <= rating <= 5


def quest_weighted_mean(observations):
    per_quest = defaultdict(list)
    for observation in observations:
        per_quest[observation["quest_id"]].append(observation["rating"])
    averages = [sum(ratings) / len(ratings) for ratings in per_quest.values()]
    return sum(averages) / len(averages) if averages else None


def practice(
    observations: list[Observation],
    attempted_kinds: set[str],
    survey: dict[str, SurveyContext] | None = None,
    *,
    all_completed: bool,
) -> tuple[list[PracticeDirection], list[str], Conclusion]:
    """Give each quest equal weight within its kind, then weight kinds equally."""
    survey = survey or {}
    latest = {
        (observation["quest_id"], observation["code"]): observation
        for observation in observations
    }
    by_kind = defaultdict(list)
    for observation in latest.values():
        if valid_rating(observation["rating"]):
            by_kind[observation["kind"]].append(observation)
    directions: list[PracticeDirection] = []
    for code, (title, kinds) in DIRECTIONS.items():
        groups = [by_kind[kind] for kind in kinds if by_kind[kind]]
        kind_scores = {kind: quest_weighted_mean(by_kind[kind]) for kind in kinds}
        values = [value for value in kind_scores.values() if value is not None]
        score = rounded(sum(values) / len(values)) if values else None
        has_main_rating = {
            kind: any(o["code"] in required for o in by_kind[kind])
            for kind, required in kinds.items()
        }
        all_values = [o["rating"] for group in groups for o in group]
        qualified = len(all_values) >= 3 and all(has_main_rating.values())
        directions.append(
            {
                "code": code,
                "title": title,
                "score": score,
                "traits": [],
                "coverage": len(groups) / 2,
                "attempted": sum(kind in attempted_kinds for kind in kinds),
                "rated": len(groups),
                "action_count": len(all_values),
                "sufficient": qualified,
                "questionnaire": {
                    context: survey.get(context, {"label": "insufficient"})
                    for context in CONTEXTS[code]
                },
                "trials": [
                    {
                        "kind": kind,
                        "score": rounded(kind_scores[kind])
                        if kind_scores[kind] is not None
                        else None,
                        "observations": by_kind[kind],
                        "has_main_rating": has_main_rating[kind],
                        "main_actions": sorted(kinds[kind]),
                    }
                    for kind in kinds
                ],
                "uneven": bool(all_values and max(all_values) - min(all_values) >= 1.5)
                or bool(values and max(values) - min(values) >= 1.5),
            }
        )
    comparable = all_completed and all(d["sufficient"] for d in directions)
    scores = [d["score"] for d in directions if d["score"] is not None]
    maximum = max(scores, default=None)
    leaders = (
        [
            d["code"]
            for d in directions
            if comparable
            and d["score"] is not None
            and d["score"] >= STRONG_PRACTICE
            and rounded(maximum - d["score"]) <= LEADER_MARGIN
        ]
        if maximum is not None
        else []
    )
    conclusion = (
        "leaders"
        if leaders
        else "weak"
        if comparable and maximum is not None and maximum <= LOW_PRACTICE
        else "no_clear_direction"
        if comparable
        else "local"
        if scores
        else "survey"
        if any(v["label"] != "insufficient" for v in survey.values())
        else "empty"
    )
    return directions, leaders, conclusion
