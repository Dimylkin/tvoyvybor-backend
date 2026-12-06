from uuid import uuid4

import pytest

from tests.integration.test_minigames import action, solve, start
from tests.integration.test_minigames import games as games
from tests.integration.test_quest_api import client as client
from tests.integration.test_quest_api import headers
from tests.integration.test_questionnaire import seed_historical_attempt


def profile(client):
    return client.get("/activity-profile", headers=headers()).json()


def reflect(client, qid, response, code=None, request_id=None):
    return client.post(
        f"/quests/{qid}/reflection",
        headers=headers(),
        json={
            "request_id": request_id or str(uuid4()),
            "response": response,
            "activity_code": code,
        },
    )


def test_failed_attempt_reflection_is_independent_and_idempotent(games):
    qid = start(games, "code")
    assert action(games, qid, "hint").status_code == 200
    assert profile(games)["insights"] == []
    assert reflect(games, qid, "repeat", "coding").status_code == 409
    assert (
        action(
            games, qid, "run", "def calculate_average(grades):\n    return 0"
        ).status_code
        == 200
    )
    assert profile(games)["insights"] == []
    request_id = str(uuid4())
    first = reflect(games, qid, "repeat", "coding", request_id)
    assert first.status_code == 200
    assert reflect(games, qid, "unsure").status_code == 200
    assert reflect(games, qid, "repeat", "coding", request_id).json() == first.json()
    assert reflect(games, qid, "not_mine", "coding", request_id).status_code == 409
    assert profile(games)["insights"] == []
    assert games.get(f"/quests/{qid}", headers=headers()).json()["status"] == "active"
    assert games.post(f"/quests/{qid}/abandon", headers=headers()).status_code == 200
    assert profile(games)["history"][0]["reflection"]["response"] == "unsure"


def test_investigation_suggests_another_context(games):
    qid = start(games, "diagnosis")
    assert action(games, qid, "inspect", "logs").status_code == 200
    assert action(games, qid, "log", "syntax").status_code == 200
    assert reflect(games, qid, "repeat", "investigation").status_code == 200
    result = profile(games)
    assert result["insights"][0]["status"] == "hypothesis"
    assert result["next_step"]["title"] == "Почему всё стало лучше?"
    assert result["careers"] == []


def test_interest_requires_distinct_quests_and_mixed_responses(games):
    first = start(games, "diagnosis")
    assert action(games, first, "inspect", "logs").status_code == 200
    assert action(games, first, "log", "syntax").status_code == 200
    assert reflect(games, first, "repeat", "investigation").status_code == 200
    assert reflect(games, first, "repeat", "investigation").status_code == 200
    assert profile(games)["insights"][0]["status"] == "hypothesis"
    assert profile(games)["careers"] == []

    second = start(games, "data")
    assert action(games, second, "slice", "operations").status_code == 200
    assert action(games, second, "operation", "TEST-409").status_code == 200
    assert reflect(games, second, "repeat", "investigation").status_code == 200
    result = profile(games)
    insight = next(
        i for i in result["insights"] if i["activity_code"] == "investigation"
    )
    assert insight["status"] == "repeated"
    assert {e["quest_id"] for e in insight["evidence"]} == {first, second}
    assert result["careers"]

    assert reflect(games, second, "not_mine", "investigation").status_code == 200
    result = profile(games)
    insight = next(
        i for i in result["insights"] if i["activity_code"] == "investigation"
    )
    assert insight["status"] == "mixed"
    assert result["careers"] == []


def test_other_players_actions_do_not_authorize_reflection(games):
    qid = start(games, "code")
    assert (
        action(
            games, qid, "run", "def calculate_average(grades):\n    return 0"
        ).status_code
        == 200
    )
    quest = games.get(f"/quests/{qid}", headers=headers()).json()
    assert (
        games.post(
            f"/quests/{qid}/offer",
            headers=headers(2),
            json={"npc_id": quest["giver_npc_id"]},
        ).status_code
        == 200
    )
    assert games.post(f"/quests/{qid}/accept", headers=headers(2)).status_code == 200
    response = games.post(
        f"/quests/{qid}/reflection",
        headers=headers(2),
        json={
            "request_id": str(uuid4()),
            "response": "repeat",
            "activity_code": "coding",
        },
    )
    assert response.status_code == 409


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("diagnosis", {"investigation", "coding", "verification"}),
        ("code", {"coding", "verification"}),
        ("responsive", {"interface", "verification"}),
        ("ux", {"interface", "users"}),
        ("interview", {"users", "requirements"}),
        ("data", {"investigation", "data", "verification"}),
    ],
)
def test_each_game_offers_observed_activities_for_reflection(games, kind, expected):
    qid = start(games, kind)
    initial = next(row for row in profile(games)["history"] if row["quest_id"] == qid)
    assert initial["activities"] == []
    assert profile(games)["insights"] == []

    solve(games, qid, kind)
    history = next(row for row in profile(games)["history"] if row["quest_id"] == qid)
    assert {row["code"] for row in history["activities"]} == expected
    assert profile(games)["insights"] == []
    for code in expected:
        response = reflect(games, qid, "repeat", code)
        assert response.status_code == 200
        assert response.json()["activity_code"] == code
        assert profile(games)["insights"][0]["status"] == "hypothesis"
    assert games.get(f"/quests/{qid}", headers=headers()).json()["status"] == "active"


