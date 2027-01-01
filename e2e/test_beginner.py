"""The page as a beginner meets it: a reload in a build, a login that is missing, a sample to leave, billing that is off."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from orchestrator_core import gemini_key, runner
from test_build_page import CODE, FOUND, GEMINI, PHOTOS, bar, build_two, button, connect, exists, get_plan, plan, saved, send, standing, title, yes


def go_online(site, page, monkeypatch):
    monkeypatch.setenv("PUBLIC", "1")
    page.on("dialog", lambda dialog: dialog.accept())
    inner = runner._backend

    def google(args, stdin, timeout, env):
        if args[1:3] == ["projects", "list"]:
            return runner.RunResult(list(args), 0, '[{"projectId": "demo-project", "name": "Demo"}]', "")
        return inner(args, stdin, timeout, env)

    monkeypatch.setattr(runner, "_backend", google)


def plan_online(site, page):
    site.answers = [plan(PHOTOS, FOUND)]
    connect(page)
    button(page, "Next: describe it").click()
    send(page, "photos and an alert")
    title(page, "Here's the plan")


def connect_again(page):
    button(page, "Connect again").click()
    page.locator("#gemini-key").fill(GEMINI)
    button(page, "Use this key").click()
    page.locator("#gcp-code").fill(CODE)
    page.locator("#card").get_by_role("button", name="Connect", exact=True).click()


def test_online_a_reload_in_a_build_still_says_what_may_exist(site, page, monkeypatch):
    go_online(site, page, monkeypatch)
    plan_online(site, page)
    site.block_on = "buckets"
    site.cloud_ok.clear()
    button(page, "Yes, build these 2").click()
    title(page, "Building it now")
    assert site.waiting.wait(8)
    page.reload()
    title(page, "Something was being built")
    expect(bar(page)).to_contain_text("2 pieces may still be running")
    rows = standing(page).locator("li")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("Not sure, check Google Cloud")
    expect(rows.first.locator("a")).to_have_attribute("href", "https://console.cloud.google.com/storage/browser/demo-photos?project=demo-project")
    assert GEMINI not in saved(page) and CODE not in saved(page)
    exists(site)
    site.cloud_ok.set()
    # The server stopped after the piece it was on, and the page hears it.
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("demo-photos")
    expect(rows.first).to_contain_text("Still running")
    expect(bar(page)).to_contain_text("1 piece is still running")
    assert not any("topics" in command for command in site.changes())


def test_online_a_reload_in_a_build_whose_chat_is_gone_keeps_the_names(site, page, monkeypatch):
    go_online(site, page, monkeypatch)
    plan_online(site, page)
    site.block_on = "buckets"
    site.cloud_ok.clear()
    button(page, "Yes, build these 2").click()
    assert site.waiting.wait(8)
    page.route("**/api/session/start", lambda route: (site.app.state.visitors._here.clear(), route.continue_()))
    page.reload()
    title(page, "We're not sure what got built")
    expect(standing(page).locator("li")).to_have_count(2)
    site.cloud_ok.set()
    page.reload()
    expect(bar(page)).to_contain_text("2 pieces may still be running")


def test_online_after_a_reload_connecting_again_brings_the_remove_button_back(site, page, monkeypatch):
    go_online(site, page, monkeypatch)
    plan_online(site, page)
    exists(site)
    button(page, "Yes, build these 2").click()
    title(page, "It's in your cloud")
    page.reload()
    page.get_by_role("link", name="See or remove them").click()
    expect(page.locator("#why-not")).to_have_text("Connect again to remove these.")
    expect(button(page, "Remove everything")).to_have_count(0)
    connect_again(page)
    button(page, "Next: back to your pieces").click()
    button(page, "Remove everything").click()
    button(page, "Yes, remove them").click()
    title(page, "All cleared away")
    assert len([command for command in site.changes() if "delete" in command]) == 2


def test_when_the_chat_is_gone_it_says_why_there_is_no_button(site, page, monkeypatch):
    go_online(site, page, monkeypatch)
    plan_online(site, page)
    button(page, "Yes, build these 2").click()
    title(page, "It's in your cloud")
    page.reload()
    site.app.state.visitors._here.clear()
    page.reload()
    page.get_by_role("link", name="See or remove them").click()
    expect(page.locator("#card")).to_contain_text("our button can't remove them")
    expect(button(page, "Remove everything")).to_have_count(0)


def test_a_reload_on_this_computer_shows_the_build_too(site, page):
    page.on("dialog", lambda dialog: dialog.accept())
    site.block_on = "buckets"
    site.cloud_ok.clear()
    build_two(site, page)
    assert site.waiting.wait(8)
    page.reload()
    title(page, "Something was being built")
    site.cloud_ok.set()
    title(page, "It's in your cloud")
    expect(standing(page).locator("li")).to_have_count(2)
    expect(standing(page)).not_to_contain_text("Not sure")
    page.get_by_role("button", name="Describe").click()
    expect(page.locator("#card .chat")).to_contain_text("That build is over.")
    expect(page.locator("#card .chat")).not_to_contain_text("Nothing has been created yet")


# --- is this computer ready? ---


def test_a_missing_login_is_said_with_one_command(site, page, monkeypatch):
    monkeypatch.setattr(gemini_key, "own_problem", lambda _model: "not_connected")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    site.cloud.on("gcloud", "auth", "list", stdout="[]")
    page.goto("/build")
    title(page, "One thing is missing")
    expect(page.locator("#login code")).to_have_text("gcloud auth login")
    site.cloud.on("gcloud", "auth", "list", stdout=json.dumps([{"account": "sam@example.com", "status": "ACTIVE"}]))
    button(page, "Check again").click()
    expect(page.locator("#login code")).to_have_text("gcloud auth application-default login")
    expect(page.locator("#card")).to_contain_text("Gemini isn't connected")
    monkeypatch.setattr(gemini_key, "own_problem", lambda _model: "")
    button(page, "Check again").click()
    title(page, "You're ready to go")
    assert "sam@example.com" not in page.content()


# --- the sample ends ---


def test_every_button_but_the_sample_leads_to_the_real_builder(site, page):
    for way in ("Start building", "Build"):
        page.goto("/")
        page.get_by_role("link", name="Try a sample, no keys needed").click()
        button(page, "Make a plan").click()
        title(page, "Here's the plan")
        page.get_by_role("link", name="About").click()
        page.get_by_role("link", name=way, exact=True).click()
        title(page, "You're ready to go")
        expect(page.locator("#card .sample")).to_have_count(0)


def test_the_end_of_the_sample_leads_to_something_real(site, page):
    page.goto("/build#sample")
    button(page, "Make a plan").click()
    yes(page, "Yes, build these 4")
    title(page, "It's in your cloud")
    button(page, "Remove everything").click()
    button(page, "Yes, remove them").click()
    button(page, "Build something real").click()
    title(page, "What are you making?")
    expect(page.locator("#card .sample")).to_have_count(0)
    expect(page.locator("#ask")).to_be_editable()


# --- a blocked plan ---


def test_billing_that_was_fixed_needs_one_button(site, page):
    def billing(on):
        site.cloud.on("gcloud", "billing", "projects", "describe", stdout=json.dumps({"projectId": "demo-project", "billingEnabled": on, "billingAccountName": "billingAccounts/A" if on else ""}))

    billing(False)
    site.answers = [plan(PHOTOS)]
    page.goto("/build")
    button(page, "Next: describe it").click()
    send(page, "a place for photos")
    title(page, "This plan can't be built yet")
    expect(page.locator("#card")).to_contain_text("lets you ask for a different plan")
    button(page, "Check again").click()
    expect(page.locator("#card")).to_contain_text("still the same")
    billing(True)
    button(page, "Check again").click()
    title(page, "Here's the plan")
    expect(page.locator(".pieces")).to_contain_text("demo-photos")
    button(page, "Yes, build it").click()
    title(page, "It's in your cloud")


# --- nobody pastes twice ---


def test_a_busy_moment_keeps_what_was_pasted(site, page, monkeypatch):
    go_online(site, page, monkeypatch)
    busy = {"error": {"code": "busy", "message": "Too many people are connecting right now. Wait a moment, then try again."}}
    page.route("**/api/*/check", lambda route: route.fulfill(status=409, json=busy))
    page.goto("/build")
    page.locator("#gemini-key").fill(GEMINI)
    button(page, "Use this key").click()
    expect(page.locator("#card")).to_contain_text("What you pasted is still in the box.")
    expect(page.locator("#gemini-key")).to_have_value(GEMINI)
    page.locator("#gcp-code").fill(CODE)
    page.locator("#card").get_by_role("button", name="Connect", exact=True).click()
    expect(page.locator("#gcp-code")).to_have_value(CODE)
    page.unroute("**/api/*/check")
    button(page, "Use this key").click()
    expect(page.locator("#card")).to_contain_text("Key added")
    page.locator("#card").get_by_role("button", name="Connect", exact=True).click()
    expect(button(page, "Next: describe it")).to_be_enabled()
