"""The paywall on every Fire-backed route (T-204): 402 when a free allowance is
used up, the use given back when the work fails, nothing changed while
PAYMENTS=off. Fire is always mocked."""

import io
from datetime import timedelta

import pytest

from app.extensions import db
from app.models import Answer, BillingAccount, FreeUse, Session, User
from app.models.base import utcnow
from app.services import billing
from app.services.fire import FireError
from tests.fakes import PLAN
from tests.test_company import web  # noqa: F401  (fixture)
from tests.test_debriefs import ITEMS
from tests.test_decoder import POSTING
from tests.test_reports import finished, retry
from tests.test_work import two_problem_plan


@pytest.fixture()
def on(app):
    app.config["PAYMENTS"] = "on"
    return app


def used(feature: str, user_id: int = 1) -> int:
    row = db.session.get(FreeUse, (user_id, feature))
    return row.used if row else 0


def make_premium(user_id: int = 1) -> None:
    db.session.add(
        BillingAccount(
            user_id=user_id,
            plan="monthly",
            status="active",
            premium_until=utcnow() + timedelta(days=30),
        )
    )
    db.session.commit()


def new_session(client, auth, docs, **extra):
    return client.post(
        "/api/sessions",
        json={**docs, "duration_min": 10, **extra},
        headers=auth,
    )


def paywalled(res, feature: str) -> None:
    assert res.status_code == 402, res.get_json()
    body = res.get_json()
    assert body["code"] == "payment_required"
    assert body["feature"] == feature
    assert body["upgrade_url"] == "/pricing"
    assert "Premium" in body["error"]


# --- interviews -------------------------------------------------------------------


def test_one_free_interview_then_402(on, client, auth, docs, fire):
    assert new_session(client, auth, docs).status_code == 201
    assert used("interview") == 1
    calls = len(fire.calls)
    res = new_session(client, auth, docs)
    paywalled(res, "interview")
    assert res.get_json()["error"] == (
        "You've used your free interview. Upgrade to Premium to keep practicing."
    )
    assert len(fire.calls) == calls  # refused before any Fire call


def test_free_interview_length_limit(on, client, auth, docs, fire):
    res = new_session(client, auth, docs, duration_min=45)
    paywalled(res, "interview")
    assert "up to 30 minutes" in res.get_json()["error"]
    assert fire.calls == [] and used("interview") == 0
    assert new_session(client, auth, docs, duration_min=30).status_code == 201


def test_modes_use_their_own_allowance(on, client, auth, docs):
    pressure = new_session(client, auth, docs, pressure_level=2)
    assert pressure.status_code == 201, pressure.get_json()
    assert used("pressure") == 1 and used("interview") == 0
    paywalled(new_session(client, auth, docs, pressure_level=3), "pressure")
    long = new_session(client, auth, docs, format="panel", duration_min=20)
    paywalled(long, "panel")
    assert "up to 15 minutes" in long.get_json()["error"]
    # Panel with pressure needs both, and pressure is used up: nothing is taken.
    paywalled(
        new_session(client, auth, docs, format="panel", pressure_level=1), "pressure"
    )
    assert used("panel") == 0
    assert new_session(client, auth, docs, format="panel").status_code == 201
    assert used("panel") == 1


def test_failed_planning_gives_the_free_use_back(on, client, auth, docs, fire):
    fire.plan = "not json at all"
    res = new_session(client, auth, docs)
    assert res.status_code >= 500, res.get_json()
    assert used("interview") == 0
    fire.plan = PLAN
    assert new_session(client, auth, docs).status_code == 201


def test_abandoning_an_unstarted_plan_gives_it_back(on, client, auth, docs):
    sid = new_session(client, auth, docs).get_json()["session"]["id"]
    assert used("interview") == 1
    client.post(f"/api/sessions/{sid}/end", headers=auth)
    assert used("interview") == 0
    sid = new_session(client, auth, docs).get_json()["session"]["id"]
    client.delete(f"/api/sessions/{sid}", headers=auth)
    assert used("interview") == 0


def test_a_started_interview_keeps_its_use(on, client, auth, docs):
    sid = new_session(client, auth, docs).get_json()["session"]["id"]
    assert client.post(f"/api/sessions/{sid}/start", headers=auth).status_code == 200
    client.post(f"/api/sessions/{sid}/end", headers=auth)
    assert used("interview") == 1


