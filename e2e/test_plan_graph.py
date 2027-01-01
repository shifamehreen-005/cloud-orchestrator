"""The plan drawn as a graph: on the plan, while it is built, and on the last step."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from test_build_page import FOUND, PHOTOS, button, exists, get_plan, plan, send, step, title, yes

STATUS = step("s1", "monitoring.create_dashboard", display_name="demo-status", bucket="demo-photos", topic="demo-found")
# The server gives them new ids: s1, s2, s3.
THREE = plan(STATUS, PHOTOS, FOUND)  # The model put the last one first and named no dependency.


def node(page, sid):
    return page.locator(f'.node[data-id="{sid}"]')


def arrows(page):
    return {tuple(edge.split(">")) for edge in page.locator("[data-edge]").evaluate_all("all => all.map(x => x.dataset.edge)")}


def look(page, sid):
    return node(page, sid).get_attribute("class").split()


def start(site, page):
    site.answers = [THREE]
    get_plan(page, "photos, an alert and a status page")


def test_the_arrows_are_the_servers_order(site, page):
    start(site, page)
    graph = page.request.get("/api/snapshot").json()["plan_graph"]
    assert arrows(page) == {(edge["source"], edge["target"]) for edge in graph["edges"]} >= {("s2", "s1"), ("s3", "s1")}
    expect(page.locator("#card")).to_contain_text("Arrows show what gets built first.")
    expect(node(page, "s2")).to_contain_text("usually $0")
    tops = {sid: node(page, sid).bounding_box()["y"] for sid in graph["order"]}
    assert all(tops[edge["source"]] < tops[edge["target"]] for edge in graph["edges"])
    said = page.locator('ol[aria-label="The order"] li').all_text_contents()
    assert len(said) == len(graph["order"])
    assert "After Storage bucket and Message topic" in said[graph["order"].index("s1")]


def test_each_piece_lights_up_while_it_is_built(site, page):
    start(site, page)
    site.block_on = "topics"
    site.cloud_ok.clear()
    page.locator("#card .btn.main").click()
    expect(node(page, "s2")).to_contain_text("Ready")
    expect(node(page, "s3")).to_contain_text("Building")
    expect(node(page, "s1")).to_contain_text("Waiting")
    assert "done" in look(page, "s2") and "now" in look(page, "s3")
    site.cloud_ok.set()
    title(page, "It's in your cloud")
    expect(node(page, "s1")).to_contain_text("Ready")


def test_a_failed_piece_and_what_was_skipped_because_of_it(site, page):
    site.fails = {"demo-found"}
    start(site, page)
    page.locator("#card .btn.main").click()
    title(page, "Some of it is in your cloud")
    expect(node(page, "s3")).to_contain_text("Didn't work")
    expect(node(page, "s1")).to_contain_text("Skipped")
    expect(node(page, "s2")).to_contain_text("Ready")
    expect(page.locator("#card")).to_contain_text("Skipped. One it needs didn't work")
    expect(page.locator("#card")).not_to_contain_text("locked by")


def test_removed_pieces_fade(site, page):
    exists(site)
    site.answers = [plan(PHOTOS, FOUND)]
    get_plan(page, "photos and an alert")
    page.locator("#card .btn.main").click()
    title(page, "It's in your cloud")
    button(page, "Remove everything").click()
    button(page, "Yes, remove them").click()
    title(page, "All cleared away")
    assert "gone" in look(page, "s1") and "gone" in look(page, "s2")
    expect(node(page, "s1")).to_contain_text("Removed")


def test_a_new_plan_never_shows_what_the_last_build_said(site, page):
    site.answers = [plan(PHOTOS), plan(FOUND)]
    get_plan(page, "photos")
    yes(page, "Yes, build it")
    title(page, "It's in your cloud")
    button(page, "Add something else").click()
    send(page, "and an alert")
    title(page, "Here's the plan")
    page.get_by_role("button", name="Your cloud").click()
    expect(page.locator("#card .lines").first).to_contain_text("demo-photos")
    expect(page.locator(".node.done")).to_have_count(0)


def test_one_piece_has_no_arrow_and_no_line_about_arrows(site, page):
    site.answers = [plan(PHOTOS)]
    get_plan(page, "photos")
    expect(page.locator(".node")).to_have_count(1)
    expect(page.locator("#card")).not_to_contain_text("Arrows show")


@pytest.mark.parametrize("width", [1280, 1440])
def test_twelve_pieces_with_long_names_fit(site, page, width):
    page.set_viewport_size({"width": width, "height": 900})
    many = [step(f"b{i}", "storage.create_bucket", bucket=f"demo-a-very-long-name-for-one-bucket-{i}") for i in range(11)]
    site.answers = [plan(*many, step("d", "monitoring.create_dashboard", display_name="demo-status", bucket=many[4]["params"]["bucket"]))]
    get_plan(page, "a lot")
    expect(page.locator(".node")).to_have_count(12)
    assert page.evaluate("document.querySelector('.dag').scrollWidth <= document.querySelector('.dag').clientWidth")
    spilled = page.locator(".node").evaluate_all("all => all.filter(n => n.scrollHeight > n.clientHeight + 1).length")
    assert spilled == 0
    boxes = [box.bounding_box() for box in page.locator(".node").all()]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert a["x"] + a["width"] <= b["x"] or b["x"] + b["width"] <= a["x"] or a["y"] + a["height"] <= b["y"] or b["y"] + b["height"] <= a["y"]


def test_the_sample_shows_its_arrows(site, page):
    page.goto("/build#sample")
    button(page, "Make a plan").click()
    title(page, "Here's the plan")
    assert len(arrows(page)) >= 2


def names(page, where):
    return page.locator(where).all_text_contents()


def test_the_lists_are_in_build_order_on_every_step(site, page):
    start(site, page)
    order = ["Storage bucket", "Message topic", "Status page"]
    assert names(page, ".pieces .piece strong") == order
    site.block_on = "topics"
    site.cloud_ok.clear()
    page.locator("#card .btn.main").click()
    title(page, "Building it now")
    assert names(page, "#card .lines li strong") == order
    site.cloud_ok.set()
    title(page, "It's in your cloud")
    assert names(page, "#card .lines li strong") == order


def test_what_failed_is_also_in_build_order(site, page):
    site.fails = {"demo-found"}
    start(site, page)
    page.locator("#card .btn.main").click()
    title(page, "Some of it is in your cloud")
    assert names(page, "#card .lines li strong") == ["Storage bucket", "Message topic", "Status page"]


def test_a_failure_is_plain_and_googles_words_are_behind_details(site, page):
    site.fails = {"demo-found"}
    start(site, page)
    page.locator("#card .btn.main").click()
    title(page, "Some of it is in your cloud")
    row = page.locator("#card .lines .failed")
    expect(row).to_contain_text("not allowed to do this")
    expect(row).to_contain_text("Ask the project owner for access")
    expect(row).not_to_contain_text("Part of it may exist")  # Google clearly said no.
    raw = row.get_by_text("PERMISSION_DENIED")
    expect(raw).to_be_hidden()
    row.locator("summary").click()
    expect(raw).to_be_visible()


def test_a_clean_up_that_failed_is_plain_too(site, page):
    exists(site)
    site.answers = [plan(PHOTOS)]
    get_plan(page, "photos")
    page.locator("#card .btn.main").click()
    title(page, "It's in your cloud")
    site.fails = {"demo-photos"}
    button(page, "Remove everything").click()
    button(page, "Yes, remove them").click()
    row = page.locator("#card .lines li").first
    expect(row).to_contain_text("not allowed to do this")
    expect(row.get_by_text("PERMISSION_DENIED")).to_be_hidden()


def test_after_a_reload_what_failed_and_what_was_skipped_is_still_said(site, page):
    site.fails = {"demo-found"}
    start(site, page)
    page.locator("#card .btn.main").click()
    title(page, "Some of it is in your cloud")
    page.once("dialog", lambda dialog: dialog.accept())
    page.reload()
    page.get_by_role("button", name="Your cloud").click()
    title(page, "Some of it is in your cloud")
    expect(node(page, "s2")).to_contain_text("Ready")
    expect(node(page, "s3")).to_contain_text("Didn't work")
    expect(node(page, "s1")).to_contain_text("Skipped")
    expect(page.locator("#card .lines .failed")).to_contain_text("not allowed to do this")
