"""Every create, and every way it can end. A piece that may exist is on the list, and only ours is ever deleted."""

import json
import shutil
from dataclasses import replace

import pytest

from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan
from google_double import NO_NET, PROJECT, REFUSED, REGION, ROWS, Admin, Google
from orchestrator_core import built, clean_up, ledger, pieces, runner
from orchestrator_core.messages import results_card
from orchestrator_core.registry import discover
from orchestrator_core.server import resource_cards
from orchestrator_core.services import cloud_sql

discover()
STARTED = "ERROR: (gcloud.x) Operation [op-1] finished with error: something broke on the way"
every = pytest.mark.parametrize("row", ROWS, ids=[row.id for row in ROWS])
removable = [row for row in ROWS if row.delete and row.id != "vpc.create_serverless_connector"]


@pytest.fixture(autouse=True)
def tools(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: name)
    yield
    runner.set_backend(None)
    cloud_sql.set_sqladmin_factory(None)


def run(row, book=None, google=None, refuse=(), **how):
    google = google or Google(row, **how)
    book = book if book is not None else ledger.Ledger()
    runner.set_backend(google)
    cloud_sql.set_sqladmin_factory(lambda: Admin(google, refuse))
    step = {"id": "s1", "action": row.action, "params": row.params, "depends_on": []}
    plan = {"project": PROJECT, "region": REGION, "create_resources": True, "steps": [step]}
    with ledger.using(book):
        summary = execute_plan(plan, approved=["s1"], typed={"s1": row.typed} if row.typed else {})
    assert "results" in summary, summary
    return google, book, summary["results"][0]


def mine(book, row):
    return [p for p in book.pieces if p.action == row.id]


def clean(google, book, items):
    google.commands.clear()
    runner.set_backend(google)
    return clean_up.clean_up(book, [p.id for p in items])


def test_no_create_is_missing_here():
    makes = {name for name, action in discover().items() if action.creates}
    changes = {"cloud_run.update_env", "firestore.set_ttl"}  # They change a setting. Nothing new is made.
    assert makes - changes == {row.action for row in ROWS} | pieces.BY_CLIENT
    assert set(pieces.KINDS) == {row.id for row in ROWS} | pieces.BY_CLIENT and set(pieces.MAKING) == {row.id for row in ROWS}


@every
def test_it_is_on_the_saved_list_before_google_is_asked(row, tmp_path):
    path, seen = tmp_path / "pieces.json", []
    google = Google(row)
    google.watch = lambda: seen.extend(p for p in ledger.saved(path).pieces if p.action == row.id)
    run(row, ledger.Ledger(path), google)
    assert [p.left for p in seen] == ["trying"]


@every
def test_success_is_listed_and_only_a_proven_piece_can_be_removed(row):
    google, book, result = run(row)
    assert result["status"] in ("created", "updated"), result
    [piece] = mine(book, row)
    [shown] = [r for r in clean_up.standing(book) if r["id"] == piece.id]
    assert piece.left == "" and shown["can_remove"] is (row in removable)
    if not shown["can_remove"]:
        assert "Check this one yourself" in shown["note"] and shown["console_url"].startswith("https://console.cloud.google.com/")
        assert bool(shown["warning"]) is (piece.cost not in ("free", "low"))
    [done] = [r for r in clean(google, book, [piece]) if r.piece.id == piece.id]
    assert done.outcome == ("removed" if row in removable else "by_hand"), done
    assert len(google.deletes) == (1 if row in removable else 0)
    assert bool(mine(book, row)) is (row not in removable)


@pytest.mark.parametrize("row", [r for r in removable if not r.named_by_google], ids=lambda r: r.id)
def test_one_made_again_under_the_same_name_is_left_alone(row):
    google, book, _ = run(row)
    google.remake()
    [piece] = mine(book, row)
    [done] = clean(google, book, [piece])
    known_id = bool(piece.proof.get("id"))
    assert done.outcome == "left" and ("not the one I made" if known_id else "My mark is not on this one") in done.message
    assert google.deletes == [] and google.live and mine(book, row) == [piece]


