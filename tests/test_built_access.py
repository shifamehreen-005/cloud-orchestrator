"""Who was given access, from worker results only."""

from orchestrator_core import built


def grant(who: str, resource: str = "bucket:demo-a", role: str = "roles/storage.objectViewer") -> dict:
    return {"action": "iam.grant_resource_role", "status": "updated", "resource": resource, "message": f"granted {role} to user:{who}"}


def test_two_people_on_one_bucket_are_both_remembered():
    pieces = built.after(built.after([], [grant("ana@example.com")]), [grant("sam@example.com"), grant("sam@example.com")])
    said = built.access(pieces)
    assert said.count("ana@example.com") == 1 and said.count("sam@example.com") == 1


def test_a_role_on_the_whole_project_and_one_we_have_no_words_for():
    said = built.access(built.after([], [{**grant("ana@example.com", "demo-project", "roles/run.invoker"), "action": "iam.grant_role"}]))
    assert said == "Access given in this chat: `ana@example.com` can use the role `roles/run.invoker` on your whole project."


def test_open_to_everyone_is_said():
    run = {"action": "cloud_run.deploy_service", "status": "created", "resource": "demo-web", "details": {"public": True}}
    assert "anyone on the internet can open `demo-web`" in built.access(built.after([], [run]))
    bucket = {"action": "storage.set_public_read", "status": "updated", "resource": "demo-a"}
    assert "anyone on the internet can open `demo-a`" in built.access(built.after([], [bucket]))
    made = built.after([], [{**run, "details": {}}])
    assert built.access(made) == "" and built.access(built.after(made, [{**run, "status": "updated"}]))


def test_what_failed_or_was_there_gives_nothing():
    for status in ("failed", "needs_approval", "exists_owned"):
        assert built.access(built.after([], [{**grant("ana@example.com"), "status": status}])) == ""


def test_access_to_a_removed_piece_is_gone():
    pieces = built.after([], [grant("ana@example.com"), {"action": "storage.delete_bucket", "status": "deleted", "resource": "demo-a"}])
    assert built.access(pieces) == ""
