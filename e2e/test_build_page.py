"""The build page, used the way a visitor uses it."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from orchestrator_core import gemini_key, google_code, runner
from orchestrator_core.services import cloud_sql


LANDED = {
    "public": False, "needs_key": False, "needs_gcp": False, "limits": {"message": 8000},
    "features": {"cleanup": True, "keys": True, "google": True},
}


def step(sid, action, **params):
    return {"id": sid, "action": action, "params": params, "depends_on": []}


def plan(*steps):
    return {"kind": "plan", "steps": list(steps)}


PHOTOS = step("s1", "storage.create_bucket", bucket="demo-photos")
FOUND = step("s2", "pubsub.create_topic", topic="demo-found")
OLD = plan(step("s1", "storage.delete_bucket", bucket="demo-old"))
WEDDING = plan(step("s1", "storage.delete_bucket", bucket="demo-wedding-photos"))
CHANGED = "The plan changed. Please check it again."
KEY_WARNING = "That looks like a key. Keys go on the Connect step."


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def title(page, words):
    expect(page.locator("h1")).to_have_text(words)


def open_describe(page):
    page.goto("/build")
    button(page, "Next: describe it").click()
    title(page, "What are you making?")


def send(page, words):
    page.locator("#ask").fill(words)
    page.locator("#card .btn.main").click()


def get_plan(page, words):
    open_describe(page)
    send(page, words)
    title(page, "Here's the plan")


# --- the yes belongs to the plan on screen ---


def test_one_tab_reload_while_it_plans_then_yes(site, page):
    site.answers = [OLD, WEDDING]
    get_plan(page, "delete the bucket demo-old")
    expect(page.locator("#card")).to_contain_text("demo-old")
    button(page, "Change something").click()
    site.hold.clear()
    send(page, "no, delete the bucket demo-wedding-photos instead")
    expect(page.locator("#live")).to_be_visible()
    page.reload()
    # No plan can be opened while the server is still working one out.
    expect(page.locator("#live")).to_contain_text("Still working on your last request")
    expect(page.get_by_role("button", name="Check")).to_be_disabled()
    site.hold.set()
    page.get_by_role("button", name="Check").click()
    expect(page.locator("#card")).to_contain_text("demo-wedding-photos")
    expect(page.locator(".pieces")).not_to_contain_text("demo-old")
    expect(button(page, "Yes, go ahead")).to_be_disabled()
    page.locator(".tick input").check()
    button(page, "Yes, go ahead").click()
    title(page, "It's removed")
    ran = json.dumps(site.changes())
    assert "demo-wedding-photos" in ran and "demo-old" not in ran


def test_two_tabs_the_old_one_cannot_approve_the_new_plan(site, page, context):
    site.answers = [OLD, WEDDING]
    get_plan(page, "delete the bucket demo-old")
    page.locator(".tick input").check()
    other = context.new_page()
    other.goto("/build")
    button(other, "Next: describe it").click()
    send(other, "no, delete the bucket demo-wedding-photos instead")
    title(other, "Here's the plan")
    button(page, "Yes, go ahead").click()
    expect(page.locator("#card")).to_contain_text(CHANGED)
    title(page, "Here's the plan")
    expect(page.locator(".pieces")).to_contain_text("demo-wedding-photos")
    expect(page.locator(".tick input")).not_to_be_checked()
    assert site.changes() == []


# --- keys in a message ---


def test_a_key_in_a_message_stays_in_the_page(site, page):
    sent = []
    page.on("request", lambda request: sent.append(request.post_data or ""))
    open_describe(page)
    key = "AI" + "zaSy" + "Dummy0" * 5
    send(page, f"photos please, my key is {key}")
    expect(page.locator("#card")).to_contain_text(KEY_WARNING)
    assert not any(key in body for body in sent)


# --- journeys ---


def yes(page, name):
    button(page, name).click()


def standing(page):
    return page.locator("#card .lines").first


def build_two(site, page):
    site.answers = [plan(PHOTOS, FOUND)]
    get_plan(page, "photos and an alert")
    yes(page, "Yes, build these 2")


def bar(page):
    return page.locator("#bar")


def saved(page):
    return page.evaluate("JSON.stringify({...sessionStorage})")


def test_the_sample_needs_nothing_and_sends_nothing(site, page):
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    page.goto("/")
    page.get_by_role("link", name="Try a sample, no keys needed").click()
    button(page, "Make a plan").click()
    title(page, "Here's the plan")
    yes(page, "Yes, build these 4")
    title(page, "It's in your cloud")
    expect(standing(page).locator("li")).to_have_count(4)
    expect(bar(page)).to_have_count(0)
    button(page, "Remove everything").click()
    button(page, "Yes, remove them").click()
    title(page, "All cleared away")
    assert posts == [] and site.changes() == [] and saved(page) == "{}"


def test_from_words_to_the_cloud(site, page):
    build_two(site, page)
    title(page, "It's in your cloud")
    expect(standing(page)).to_contain_text("demo-photos")
    expect(standing(page)).to_contain_text("demo-found")
    expect(page.locator("#card")).to_contain_text("This list is saved on this computer too")
    expect(bar(page)).to_contain_text("2 pieces are still running")
    assert len(site.changes()) == 2


def test_a_plan_with_a_delete_waits_for_the_tick(site, page):
    site.answers = [OLD]
    get_plan(page, "delete the bucket demo-old")
    expect(button(page, "Yes, go ahead")).to_be_disabled()
    page.evaluate("[...document.querySelectorAll('#card button')].find(b => b.textContent === 'Yes, go ahead').disabled = false")
    button(page, "Yes, go ahead").click()  # Even when the button is forced open.
    title(page, "Here's the plan")
    assert site.changes() == []


def test_after_a_delete_the_page_says_removed(site, page):
    site.answers = [plan(PHOTOS), plan(step("s1", "storage.delete_bucket", bucket="demo-photos"))]
    get_plan(page, "a place for photos")
    yes(page, "Yes, build it")
    title(page, "It's in your cloud")
    button(page, "Add something else").click()
    send(page, "delete the bucket demo-photos")
    title(page, "Here's the plan")
    page.get_by_role("checkbox").check()
    yes(page, "Yes, go ahead")
    title(page, "It's removed")
    expect(page.locator("#also")).to_contain_text("Removed")
    expect(page.locator("#card")).not_to_contain_text("Ready")
    expect(page.locator("#card")).not_to_contain_text("Still running")


def test_what_the_user_must_know_is_on_the_last_step(site, page):
    site.cloud.on("gcloud", "compute", "instances", "describe", returncode=1, stderr="ERROR: (gcloud.compute.instances.describe) Could not fetch resource:\n - The resource 'projects/demo-project/zones/us-central1-a/instances/demo-vm' was not found")
    site.answers = [plan(step("s1", "compute.create_vm", instance="demo-vm", zone="us-central1-a", machine_type="e2-micro"))]
    get_plan(page, "a small server")
    expect(page.locator("#card")).to_contain_text("It has no public address")
    page.get_by_role("checkbox").check()
    yes(page, "Yes, build it")
    title(page, "It's in your cloud")
    expect(standing(page)).to_contain_text("Connect with: gcloud compute ssh demo-vm")


def test_a_typed_yes_does_not_build(site, page):
    site.answers = [plan(PHOTOS)]
    get_plan(page, "a place for photos")
    button(page, "Change something").click()
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    send(page, "yes, go ahead")
    expect(page.locator("#card")).to_contain_text("use the yes button on the plan")
    assert posts == [] and site.changes() == []


def test_a_double_click_builds_once(site, page):
    site.answers = [plan(PHOTOS)]
    get_plan(page, "a place for photos")
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    page.evaluate("""() => {
        const yes = [...document.querySelectorAll('#card button')].find(b => b.textContent === 'Yes, build it');
        yes.click(); yes.click();
    }""")
    title(page, "It's in your cloud")
    assert len(posts) == 1 and len(site.changes()) == 1


def test_one_piece_that_fails_is_named(site, page):
    site.fails = {"demo-found"}
    build_two(site, page)
    title(page, "Some of it is in your cloud")
    expect(standing(page)).to_contain_text("demo-photos")
    expect(standing(page)).not_to_contain_text("demo-found")
    expect(page.locator("#card .lines .failed")).to_have_count(1)
    expect(bar(page)).to_contain_text("1 piece is still running")


# --- the page never forgets ---


def test_a_late_answer_never_replaces_what_you_are_doing(site, page):
    """The server's first answer about the chat can arrive after the sample's plan is open."""
    waiting = []
    for path in ("snapshot", "session/start"):
        page.route(f"**/api/{path}", lambda route: waiting.append(route))
    page.goto("/build")
    for _ in range(100):  # The bar's own question, and the build page's.
        if len(waiting) == 2:
            break
        page.wait_for_timeout(20)
    assert len(waiting) == 2
    button(page, "Try a sample instead").click()
    button(page, "Make a plan").click()
    title(page, "Here's the plan")
    with page.expect_response(lambda r: "/api/s" in r.url):
        for route in waiting:
            route.continue_()
    page.wait_for_timeout(300)
    title(page, "Here's the plan")
    yes(page, "Yes, build these 4")
    title(page, "It's in your cloud")
    expect(standing(page).locator("li")).to_have_count(4)


def test_a_late_answer_keeps_your_words_and_brings_the_old_chat(site, page):
    site.answers = [plan(PHOTOS)]
    get_plan(page, "a place for photos")
    waiting = []
    page.route("**/api/session/start", lambda route: waiting.append(route))
    page.goto("/")
    page.get_by_role("link", name="Try a sample, no keys needed").click()
    title(page, "What are you making?")
    page.locator("#rail").get_by_role("button", name="Connect").click()
    button(page, "Next: describe it").click()
    page.locator("#ask").fill("and a list of names")
    for _ in range(100):
        if waiting:
            break
        page.wait_for_timeout(20)
    with page.expect_response("**/api/session/start"):
        waiting[0].continue_()
    expect(page.locator("#card")).to_contain_text("a place for photos")
    expect(page.locator("#ask")).to_have_value("and a list of names")
    expect(page.locator("#ask")).to_be_focused()


def test_two_browsers_have_two_chats(site, page, browser):
    site.answers = [plan(PHOTOS)]
    get_plan(page, "a place for photos")
    other = browser.new_context(base_url=site.url)
    try:
        theirs = other.new_page()
        open_describe(theirs)
        expect(theirs.locator("#card")).not_to_contain_text("a place for photos")
        assert "demo-photos" not in theirs.request.get("/api/snapshot").text()
        assert "demo-photos" in page.request.get("/api/snapshot").text()
        assert theirs.evaluate("document.cookie") == ""
    finally:
        other.close()


def test_a_chat_that_ended_gives_your_words_back(site, page):
    open_describe(page)
    site.app.state.visitors._here.clear()
    send(page, "a place for photos")
    expect(page.locator("#card")).to_contain_text("This session has ended. Start again.")
    expect(page.locator("#ask")).to_have_value("a place for photos")
    site.answers = [plan(PHOTOS)]
    page.locator("#card .btn.main").click()
    title(page, "Here's the plan")


def test_a_server_restart_forgets_nothing_on_the_page(site, page):
    site.answers = [plan(PHOTOS, FOUND)]
    get_plan(page, "photos and an alert")
    first_done = page.locator("#card .lines li.ready")
    site.block_on = "topics"
    site.cloud_ok.clear()
    yes(page, "Yes, build these 2")
    expect(first_done).to_have_count(1)
    assert site.waiting.wait(8)
    site.stop()
    title(page, "We lost touch with the server")
    site.cloud_ok.set()
    site.start()
    button(page, "Check again").click()
    rows = page.locator("#card .lines li")
    expect(rows.nth(0)).to_contain_text("Was built. Check Google Cloud")
    expect(rows.nth(1)).to_contain_text("Not sure. Check Google Cloud")
    expect(page.locator("#card .lines")).not_to_contain_text("Waiting")
    expect(bar(page)).to_contain_text("1 piece is still running")
    # Also after a reload, when only the tab still knows.
    page.once("dialog", lambda dialog: dialog.accept())
    page.reload()
    expect(bar(page)).to_contain_text("2 pieces may still be running")  # Nobody heard how the second one ended.
    page.get_by_role("link", name="See or remove them").click()
    expect(standing(page)).to_contain_text("demo-photos")
    expect(standing(page)).to_contain_text("Was built. Check Google Cloud")


def test_starting_over_keeps_the_list(site, page):
    build_two(site, page)
    title(page, "It's in your cloud")
    button(page, "Start over").click()
    button(page, "Start over anyway").click()
    title(page, "What are you making?")
    expect(bar(page)).to_contain_text("2 pieces are still running")
    page.get_by_role("button", name="Your cloud").click()
    expect(standing(page).locator("li")).to_have_count(2)
    kept = json.loads(json.loads(saved(page))["pieces"])
    assert [set(piece) for piece in kept] == [{"id", "action", "label", "name", "console_url", "left"}] * 2
    assert "photos and an alert" not in saved(page)
    page.once("dialog", lambda dialog: dialog.accept())
    page.reload()
    expect(bar(page)).to_contain_text("2 pieces are still running")


def exists(site):
    """Google Cloud shows both pieces, until they are deleted."""
    site.shows = {
        "demo-photos": {"name": "demo-photos", "location": "US-CENTRAL1"},
        "demo-found": {"name": "projects/demo-project/topics/demo-found"},
    }


def test_remove_everything_clears_the_saved_list(site, page):
    page.route("**/api/config", lambda route: route.fulfill(json=LANDED))
    exists(site)
    build_two(site, page)
    title(page, "It's in your cloud")
    assert saved(page) != "{}"
    button(page, "Remove everything").click()
    button(page, "Yes, remove them").click()
    title(page, "All cleared away")
    expect(bar(page)).to_have_count(0)
    assert saved(page) == "{}"
    assert [c[1:4] for c in site.changes() if "delete" in c] == [["pubsub", "topics", "delete"], ["storage", "buckets", "delete"]]


def test_one_that_stays_says_why_and_the_button_works_again(site, page):
    exists(site)
    build_two(site, page)
    title(page, "It's in your cloud")
    site.refuses_delete = "demo-photos"
    button(page, "Remove everything").click()
    button(page, "Yes, remove them").click()
    expect(page.locator("#card")).to_contain_text("1 piece is still there. The list says why.")
    expect(standing(page)).to_contain_text("It still has files I didn't put there")
    site.refuses_delete = ""
    button(page, "Remove everything").click()
    button(page, "Yes, remove them").click()
    title(page, "All cleared away")


def test_a_server_that_was_made_but_not_finished_is_shown_and_removed(site, page):
    server = {"name": "demo-sql"}

    class Admin:
        asked = ""

        def __getattr__(self, name):
            def call(**more):
                self.asked = name
                if name == "patch":
                    server.update(more["body"])
                return self
            return call

        def execute(self):
            if self.asked == "update":
                raise RuntimeError("the password was refused")
            return {"status": "DONE"}

    site.cloud.on("gcloud", "sql", "instances", "describe", returncode=1, stderr="ERROR: (gcloud.sql.instances.describe) HTTPError 404: does not exist")
    cloud_sql.set_sqladmin_factory(Admin)
    try:
        site.answers = [plan(step("s1", "cloud_sql.create_instance", instance="demo-sql"))]
        get_plan(page, "a database server")
        page.locator(".tick input").check()
        page.locator(".secret input").fill("DummyPass-123")
        button(page, "Yes, build it").click()
        title(page, "Some of it is in your cloud")
    finally:
        cloud_sql.set_sqladmin_factory(None)
    expect(standing(page).first).to_contain_text("demo-sql · Partly set up")
    expect(page.locator("#card")).to_contain_text("its password was not set")
    expect(page.locator("#card")).not_to_contain_text("Nothing from this session is running")
    expect(page.locator("#card")).to_contain_text("can cost money")
    expect(bar(page)).to_contain_text("1 piece is still running")
    site.shows = {"demo-sql": server}
    button(page, "Remove everything").click()
    button(page, "Yes, remove them").click()
    title(page, "All cleared away")
    expect(bar(page)).to_have_count(0)


def test_a_list_that_changed_in_another_tab_removes_nothing(site, page, context):
    exists(site)
    build_two(site, page)
    title(page, "It's in your cloud")
    button(page, "Remove everything").click()
    other = context.new_page()
    other.goto("/build")
    button(other, "Next: describe it").click()
    site.answers = [plan(step("s1", "pubsub.create_topic", topic="demo-more"))]
    send(other, "one more topic")
    title(other, "Here's the plan")
    button(other, "Yes, build it").click()
    title(other, "It's in your cloud")
    before = len(site.changes())
    button(page, "Yes, remove them").click()
    expect(page.locator("#card")).to_contain_text("The list of pieces changed.")
    expect(standing(page).locator("li")).to_have_count(3)
    assert len(site.changes()) == before


def test_a_password_that_is_too_short_keeps_the_yes_off(site, page):
    site.answers = [plan(step("s1", "cloud_sql.create_instance", instance="demo-sql"))]
    get_plan(page, "a database server")
    page.locator(".tick input").check()
    box = page.locator(".secret input")
    box.fill("short")
    expect(page.locator(".secret")).to_contain_text("Use at least 8 characters.")
    expect(page.locator("#card .btn.main")).to_be_disabled()
    box.fill("long-enough-1")
    expect(page.locator(".secret")).not_to_contain_text("Use at least 8 characters.")
    expect(page.locator("#card .btn.main")).to_be_enabled()


def test_leaving_with_pieces_running_asks_first(site, page):
    build_two(site, page)
    title(page, "It's in your cloud")
    asked = []

    def stay(dialog):
        asked.append(dialog.type)
        dialog.dismiss()

    page.on("dialog", stay)
    page.close(run_before_unload=True)
    page.wait_for_timeout(300)
    assert asked == ["beforeunload"] and not page.is_closed()


# --- keys ---

GEMINI = "PLANTED-gemini-value-1"
CODE = "PLANTED-cloud-code-2"


def ask_for_keys(page):
    """A server that wants keys, until the real one does."""
    page.route("**/api/config", lambda route: route.fulfill(json={**LANDED, "public": True, "needs_key": True, "needs_gcp": True}))
    page.route("**/api/key/check", lambda route: route.fulfill(json={"ok": True, "message": ""}))
    page.route("**/api/gcp/check", lambda route: route.fulfill(json={"ok": True, "message": "", "projects": [{"id": "demo-project", "name": "Demo"}]}))
    page.route("**/api/session/end", lambda route: route.fulfill(json={"ok": True}))


def connect(page):
    page.goto("/build")
    page.locator("#gemini-key").fill(GEMINI)
    button(page, "Use this key").click()
    page.locator("#gcp-code").fill(CODE)
    page.locator("#card").get_by_role("button", name="Connect").click()
    expect(button(page, "Next: describe it")).to_be_enabled()


def test_the_real_server_checks_the_key_and_a_refused_one_gives_the_words_back(site, page, monkeypatch):
    page.route("**/api/config", lambda route: route.fulfill(json={**LANDED, "needs_key": True}))
    sound, seen = gemini_key.check, []
    monkeypatch.setattr(gemini_key, "check", lambda _model: {"ok": False, "message": gemini_key.WORDS["bad_key"]})
    page.goto("/build")
    page.locator("#gemini-key").fill(GEMINI)
    button(page, "Use this key").click()
    expect(page.locator("#card")).to_contain_text("That Gemini key didn't work.")
    expect(button(page, "Next: describe it")).to_be_disabled()
    monkeypatch.setattr(gemini_key, "check", sound)
    page.locator("#gemini-key").fill(GEMINI)
    button(page, "Use this key").click()
    button(page, "Next: describe it").click()

    def refused(_prompt):
        seen.append(gemini_key._held.get().key)
        gemini_key._held.get().problem = "bad_key"
        raise gemini_key.Problem("bad_key")

    monkeypatch.setattr(gemini_key, "ask", lambda _model, prompt: refused(prompt))
    monkeypatch.setattr("cloud_orchestrator.fake_llm.complete_json", lambda _prompt: None)
    send(page, "photos for my club")
    title(page, "Connect your account")
    expect(page.locator("#card")).to_contain_text("That Gemini key didn't work.")
    assert seen == [GEMINI]
    page.locator("#gemini-key").fill(GEMINI)
    button(page, "Use this key").click()
    button(page, "Next: describe it").click()
    expect(page.locator("#ask")).to_have_value("photos for my club")


def test_online_from_two_codes_to_the_cloud_and_back(site, page, context, monkeypatch):
    """The real server, online: connect, plan, build, the code runs out, a new code, go on, remove everything."""
    monkeypatch.setenv("PUBLIC", "1")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "servers-project")
    monkeypatch.setattr(google_code, "FRESH_S", 0)
    fresh, over, inner, used = "PLANTED-cloud-code-3-fresh", [], runner._backend, set()

    def google(args, stdin, timeout, env):
        used.add(env["CLOUDSDK_AUTH_ACCESS_TOKEN"])
        assert "servers-project" not in " ".join(args)
        if env["CLOUDSDK_AUTH_ACCESS_TOKEN"] in over:
            return runner.RunResult(list(args), 1, "", "ERROR: (gcloud.x) UNAUTHENTICATED: Request had invalid authentication credentials.")
        if args[1:3] == ["projects", "list"]:
            return runner.RunResult(list(args), 0, '[{"projectId": "demo-first", "name": "First"}, {"projectId": "demo-project", "name": "Second"}]', "")
        done = inner(args, stdin, timeout, env)
        if "create" in args and "gs://demo-photos" in args:
            site.shows["demo-photos"] = {}
            over.append(CODE)
        return done

    monkeypatch.setattr(runner, "_backend", google)
    seen = []
    page.on("request", lambda request: seen.append(request.url + (request.post_data or "")))
    page.on("dialog", lambda dialog: dialog.accept())
    site.answers = [plan(PHOTOS, FOUND)]
    connect(page)
    page.locator("#project").select_option("demo-project")
    button(page, "Next: describe it").click()
    send(page, "photos and news")
    title(page, "Here's the plan")
    expect(page.locator("#card")).to_contain_text("demo-project")
    other = context.new_page()  # A second tab that closes ends nothing.
    other.goto("/build")
    expect(other.locator("#gemini-key")).to_be_visible()
    other.close(run_before_unload=True)
    button(page, "Yes, build these 2").click()
    title(page, "Some of it is in your cloud")
    expect(page.locator("#card")).to_contain_text("code ran out")
    expect(page.locator("#card")).to_contain_text("demo-photos")
    button(page, "Connect again").click()
    page.locator("#gcp-code").fill(fresh)
    page.locator("#card").get_by_role("button", name="Connect", exact=True).click()
    expect(page.locator("#project")).to_have_value("demo-project")
    button(page, "Next: go on with your plan").click()
    title(page, "Here's the plan")
    button(page, "Yes, build these 2").click()
    title(page, "It's in your cloud")
    site.shows["demo-found"] = {}
    button(page, "Remove everything").click()
    button(page, "Yes, remove them").click()
    title(page, "All cleared away")
    assert used == {CODE, fresh}
    assert not any(secret in line for line in seen for secret in (CODE, fresh, GEMINI))


def test_a_key_is_only_ever_in_a_header(site, page):
    ask_for_keys(page)
    seen, headers = [], []

    def note(request):
        seen.append(request.url + (request.post_data or ""))
        headers.append(json.dumps(request.headers))

    page.on("request", note)
    site.answers = [plan(PHOTOS)]
    connect(page)
    button(page, "Next: describe it").click()
    send(page, "a place for photos")
    title(page, "Here's the plan")
    send_back = page.evaluate("""() => JSON.stringify([
        document.documentElement.outerHTML, location.href, document.cookie, {...localStorage}, {...sessionStorage},
        [...document.querySelectorAll('input, textarea')].map((box) => box.value)])""")
    for secret in (GEMINI, CODE):
        assert any(secret in line for line in headers)  # So this test would notice a key.
        assert secret not in send_back
        assert not any(secret in line for line in seen)
        assert not any(secret in str(cookie) for cookie in page.context.cookies())


def test_idle_keys_are_erased_also_when_never_submitted(site, page):
    ask_for_keys(page)
    page.clock.install()
    page.goto("/build")
    page.locator("#gemini-key").fill(GEMINI)
    button(page, "Use this key").click()
    expect(page.locator("#card")).to_contain_text("Key added")
    page.locator("#gcp-code").fill(CODE)
    page.clock.fast_forward("31:00")
    expect(page.locator("#card")).to_contain_text("erased after 30 minutes")
    expect(page.locator("#gemini-key")).to_have_value("")
    expect(page.locator("#gcp-code")).to_have_value("")
    # Typed, and nothing submitted at all.
    page.locator("#gcp-code").fill(CODE)
    page.clock.fast_forward("31:00")
    expect(page.locator("#gcp-code")).to_have_value("")


def test_leaving_connect_forgets_what_was_typed(site, page):
    ask_for_keys(page)
    page.goto("/build")
    page.locator("#gemini-key").fill(GEMINI)
    page.get_by_role("link", name="Tech").click()
    title(page, "AI plans. Code checks and builds.")
    page.get_by_role("link", name="Build", exact=True).click()
    expect(page.locator("#gemini-key")).to_have_value("")
    page.locator("#gemini-key").fill(GEMINI)
    button(page, "Try a sample instead").click()
    page.get_by_role("button", name="Connect").click()
    expect(page.locator("#gemini-key")).to_have_value("")


def test_closing_the_page_erases_the_keys(site, page):
    """pagehide runs when a tab closes. The back button can bring the same page back, keys and all."""
    ask_for_keys(page)
    ended = []
    page.on("request", lambda r: ended.append(r.headers) if r.url.endswith("/api/session/end") else None)
    connect(page)
    page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true }))")
    page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))")
    expect(page.locator("#gemini-key")).to_have_value("")
    expect(page.locator("#card")).not_to_contain_text("Key added")
    expect(button(page, "Next: describe it")).to_be_disabled()
    assert len(ended) == 1


# --- what the pages say ---


def test_nothing_loads_from_another_site(site, context):
    """Also proves that the safety headers let the pages work."""
    page = context.new_page()
    asked, blocked = [], []
    page.on("request", lambda r: asked.append(r.url))
    page.on("console", lambda m: blocked.append(m.text) if "Content Security Policy" in m.text else None)
    for path in ("/", "/tech", "/tests", "/sources", "/build"):
        page.goto(path)
        expect(page.locator("h1")).to_be_visible()
    assert page.evaluate("document.fonts.ready.then(() => document.fonts.check('16px Figtree') && document.fonts.check('700 16px \"Bricolage Grotesque\"'))")
    assert [url for url in asked if not url.startswith((site.url, "data:"))] == []
    assert blocked == []


def test_promises_change_by_themselves_when_a_feature_lands(site, page):
    now = {**LANDED, "features": {"cleanup": False, "keys": False, "google": False}}
    page.route("**/api/config", lambda route: route.fulfill(json=now))

    def visit(path):
        with page.expect_response("**/api/config"):  # The words change once the answer is there.
            page.goto(path)

    promises = page.locator("[data-soon]:visible")
    visit("/")
    expect(promises.first).to_contain_text("coming soon", ignore_case=True)
    visit("/build")
    expect(page.locator("#card .note")).to_contain_text("coming soon")
    expect(page.locator("#card")).not_to_contain_text("Remove everything")
    now = LANDED
    visit("/")
    expect(promises).to_have_count(0)
    visit("/build")
    expect(page.locator("#card .note")).to_contain_text("press Remove everything")


def test_online_without_keys_it_says_coming_soon(site, page):
    page.route("**/api/config", lambda route: route.fulfill(json={**LANDED, "needs_key": True, "needs_gcp": True, "features": {}}))
    page.goto("/build")
    expect(page.locator("#card")).to_contain_text("Coming soon")
    expect(page.locator("#gemini-key")).to_have_count(0)
    expect(button(page, "Next: describe it")).to_be_disabled()
    expect(button(page, "Try a sample instead")).to_be_enabled()


def test_a_failed_config_can_be_tried_again(site, page):
    page.route("**/api/config", lambda route: route.fulfill(status=500, json={}))
    page.goto("/build")
    expect(button(page, "Next: describe it")).to_be_disabled()
    page.unroute("**/api/config")
    button(page, "Try again").click()
    expect(button(page, "Next: describe it")).to_be_enabled()


def test_a_long_message_is_named_and_kept(site, page):
    open_describe(page)
    send(page, "photos " * 1200)
    expect(page.locator("#card")).to_contain_text("That message is too long. Keep it under 8,000 characters.")
    assert len(page.locator("#ask").input_value()) == 8400


def test_the_confirmation_gets_the_focus(site, page):
    page.route("**/api/config", lambda route: route.fulfill(json=LANDED))
    build_two(site, page)
    title(page, "It's in your cloud")
    expect(bar(page)).to_contain_text("See or remove them")
    button(page, "Remove everything").click()
    expect(page.locator(".sure")).to_be_focused()
    button(page, "Keep them").click()
    expect(button(page, "Remove everything")).to_be_focused()


def test_a_piece_has_one_name_on_every_step(site, page):
    site.cloud_ok.clear()
    site.block_on = "topics"
    site.answers = [plan(PHOTOS, FOUND)]
    get_plan(page, "photos and an alert")
    names = page.locator(".pieces .piece strong").all_text_contents()
    yes(page, "Yes, build these 2")
    expect(page.locator("#card .lines li strong")).to_have_text(names)
    site.cloud_ok.set()
    title(page, "It's in your cloud")
    expect(standing(page).locator("strong")).to_have_text(names)


def test_a_build_that_breaks_off_does_not_claim_to_know(site, page):
    site.answers = [plan(PHOTOS)]
    get_plan(page, "a place for photos")

    async def broken(_text):
        raise RuntimeError("the turn died")

    [visitor] = site.app.state.visitors.all()
    visitor.backend.send = broken
    yes(page, "Yes, build it")
    title(page, "We're not sure it started")
    expect(page.locator("#card .lines")).to_contain_text("Not sure. Check Google Cloud")
    expect(page.locator("#card")).not_to_contain_text("**")


# --- the password box ---

SAFE = step("s1", "secret_manager.create_secret", secret_id="demo-login")
TYPED = "DummyPass-123"


def box(page):
    return page.get_by_label("Password or secret")


def saved_values(site):
    return [call["stdin"] for call in site.cloud.calls if call["args"][1:3] == ["secrets", "create"]]


def test_the_password_goes_from_the_box_to_the_command_and_nowhere_else(site, page):
    site.answers = [plan(SAFE, {**PHOTOS, "id": "s2"})]
    sent, heard = [], []
    page.on("request", lambda request: sent.append((request.url, request.post_data or "")))
    page.on("console", lambda message: heard.append(message.text))
    get_plan(page, "a safe place for a password, and photos")
    expect(button(page, "Yes, build these 2")).to_be_disabled()
    box(page).fill(TYPED)
    expect(box(page)).to_have_attribute("type", "password")
    button(page, "Show").click()
    expect(box(page)).to_have_attribute("type", "text")
    button(page, "Hide").click()
    yes(page, "Yes, build these 2")
    title(page, "It's in your cloud")
    assert saved_values(site) == [TYPED]
    bodies = [json.loads(body) for _, body in sent if TYPED in body]
    assert len(bodies) == 1 and TYPED not in bodies[0]["message"]
    assert bodies[0]["secrets"] == {"s1": {"value": TYPED}} and bodies[0]["plan_id"]
    assert not any(TYPED in url for url, _ in sent)
    assert TYPED not in page.content() + saved(page) + "".join(heard)
    assert TYPED not in page.evaluate("JSON.stringify({...localStorage}) + document.cookie + location.href")
    assert TYPED not in page.request.get("/api/snapshot").text()
    page.get_by_role("button", name="Check", exact=True).click()
    assert page.locator("#card input[type=password]").evaluate_all("(all) => all.map((x) => x.value).join('')") == ""


def test_a_made_up_password_is_shown_once_with_a_warning(site, page):
    site.answers = [plan(SAFE)]
    get_plan(page, "a safe place for a password")
    button(page, "Make a strong one for me").click()
    expect(page.locator(".secret")).to_contain_text("Save it now. We don't keep it.")
    made = box(page).input_value()
    assert len(made) == 24
    page.evaluate("navigator.clipboard.writeText = (text) => { window.copied = text; return Promise.resolve(); }")
    button(page, "Copy").click()
    assert page.evaluate("window.copied") == made
    expect(button(page, "Copied")).to_be_visible()
    yes(page, "Yes, build it")
    title(page, "It's in your cloud")
    assert saved_values(site) == [made]
    assert made not in page.content()


def test_the_box_is_emptied_when_you_leave_the_plan(site, page):
    site.answers = [plan(SAFE), plan({**SAFE, "params": {"secret_id": "demo-other"}})]
    get_plan(page, "a safe place for a password")
    box(page).fill(TYPED)
    button(page, "Change something").click()
    page.get_by_role("button", name="Check", exact=True).click()
    expect(box(page)).to_have_value("")
    box(page).fill(TYPED)
    button(page, "Change something").click()
    send(page, "name it other")
    title(page, "Here's the plan")
    expect(box(page)).to_have_value("")
    box(page).fill(TYPED)
    page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide'))")
    expect(box(page)).to_have_value("")


def test_an_idle_box_is_emptied(site, page):
    site.answers = [plan(SAFE)]
    page.clock.install()
    get_plan(page, "a safe place for a password")
    box(page).fill(TYPED)
    page.clock.fast_forward(31 * 60 * 1000)
    expect(page.locator("#card")).to_contain_text("The password box was emptied after 30 minutes. Type it again.")
    expect(box(page)).to_have_value("")
    expect(button(page, "Yes, build it")).to_be_disabled()


def test_a_password_typed_in_the_chat_is_not_kept(site, page):
    site.answers = [plan(SAFE)]
    get_plan(page, "keep this, my password is sunshine99")
    expect(page.locator("#card")).to_contain_text("Don't type passwords in the chat. You'll get a box for it on the plan.")
    button(page, "Change something").click()
    expect(page.locator(".chat")).to_contain_text("my password is ***")
    assert "sunshine99" not in page.content() + saved(page)


# --- access ---


def test_each_person_gets_their_own_tick(site, page):
    def let_in(sid, who):
        return step(sid, "iam.grant_resource_role", resource_type="bucket", resource="demo-photos", member=f"user:{who}", role="roles/storage.objectViewer")

    site.answers = [plan(let_in("s1", "sam@x.com"), let_in("s2", "ana@x.com"))]
    get_plan(page, "let sam@x.com and ana@x.com see the photos")
    go = button(page, "Yes, go ahead")
    expect(go).to_be_disabled()
    page.get_by_label("Give sam@x.com permission to see and download the files in the bucket demo-photos").check()
    expect(go).to_be_disabled()
    page.get_by_label("Give ana@x.com permission to see and download the files in the bucket demo-photos").check()
    go.click()
    expect(page.locator("#also li")).to_have_count(2)
    ran = [" ".join(c) for c in site.cloud.commands if "add-iam-policy-binding" in c]
    assert len(ran) == 2 and "sam@x.com" in ran[0] and "ana@x.com" in ran[1]


def test_a_password_that_was_not_saved_is_said(site, page):
    site.answers = [plan(SAFE)]
    site.cloud.on("gcloud", "secrets", "describe", stdout="{}")
    get_plan(page, "a safe place for a password")
    box(page).fill(TYPED)
    yes(page, "Yes, build it")
    title(page, "Your new password was not saved")
    card = page.locator("#card")
    expect(card).not_to_contain_text("in your cloud")
    assert saved_values(site) == []
    # It is the user's older secret, not something this session made.
    expect(card).to_contain_text("Nothing new was built.")
    expect(card).not_to_contain_text("Done testing?")
    expect(page.locator("#remove-all")).to_have_count(0)


def test_a_step_that_changed_nothing_does_not_say_a_part_may_exist(site, page):
    site.answers = [plan(step("s1", "cloud_run.deploy_service", service="demo-site"))]
    site.cloud.on("gcloud", "run", "services", "describe", stdout="garbage")
    get_plan(page, "a website with the sample page")
    yes(page, "Yes, build it")
    card = page.locator("#card")
    expect(card).to_contain_text("Nothing was changed.")
    expect(card).not_to_contain_text("Part of it may exist")


def test_a_piece_nobody_can_prove_is_yours_to_check_and_shown_in_red(site, page):
    site.shows = {}
    site.cloud.on("gcloud", "compute", "networks", "vpc-access", "connectors", "describe", returncode=1, stderr="ERROR: (gcloud.x) NOT_FOUND: gone")
    site.answers = [plan(step("s1", "vpc.create_serverless_connector", connector="demo-link", network="demo-net", range="10.8.0.0/28"))]
    get_plan(page, "link my app to my network")
    page.locator(".tick input").check()
    button(page, "Yes, build it").click()
    title(page, "It's in your cloud")
    row = standing(page).locator("li")
    expect(row).to_contain_text("Check this one yourself")
    expect(row.locator(".costs")).to_have_css("color", "rgb(143, 36, 16)")
    expect(row.locator(".costs")).to_contain_text("It can cost money until you delete it.")
    expect(button(page, "Remove everything")).to_have_count(0)


def test_after_starting_over_the_page_names_the_command(site, page):
    build_two(site, page)
    title(page, "It's in your cloud")
    button(page, "Start over").click()
    button(page, "Start over anyway").click()
    title(page, "What are you making?")
    page.get_by_role("button", name="Your cloud").click()
    expect(page.locator("#card")).to_contain_text("2 pieces from earlier are on this computer's saved list.")
    expect(page.locator("#card code")).to_have_text("python scripts/cleanup.py")


def test_a_piece_nobody_is_sure_of_stays_in_red_until_the_user_checked_it(site, page):
    gone = "ERROR: (gcloud.x) HTTPError 404: The Cloud SQL instance does not exist."
    site.cloud.on("gcloud", "sql", "instances", "describe", returncode=1, stderr=gone)
    site.cloud.on("gcloud", "sql", "instances", "create", returncode=1, stderr="ERROR: gcloud crashed (ServerNotFoundError): the line went dead")
    cloud_sql.set_sqladmin_factory(lambda: object())
    try:
        site.answers = [plan(step("s1", "cloud_sql.create_instance", instance="demo-sql"))]
        get_plan(page, "a database server")
        page.locator(".tick input").check()
        page.locator(".secret input").fill("DummyPass-123")
        button(page, "Yes, build it").click()
        row = standing(page).locator("li")
        expect(row).to_contain_text("Not sure")
    finally:
        cloud_sql.set_sqladmin_factory(None)
    expect(row.locator(".costs")).to_contain_text("If it was made, it can cost money")
    expect(row.get_by_role("link", name="Open in Google Cloud")).to_have_count(1)
    site.shows = {"demo-sql": {"name": "demo-sql"}}
    button(page, "I checked, it's gone").click()
    expect(row).to_contain_text("I can still see it in Google Cloud")
    site.shows = {}
    button(page, "I checked, it's gone").click()
    expect(page.locator("#card")).to_contain_text("demo-sql is off the list.")
    expect(button(page, "I checked, it's gone")).to_have_count(0)
    expect(page.locator("#card")).not_to_contain_text("Part of it may exist")
    expect(bar(page)).to_have_count(0)
    page.reload()
    expect(bar(page)).to_have_count(0)


# --- a wait is never silent, and nothing is dropped in silence ---


def test_the_page_says_what_it_waits_for_and_what_is_not_in_the_plan(site, page, monkeypatch):
    monkeypatch.setattr("orchestrator_core.events.EVERY_S", 0.3)
    site.answers = [plan(PHOTOS)]
    site.hold.clear()
    open_describe(page)
    send(page, "a bucket for photos and a dashboard")
    expect(page.locator("#live")).to_contain_text("Working out your plan", timeout=1500)
    expect(page.locator("#live")).to_contain_text("Working out your plan (1 s)")
    site.hold.set()
    title(page, "Here's the plan")
    expect(page.locator("#card")).to_contain_text('Not in this plan: Status page. To add it, say "add a status page".')
