"""Access goes only to who the user typed, as what the user called them."""

from __future__ import annotations

import pytest

from cloud_orchestrator.agents import consent
from cloud_orchestrator.agents.orchestrator.plan_view import plan_view
from cloud_orchestrator.agents.orchestrator.tests.test_consent import PROJECT, Chat, _env, plan, step  # noqa: F401
from orchestrator_core import plan_facts

SAM = "sam@example.com"
ROLE = "roles/storage.objectViewer"


def grant(member: str, *, project: bool = False, role: str = ROLE):
    if project:
        return step("iam.grant_role", member=member, role=role)
    return step("iam.grant_resource_role", resource_type="bucket", resource="demo-photos", member=member, role=role)


def ask(typed: str, member: str, **kw) -> Chat:
    chat = Chat()
    chat.reply = chat.say(typed, plan(grant(member, **kw)))
    return chat


def is_asked(chat: Chat) -> bool:
    asked = "Who should get access?" in chat.reply or "¿Quién debe tener acceso?" in chat.reply
    assert asked == (consent.waiting_plan(chat.state) is None), chat.reply
    return asked


@pytest.mark.parametrize(
    "typed, member",
    [
        # Only a piece of a longer address was typed.
        ("give o'brien@example.com the photos", "user:brien@example.com"),
        ("let bob%sam@example.com in", f"user:{SAM}"),
        ('let "bob/sam@example.com" in', f"user:{SAM}"),
        ("let sam+x@example.com in", "user:x@example.com"),
        ("let a.sam@example.com in", f"user:{SAM}"),
        ("let sam@example.com.br in", f"user:{SAM}"),
        ("let sam@example.com-x in", f"user:{SAM}"),
        ("let éloïsam@example.com in", f"user:{SAM}"),
        ("let sam@example.com in", "user:\u017fam@example.com"),
        ("let sam@example.com in", "user:s\u0430m@example.com"),
        # Not an address.
        ("give a friend access", "user:a"),
        ("let friend in", "user:friend"),
        # Not what the user called them.
        (f"let {SAM} in", "domain:example.com"),
        ("my site is example.com, let my friend in", "domain:example.com"),
        ("my site is acme.com, let my designer Ana see the photos", "domain:acme.com"),
        ("everyone can see my site acme.com", "domain:acme.com"),
        ("everyone visits my site at acme.com, let them in", "domain:acme.com"),
        (f"let {SAM} in", f"group:{SAM}"),
        (f"let {SAM} and the group devs@example.com in", f"group:{SAM}"),
        (f"let {SAM} in", f"serviceAccount:{SAM}"),
        ("let the group devs@example.com in", "user:devs@example.com"),
        (f"let {SAM} in", f"deleted:user:{SAM}"),
        (f"let {SAM} in", SAM),
        # Named, but not to be let in.
        ("do not let eve@x.com in, let my friend in", "user:eve@x.com"),
        ("don't let eve@x.com see it", "user:eve@x.com"),
        ("don’t give eve@x.com access", "user:eve@x.com"),
        (f"let everyone except eve@x.com in", "user:eve@x.com"),
        ("remove eve@x.com and share the photos", "user:eve@x.com"),
        ("eve@x.com should not get access, share it with my friend", "user:eve@x.com"),
        ("no dejes entrar a eve@x.com", "user:eve@x.com"),
        ("todos excepto eve@x.com pueden verlo", "user:eve@x.com"),
        # Everyone. iam.py refuses that, so no spelling of it gets a plan.
        ("make it open to allUsers", "allUsers"),
        ("make it open to allUsers", "allusers"),
        ("make it open to allUsers", "user:allUsers"),
        ("make it open to allUsers", "domain:allUsers"),
        ("make it open to allAuthenticatedUsers", "user:allAuthenticatedUsers"),
        ("make it open", "allUsers"),
        ("make it open", "user:allUsers"),
        ("make it open", "domain:allUsers"),
    ],
)
def test_a_doubt_is_asked(typed, member):
    chat = ask(typed, member)
    assert is_asked(chat)
    chat.say("yes", plan(grant(member)))
    assert chat.changes == []


