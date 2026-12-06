from src.logic.career_profile.interpretation import (
    contradicts_career,
    interpret_profile,
    positive_traits,
    rank_cards,
)
from src.logic.career_profile.service import recommend_development


def direction(code, score, sufficient=True):
    return {
        "code": code,
        "title": code,
        "score": score,
        "sufficient": sufficient,
        "quests": [],
        "trials": [],
    }


def card(code, observations=(), questions=()):
    return {
        "code": code,
        "title": code,
        "evidence": list(observations),
        "question_evidence": list(questions),
        "preliminary": True,
    }


def observation(quest_id, code):
    return {"quest_id": quest_id, "code": code, "rating": 5}


def test_close_results_keep_distinct_leader_and_ties():
    directions = [
        direction("backend", 4.5),
        direction("frontend", 4.3),
        direction("analytics", 4.3),
    ]
    result = interpret_profile(directions, [], all_completed=True)
    assert result["codes"] == ["backend"]
    assert result["close_directions"] == ["frontend", "analytics"]
    assert not result["preliminary"]
    directions[1]["score"] = 4.5
    assert interpret_profile(directions, [], all_completed=True)["codes"] == [
        "backend",
        "frontend",
    ]


def test_partial_comparison_ignores_insufficient_scores():
    directions = [
        direction("backend", 4.5),
        direction("frontend", 5, False),
        direction("analytics", None, False),
    ]
    result = interpret_profile(directions, [], all_completed=True)
    assert result["codes"] == ["backend"] and result["preliminary"]


def test_local_activity_and_questionnaire_remain_distinct():
    directions = [direction("analytics", 2.5)]
    data = card("analytics", [observation(1, "data"), observation(1, "investigation")])
    assert interpret_profile(directions, [data], all_completed=True)["kind"] == "local"
    data["evidence"].pop()
    assert interpret_profile(directions, [data], all_completed=True)["kind"] == "none"
    data["question_evidence"] = [{"question_id": "q1"}]
    assert interpret_profile(directions, [data], all_completed=True)["kind"] == "survey"


def test_ranking_preserves_equal_priority_and_deduplicates_evidence():
    direction_result = {"kind": "direction", "codes": ["backend"]}
    items = [
        card("frontend", [observation(2, "interface")]),
        card("backend", [observation(1, "coding")]),
    ]
    ranked = rank_cards(items, direction_result, {})
    assert [c["code"] for c in ranked] == ["backend", "frontend"]
    assert [c["priority"] for c in ranked] == ["primary", "additional"]
    assert [c["rank_group"] for c in ranked] == [1, 2]
    tied = rank_cards([card("frontend"), card("backend")], {"kind": "none"}, {})
    assert all(c["priority"] == "primary" for c in tied)
    assert [c["rank_group"] for c in tied] == [1, 1]


def test_distinct_additional_ranks_do_not_imply_a_tie():
    items = [
        card("backend", [observation(1, "coding"), observation(2, "coding")]),
        card("frontend", [observation(3, "interface"), observation(4, "interface")]),
        card("qa", [observation(5, "verification")]),
        card("system"),
    ]
    ranked = rank_cards(items, {"kind": "direction", "codes": ["backend"]}, {})
    assert [c["rank_group"] for c in ranked] == [1, 2, 3, 4]
    assert [c["priority"] for c in ranked] == [
        "primary",
        "additional",
        "additional",
        "additional",
    ]


def test_refusal_to_repeat_is_explained_without_changing_interest():
    backend = direction("backend", 5)
    backend["quests"] = [{"id": 1, "completed": True}, {"id": 2, "completed": True}]
    backend["trials"] = [
        {"observations": [observation(1, "coding"), observation(2, "coding")]}
    ]
    result = recommend_development(
        [backend], ["backend"], [], None, {1: False, 2: False}
    )
    assert "повторять похожие задачи не захотелось" in result["explanation"]
    assert backend["score"] == 5