def test_free_accounts_get_only_the_coding_rounds_they_pick(
    on, client, auth, docs, fire
):
    paywalled(new_session(client, auth, docs, coding_problems=2), "coding")
    fire.plan = two_problem_plan()
    fire.plan["sections"][0]["questions"] = ["Reverse a list."]
    res = new_session(
        client, auth, docs, duration_min=20, coding_problems=1, system_design=0
    )
    assert res.status_code == 201, res.get_json()
    sections = res.get_json()["session"]["plan"]["sections"]
    assert sum(len(s["questions"]) for s in sections if s["module"] == "coding") == 1
    assert used("coding") == 1
    s = db.session.get(Session, res.get_json()["session"]["id"])
    assert s.plan_json["free_uses"] == {"interview": 1, "coding": 1}


def test_plan_decided_rounds_are_none_for_free_accounts(on, client, auth, docs):
    res = new_session(client, auth, docs, duration_min=30)
    assert res.status_code == 201
    sections = res.get_json()["session"]["plan"]["sections"]
    assert not [s for s in sections if s["module"] in ("coding", "system_design")]
    assert used("coding") == 0 and used("system_design") == 0


def test_premium_and_admins_have_no_allowance(on, client, auth, docs, signup):
    make_premium()
    for _ in range(3):
        assert new_session(client, auth, docs, duration_min=45).status_code == 201
    assert used("interview") == 0


def test_payments_off_changes_nothing(client, auth, docs):
    for _ in range(3):
        assert new_session(client, auth, docs, duration_min=45).status_code == 201
    assert db.session.scalar(db.select(db.func.count()).select_from(FreeUse)) == 0


def test_test_mode_only_paywalls_listed_testers(app, client, auth, docs, signup):
    app.config["PAYMENTS"] = "test"
    app.config["PAYMENTS_TEST_EMAILS"] = {"bo@example.com"}
    for _ in range(2):
        assert new_session(client, auth, docs).status_code == 201
    token = signup("bo@example.com", "correct-horse", "Bo").get_json()["access_token"]
    bo = {"Authorization": f"Bearer {token}"}
    paywalled(client.post("/api/lab/chat", json=LAB_CHAT, headers=bo), "lab")


# --- reverse, debrief, retry --------------------------------------------------------


def test_reverse_interview(on, client, auth, docs):
    start = {"jd_id": docs["jd_id"], "duration_min": 10}
    paywalled(
        client.post("/api/reverse", json={**start, "duration_min": 20}, headers=auth),
        "reverse",
    )
    assert client.post("/api/reverse", json=start, headers=auth).status_code == 201
    paywalled(client.post("/api/reverse", json=start, headers=auth), "reverse")


def test_debrief_and_recall(on, client, auth):
    body = {"role": "Backend Engineer", "items": ITEMS}
    assert client.post("/api/debriefs", json=body, headers=auth).status_code == 201
    paywalled(client.post("/api/debriefs", json=body, headers=auth), "debrief")
    from tests.test_transcription import CLIP

    clip = client.post(
        "/api/debriefs/transcribe",
        data={"audio": (io.BytesIO(CLIP), "a.webm", "audio/webm")},
        headers=auth,
        content_type="multipart/form-data",
    )
    paywalled(clip, "debrief")


def test_three_free_retries_and_a_failed_one_is_given_back(
    on, client, auth, docs, fire
):
    sid = new_session(client, auth, docs).get_json()["session"]["id"]
    finished(client, auth, fire, sid)
    qid = Answer.query.first().question_id
    fire.scores = [FireError("The AI service is busy", 429)]
    assert retry(client, auth, sid, qid).status_code == 429
    assert used("retry") == 0
    for _ in range(3):
        assert retry(client, auth, sid, qid).status_code == 201
    paywalled(retry(client, auth, sid, qid), "retry")


# --- extras ---------------------------------------------------------------------------


def test_gap_analysis_is_free_once_and_a_cached_one_stays_free(on, client, auth, docs):
    url = f"/api/documents/{docs['jd_id']}/gaps"
    body = {"resume_id": docs["resume_id"]}
    assert client.post(url, json=body, headers=auth).status_code == 200
    assert client.post(url, json=body, headers=auth).status_code == 200  # cached
    assert used("gap_analysis") == 1
    other = client.post(
        "/api/documents",
        json={
            "kind": "resume",
            "text": "Bo Smith. Data analyst. Built SQL dashboards and Python reports at Initech for five years.",
        },
        headers=auth,
    ).get_json()["document"]["id"]
    paywalled(client.post(url, json={"resume_id": other}, headers=auth), "gap_analysis")