@pytest.mark.parametrize(
    ("kind", "steps", "code"),
    [
        (
            "diagnosis",
            [("inspect", "logs", None), ("log", "syntax", None)],
            "investigation",
        ),
        (
            "code",
            [("run", "def calculate_average(grades):\n    return 0", None)],
            "coding",
        ),
        ("responsive", [("property", "100%", "width")], "interface"),
        ("ux", [("simulate", None, None)], "users"),
        ("interview", [("question", "who", None)], "users"),
        ("data", [("slice", "regions", None)], "data"),
    ],
)
def test_each_game_allows_reflection_before_success(games, kind, steps, code):
    qid = start(games, kind)
    for name, value, key in steps:
        result = action(games, qid, name, value, key)
        assert result.status_code == 200
        assert not result.json()["state"]["success"]
    history = next(row for row in profile(games)["history"] if row["quest_id"] == qid)
    assert code in {row["code"] for row in history["activities"]}
    assert reflect(games, qid, "repeat", code).status_code == 200
    assert profile(games)["insights"][0]["status"] == "hypothesis"
    assert games.get(f"/quests/{qid}", headers=headers()).json()["status"] == "active"


def test_completed_legacy_reaction_can_be_clarified_from_history(games):
    qid = start(games, "diagnosis")
    solve(games, qid, "diagnosis")
    for line in ("1", "2"):
        assert action(games, qid, "dialogue-line", line, "debrief").status_code == 200
    assert action(games, qid, "report").status_code == 200
    assert action(games, qid, "react", "interesting").status_code == 200

    before = profile(games)
    history = next(row for row in before["history"] if row["quest_id"] == qid)
    assert history["status"] == "completed"
    assert history["legacy_reaction"] == "interesting"
    assert history["reflection"] is None
    assert "investigation" in {row["code"] for row in history["activities"]}
    assert before["insights"] == []

    assert reflect(games, qid, "repeat", "investigation").status_code == 200
    restored = profile(games)
    history = next(row for row in restored["history"] if row["quest_id"] == qid)
    assert history["legacy_reaction"] == "interesting"
    assert history["reflection"]["activity_code"] == "investigation"
    assert restored["insights"][0]["status"] == "hypothesis"
    assert (
        games.get(f"/quests/{qid}", headers=headers()).json()["status"] == "completed"
    )


def test_reset_preserves_reflection_but_requires_new_actions_for_new_answer(games):
    qid = start(games, "code")
    assert (
        action(
            games, qid, "run", "def calculate_average(grades):\n    return 0"
        ).status_code
        == 200
    )
    saved = reflect(games, qid, "repeat", "coding").json()
    assert games.post(f"/quests/{qid}/abandon", headers=headers()).status_code == 200
    history = next(row for row in profile(games)["history"] if row["quest_id"] == qid)
    assert history["reflection"] == saved
    assert history["activities"] == []
    assert profile(games)["insights"][0]["status"] == "hypothesis"

    assert games.post(f"/quests/{qid}/accept", headers=headers()).status_code == 200
    assert reflect(games, qid, "repeat", "coding").status_code == 409
    for line in range(1, 7):
        assert action(games, qid, "intro-line", str(line)).status_code == 200
    assert action(games, qid, "intro-complete").status_code == 200
    assert action(games, qid, "open").status_code == 200
    assert (
        action(
            games, qid, "run", "def calculate_average(grades):\n    return 0"
        ).status_code
        == 200
    )
    assert reflect(games, qid, "not_mine", "coding").status_code == 200
    assert profile(games)["insights"] == []


def test_stronger_conclusion_precedes_hypothesis_and_mixed(games):
    diagnosis = start(games, "diagnosis")
    assert action(games, diagnosis, "inspect", "logs").status_code == 200
    assert action(games, diagnosis, "log", "syntax").status_code == 200
    assert reflect(games, diagnosis, "repeat", "investigation").status_code == 200
    assert (
        games.post(f"/quests/{diagnosis}/abandon", headers=headers()).status_code == 200
    )

    data = start(games, "data")
    assert action(games, data, "slice", "operations").status_code == 200
    assert action(games, data, "operation", "TEST-409").status_code == 200
    assert reflect(games, data, "not_mine", "investigation").status_code == 200
    assert games.post(f"/quests/{data}/abandon", headers=headers()).status_code == 200

    interview = start(games, "interview")
    assert action(games, interview, "question", "who").status_code == 200
    assert reflect(games, interview, "repeat", "users").status_code == 200

    code = start(games, "code")
    assert (
        action(
            games, code, "run", "def calculate_average(grades):\n    return 0"
        ).status_code
        == 200
    )
    assert reflect(games, code, "repeat", "verification").status_code == 200
    responsive = start(games, "responsive")
    assert action(games, responsive, "device", "Mobile").status_code == 200
    assert reflect(games, responsive, "repeat", "verification").status_code == 200

    result = profile(games)
    assert [i["status"] for i in result["insights"]] == [
        "repeated",
        "hypothesis",
        "mixed",
    ]
    assert [i["activity_code"] for i in result["insights"]] == [
        "verification",
        "users",
        "investigation",
    ]
    assert result["careers"][0]["name"] == "QA"
    main = result["main_observation"]
    assert main["activity_code"] == "verification"
    assert main["status"] == "repeated"
    assert main["direction"] == "QA"
    assert main["headline"] and main["interest"] and main["example"]
    assert result["next_step"] is not None
    if result["next_step"]["quest_id"] is None:
        assert result["next_step"]["explanation"] == main["example"]
    else:
        candidate = games.get(
            f"/quests/{result['next_step']['quest_id']}", headers=headers()
        ).json()
        assert candidate["gameplay"]["kind"] in {
            "diagnosis",
            "code",
            "responsive",
            "data",
        }