def test_a_paid_server_that_lost_its_label_is_said_in_red_and_not_called_somebody_elses():
    google, book, _ = run(vertex("cloud_sql.create_instance"))
    google.live["settings"]["userLabels"] = {}
    [done] = clean(google, book, book.pieces)
    assert done.outcome == "left" and "not the one I made" not in done.message and "cost money" in done.warning


@pytest.mark.parametrize("kind", ["compute.create_vm", "cloud_run.deploy_service"])
def test_a_label_copied_onto_a_new_one_is_not_enough_when_google_gives_an_id(kind):
    google, book, _ = run(vertex(kind))
    [piece] = book.pieces
    google.put([f"--labels={pieces.MARK}={piece.proof['mark']}"])
    [done] = clean(google, book, [piece])
    assert done.outcome == "left" and google.deletes == []


def test_a_file_replaced_before_we_read_its_id_is_not_ours():
    row = replace(vertex("storage.upload_blob"), answer=lambda _doc: {})  # `gcloud storage cp` answers nothing.
    google = Google(row)
    google.swap_after = True
    _google, book, _ = run(row, google=google)
    clean(google, book, book.pieces)
    assert google.deletes == [] and "id" not in book.pieces[0].proof


@pytest.mark.parametrize("row", [r for r in removable if r.named_by_google], ids=lambda r: r.id)
def test_a_name_google_made_up_is_never_used_twice_so_a_new_one_is_not_touched(row):
    google, book, _ = run(row)
    google.live = None
    [piece] = mine(book, row)
    assert [r.outcome for r in clean(google, book, [piece]) if r.piece.id == piece.id] == ["gone"] and google.deletes == []


@every
@pytest.mark.parametrize("ends", ["timeout", NO_NET, STARTED, "ERROR: (gcloud.x) UNAVAILABLE: The service is currently unavailable."])
def test_a_create_that_was_cut_off_is_never_forgotten(row, ends):
    google, book, result = run(row, ends=ends)
    [piece] = mine(book, row)
    if row.action != "logging.create_sink":  # That one looks for itself afterwards, and says what is there.
        assert result["status"] == "failed" and built.outcome(result) in ("unsure", "partly")
    [shown] = [r for r in clean_up.standing(book) if r["id"] == piece.id]
    assert shown["left"] == (("partly" if result["status"] == "failed" else "") if row.marked else "unsure") and shown["can_remove"] is row.marked
    [done] = [r for r in clean(google, book, [piece]) if r.piece.id == piece.id]
    assert done.outcome == ("removed" if row.marked else "by_hand") and len(google.deletes) == int(row.marked)


# Google makes these in the background, so for a while nobody can see them.
BACKGROUND = {
    "artifacts.create_repo", "cloud_run.deploy_service", "cloud_sql.create_instance", "compute.create_vm", "compute.snapshot_disk", "firestore.create_db",
    "gke.create_autopilot_cluster", "vertex.deploy_model", "vpc.create_network", "vpc.create_subnet", "vpc.create_firewall_rule", "vpc.create_serverless_connector",
}


@every
def test_a_cut_off_create_that_cannot_be_seen_is_gone_only_when_google_makes_it_at_once(row):
    google, book, _ = run(row, ends="timeout", makes=False)
    [piece] = mine(book, row)
    assert piece.left == "unsure"
    [done] = [r for r in clean(google, book, [piece]) if r.piece.id == piece.id]
    at_once = bool(pieces.look_command(row.id, piece.where, PROJECT)) and row.id not in BACKGROUND
    assert (done.outcome == "gone") is at_once and google.deletes == []
    assert bool(mine(book, row)) is not at_once


@pytest.mark.parametrize("row", [r for r in ROWS if r.id in BACKGROUND], ids=lambda r: r.id)
def test_one_that_shows_up_late_is_still_ours_to_find(row):
    """The first clean-up is too early, the second one finds it."""
    google, book, _ = run(row, ends="timeout", makes=False)
    [piece] = mine(book, row)
    [early] = [r for r in clean(google, book, [piece]) if r.piece.id == piece.id]
    paid = piece.cost == "paid"
    assert early.status != "gone" and "can't see it" in early.message and bool(early.warning) is paid
    [shown] = [r for r in clean_up.standing(book) if r["id"] == piece.id]
    assert shown["left"] == "unsure" and "Not sure" in shown["note"] and bool(shown["warning"]) is paid and shown["can_say_gone"]
    assert shown["console_url"].startswith("https://console.cloud.google.com/")
    google.put([f"--labels={pieces.MARK}={piece.proof.get('mark', '')}", f"--deployed-model-id={piece.where.get('deployed_model', '')}"])
    [late] = [r for r in clean(google, book, [piece]) if r.piece.id == piece.id]
    assert late.outcome == ("removed" if row.marked else "by_hand") and len(google.deletes) == int(row.marked)
    google.live = None  # The user deletes the ones nobody can prove. It was seen, so now "not there" is an answer.
    clean(google, book, book.pieces)
    assert mine(book, row) == []