def test_repeat_refusal_is_not_lost_with_equal_leaders():
    backend = direction("backend", 5)
    frontend = direction("frontend", 5)
    backend["quests"] = [{"id": 1, "completed": True}, {"id": 2, "completed": True}]
    frontend["quests"] = [{"id": 3, "completed": True}, {"id": 4, "completed": True}]
    backend["trials"] = [
        {"observations": [observation(1, "coding"), observation(2, "coding")]}
    ]
    frontend["trials"] = [
        {"observations": [observation(3, "interface"), observation(4, "interface")]}
    ]
    result = recommend_development(
        [backend, frontend],
        ["backend", "frontend"],
        [],
        None,
        {1: False, 2: False, 3: False, 4: False},
    )
    assert "backend, frontend" in result["explanation"]
    assert "повторять похожие задачи не захотелось" in result["explanation"]


def test_refusal_does_not_claim_all_quests_were_liked_when_one_was_low():
    backend = direction("backend", 3.5)
    backend["quests"] = [{"id": 1, "completed": True}, {"id": 2, "completed": True}]
    low = {**observation(2, "coding"), "rating": 2}
    backend["trials"] = [{"observations": [observation(1, "coding"), low]}]
    result = recommend_development(
        [backend], ["backend"], [], None, {1: False, 2: False}
    )
    assert "понравились" not in result["explanation"]


def test_survey_conflict_in_nonleading_direction_is_explained():
    backend = {**direction("backend", 2), "divergent": True}
    frontend = direction("frontend", 5)
    result = recommend_development([backend, frontend], ["frontend"], [])
    assert "опроса и практические впечатления различаются" in result["explanation"]


def test_rank_compares_profile_actions_not_coverage_or_catalog_order():
    data = [
        {**observation(1, code), "kind": "data"} for code in ("data", "investigation")
    ]
    business = [
        {**observation(2, code), "kind": "interview", "rating": 4}
        for code in ("users", "requirements")
    ]
    cards = [card("business", business), card("analytics", data)]
    orientation = {"kind": "direction", "codes": ["analytics"]}
    first = rank_cards(cards, orientation, {}, data + business)
    assert [c["code"] for c in first] == ["analytics", "business"]
    assert first[0]["rank_group"] < first[1]["rank_group"]
    other = rank_cards(
        list(reversed(cards)), orientation, {}, list(reversed(data + business))
    )
    assert [(c["code"], c["rank_group"]) for c in first] == [
        (c["code"], c["rank_group"]) for c in other
    ]


def test_low_second_action_does_not_promote_a_career():
    data = {**observation(1, "data"), "kind": "data"}
    business = {**observation(2, "users"), "kind": "interview"}
    cards = [card("analytics", [data]), card("business", [business])]
    orientation = {"kind": "direction", "codes": ["analytics"]}
    tied = rank_cards(cards, orientation, {}, [data, business])
    assert [item["rank_group"] for item in tied] == [1, 1]
    low = {**observation(1, "investigation"), "kind": "data", "rating": 1}
    ranked = rank_cards(cards, orientation, {}, [data, business, low])
    assert ranked[0]["code"] == "business"
    assert ranked[1]["rank_group"] > ranked[0]["rank_group"]


def test_missing_strength_does_not_count_as_zero():
    data = {**observation(1, "data"), "kind": "data"}
    cards = [card("analytics", [data]), card("business", [observation(2, "users")])]
    ranked = rank_cards(cards, {"kind": "none"}, {}, [data])
    assert [item["code"] for item in ranked] == ["analytics", "business"]
    assert [item["rank_group"] for item in ranked] == [1, 2]


def test_survey_only_card_does_not_hide_difference_between_practice_scores():
    data = [
        {**observation(1, code), "kind": "data"} for code in ("data", "investigation")
    ]
    business = [
        {**observation(2, code), "kind": "interview", "rating": 4}
        for code in ("users", "requirements")
    ]
    cards = [card("analytics", data), card("business", business)]
    survey = card("frontend", questions=[{"question_id": "q1"}])
    orientation = {"kind": "direction", "codes": ["analytics"]}
    for order in (cards + [survey], [survey] + list(reversed(cards))):
        ranked = rank_cards(order, orientation, {}, data + business)
        groups = {item["code"]: item["rank_group"] for item in ranked}
        assert groups["analytics"] < groups["business"]