def test_failed_code_attempt_is_described_without_success_or_source_code(games):
    qid = start(games, "code")
    submitted = "def calculate_average(grades):\n    return 0 # secret_draft_marker"
    result = action(games, qid, "run", submitted)
    assert result.status_code == 200 and not result.json()["state"]["success"]
    assert reflect(games, qid, "repeat", "coding").status_code == 200
    result = profile(games)
    insight = next(i for i in result["insights"] if i["activity_code"] == "coding")
    evidence = insight["evidence"][0]["description"].lower()
    assert "тест" in evidence or "запуск" in evidence
    assert "secret_draft_marker" not in str(result)
    assert result["main_observation"]["activity_code"] == "coding"
    assert result["main_observation"]["status"] == "hypothesis"
    assert result["main_observation"]["direction"] == "Backend"
    assert not any(
        word in evidence for word in ("написал функцию", "исправил", "успешно", "решил")
    )


def test_failed_repair_is_reported_as_attempt_not_success(games):
    qid = start(games, "diagnosis")
    assert action(games, qid, "inspect", "logs").status_code == 200
    assert action(games, qid, "log", "syntax").status_code == 200
    assert action(games, qid, "hypothesis", "release").status_code == 200
    attempt = action(games, qid, "repair", "restart")
    assert attempt.status_code == 200
    assert not attempt.json()["state"]["success"]
    assert reflect(games, qid, "repeat", "coding").status_code == 200
    evidence = profile(games)["insights"][0]["evidence"][0]["description"].lower()
    assert any(word in evidence for word in ("отправ", "попыт", "проб", "исправлени"))
    assert not any(word in evidence for word in ("успешно", "исправил сбой", "решил"))


def test_missing_evidence_reference_retains_quest_reflection(games):
    from sqlalchemy import select

    from src.app.application import app
    from src.database.postgres.connection import get_session
    from src.database.postgres.tables.quests import QuestEvent

    qid = start(games, "diagnosis")
    assert action(games, qid, "inspect", "logs").status_code == 200
    assert action(games, qid, "log", "syntax").status_code == 200
    assert reflect(games, qid, "repeat", "investigation").status_code == 200
    generator = app.dependency_overrides[get_session]()
    session = next(generator)
    event = session.scalar(
        select(QuestEvent).where(QuestEvent.event_type == "activity_reflection")
    )
    event.result = {
        key: value for key, value in event.result.items() if key != "evidence_event_id"
    }
    session.commit()
    generator.close()
    response = games.get("/activity-profile", headers=headers())
    assert response.status_code == 200
    evidence = response.json()["insights"][0]["evidence"][0]["description"]
    assert "Пятничный релиз" in evidence
    assert "захот" in evidence


def test_mixed_conclusion_shows_opposing_evidence_among_first_two(games):
    diagnosis = start(games, "diagnosis")
    solve(games, diagnosis, "diagnosis")
    assert reflect(games, diagnosis, "repeat", "verification").status_code == 200
    assert (
        games.post(f"/quests/{diagnosis}/abandon", headers=headers()).status_code == 200
    )
    code = start(games, "code")
    assert (
        action(
            games, code, "run", "def calculate_average(grades):\n    return 0"
        ).status_code
        == 200
    )
    assert reflect(games, code, "repeat", "verification").status_code == 200
    responsive = start(games, "responsive")
    assert action(games, responsive, "device", "Mobile").status_code == 200
    assert reflect(games, responsive, "not_mine", "verification").status_code == 200
    insight = profile(games)["insights"][0]
    assert insight["status"] == "mixed"
    first_two = insight["evidence"][:2]
    assert len(first_two) == 2
    assert any("захотел повторить" in row["description"] for row in first_two)
    assert any("не твоё" in row["description"] for row in first_two)
    assert {row["quest_id"] for row in first_two} >= {responsive}


def test_reflection_v2_validates_evidence_and_replaces_rating(games):
    qid = start(games, "diagnosis")
    url = f"/quests/{qid}/reflection-v2"
    payload = {
        "request_id": str(uuid4()),
        "changes": [{"code": "investigation", "rating": 4}],
    }
    assert games.put(url, headers=headers(), json=payload).status_code == 409
    assert action(games, qid, "inspect", "logs").status_code == 200
    assert action(games, qid, "log", "syntax").status_code == 200
    response = games.put(url, headers=headers(), json=payload)
    assert response.status_code == 200, response.text
    assert games.put(url, headers=headers(), json=payload).json() == response.json()
    assert (
        games.put(url, headers=headers(), json={**payload, "changes": []}).status_code
        == 409
    )
    profile = games.get("/activity-profile", headers=headers()).json()["career_profile"]
    assert profile["traits"]["investigation"]["game"] == 4
    changed = {
        "request_id": str(uuid4()),
        "changes": [{"code": "investigation", "rating": 1, "reason": "difficulty"}],
    }
    assert games.put(url, headers=headers(), json=changed).status_code == 200
    profile = games.get("/activity-profile", headers=headers()).json()["career_profile"]
    assert profile["traits"]["investigation"]["game"] == 1
    cleared = {
        "request_id": str(uuid4()),
        "changes": [{"code": "investigation", "rating": None}],
    }
    assert games.put(url, headers=headers(), json=cleared).status_code == 200
    profile = games.get("/activity-profile", headers=headers()).json()["career_profile"]
    assert "investigation" not in profile["traits"]