def test_a_model_that_is_still_starting_keeps_its_endpoint_ours():
    google, book, _ = run(vertex("vertex.deploy_endpoint"))
    end, model = book.pieces
    book.add(replace(model, left="unsure"))
    google.refuse_delete = "ERROR: (gcloud.ai.endpoints.delete) FAILED_PRECONDITION: the endpoint is busy"
    google.live["deployedModels"] = []
    done = {r.piece.action: r for r in clean(google, book, book.pieces)}
    assert done["vertex.deploy_endpoint"].outcome == "failed" and done["vertex.deploy_model"].outcome == "left"
    assert [p.action for p in book.pieces] == ["vertex.deploy_endpoint", "vertex.deploy_model"]
    google.refuse_delete, google.live["deployedModels"] = "", [{"id": model.where["deployed_model"]}]
    assert {r.outcome for r in clean(google, book, book.pieces)} == {"removed"} and book.pieces == []


@pytest.mark.parametrize("delete, params", [("compute.delete_vm", {"instance": "demo-vm", "zone": "us-central1-a"})])
def test_a_delete_in_the_chat_that_finds_nothing_does_not_forget_it_either(delete, params):
    google, book, _ = run(vertex("compute.create_vm"), ends="timeout", makes=False)
    step = {"id": "s1", "action": delete, "params": params, "depends_on": []}
    with ledger.using(book):
        execute_plan({"project": PROJECT, "region": REGION, "create_resources": True, "steps": [step]}, approved=["s1"])
    assert [p.left for p in book.pieces] == ["unsure"]


# --- "I checked, it's gone" ---


def test_the_user_can_say_it_is_gone():
    google, book, _ = run(vertex("cloud_sql.create_instance"), ends="timeout", makes=False)
    [piece] = book.pieces
    book.add(replace(piece, id="db", action="cloud_sql.create_database", where={"instance": "demo-sql", "database": "shop"}))
    google.commands.clear()
    results = clean_up.say_gone(book, piece.id)
    assert {r.outcome for r in results} == {"checked"} and {r.status for r in results} == {"gone"} and len(results) == 2
    assert book.pieces == [] and google.deletes == [] and len(google.commands) == 1  # It looks once more.


def test_the_users_word_is_not_enough_while_google_still_shows_it():
    google, book, _ = run(vertex("cloud_sql.create_instance"), ends="timeout")
    [result] = clean_up.say_gone(book, book.pieces[0].id)
    assert result.outcome == "left" and "still see it" in result.message and result.warning and len(book.pieces) == 1


def test_a_piece_we_made_for_sure_cannot_be_talked_off_the_list():
    google, book, _ = run(vertex("compute.create_vm"))
    google.live = None
    [result] = clean_up.say_gone(book, book.pieces[0].id)
    assert result.outcome == "left" and len(book.pieces) == 1
    with pytest.raises(clean_up.NotOnTheList):
        clean_up.say_gone(book, "demo-vm")


@every
def test_a_cut_off_create_that_met_somebody_elses_piece_never_deletes_it(row):
    google, book, _ = run(row, ends="timeout", makes=False)
    google.put([])
    [piece] = mine(book, row)
    clean(google, book, [piece])
    assert google.deletes == [] and google.live is not None


@every
@pytest.mark.parametrize("why", ["permission", "argument"])
def test_what_google_clearly_refused_is_not_listed(row, why):
    _google, book, _result = run(row, ends=REFUSED[why], makes=False)
    assert mine(book, row) == []


