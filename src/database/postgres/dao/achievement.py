from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from src.database.postgres.tables.core import Achievement, UserAchievement


def grant_achievement(
    session: Session, user_id: int, slug: str, title: str, description: str
) -> bool:
    insert = (
        sqlite_insert
        if session.get_bind().dialect.name == "sqlite"
        else postgres_insert
    )
    achievement_id = session.scalar(
        insert(Achievement)
        .values(slug=slug, title=title, description=description)
        .on_conflict_do_nothing(index_elements=[Achievement.slug])
        .returning(Achievement.id)
    )
    if achievement_id is None:
        achievement_id = session.execute(
            select(Achievement.id).where(Achievement.slug == slug)
        ).scalar_one()

    award_id = session.scalar(
        insert(UserAchievement)
        .values(user_id=user_id, achievement_id=achievement_id)
        .on_conflict_do_nothing(
            index_elements=[UserAchievement.user_id, UserAchievement.achievement_id]
        )
        .returning(UserAchievement.id)
    )
    return award_id is not None
