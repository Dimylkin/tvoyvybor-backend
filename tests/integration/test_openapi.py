from src.app.application import app


def test_openapi_keeps_distinct_published_attempt_schema_names():
    schema = app.openapi()
    paths = schema["paths"]
    task_response = paths["/tasks/{task_id}/attempts"]["post"]["responses"]["201"]
    survey_response = paths["/questionnaire/attempts"]["post"]["responses"]["201"]

    assert task_response["content"]["application/json"]["schema"]["$ref"] == (
        "#/components/schemas/app__attempt_api__AttemptOutput"
    )
    assert survey_response["content"]["application/json"]["schema"]["$ref"] == (
        "#/components/schemas/app__questionnaire_api__AttemptOutput"
    )