def test_career_profile_combines_only_completed_questionnaire_with_explicit_rating(
    games,
):
    qid = start(games, "diagnosis")
    assert action(games, qid, "inspect", "logs").status_code == 200
    assert action(games, qid, "log", "syntax").status_code == 200
    rating = {
        "request_id": str(uuid4()),
        "changes": [{"code": "investigation", "rating": 1}],
    }
    assert (
        games.put(
            f"/quests/{qid}/reflection-v2", headers=headers(), json=rating
        ).status_code
        == 200
    )
    initial = profile(games)["career_profile"]
    assert initial["traits"]["investigation"]["value"] == 1
    attempt = seed_historical_attempt(1)
    for index in range(1, 25):
        question_id = f"Q{index:02}"
        answer = (
            {"status": "answered", "value": 5} if index == 9 else {"status": "skipped"}
        )
        response = games.put(
            f"/questionnaire/attempts/{attempt['id']}/progress",
            headers=headers(),
            json={
                "request_id": str(uuid4()),
                "expected_revision": index - 1,
                "current_question_id": question_id,
                "answer": {"question_id": question_id, "answer": answer},
            },
        )
        assert response.status_code == 200
    assert profile(games)["career_profile"]["traits"]["investigation"]["value"] == 1
    assert (
        games.post(
            f"/questionnaire/attempts/{attempt['id']}/complete",
            headers=headers(),
            json={"request_id": str(uuid4()), "expected_revision": 24},
        ).status_code
        == 200
    )
    trait = profile(games)["career_profile"]["traits"]["investigation"]
    assert trait["value"] == 1
    assert trait["questionnaire"] == 5
    assert trait["game"] == 1
    assert trait["divergent"] is True


@pytest.mark.parametrize(
    "kind", ["diagnosis", "code", "responsive", "ux", "interview", "data"]
)
def test_each_game_exposes_confirmed_actions_for_ratings(games, kind):
    qid = start(games, kind)
    solve(games, qid, kind)
    item = next(row for row in profile(games)["history"] if row["quest_id"] == qid)
    assert len(item["activities"]) >= 2
    changes = [
        {"code": activity["code"], "rating": 4} for activity in item["activities"]
    ]
    result = games.put(
        f"/quests/{qid}/reflection-v2",
        headers=headers(),
        json={"request_id": str(uuid4()), "changes": changes},
    )
    assert result.status_code == 200
    assert len(result.json()["changes"]) == len(changes)


def test_next_step_respects_ranked_direction_and_mentor_availability(games):
    attempt = seed_historical_attempt(1)
    for index in range(1, 25):
        question = f"Q{index:02}"
        answer = (
            {"status": "answered", "value": 5}
            if index in (1, 2)
            else {"status": "skipped"}
        )
        response = games.put(
            f"/questionnaire/attempts/{attempt['id']}/progress",
            headers=headers(),
            json={
                "request_id": str(uuid4()),
                "expected_revision": index - 1,
                "current_question_id": question,
                "answer": {"question_id": question, "answer": answer},
            },
        )
        assert response.status_code == 200
    assert (
        games.post(
            f"/questionnaire/attempts/{attempt['id']}/complete",
            headers=headers(),
            json={"request_id": str(uuid4()), "expected_revision": 24},
        ).status_code
        == 200
    )
    result = profile(games)["career_profile"]
    assert result["leaders"] == []
    assert result["survey_contexts"]["B"]["label"] == "positive"
    quest = games.get(
        f"/quests/{result['next_step']['quest_id']}", headers=headers()
    ).json()
    assert quest["location_slug"] == "backend"
    active = start(games, "code")
    result = profile(games)["career_profile"]
    assert result["next_step"]["quest_id"] == active


def test_clear_repeat_preserves_ratings_and_idempotency(games):
    qid = start(games, "diagnosis")
    assert action(games, qid, "inspect", "logs").status_code == 200
    assert action(games, qid, "log", "syntax").status_code == 200
    url = f"/quests/{qid}/reflection-v2"
    saved = {
        "request_id": str(uuid4()),
        "changes": [{"code": "investigation", "rating": 5}],
        "repeat": False,
    }
    assert games.put(url, headers=headers(), json=saved).status_code == 200
    assert profile(games)["career_profile"]["repeat"][str(qid)] is False
    clear = {"request_id": str(uuid4()), "changes": [], "clear_repeat": True}
    first = games.put(url, headers=headers(), json=clear)
    assert first.status_code == 200
    assert games.put(url, headers=headers(), json=clear).json() == first.json()
    result = profile(games)["career_profile"]
    assert str(qid) not in result["repeat"]
    assert result["traits"]["investigation"]["game"] == 5
    invalid = {**clear, "request_id": str(uuid4()), "repeat": True}
    assert games.put(url, headers=headers(), json=invalid).status_code == 422


