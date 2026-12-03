import os
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier, Event
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Insert, Select, create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from src.database.postgres.connection import Base
from src.database.postgres.dao.quest import QuestRepository
from src.database.postgres.tables.core import (
    Achievement,
    CareerDirection,
    User,
    UserAchievement,
)
from src.database.postgres.tables.quests import PlayerQuest, QuestDefinition, QuestEvent
from src.interfaces.routes.story import complete_final
from src.logic.quests.gameplay import act, initial_state
from src.logic.quests.service import QuestService
from tests.integration.test_minigames import seed as seed_minigames

POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")


def test_offline_migrations_accept_percent_encoded_url(monkeypatch) -> None:
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://test:local%40test%25pw@localhost/test"
    )
    output = StringIO()
    command.upgrade(Config("alembic.ini", output_buffer=output), "head", sql=True)
    assert "CREATE TABLE users" in output.getvalue()
    assert "0007_questionnaire" in output.getvalue()


@pytest.fixture
def award_engine():
    if not POSTGRES_URL:
        pytest.skip("TEST_POSTGRES_URL is not configured")
    engine = create_engine(POSTGRES_URL)
    schema = f"awards_{uuid4().hex}"
    isolated = engine.execution_options(schema_translate_map={None: schema})
    with engine.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        Base.metadata.create_all(isolated)
        yield isolated
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        engine.dispose()


@pytest.mark.parametrize("route", ["minigame", "final"])
def test_concurrent_first_achievement_preserves_both_players(award_engine, route):
    slug = "my-monitor" if route == "minigame" else "tried-everything"
    with Session(award_engine) as session:
        session.add_all(
            CareerDirection(slug=slug, title=slug, description=slug)
            for slug in ("backend", "frontend", "analytics")
        )
        seed_minigames(session)
        definitions = session.scalars(select(QuestDefinition)).all()
        quest_id = next(quest.id for quest in definitions if quest.slug == "my-monitor")
        users = [
            User(email=f"award-{uuid4()}@example.test", password_hash="test-hash")
            for _ in range(2)
        ]
        session.add_all(users)
        session.flush()
        user_ids = [user.id for user in users]
        for user_id in user_ids:
            if route == "final":
                session.add_all(
                    PlayerQuest(user_id=user_id, quest_id=quest.id, status="completed")
                    for quest in definitions
                )
            else:
                session.add(
                    PlayerQuest(user_id=user_id, quest_id=quest_id, status="active")
                )
                session.add(
                    QuestEvent(
                        user_id=user_id,
                        request_id=str(uuid4()),
                        event_type="minigame_action",
                        target_key=f"quest:{quest_id}",
                        payload={"action": "report", "payload": {}},
                        result={"state": {**initial_state(), "stage": "result"}},
                    )
                )
        session.commit()

    barrier = Barrier(2, timeout=5)

    class ConcurrentAwardSession(Session):
        def scalar(self, statement, *args, **kwargs):
            # Align atomic inserts, or the two catalog misses in a read-first writer.
            if isinstance(statement, Insert) and statement.table.name == "achievements":
                barrier.wait()
            result = super().scalar(statement, *args, **kwargs)
            if (
                isinstance(statement, Select)
                and statement.column_descriptions[0]["entity"] is Achievement
                and result is None
            ):
                barrier.wait()
            return result

    request_ids = {user_id: str(uuid4()) for user_id in user_ids}

    def earn(user_id):
        with ConcurrentAwardSession(award_engine) as session:
            if route == "final":
                return complete_final(session, session.get(User, user_id))
            return act(
                QuestService(session, user_id),
                quest_id,
                request_ids[user_id],
                "finish",
                {},
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(earn, user_ids))

    with Session(award_engine) as session:
        achievement = session.execute(
            select(Achievement).filter_by(slug=slug)
        ).scalar_one()
        awarded_users = session.scalars(
            select(UserAchievement.user_id).filter_by(achievement_id=achievement.id)
        ).all()
        assert sorted(awarded_users) == user_ids
        for user_id, result in zip(user_ids, results, strict=True):
            if route == "final":
                user = session.get(User, user_id)
                assert user.main_story_completed
                assert complete_final(session, user) == result
            else:
                assert [award.slug for award in result.awards] == [slug]
                service = QuestService(session, user_id)
                assert service.repo.player(user_id, quest_id).status == "completed"
                assert (
                    act(service, quest_id, request_ids[user_id], "finish", {}) == result
                )
                assert act(service, quest_id, str(uuid4()), "finish", {}).awards == []


@pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL is not configured")
def test_user_lock_serializes_independent_postgres_sessions() -> None:
    assert POSTGRES_URL is not None
    assert POSTGRES_URL.startswith("postgresql+")
    engine = create_engine(POSTGRES_URL, pool_pre_ping=True)
    email = f"lock-{uuid4()}@example.test"
    started = Event()
    acquired = Event()

    try:
        with Session(engine) as setup:
            user = User(email=email, password_hash="test-hash")
            setup.add(user)
            setup.commit()
            user_id = user.id

        blocker = Session(engine)
        QuestRepository(blocker).lock_user(user_id)

        def acquire_lock() -> None:
            with Session(engine) as contender:
                started.set()
                QuestRepository(contender).lock_user(user_id)
                acquired.set()
                contender.commit()

        with ThreadPoolExecutor(max_workers=1) as executor:
            contender = executor.submit(acquire_lock)
            try:
                assert started.wait(timeout=2)
                assert not acquired.wait(timeout=0.15)
            finally:
                blocker.commit()
            assert acquired.wait(timeout=3)
            contender.result(timeout=1)
        blocker.close()
    finally:
        with Session(engine) as cleanup:
            cleanup.query(User).filter(User.email == email).delete()
            cleanup.commit()
        engine.dispose()


@pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL is not configured")
def test_concurrent_reflections_serialize_and_retry_keeps_latest() -> None:
    from sqlalchemy import select

    from src.database.postgres.tables.quests import (
        PlayerQuest,
        QuestDefinition,
        QuestEvent,
    )
    from src.logic.career_profile.activity import activity_profile, save_reflection
    from src.logic.quests.service import QuestService

    assert POSTGRES_URL is not None
    engine = create_engine(POSTGRES_URL, pool_pre_ping=True)
    email = f"reflection-{uuid4()}@example.test"
    slug = f"reflection-{uuid4()}"
    started = Event()
    finished = Event()
    first_id, second_id = str(uuid4()), str(uuid4())
    user_id = quest_id = None
    try:
        with Session(engine) as setup:
            user = User(email=email, password_hash="test-hash")
            quest = QuestDefinition(
                slug=slug,
                title="Проба",
                description="Проба",
                category="professional",
                giver_npc_id="mentor",
                location_slug="backend",
                availability_config={"engine": 2, "kind": "code"},
                is_published=True,
            )
            setup.add_all([user, quest])
            setup.flush()
            user_id, quest_id = user.id, quest.id
            setup.add(PlayerQuest(user_id=user_id, quest_id=quest_id, status="active"))
            setup.add(
                QuestEvent(
                    user_id=user_id,
                    request_id=str(uuid4()),
                    event_type="minigame_action",
                    target_key=f"quest:{quest_id}",
                    payload={"action": "run", "payload": {"value": "return 0"}},
                    result={"state": {}},
                )
            )
            setup.commit()

        def second_write():
            with Session(engine) as session:
                started.set()
                result = save_reflection(
                    QuestService(session, user_id),
                    quest_id,
                    second_id,
                    "unsure",
                    None,
                    None,
                )
                finished.set()
                return result

        with Session(engine) as first, ThreadPoolExecutor(max_workers=1) as executor:
            QuestRepository(first).lock_user(user_id)
            future = executor.submit(second_write)
            try:
                assert started.wait(2)
                assert not finished.wait(0.2)
                initial = save_reflection(
                    QuestService(first, user_id),
                    quest_id,
                    first_id,
                    "repeat",
                    "coding",
                    None,
                )
            finally:
                first.rollback()
            assert future.result(timeout=5)["response"] == "unsure"
        with Session(engine) as verify:
            retried = save_reflection(
                QuestService(verify, user_id),
                quest_id,
                first_id,
                "repeat",
                "coding",
                None,
            )
            assert retried == initial
            result = activity_profile(verify, user_id)
            assert (
                next(
                    item for item in result["history"] if item["quest_id"] == quest_id
                )["reflection"]["response"]
                == "unsure"
            )
            events = verify.scalars(
                select(QuestEvent).where(
                    QuestEvent.user_id == user_id,
                    QuestEvent.event_type == "activity_reflection",
                )
            ).all()
            assert len(events) == 2
    finally:
        with Session(engine) as cleanup:
            if user_id is not None:
                cleanup.query(QuestEvent).filter_by(user_id=user_id).delete()
                cleanup.query(PlayerQuest).filter_by(user_id=user_id).delete()
                cleanup.query(User).filter_by(id=user_id).delete()
            if quest_id is not None:
                cleanup.query(QuestDefinition).filter_by(id=quest_id).delete()
            cleanup.commit()
        engine.dispose()


@pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL is not configured")
def test_questionnaire_conflicting_revisions_are_serialized():
    from fastapi import HTTPException

    from src.database.postgres.tables.questionnaire import (
        QuestionnaireAnswer,
        QuestionnaireAttempt,
        QuestionnaireOperation,
    )
    from src.logic.questionnaire.service import CATALOGS, QuestionnaireService

    engine = create_engine(POSTGRES_URL, pool_pre_ping=True)
    email = f"questionnaire-{uuid4()}@example.test"
    user_id = None
    try:
        with Session(engine) as session:
            user = User(email=email, password_hash="test-hash")
            session.add(user)
            session.commit()
            user_id = user.id
            service = QuestionnaireService(session, user_id)
            initial, _ = service.execute(
                str(uuid4()), "start", {"retake": False}, lambda: service.start(False)
            )
        questions = CATALOGS[initial["catalog_version"]]
        next_question, other_question = (question["id"] for question in questions[1:3])
        started, finished = Event(), Event()

        def second_write():
            with Session(engine) as session:
                service = QuestionnaireService(session, user_id)
                started.set()
                try:
                    service.execute(
                        str(uuid4()),
                        "progress",
                        {"attempt": initial["id"], "revision": 0},
                        lambda: service.progress(
                            initial["id"], 0, other_question, None
                        ),
                    )
                except HTTPException as error:
                    assert error.status_code == 409
                else:
                    pytest.fail("Stale revision was accepted")
                finally:
                    finished.set()

        with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as first:
            QuestRepository(first).lock_user(user_id)
            future = pool.submit(second_write)
            assert started.wait(2)
            assert not finished.wait(0.2)
            service = QuestionnaireService(first, user_id)
            service.execute(
                str(uuid4()),
                "progress",
                {"attempt": initial["id"], "revision": 0},
                lambda: service.progress(initial["id"], 0, next_question, None),
            )
            future.result(timeout=5)
    finally:
        with Session(engine) as cleanup:
            if user_id is not None:
                ids = cleanup.query(QuestionnaireAttempt.id).filter_by(user_id=user_id)
                cleanup.query(QuestionnaireAnswer).filter(
                    QuestionnaireAnswer.attempt_id.in_(ids)
                ).delete(synchronize_session=False)
                cleanup.query(QuestionnaireOperation).filter_by(
                    user_id=user_id
                ).delete()
                cleanup.query(QuestionnaireAttempt).filter_by(user_id=user_id).delete()
                cleanup.query(User).filter_by(id=user_id).delete()
                cleanup.commit()
        engine.dispose()


@pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL is not configured")
def test_questionnaire_concurrent_revision_and_exact_retry() -> None:
    from fastapi import HTTPException
    from sqlalchemy import delete, select

    from src.database.postgres.tables.questionnaire import (
        QuestionnaireAnswer,
        QuestionnaireAttempt,
        QuestionnaireOperation,
    )
    from src.logic.questionnaire.service import CATALOGS, QuestionnaireService

    engine = create_engine(POSTGRES_URL, pool_pre_ping=True)
    email = f"questionnaire-{uuid4()}@example.test"
    try:
        with Session(engine) as session:
            user = User(email=email, password_hash="test-hash")
            session.add(user)
            session.commit()
            user_id = user.id
            service = QuestionnaireService(session, user_id)
            start, _ = service.execute(
                str(uuid4()),
                "start",
                {"retake": False},
                lambda: service.start(False),
            )
            attempt_id = start["id"]
        first_question, next_question = (
            question["id"] for question in CATALOGS[start["catalog_version"]][:2]
        )
        ids = [str(uuid4()), str(uuid4())]
        payload = {
            "attempt_id": attempt_id,
            "expected_revision": 0,
            "current_question_id": next_question,
            "answer": {
                "question_id": first_question,
                "answer": {"status": "answered", "value": 0},
            },
        }

        def save(key):
            with Session(engine) as session:
                service = QuestionnaireService(session, user_id)
                try:
                    result, _ = service.execute(
                        key,
                        "progress",
                        payload,
                        lambda: service.progress(
                            attempt_id, 0, "V4Q15", payload["answer"]
                        ),
                    )
                    return result
                except HTTPException as exc:
                    assert exc.status_code == 409
                    return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, ids))
        assert sum(result is not None for result in results) == 1
        winner = next(i for i, result in enumerate(results) if result is not None)
        assert save(ids[winner]) == results[winner]
    finally:
        with Session(engine) as session:
            session.execute(
                delete(QuestionnaireAnswer).where(
                    QuestionnaireAnswer.attempt_id.in_(
                        select(QuestionnaireAttempt.id).where(
                            QuestionnaireAttempt.user_id == user_id
                        )
                    )
                )
            )
            session.execute(
                delete(QuestionnaireOperation).where(
                    QuestionnaireOperation.user_id == user_id
                )
            )
            session.execute(
                delete(QuestionnaireAttempt).where(
                    QuestionnaireAttempt.user_id == user_id
                )
            )
            session.execute(delete(User).where(User.id == user_id))
            session.commit()
        engine.dispose()