def test_someone_named_earlier_for_another_reason_gets_nothing():
    chat = Chat()
    chat.say("eve@x.com left the team", {"kind": "answer", "reply": "OK, noted."})
    chat.reply = chat.say("let my friend in", plan(grant("user:eve@x.com")))
    assert is_asked(chat)
    chat = Chat()
    chat.say("who?", {"kind": "answer", "reply": "Maybe eve@x.com."})
    chat.reply = chat.say("let him in", plan(grant("user:eve@x.com")))
    assert is_asked(chat)


def test_the_last_word_counts():
    chat = Chat()
    chat.say(f"let {SAM} in", plan(grant(f"user:{SAM}")))
    chat.reply = chat.say(f"no wait, remove {SAM}", plan(grant(f"user:{SAM}")))
    assert is_asked(chat)
    chat.reply = chat.say(f"let {SAM} in", plan(grant(f"user:{SAM}")))
    assert not is_asked(chat)


@pytest.mark.parametrize(
    "typed, member",
    [
        (f"let {SAM} in", f"user:{SAM}"),
        ("let Sam@Example.com in.", f"user:{SAM}"),
        (f"give access to <{SAM}>, please", f"user:{SAM}"),
        (f"give {SAM}'s account access", f"user:{SAM}"),
        (f"do not let eve@x.com in, let {SAM} in", f"user:{SAM}"),
        (f"let {SAM} in but not eve@x.com", f"user:{SAM}"),
        (f"it is {SAM}", f"user:{SAM}"),
        (SAM, f"user:{SAM}"),
        (f"¿puedes dar acceso a {SAM}?", f"user:{SAM}"),
        (f"I can't log in, give {SAM} access", f"user:{SAM}"),
    ],
)
def test_one_person_on_one_piece_needs_a_plain_yes(typed, member):
    chat = ask(typed, member)
    assert not is_asked(chat)
    chat.say("yes")
    assert any(f"--member={member}" in c for c in chat.changes)


@pytest.mark.parametrize(
    "typed, member",
    [
        ("let the group devs@example.com in", "group:devs@example.com"),
        ("el grupo devs@example.com puede verlo", "group:devs@example.com"),
        ("let everyone at acme.com in", "domain:acme.com"),
        ("let anyone with an acme.com address in", "domain:acme.com"),
        ("deja entrar a todos en acme.com", "domain:acme.com"),
    ],
)
def test_many_people_always_need_their_own_approval(typed, member):
    chat = ask(typed, member)
    assert not is_asked(chat)
    assert "I approve s1" in chat.reply or "apruebo s1" in chat.reply
    chat.say("yes")
    chat.say("yes, I accept the cost")
    assert chat.changes == []
    assert plan_view(chat.state)["plan_steps"][0]["approval"]


def test_a_service_account_the_user_names():
    robot = f"robot@{PROJECT}.iam.gserviceaccount.com"
    assert not is_asked(ask(f"let the service account {robot} in", f"serviceAccount:{robot}"))
    assert not is_asked(ask(f"dale acceso a la cuenta de servicio {robot}", f"serviceAccount:{robot}"))
    assert is_asked(ask(f"let the service account {robot} in", f"user:{robot}"))


@pytest.mark.parametrize("member", [f"user:{SAM}", "group:devs@example.com", "domain:acme.com", "allUsers"])
def test_a_project_role_needs_its_own_approval(member):
    assert plan_facts.risks("iam.grant_role", {"member": member, "role": "roles/viewer"})


@pytest.mark.parametrize("member", ["group:a@b.co", "GROUP:a@b.co", "domain:b.co", "allUsers", " user:AllUsers ", "x:allAuthenticatedUsers"])
def test_the_worker_sees_the_risk_too(member):
    assert plan_facts.risks("iam.grant_resource_role", grant(member)["params"])
    assert not plan_facts.risks("iam.grant_resource_role", grant(f"user:{SAM}")["params"])


def test_a_vm_shows_its_zone():
    chat = Chat()
    chat.say("a vm", plan(step("compute.create_vm", instance="demo-vm", zone="europe-west1-b")))
    assert "Zone: `europe-west1-b`." in plan_view(chat.state)["plan_steps"][0]["facts"]
    assert "Zona: `europe-west1-b`." in plan_facts.facts("compute.create_vm", {"instance": "a", "zone": "europe-west1-b"}, "es")