def run_complete_career_scenario(client):
    # This scenario also runs against the live stand through its public API.
    catalog_version = 5
    questions = client.get(
        f"/questionnaire/catalog?version={catalog_version}", headers=headers()
    ).json()["questions"]
    attempt = client.post(
        "/questionnaire/attempts",
        headers=headers(),
        json={"request_id": str(uuid4()), "catalog_version": catalog_version},
    ).json()
    base = f"/questionnaire/attempts/{attempt['id']}"
    choices = {
        "V4Q01": 0,
        "V4Q02": 2,
        "V4Q09": 2,
        "V4Q15": ["option2"],
        "V4Q16": ["option2", "option4"],
        "V4Q21": 5,
        "V4Q22": 5,
        "V4Q23": 5,
    }
    for index, question in enumerate(questions):
        qid = question["id"]
        saved = client.put(
            base + "/progress",
            headers=headers(),
            json={
                "request_id": str(uuid4()),
                "expected_revision": index,
                "current_question_id": questions[min(index + 1, 23)]["id"],
                "answer": {
                    "question_id": qid,
                    "answer": {"status": "answered", "value": choices[qid]}
                    if qid in choices
                    else {"status": "skipped"},
                },
            },
        )
        assert saved.status_code == 200, saved.text
    initial = profile(client)["career_profile"]
    assert not initial["survey_available"]
    assert initial["orientation"]["title"] == "Пока недостаточно данных"
    assert initial["practice_readiness"]["total_quests"] == 6
    completed = client.post(
        base + "/complete",
        headers=headers(),
        json={
            "request_id": str(uuid4()),
            "expected_revision": 24,
        },
    )
    assert completed.status_code == 200, completed.text
    summary = client.get(base + "/results", headers=headers()).json()["summary"]
    surveyed = profile(client)["career_profile"]
    assert surveyed["survey_available"]
    assert summary["B"]["label"] == surveyed["survey_contexts"]["B"]["label"] == "mixed"
    assert summary["F"]["high_questions"] == ["V4Q22"]
    assert "V4Q01" not in summary["B"]["negative_questions"]
    assert surveyed["conclusion"] == "survey"
    assert all(
        card["basis"] == "questionnaire" and card["score"] is None
        for card in surveyed["careers"]
    )

    ratings = {
        "diagnosis": 5,
        "code": 5,
        "responsive": 2,
        "ux": 2,
        "interview": 4,
        "data": 4,
    }
    ids = {}
    for index, (kind, rating) in enumerate(ratings.items()):
        qid = start(client, kind)
        ids[kind] = qid
        solve(client, qid, kind)
        history = next(
            item for item in profile(client)["history"] if item["quest_id"] == qid
        )
        changes = []
        for activity in history["activities"]:
            code = activity["code"]
            change = {"code": code, "rating": rating}
            if (kind, code) == ("diagnosis", "verification"):
                change["rating"] = "unable"
            if (kind, code) == ("responsive", "interface"):
                change["reason"] = "difficulty"
            changes.append(change)
        payload = {
            "request_id": str(uuid4()),
            "changes": changes,
            "repeat": rating >= 4,
        }
        endpoint = f"/quests/{qid}/reflection-v2"
        response = client.put(endpoint, headers=headers(), json=payload)
        assert response.status_code == 200, response.text
        assert (
            client.put(endpoint, headers=headers(), json=payload).json()
            == response.json()
        )
        preliminary = profile(client)["career_profile"]
        assert preliminary["practice_readiness"]["completed_quests"] == index
        assert preliminary["practice_readiness"]["rated_quests"] == index + 1
        assert preliminary["status"] == "preliminary"
        if index == 5:
            assert all(
                direction["sufficient"] for direction in preliminary["directions"]
            )
            assert preliminary["leaders"] == []
        if index == 2:
            frontend = preliminary["directions"][1]
            assert frontend["comparison"]["F"] == "insufficient"
        for line in ("1", "2"):
            assert (
                action(client, qid, "dialogue-line", line, "debrief").status_code == 200
            )
        assert action(client, qid, "report").status_code == 200
        assert action(client, qid, "finish").status_code == 200

    established = profile(client)["career_profile"]
    assert "interfaces" not in established["highlighted_traits"]
    assert established["status"] == "established"
    assert established["practice_readiness"] == {
        "ready": True,
        "total_quests": 6,
        "completed_quests": 6,
        "rated_quests": 6,
    }
    assert [item["score"] for item in established["directions"]] == [5, 2, 4]
    assert established["directions"][0]["comparison"] == {"B": "mixed"}
    assert established["directions"][1]["comparison"] == {"F": "divergent"}
    assert established["directions"][2]["comparison"] == {
        "D": "aligned",
        "R": "insufficient",
    }
    assert all(
        item["questionnaire_order"] == "before"
        for direction in established["directions"]
        for trial in direction["trials"]
        for item in trial["observations"]
    )
    assert established["next_step"]["quest_id"] is None
    cards = {card["code"]: card for card in established["careers"]}
    assert cards["backend"]["score"] == 5
    assert {item["quest_id"] for item in cards["backend"]["evidence"]} == {
        ids["diagnosis"],
        ids["code"],
    }
    assert cards["backend"]["basis"] == "combined"
    assert {q["question_id"] for q in cards["backend"]["question_evidence"]} == {
        "V4Q02",
        "V4Q09",
        "V4Q21",
    }
    assert (
        cards["analytics"]["basis"] == "combined" and cards["analytics"]["preliminary"]
    )
    assert cards["analytics"]["score"] is not None
    assert (
        cards["business"]["basis"] == "first_impression"
        and cards["business"]["score"] is not None
    )
    assert cards["qa"]["basis"] == "practice"
    assert all(
        item["activity"] == "Проверять результат" for item in cards["qa"]["evidence"]
    )
    assert established["repeat"][str(ids["diagnosis"])] is True
    assert established["repeat"][str(ids["responsive"])] is False

    other = client.get("/activity-profile", headers=headers(2)).json()["career_profile"]
    assert other["status"] == "empty"
    assert (
        not other["survey_available"]
        and other["practice_readiness"]["rated_quests"] == 0
    )
    retake = client.post(
        "/questionnaire/attempts",
        headers=headers(),
        json={
            "request_id": str(uuid4()),
            "catalog_version": catalog_version,
            "retake": True,
        },
    )
    assert retake.status_code == 201
    assert (
        profile(client)["career_profile"]["survey_contexts"]
        == established["survey_contexts"]
    )
    return established


