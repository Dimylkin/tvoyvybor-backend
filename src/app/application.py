from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from src.database.postgres.connection import engine
from src.exceptions.quests import QuestError
from src.interfaces.routes.attempt import router as attempt_router
from src.interfaces.routes.auth import router as auth_router
from src.interfaces.routes.content import router as content_router
from src.interfaces.routes.quest import router as quest_router
from src.interfaces.routes.questionnaire import router as questionnaire_router
from src.interfaces.routes.story import router as story_router
from src.settings.base import load_settings

settings = load_settings()

app = FastAPI(title="ТвойВыбор.exe API")
app.include_router(auth_router)
app.include_router(content_router)
app.include_router(attempt_router)
app.include_router(quest_router)
app.include_router(questionnaire_router)
app.include_router(story_router)


@app.exception_handler(QuestError)
def quest_error_response(request: Request, exc: QuestError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
    )


app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class HealthResponse(BaseModel):
    status: str


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return HealthResponse(status="ok")
