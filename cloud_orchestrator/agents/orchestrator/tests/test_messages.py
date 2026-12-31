"""Markdown templates, console URLs, and question limits. No cloud calls."""

from orchestrator_core.messages import (
    MAX_QUESTIONS,
    console_url,
    error_card,
    looks_internal,
    plan_card,
    progress_lines,
    question_card,
    results_card,
    select_questions,
)
from orchestrator_core.registry import discover


def setup_module():
    discover()


def test_question_card_caps_at_three_and_skips_answered_facts():
    questions = [
        "Which region should I use?",
        "What name prefix should I use?",
        "What password should I store?",
        "Which project id should I use?",
    ]
    conversation = "Project demo-project, region us-central1, prefix dorm, password DummyPass-123"
    chosen = select_questions(questions, conversation)
    assert chosen == []
    card = question_card(questions[:3], "en", "")
    assert card.count("\n1.") + card.count("1. ") >= 1
    assert "4." not in question_card(questions, "en", "")
    assert len(select_questions(questions, "")) == MAX_QUESTIONS


def test_console_urls_include_project_and_official_paths():
    project = "demo-project"
    bucket = console_url("storage.create_bucket", "dorm-photos", project, {"bucket": "dorm-photos"})
    assert bucket.startswith("https://console.cloud.google.com/storage/browser/dorm-photos")
    assert "project=demo-project" in bucket

    topic = console_url("pubsub.create_topic", "dorm-found", project, {"topic": "dorm-found"})
    assert "/cloudpubsub/topic/detail/dorm-found" in topic
    assert "project=demo-project" in topic

    sub = console_url(
        "pubsub.create_subscription",
        "dorm-found-sub",
        project,
        {"subscription": "dorm-found-sub"},
    )
    assert "/cloudpubsub/subscription/detail/dorm-found-sub" in sub

    firestore = console_url("firestore.create_db", "dorm-items", project, {"database": "dorm-items"})
    assert "/firestore/databases/dorm-items/data" in firestore

    secret = console_url(
        "secret_manager.create_secret",
        "dorm-db-password",
        project,
        {"secret_id": "dorm-db-password"},
    )
    assert "/security/secret-manager/secret/dorm-db-password" in secret

    iam = console_url("iam.create_sa", "dorm-app", project, {"account_id": "dorm-app"})
    assert "/iam-admin/serviceaccounts" in iam

    dash = console_url("monitoring.create_dashboard", "dorm-status", project, {})
    assert "/monitoring/dashboards" in dash


def test_plan_and_results_cards_are_markdown_without_secrets():
    plan = {
        "project": "demo-project",
        "region": "us-central1",
        "steps": [
            {
                "id": "s1",
                "action": "storage.create_bucket",
                "params": {"bucket": "dorm-photos", "location": "us-central1"},
            }
        ],
    }
    user = "students can upload photos of found items"
    card = plan_card(plan, language="en", mermaid="flowchart TD\n    s1[\"bucket\"]", user_text=user)
    assert "### Plan" in card
    assert "| Storage bucket | `dorm-photos` | Keeps photos and other files | usually $0 |" in card
    assert "Location: us-central1 (you can change it)" in card
    assert "```mermaid" in card
    assert "DummyPass-123" not in card
    assert not looks_internal(card)

    results = results_card(
        [{"action": "storage.create_bucket", "resource": "dorm-photos", "status": "created"}],
        plan=plan,
        language="en",
        user_text=user,
        success=True,
    )
    assert "### Results" in results
    assert "console.cloud.google.com/storage/browser/dorm-photos" in results
    assert "gcloud storage cp" in results
    assert "Next steps" in results
    assert not looks_internal(results)


def test_progress_error_and_spanish_templates():
    line = progress_lines(language="en", planning="done", checking="done", building="running", built=5, total=8)
    assert "Planning" in line and "5/8" in line
    err = error_card("The project check did not pass.", "Turn on billing, then try again.")
    assert "Try this:" in err
    spanish = question_card(["¿Quién usará la app?", "¿Qué quieres guardar?"], "es")
    assert "preguntas" in spanish.lower() or "Preguntas" in spanish or "Unas preguntas" in spanish
    # One question needs no heading.
    assert question_card(["¿Quién usará la app?"], "es") == "¿Quién usará la app?"
