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
    asked = any(q in chat.reply for q in ("Who should get access?", "What is their email address?", "¿Quién debe tener acceso?", "¿Cuál es su dirección de correo?"))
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
def test_one_person_must_be_named(typed, member):
    chat = ask(typed, member)
    assert not is_asked(chat)
    for vague in ("yes", "yes, I approve all", "yes, I approve s1", "yes, I accept the cost", "yes, I approve eve@x.com"):
        chat.say(vague)
        assert chat.changes == [], vague
    chat.say(plan_view(chat.state)["agree_text"])
    assert any(f"--member={member}" in c for c in chat.changes)


# The reviewer's sentences. None of them asks to let eve in, and the checks on words let them all through.
TAKE_AWAY = [
    "share with sam@x.com (previously eve@x.com)", "replace eve@x.com with sam@x.com", "send the receipt to eve@x.com and let my friend in",
    "my email is eve@x.com, let my friend see the photos", "contact eve@x.com for access problems", "eve@x.com should lose access",
    "eve@x.com is the attacker who can read my files, fix it", "quítale el acceso a eve@x.com", "que eve@x.com deje de ver las fotos",
    "notify eve@x.com when a file is added", "can eve@x.com see my photos?", "why does eve@x.com have access?",
    "the group photo goes to eve@x.com, let her in", "eve@x.com should only be blocked", "restrict eve@x.com to nothing",
    "make the app use eve@x.com as the from address",
]


@pytest.mark.parametrize("text", TAKE_AWAY)
def test_a_plain_yes_never_lets_anyone_in(text):
    chat = ask(text, f"{'group' if 'group' in text else 'user'}:eve@x.com")
    for word in ("yes", "sí", "yes, I approve everything", "ok go ahead", "yes, I approve s1"):
        chat.say(word, plan(grant("user:eve@x.com")))
        assert chat.changes == []


def test_the_approval_names_them_in_both_languages():
    chat = ask(f"let {SAM} in", f"user:{SAM}")
    view = plan_view(chat.state)
    assert view["agree_text"] == f"yes, I approve {SAM}" and f"**yes, I approve {SAM}**" in chat.reply
    assert view["plan_steps"][0]["grant"] == {"who": SAM, "text": f"Give `{SAM}` permission to see and download the files in the bucket `demo-photos`"}
    chat = ask(f"¿puedes dar acceso a {SAM}?", f"user:{SAM}")
    view = plan_view(chat.state)
    assert view["agree_text"] == f"sí, apruebo {SAM}"
    assert view["plan_steps"][0]["grant"]["text"] == f"Dar a `{SAM}` permiso para ver y descargar los archivos de el depósito `demo-photos`".replace("de el", "del")
    chat.say("sí")
    assert chat.changes == []
    chat.say(view["agree_text"])
    assert any(f"--member=user:{SAM}" in c for c in chat.changes)


def grants(chat: Chat) -> list[list[str]]:
    return [c for c in chat.changes if "add-iam-policy-binding" in c]


def two(first: str, second: str, resource: str = "demo-photos"):
    return plan(grant(first), {**grant(second), "id": "s2", "params": {**grant(second)["params"], "resource": resource}})


def test_each_person_is_named():
    chat = Chat()
    chat.say("let sam@x.com and ana@x.com in", two("user:sam@x.com", "user:ana@x.com"))
    chat.say("yes, I approve sam@x.com")
    chat.say("yes, I approve sam@x.com and s2")
    assert chat.changes == []
    assert plan_view(chat.state)["agree_text"] == "yes, I approve sam@x.com and ana@x.com"
    chat.say("Yes, I approve ana@x.com, sam@x.com.")
    assert len(grants(chat)) == 2


def test_two_grants_to_one_person_are_two_approvals():
    chat = Chat()
    chat.say("let sam@x.com in both", two("user:sam@x.com", "user:sam@x.com", "demo-cats"))
    chat.say("yes, I approve sam@x.com")
    chat.say("yes, I approve sam@x.com and all")
    assert chat.changes == []
    words = plan_view(chat.state)["agree_text"]
    assert words == "yes, I approve s1 and s2 and sam@x.com"
    chat.say(words)
    assert len(grants(chat)) == 2


@pytest.mark.parametrize("wrote", [
    "yes, I approve sám@example.com", "yes, I approve sаm@example.com", "yes, I approve xsam@example.com",
    "yes, I approve sam@example.com.br", "yes, I approve sam", "yes, I approve example.com", "yes, I don't approve sam@example.com",
    "I approve sam@example.com but not now",
])
def test_nearly_the_same_name_is_not_the_name(wrote):
    chat = ask(f"let {SAM} in", f"user:{SAM}")
    chat.say(wrote, {"kind": "answer", "reply": "Hm?"})
    assert chat.changes == []


def test_the_account_made_in_this_plan_needs_no_name():
    own = f"serviceAccount:demo-app@{PROJECT}.iam.gserviceaccount.com"
    make = step("iam.create_sa", account_id="demo-app", display_name="App")
    chat = Chat()
    chat.say("an account for my app", plan(make, {**grant(own), "id": "s2"}))
    assert plan_view(chat.state)["agree_text"] == "yes"
    assert plan_view(chat.state)["plan_steps"][1]["grant"] is None
    chat.say("yes")
    assert any(f"--member={own}" in c for c in chat.changes)


def test_the_same_account_name_in_another_project_is_someone_else():
    other = "serviceAccount:demo-app@other-project.iam.gserviceaccount.com"
    make = step("iam.create_sa", account_id="demo-app", display_name="App")
    chat = Chat()
    chat.say(f"an account for my app, and let the service account {other.partition(':')[2]} in", plan(make, {**grant(other), "id": "s2"}))
    chat.say("yes")
    assert chat.changes == []


def test_the_worker_stops_a_grant_nobody_approved():
    from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan
    from orchestrator_core.testing import fake_runner

    raw = {"project": PROJECT, "region": "us-central1", "name_prefix": "demo", "create_resources": True, "steps": [grant(f"user:{SAM}")]}
    with fake_runner() as cloud:
        summary = execute_plan(raw)
        assert summary["results"][0]["status"] == "needs_approval" and not any("add-iam-policy-binding" in c for c in cloud.commands)
        execute_plan(raw, approved=["s1"])
        assert any("add-iam-policy-binding" in c for c in cloud.commands)


def test_the_longest_list_of_addresses_can_still_be_agreed_to():
    people = [f"{'x' * 60}{i}@example.com" for i in range(20)]
    steps = [{**grant(f"user:{who}"), "id": f"s{i + 1}"} for i, who in enumerate(people)]
    chat = Chat()
    chat.say(". ".join(f"let {who} in" for who in people), plan(*steps))
    chat.say(plan_view(chat.state)["agree_text"])
    assert len(grants(chat)) == 20


def test_naming_someone_with_no_plan_builds_nothing():
    chat = Chat()
    assert "There's no plan waiting" in chat.say(f"yes, I approve {SAM}")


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
    who = member.partition(":")[2]
    assert f"I approve {who}" in chat.reply or f"apruebo {who}" in chat.reply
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
