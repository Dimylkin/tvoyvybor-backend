from src.logic.career_profile.interpretation import interpret_profile, rank_cards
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