def test_full_career_profile_scenario(games):
    run_complete_career_scenario(games)


def test_additional_published_probe_counts_towards_readiness(games):
    established = run_complete_career_scenario(games)
    from sqlalchemy import select

    from src.app.application import app
    from src.database.postgres.connection import get_session
    from src.database.postgres.tables.quests import QuestDefinition

    generator = app.dependency_overrides[get_session]()
    session = next(generator)
    existing = session.scalar(
        select(QuestDefinition).where(
            QuestDefinition.id == established["directions"][0]["quests"][0]["id"]
        )
    )
    extra = QuestDefinition(
        slug="additional-professional-trial",
        title="Дополнительная проба",
        description="Тест",
        category=existing.category,
        direction_id=existing.direction_id,
        giver_npc_id=existing.giver_npc_id,
        location_slug=existing.location_slug,
        availability_config=existing.availability_config,
        is_published=False,
    )
    session.add(extra)
    session.commit()
    assert profile(games)["career_profile"]["practice_readiness"]["total_quests"] == 6
    extra.is_published = True
    session.commit()
    updated = profile(games)["career_profile"]
    assert updated["practice_readiness"] == {
        "ready": False,
        "total_quests": 7,
        "completed_quests": 6,
        "rated_quests": 6,
    }
    assert updated["status"] == "preliminary"
    assert updated["next_step"]["quest_id"] == extra.id
    generator.close()


def finish_game(client, quest_id, *, legacy_reaction=False):
    for line in ("1", "2"):
        assert (
            action(client, quest_id, "dialogue-line", line, "debrief").status_code
            == 200
        )
    assert action(client, quest_id, "report").status_code == 200
    # The final report must count a historical reaction and its completed quest once.
    if legacy_reaction:
        assert action(client, quest_id, "react", "interesting").status_code == 200
    else:
        assert action(client, quest_id, "finish").status_code == 200


def rate_game(client, quest_id, rating):
    history = next(
        item for item in profile(client)["history"] if item["quest_id"] == quest_id
    )
    result = client.put(
        f"/quests/{quest_id}/reflection-v2",
        headers=headers(),
        json={
            "request_id": str(uuid4()),
            "changes": [
                {"code": activity["code"], "rating": rating}
                for activity in history["activities"]
            ],
        },
    )
    assert result.status_code == 200, result.text


def verify_practice_report(client, quest_count):
    report = client.get("/final-report", headers=headers())
    assert report.status_code == 200, report.text
    result = report.json()
    activity = profile(client)
    career = activity["career_profile"]
    assert result["completed_task_count"] == quest_count
    assert result["career_profile"] == career
    assert career["practice_readiness"]["completed_quests"] == quest_count
    if quest_count == career["practice_readiness"]["total_quests"]:
        assert activity["next_step"] == career["next_step"]
    return career


