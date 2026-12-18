"""The model-writing path, with a fake model: invented facts are caught and never reach the user."""

from langchain_core.language_models.fake_chat_models import FakeListChatModel

from chartwise.agent import Nora


def ask_with(store, raman, replies):
    model = FakeListChatModel(responses=replies)
    seen = []
    orig = model.invoke

    def spy(messages, *a, **k):
        seen.append(messages)
        return orig(messages, *a, **k)

    object.__setattr__(model, "invoke", spy)
    r = Nora(store, (model, "fake:test")).ask(raman, "What allergies does James Esposito have?")
    return r, seen


def test_good_rewording_is_used(store, raman):
    base = Nora(store).ask(raman, "What allergies does James Esposito have?")
    reply = base.answer.replace("is allergic to:", "has these recorded allergies:")
    r, seen = ask_with(store, raman, [reply])
    assert r.mode == "llm:fake:test" and r.answer == reply and r.verified


def test_invented_facts_fall_back_to_the_record(store, raman):
    bad = "James is allergic to penicillin [1] and takes metformin 500 mg daily [1]."
    r, seen = ask_with(store, raman, [bad, bad, bad])
    assert "metformin" not in r.answer  # the invented medicine never reaches the user
    assert "offline" in r.mode and len(seen) == 3  # first try + two repairs, then the cited record answer


def test_model_never_sees_identifiers(store, raman):
    patient = store.patient("P001")
    _, seen = ask_with(store, raman, ["NOT_IN_RECORD"])
    sent = " ".join(str(m.content) for m in seen[0])
    for ident in (patient["name"], patient["name"].split()[-1], patient["mrn"]):
        assert ident not in sent
    assert "[PATIENT]" in sent