@pytest.mark.parametrize("row", [r for r in ROWS if r.make.startswith("gcloud")], ids=lambda r: r.id)
def test_already_exists_right_after_it_was_not_there_is_about_ours(row):
    """gcloud repeats a create by itself. A mark that can be read proves it, and without one it is not sure."""
    google, book, _ = run(row, ends=REFUSED["exists"])
    [piece] = mine(book, row)
    knows = row.marked and row.id != "vertex.upload_model"  # Its id was in the answer that got lost.
    assert piece.unsure is not knows
    clean(google, book, [piece])
    assert len(google.deletes) == int(knows)


@pytest.mark.parametrize("row", [r for r in ROWS if r.marked and r.look and r.id != "vertex.deploy_model"], ids=lambda r: r.id)
def test_already_exists_with_a_mark_nobody_can_read_is_not_sure(row):
    google = Google(row, ends=REFUSED["exists"])
    google.blind_after = True
    _google, book, _ = run(row, google=google)
    assert [p.left for p in mine(book, row)] == ["unsure"]


@pytest.mark.parametrize("row", [r for r in ROWS if r.look and not r.named_by_google and r.id != "vertex.upload_model"], ids=lambda r: r.id)
def test_already_exists_because_somebody_else_has_it_is_not_listed(row):
    google = Google(row, ends=REFUSED["exists"], makes=False)
    google.watch = lambda: google.put([]) if row.marked else None  # It came between our look and our create.
    if not row.marked:
        google.put([])
    _google, book, _ = run(row, google=google)
    assert mine(book, row) == [] and google.deletes == []


@every
def test_a_program_that_stopped_in_the_middle_leaves_it_as_not_sure(row, tmp_path):
    path = tmp_path / "pieces.json"
    google = Google(row)

    def stop():
        raise KeyboardInterrupt

    google.watch = stop
    with pytest.raises(KeyboardInterrupt):
        run(row, ledger.Ledger(path), google)
    again = ledger.saved(path)
    [shown] = [r for r in clean_up.standing(again) if r["action"] == row.id]
    assert shown["left"] == "unsure" and "Not sure" in shown["note"]


@every
def test_a_program_google_never_heard_from_leaves_nothing(row):
    google = Google(row, makes=False)

    def missing():
        raise FileNotFoundError("no such program")

    google.watch = missing
    _google, book, _ = run(row, google=google)
    assert mine(book, row) == []


@pytest.mark.parametrize("action, guard", [
    ("storage.upload_blob", "--if-generation-match=1700000001"), ("secret_manager.create_secret", '--etag="1e"'), ("firestore.create_db", "--etag=etag1==")])
def test_the_delete_tells_google_which_one_it_means(action, guard):
    google, book, _ = run(next(r for r in ROWS if r.action == action))
    clean(google, book, book.pieces)
    assert guard in google.deletes[0]


def test_nothing_secret_is_saved(tmp_path):
    for row in ROWS:
        if row.typed:
            run(row, ledger.Ledger(tmp_path / "pieces.json"))
    saved = (tmp_path / "pieces.json").read_text(encoding="utf-8")
    assert "db-credentials" in saved and "PLANTED" not in saved and "DummyPass" not in saved


# --- the ones that go through Google's Python client ---


def user_step():
    return {"id": "s1", "action": "cloud_sql.create_user", "params": {"instance": "old-sql", "username": "demo_app"}, "depends_on": []}


def make_user(error=None, stop=False, book=None):
    book = book or ledger.Ledger()

    class Client:
        def __getattr__(self, name):
            return lambda **k: self

        def execute(self):
            assert [p.left for p in book.pieces] == ["trying"]
            if stop:
                raise KeyboardInterrupt
            if error:
                raise error
            return {"status": "DONE"}

    def google(args, *_):
        out = '{"databaseVersion": "POSTGRES_16"}' if "describe" in args else "[]"
        return runner.RunResult(args, 0, out, "")

    runner.set_backend(google)
    cloud_sql.set_sqladmin_factory(Client)
    plan = {"project": PROJECT, "region": REGION, "create_resources": True, "steps": [user_step()]}
    with ledger.using(book):
        result = execute_plan(plan, approved=["s1"], typed={"s1": {"password": "DummyPass-123"}})["results"][0]
    return book, result