def test_failed_extra_gives_the_use_back(on, client, auth, docs, monkeypatch):
    from app.services import gaps

    def busy(*a, **k):
        raise FireError("The AI service is busy", 503)

    monkeypatch.setattr(gaps, "chat_json", busy)
    url = f"/api/documents/{docs['jd_id']}/gaps"
    res = client.post(url, json={"resume_id": docs["resume_id"]}, headers=auth)
    assert res.status_code == 503
    assert used("gap_analysis") == 0


def test_company_research_once_and_a_cached_one_stays_free(on, client, auth, fire, web):
    from tests.test_company import PAGE, research

    pages, _ = web
    pages["https://acme.example"] = PAGE
    pages["https://other.example"] = PAGE
    assert research(client, auth).status_code == 200
    assert research(client, auth, url="https://acme.example/").status_code == 200
    assert used("company_research") == 1
    paywalled(research(client, auth, url="other.example"), "company_research")


def test_questions_to_ask_once(on, client, auth, docs):
    url = f"/api/documents/{docs['jd_id']}/questions-to-ask"
    assert client.post(url, headers=auth).status_code == 200
    assert client.post(url, headers=auth).status_code == 200  # kept
    assert used("questions_to_ask") == 1


def test_thank_you_and_cheat_sheet_once_each(on, client, auth, docs, fire):
    from tests.test_reports import build

    sids = []
    make_premium()
    for _ in range(2):
        sid = new_session(client, auth, docs).get_json()["session"]["id"]
        finished(client, auth, fire, sid)
        build(client, auth, sid)
        sids.append(sid)
    db.session.delete(db.session.get(BillingAccount, 1))
    db.session.commit()
    for sid in sids[:1]:
        assert (
            client.get(f"/api/sessions/{sid}/cheatsheet", headers=auth).status_code
            == 200
        )
        assert (
            client.get(f"/api/sessions/{sid}/cheatsheet", headers=auth).status_code
            == 200
        )
        assert (
            client.post(f"/api/sessions/{sid}/thank-you", headers=auth).status_code
            == 200
        )
    assert used("cheat_sheet") == 1 and used("thank_you") == 1
    paywalled(
        client.get(f"/api/sessions/{sids[1]}/cheatsheet", headers=auth), "cheat_sheet"
    )
    paywalled(
        client.post(f"/api/sessions/{sids[1]}/thank-you", headers=auth), "thank_you"
    )


def test_three_free_decodes(on, client, auth, fire):
    def jd(i):
        return f"Posting {i}. " + POSTING

    for i in range(3):
        res = client.post("/api/decoder", json={"text": jd(i)}, headers=auth)
        assert res.status_code == 200, res.get_json()
    paywalled(
        client.post("/api/decoder", json={"text": jd(9)}, headers=auth),
        "decoder",
    )
    # A posting decoded before is free.
    assert (
        client.post("/api/decoder", json={"text": jd(0)}, headers=auth).status_code
        == 200
    )


LAB_CHAT = {"messages": [{"role": "user", "content": "Help me prepare."}]}


def test_chat_lab_is_premium_only(on, client, auth, fire):
    calls = len(fire.calls)
    paywalled(client.post("/api/lab/chat", json=LAB_CHAT, headers=auth), "lab")
    assert len(fire.calls) == calls
    make_premium()
    assert client.post("/api/lab/chat", json=LAB_CHAT, headers=auth).status_code == 200


# --- budget ---------------------------------------------------------------------------


def test_budget_still_stops_free_users_but_not_premium(on, app, client, auth, docs):
    from app.services.limits import record_fire_call

    record_fire_call(None, 5.0)  # a signed-out visitor spent the month's budget
    res = new_session(client, auth, docs)
    assert res.status_code == 429 and "budget" in res.get_json()["error"]
    assert used("interview") == 0
    make_premium()
    assert new_session(client, auth, docs).status_code == 201
    assert db.session.get(User, 1) is not None
    assert billing.budget_exempt(db.session.get(User, 1))


def test_admin_page_shows_premium_spend_apart(on, app, auth):
    from app.services.admin import usage
    from app.services.limits import record_fire_call

    make_premium()
    record_fire_call(1, 0.4)
    record_fire_call(None, 0.1)
    out = usage()
    assert out["month_spend_usd"] == pytest.approx(0.1)
    assert out["premium_spend_usd"] == pytest.approx(0.4)