def test_final_report_updates_after_six_trials_and_rating_change(games):
    ratings = {
        "diagnosis": 5,
        "code": 5,
        "responsive": 4,
        "ux": 4,
        "interview": 4,
        "data": 4,
    }
    quests = {}
    for index, (kind, rating) in enumerate(ratings.items(), start=1):
        quest_id = start(games, kind)
        quests[kind] = quest_id
        solve(games, quest_id, kind)
        finish_game(games, quest_id, legacy_reaction=kind == "diagnosis")
        rate_game(games, quest_id, rating)
        career = verify_practice_report(games, index)
        assert career["practice_readiness"]["ready"] is (index == 6)
    assert career["survey_available"] is False
    assert career["leaders"] == ["backend"]
    assert [direction["score"] for direction in career["directions"]] == [5, 4, 4]
    assert "Backend-разработкой" in career["next_step"]["title"]
    assert "вводные курсы" in career["next_step"]["explanation"]
    assert career["next_step"]["quest_id"] is None

    rate_game(games, quests["data"], 5)
    rate_game(games, quests["code"], 2)
    edited = verify_practice_report(games, 6)
    assert edited["leaders"] == ["analytics"]
    assert [direction["score"] for direction in edited["directions"]] == [3.5, 4, 4.5]
    assert "аналитика данных" in edited["next_step"]["title"]
    assert "SQL" in edited["next_step"]["explanation"]
    assert edited["next_step"]["quest_id"] is None

    for kind, rating in {"data": 3, "interview": 5, "responsive": 2, "ux": 2}.items():
        rate_game(games, quests[kind], rating)
    business = verify_practice_report(games, 6)["next_step"]
    assert "бизнес-аналитика" in business["title"]
    assert "работе с требованиями" in business["explanation"]

    for kind in ("responsive", "ux"):
        rate_game(games, quests[kind], 5)
    frontend = verify_practice_report(games, 6)["next_step"]
    assert "Frontend-разработкой" in frontend["title"]
    assert "вёрстку" in frontend["explanation"]

    rate_game(games, quests["code"], 5)
    multiple = verify_practice_report(games, 6)["next_step"]
    assert multiple["title"] == "Сравни заинтересовавшие профессии"
    assert "Backend, Frontend" in multiple["explanation"]

    for quest_id in quests.values():
        rate_game(games, quest_id, 2)
    weak = verify_practice_report(games, 6)
    assert weak["leaders"] == []
    assert weak["next_step"]["title"] == "Продолжи знакомство с IT-профессиями"

    isolated = games.get("/final-report", headers=headers(2)).json()
    assert isolated["completed_task_count"] == 0
    assert isolated["career_profile"]["leaders"] == []


@pytest.mark.parametrize("scenario", ["close", "equal", "partial"])
def test_v4_orientation_and_ranking_are_serialized_by_both_routes(games, scenario):
    quests = {}
    for kind in ("diagnosis", "code", "responsive", "ux", "data", "interview"):
        quest_id = start(games, kind)
        quests[kind] = quest_id
        solve(games, quest_id, kind)
        finish_game(games, quest_id)
        if scenario == "partial" and kind in ("data", "interview"):
            continue
        rating = 2 if kind in ("data", "interview") else 5
        if scenario == "partial" and kind in ("responsive", "ux"):
            rating = 4
        if scenario == "close" and kind in ("code", "responsive", "ux"):
            rating = 4
        rate_game(games, quest_id, rating)
    if scenario == "close":
        result = games.put(
            f"/quests/{quests['responsive']}/reflection-v2",
            headers=headers(),
            json={
                "request_id": str(uuid4()),
                "changes": [{"code": "verification", "rating": 5}],
            },
        )
        assert result.status_code == 200
    for path in ("/activity-profile", "/final-report"):
        response = games.get(path, headers=headers())
        assert response.status_code == 200
        result = response.json()["career_profile"]
        orientation = result["orientation"]
        assert result["version"] == 4
        assert orientation["kind"] == "direction"
        assert orientation["codes"] == (
            ["backend", "frontend"] if scenario == "equal" else ["backend"]
        )
        assert orientation["preliminary"] is (scenario == "partial")
        assert orientation["close_directions"] == (
            ["frontend"] if scenario == "close" else []
        )
        cards = {card["code"]: card for card in result["careers"]}
        assert cards["backend"]["priority"] == "primary"
        assert cards["backend"]["rank_group"] == 1
        assert all(isinstance(card["rank_group"], int) for card in cards.values())
        if scenario == "close":
            assert cards["frontend"]["priority"] == "additional"
            assert cards["frontend"]["rank_group"] > 1
        if scenario == "equal":
            assert cards["frontend"]["priority"] == "primary"
            assert cards["frontend"]["rank_group"] == cards["backend"]["rank_group"]


def test_contradicted_leader_is_removed_from_both_profile_routes(games):
    for kind in ("diagnosis", "code", "responsive", "ux", "data", "interview"):
        qid = start(games, kind)
        solve(games, qid, kind)
        finish_game(games, qid)
        rate_game(games, qid, 2)
        if kind in ("responsive", "ux"):
            response = games.put(
                f"/quests/{qid}/reflection-v2",
                headers=headers(),
                json={
                    "request_id": str(uuid4()),
                    "changes": [
                        {
                            "code": "verification" if kind == "responsive" else "users",
                            "rating": 5,
                        }
                    ],
                },
            )
            assert response.status_code == 200, response.text

    for path in ("/activity-profile", "/final-report"):
        response = games.get(path, headers=headers())
        assert response.status_code == 200
        career = response.json()["career_profile"]
        frontend = next(d for d in career["directions"] if d["code"] == "frontend")
        assert frontend["score"] == 3.5
        assert career["leaders"] == []
        assert career["conclusion"] == "no_clear_direction"
        assert career["orientation"]["kind"] == "none"
        assert "frontend" not in [card["code"] for card in career["careers"]]
        assert "Frontend" not in career["next_step"]["title"]