def test_negative_key_actions_exclude_direction_and_its_guidance():
    frontend = direction("frontend", 3.5)
    observations = [
        {**observation(3, "interface"), "kind": "responsive", "rating": 2},
        {**observation(4, "interface"), "kind": "ux", "rating": 2},
        {**observation(3, "verification"), "kind": "responsive"},
        {**observation(4, "users"), "kind": "ux"},
    ]
    result = interpret_profile(
        [frontend], [], all_completed=True, observations=observations
    )
    assert result["kind"] == "none"
    assert frontend["score"] == 3.5
    guidance = recommend_development([frontend], ["frontend"], [], result)
    assert "Frontend" not in guidance["title"]
    assert "интерфейс" not in guidance["explanation"].lower()


def test_negative_absolute_survey_prevents_positive_practice_highlight():
    traits = {"interfaces": {"game": 5, "questionnaire": None}}
    survey = {
        "comparative": {},
        "choices": {},
        "absolute": {"q1": {"signals": ["interfaces"], "value": 1}},
    }
    assert positive_traits(traits, survey) == []
    assert traits["interfaces"]["game"] == 5
    assert survey["absolute"]["q1"]["value"] == 1


def test_practice_conflict_is_not_a_highlighted_trait():
    results = {
        "comparative": {"code": {"evidence": [{"question_id": "q1", "value": 1}]}},
        "choices": {},
        "absolute": {},
    }
    traits = {
        "code": {"game": 1, "questionnaire": None},
        "testing": {"game": 5, "questionnaire": None},
    }
    assert positive_traits(traits, results) == ["testing"]
    assert positive_traits({}, results) == []


def test_insufficient_and_low_states_are_distinct():
    assert (
        interpret_profile([direction("backend", None, False)], [], all_completed=False)[
            "title"
        ]
        == "Пока недостаточно данных"
    )
    assert (
        interpret_profile([direction("backend", 2, False)], [], all_completed=False)[
            "title"
        ]
        == "Первые впечатления"
    )
    assert (
        interpret_profile([direction("backend", 2, True)], [], all_completed=True)[
            "title"
        ]
        == "Пока ни одно направление не заинтересовало"
    )


def test_negative_career_evidence_rejects_unsupported_recommendation():
    ratings = [
        {"quest_id": 1, "kind": "data", "code": "data", "rating": 1},
        {"quest_id": 1, "kind": "data", "code": "investigation", "rating": 2},
    ]
    assert contradicts_career("analytics", ratings)
    assert not contradicts_career("business", ratings)
    mixed = [
        {"quest_id": 1, "kind": "diagnosis", "code": "coding", "rating": 5},
        {"quest_id": 2, "kind": "code", "code": "coding", "rating": 5},
        {"quest_id": 3, "kind": "responsive", "code": "interface", "rating": 1},
        {"quest_id": 4, "kind": "ux", "code": "interface", "rating": 2},
    ]
    assert contradicts_career("fullstack", mixed)


def test_verification_alone_does_not_imply_interest_in_writing_code():
    evidence = [{"code": "verification"}]
    traits = {
        "code": {"game": 5, "questionnaire": None, "evidence": evidence},
        "testing": {"game": 5, "questionnaire": None, "evidence": evidence},
    }
    assert positive_traits(traits, None) == ["testing"]


def test_local_recommendation_mentions_refusal_without_changing_scores():
    data = [observation(1, "data"), observation(1, "investigation")]
    cards = [{**card("analytics", data), "title": "Аналитик данных"}]
    result = recommend_development(
        [direction("analytics", 2.5)],
        [],
        cards,
        {"kind": "local", "codes": ["analytics"]},
        {1: False},
    )
    assert "не захотелось повторять" in result["explanation"]