def test_a_user_on_an_old_server_is_listed_for_you_to_check():
    book, result = make_user()
    assert result["status"] == "created", result
    [shown] = clean_up.standing(book)
    assert (shown["name"], shown["left"], shown["can_remove"]) == ("demo_app", "", False) and "Check this one yourself" in shown["note"]


def test_a_user_google_may_have_made_is_not_sure_and_a_refused_one_is_not_listed():
    assert [p.left for p in make_user(ConnectionError("the line went dead"))[0].pieces] == ["unsure"]

    class No(Exception):
        status_code = 403

    assert make_user(No("no"))[0].pieces == []


def test_a_user_step_that_was_killed_is_not_sure():
    book = ledger.Ledger()
    with pytest.raises(KeyboardInterrupt):
        make_user(stop=True, book=book)
    assert clean_up.standing(book)[0]["left"] == "unsure"


# --- more than one piece in a step, and pieces inside others ---


def vertex(kind):
    return next(r for r in ROWS if r.id == kind)


def test_a_model_on_an_endpoint_you_had_is_listed_and_only_the_model_goes():
    google, book, result = run(vertex("vertex.deploy_model"))
    assert result["status"] == "updated"
    [piece] = book.pieces
    assert (piece.action, piece.name, piece.cost) == ("vertex.deploy_model", "demo-model", "paid")
    clean(google, book, [piece])
    [delete] = google.deletes
    assert delete[:5] == ["gcloud", "ai", "endpoints", "undeploy-model", "88"] and f"--deployed-model-id={piece.where['deployed_model']}" in delete


def test_our_endpoint_takes_our_model_along_but_not_a_strangers():
    google, book, _ = run(vertex("vertex.deploy_endpoint"))
    end, model = book.pieces
    assert (end.action, model.action) == ("vertex.deploy_endpoint", "vertex.deploy_model")
    assert "Goes away with demo-end" in clean_up.standing(book)[1]["note"]
    google.live["deployedModels"] = [{"id": model.where["deployed_model"]}, {"id": "5"}]
    done = {r.piece.action: r for r in clean(google, book, [end, model])}
    assert done["vertex.deploy_endpoint"].outcome == "left" and "a model I didn't put there" in done["vertex.deploy_endpoint"].message
    assert [c[3] for c in google.deletes] == ["undeploy-model"] and "--deployed-model-id=5" not in google.deletes[0]
    google.live = {"name": google.row.doc([], 1)["name"], "deployedModels": [{"id": model.where["deployed_model"]}]}
    done = clean(google, book, book.pieces)
    assert {r.outcome for r in done} == {"removed"} and book.pieces == []


def test_repeating_a_create_that_times_out_does_not_lose_the_first_one():
    """The bucket is ours and proved. A second try that ends in a timeout must not hide that."""
    row = vertex("storage.create_bucket")
    google, book, _ = run(row)
    first = book.pieces
    google.ends, google.makes = "timeout", False
    run(row, book, google)
    assert book.pieces == first
    assert [r.outcome for r in clean(google, book, first)] == ["removed"]


def test_a_bucket_or_a_server_whose_mark_did_not_stick_is_yours_to_check():
    google, book, result = run(vertex("cloud_sql.create_instance"), refuse=("patch",))
    assert result["status"] == "created"
    [shown] = clean_up.standing(book)
    assert not shown["can_remove"] and shown["warning"] and "Check this one yourself" in shown["note"]
    assert [r.outcome for r in clean(google, book, book.pieces)] == ["by_hand"] and google.deletes == []


def test_a_cloud_run_service_that_was_there_is_not_marked_or_listed():
    row = vertex("cloud_run.deploy_service")
    google = Google(row)
    google.live = {"metadata": {"name": "demo-web", "generation": 4}, "spec": {"template": {"spec": {"containers": [
        {"image": "us-docker.pkg.dev/cloudrun/container/hello"}]}}}}
    step = {"id": "s1", "action": row.action, "params": {"service": "demo-web", "env": {"A": "b"}}, "depends_on": []}
    runner.set_backend(google)
    book = ledger.Ledger()
    with ledger.using(book):
        execute_plan({"project": PROJECT, "region": REGION, "create_resources": True, "steps": [step]}, approved=["s1"])
    assert book.pieces == [] and not [c for c in google.commands if any(w.startswith("--labels") for w in c)]