@pytest.mark.parametrize("local", [False, True])
def test_low_rating_reason_is_explained_with_an_orientation(games, local):
    quests = {}
    for kind in ("diagnosis", "code", "responsive", "ux", "data", "interview"):
        qid = start(games, kind)
        quests[kind] = qid
        solve(games, qid, kind)
        finish_game(games, qid)
        rating = 5 if kind in (("data",) if local else ("diagnosis", "code")) else 2
        if local and kind == "interview":
            rating = 1
        rate_game(games, qid, rating)
        if local and kind == "data":
            response = games.put(
                f"/quests/{qid}/reflection-v2",
                headers=headers(),
                json={
                    "request_id": str(uuid4()),
                    "changes": [{"code": "verification", "rating": 2}],
                },
            )
            assert response.status_code == 200
    before = profile(games)["career_profile"]
    response = games.put(
        f"/quests/{quests['responsive']}/reflection-v2",
        headers=headers(),
        json={
            "request_id": str(uuid4()),
            "changes": [{"code": "interface", "rating": 2, "reason": "knowledge"}],
        },
    )
    assert response.status_code == 200
    for path in ("/activity-profile", "/final-report"):
        after = games.get(path, headers=headers()).json()["career_profile"]
        assert after["orientation"]["kind"] == ("local" if local else "direction")
        assert [d["score"] for d in after["directions"]] == [
            d["score"] for d in before["directions"]
        ]
        assert "Frontend" in after["next_step"]["explanation"]
        assert "изучить основы" in after["next_step"]["explanation"]


@pytest.mark.parametrize(
    ("kind", "scale", "context", "other_context"),
    [
        ("data", "V4Q23", "D", "R"),
        ("interview", "V4Q24", "R", "D"),
    ],
)
def test_analytics_context_compares_before_other_trial_is_rated(
    games, kind, scale, context, other_context
):
    questions = games.get("/questionnaire/catalog", headers=headers()).json()[
        "questions"
    ]
    attempt = games.post(
        "/questionnaire/attempts", headers=headers(), json={"request_id": str(uuid4())}
    ).json()
    base = f"/questionnaire/attempts/{attempt['id']}"
    for revision, question in enumerate(questions):
        qid = question["id"]
        saved = games.put(
            base + "/progress",
            headers=headers(),
            json={
                "request_id": str(uuid4()),
                "expected_revision": revision,
                "current_question_id": qid,
                "answer": {
                    "question_id": qid,
                    "answer": {"status": "answered", "value": 5}
                    if qid == scale
                    else {"status": "skipped"},
                },
            },
        )
        assert saved.status_code == 200, saved.text
    assert (
        games.post(
            base + "/complete",
            headers=headers(),
            json={
                "request_id": str(uuid4()),
                "expected_revision": len(questions),
            },
        ).status_code
        == 200
    )
    quest_id = start(games, kind)
    solve(games, quest_id, kind)
    first = games.put(
        f"/quests/{quest_id}/reflection-v2",
        headers=headers(),
        json={
            "request_id": str(uuid4()),
            "changes": [
                {"code": "data" if kind == "data" else "requirements", "rating": 2}
            ],
        },
    )
    assert first.status_code == 200, first.text
    partial = verify_practice_report(games, 0)
    analytics = next(d for d in partial["directions"] if d["code"] == "analytics")
    assert analytics["comparison"][context] == "insufficient"

    rate_game(games, quest_id, 2)
    career = verify_practice_report(games, 0)
    analytics = next(
        item for item in career["directions"] if item["code"] == "analytics"
    )
    assert analytics["comparison"] == {
        context: "divergent",
        other_context: "insufficient",
    }
    assert analytics["divergent"] is True
    assert analytics["sufficient"] is False
    assert career["leaders"] == [] and career["status"] == "preliminary"


def test_profile_and_questionnaire_openapi_describe_required_nullable_fields(games):
    schema = games.get("/openapi.json").json()

    def resolve(model):
        while "$ref" in model:
            model = schema["components"]["schemas"][model["$ref"].rsplit("/", 1)[-1]]
        return model

    def response(path):
        return resolve(
            schema["paths"][path]["get"]["responses"]["200"]["content"][
                "application/json"
            ]["schema"]
        )

    def nullable_required(model, field):
        assert field in model["required"]
        return model["properties"][field]["anyOf"]

    activity = response("/activity-profile")
    report = response("/final-report")
    assert (
        activity["properties"]["career_profile"]
        == report["properties"]["career_profile"]
    )
    career = resolve(activity["properties"]["career_profile"])
    direction = resolve(career["properties"]["directions"]["items"])
    assert any(
        item.get("type") == "null" for item in nullable_required(direction, "score")
    )
    assert {"trials", "comparison", "quests"} <= set(direction["required"])
    assert any(
        item.get("type") == "null"
        for item in nullable_required(career, "survey_results")
    )

    state = response("/questionnaire/state")
    assert "history" not in state["required"]
    attempt_ref, null = nullable_required(state, "current")
    assert null["type"] == "null"
    attempt = resolve(attempt_ref)
    assert any(
        item.get("type") == "null"
        for item in nullable_required(attempt, "completed_at")
    )
    assert "answers" in attempt["required"]
    result = response("/questionnaire/attempts/{attempt_id}/results")
    assert "catalog" in result["required"]
    assert "summary" in result["properties"]