def test_a_cut_off_deploy_that_changed_somebody_elses_service_is_left_alone():
    row = vertex("cloud_run.deploy_service")
    second = replace(row, doc=lambda a, n: {"metadata": {**row.doc(a, n)["metadata"], "generation": 2}})  # There was one before ours.
    google, book, _ = run(second, ends="timeout")
    assert [r.outcome for r in clean(google, book, book.pieces)] == ["left"] and google.deletes == []


def test_the_worker_keeps_the_text_people_wrote_for_a_log_export():
    google, _book, _ = run(vertex("logging.create_sink"))
    assert google.live["description"].startswith("for the team (cloud-orchestrator-id=")


def test_a_list_from_the_older_version_can_still_be_read(tmp_path):
    path = tmp_path / "pieces.json"
    old = {"id": "abc", "action": "storage.create_bucket", "name": "demo-photos", "project": PROJECT, "region": REGION,
           "where": {"bucket": "demo-photos"}, "cost": "free", "started": 1.0, "made": 2.0, "left": "", "fresh": True}
    path.write_text(json.dumps([old]), encoding="utf-8")
    [shown] = clean_up.standing(ledger.saved(path))
    assert shown["name"] == "demo-photos" and not shown["can_remove"]


# What each link must point at. One function makes them all: orchestrator_core/console.py.
PAGES = {
    "artifacts.create_repo": "artifacts/docker/", "artifacts.build_image": "artifacts/docker/",
    "bigquery.create_dataset": "page=dataset", "bigquery.create_table": "page=table",
    "cloud_deploy.promote_release": "deploy/delivery-pipelines", "cloud_run.deploy_service": "run/detail/",
    "cloud_sql.create_instance": "sql/instances/", "cloud_sql.create_database": "sql/instances/",
    "compute.create_vm": "compute/instancesDetail/zones/", "compute.snapshot_disk": "compute/snapshots",
    "dataflow.launch_flex_template": "dataflow/jobs", "dataproc.submit_pyspark_batch": "dataproc/batches",
    "firestore.create_db": "firestore/databases/", "firestore.export_gcs": "firestore/databases/",
    "gke.create_autopilot_cluster": "kubernetes/clusters/details/", "gke.helm_install": "kubernetes/clusters/details/",
    "iam.create_sa": "iam-admin/serviceaccounts", "logging.create_sink": "logs/router",
    "monitoring.create_dashboard": "monitoring/dashboards", "monitoring.create_alert": "monitoring/alerting/policies",
    "pubsub.create_topic": "cloudpubsub/topic/detail/", "pubsub.create_subscription": "cloudpubsub/subscription/detail/",
    "secret_manager.create_secret": "security/secret-manager/secret/", "secret_manager.add_version": "security/secret-manager/secret/",
    "storage.create_bucket": "storage/browser/", "storage.upload_blob": "storage/browser/",
    "vertex.train_custom": "vertex-ai", "vertex.upload_model": "vertex-ai", "vertex.deploy_endpoint": "vertex-ai", "vertex.deploy_model": "vertex-ai",
    "vpc.create_network": "networking/networks/details/", "vpc.create_subnet": "networking/networks/list",
    "vpc.create_firewall_rule": "networking/networks/list", "vpc.create_serverless_connector": "networking/networks/list",
}


@every
def test_the_link_is_the_same_in_results_standing_and_the_reply(row):
    _, book, result = run(row)
    step = {"id": "s1", "action": row.action, "params": row.params, "depends_on": []}
    plan = {"project": PROJECT, "region": REGION, "steps": [step]}
    [card] = resource_cards({"planned_plan": plan, "worker_results": [result]}, [])
    assert PAGES[row.id] in card["console_url"]
    assert f"({card['console_url']})" in results_card([result], plan=plan)
    for piece in clean_up.standing(book):
        if piece["action"] == row.id:
            assert PAGES[row.id] in piece["console_url"]
            if row.id == row.action and row.id != "firestore.export_gcs":
                assert piece["console_url"] == card["console_url"]
