"""The workspace API, after all 41 sample replies have been read and nobody has acted yet."""

import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.google_auth import GoogleLogin
from app.loop import SAVED_ANSWERS
from app.main import create_app
from app.reader import SavedReader
from app.state_machine import Reply, ReplyKind
from scripts.play_customers import answer
from tests.test_replies import SAMPLES, World, after_the_first_reminders  # noqa: F401

PAYMENT, NOT_RECEIVED, RESOLVE, RESUME, CLOSE = (
    "record_payment",
    "not_received",
    "resolve",
    "resume",
    "close",
)
HTML = "<img src=x onerror=alert(1)> <b>Paid</b>"


@pytest.fixture(scope="module")
def after_the_replies(
    tmp_path_factory: pytest.TempPathFactory,
    after_the_first_reminders: Path,  # noqa: F811
) -> Path:
    path = tmp_path_factory.mktemp("replied") / "replied.db"
    shutil.copy(after_the_first_reminders, path)
    world = World(Settings(_env_file=None, database_path=path), SavedReader(SAVED_ANSWERS))
    assert all(answer(world.database, sample) for sample in SAMPLES)
    for _ in range(45):
        world.moment += timedelta(seconds=1)
        world.agent.turn()
    return path


class Page:
    """Uses the API the way the page does. The agent itself is not running."""

    def __init__(self, settings: Settings) -> None:
        self.world = World(settings)
        app = create_app(settings, web_build=Path("none"))
        self.client = TestClient(app, base_url="http://127.0.0.1")

    def get(self, path: str) -> Any:
        response = self.client.get(f"/api/{path}")
        assert response.status_code == 200, response.text
        return response.json()

    def waiting(self) -> dict[str, Any]:
        return {item["invoice_no"]: item for item in self.get("attention")["invoices"]}

    def invoice(self, invoice_no: str) -> Any:
        return next(row for row in self.get("invoices") if row["invoice_no"] == invoice_no)

    def newest(self, invoice_no: str) -> Any:
        return self.get(f"activity?invoice_no={invoice_no}")["entries"][0]

    def act(self, invoice_no: str, action: str, **asked: Any) -> tuple[int, Any]:
        asked = {"seen": self.invoice(invoice_no)["seen"], **asked}
        response = self.client.post(f"/api/invoices/{invoice_no}/{action}", json=asked)
        return response.status_code, response.json()

    def everything(self) -> list[Any]:
        """All that a mistaken action could change."""
        tables = ("invoice", "handoff", "payment", "promise", "activity", "incoming_email")
        return [[tuple(row) for row in self.world.rows(f"SELECT * FROM {t}")] for t in tables]  # noqa: S608


@pytest.fixture
def page(local_settings: Settings, after_the_replies: Path) -> Page:
    shutil.copy(after_the_replies, local_settings.database_path)
    return Page(local_settings)


# What needs attention


def test_every_handover_shows_what_the_brief_asks_for(page: Page) -> None:
    waiting = page.waiting()

    assert len(waiting) == 21
    for item in waiting.values():
        assert item["customer"] and item["amount_inr"] and item["why"] and item["details"]
        assert item["customer_words"]
    kaveri = waiting["INV-104"]
    assert kaveri["why"] == "Says paid"
    assert "HDFCN52026122104471" in kaveri["details"]


def test_each_reason_offers_the_actions_the_brief_allows(page: Page) -> None:
    allowed = {
        "says_paid": [PAYMENT, NOT_RECEIVED],
        "dispute": [RESOLVE, CLOSE, PAYMENT],
        "asked_to_stop": [RESUME, CLOSE, PAYMENT],
        "new_contact": [RESUME, CLOSE, PAYMENT],
    }
    found = {item["reason"]: item["actions"] for item in page.waiting().values()}
    assert found == allowed


def test_a_passed_promise_and_silence_can_be_resumed_or_closed(page: Page) -> None:
    page.act("INV-115", RESUME)  # a new round, in which this customer says nothing
    for _ in range(60):  # long enough for every date to pass and every playbook to run out
        page.world.moment += timedelta(days=5)
        page.world.agent.turn()

    waiting = page.waiting().values()
    assert {"promise_passed", "no_reply", "no_commitment"} <= {item["reason"] for item in waiting}
    for item in waiting:
        if item["reason"] in {"promise_passed", "no_reply", "no_commitment"}:
            assert item["actions"] == [RESUME, CLOSE, PAYMENT]
            assert item["close_needs_note"] is True


def test_it_says_which_other_invoices_wait_for_the_same_decision(page: Page) -> None:
    assert page.waiting()["INV-142"]["also_on_hold"] == []  # INV-143 has a promised date

    page.act("INV-142", RESUME)
    page.world.agent.invoices.apply_reply("INV-101", Reply(ReplyKind.STOP, "Unsubscribe"))

    assert page.waiting()["INV-101"]["also_on_hold"] == ["INV-102"]


# Acting on it


@pytest.mark.parametrize(
    ("invoice_no", "action", "asked", "status", "reason"),
    [
        ("INV-104", NOT_RECEIVED, {}, "chasing", "The payment was not received"),
        ("INV-106", RESOLVE, {"note": "New invoice sent"}, "chasing", "New invoice sent"),
        ("INV-106", CLOSE, {}, "closed", "A person closed the invoice"),
        ("INV-115", RESUME, {}, "chasing", "A person chose to continue"),
        ("INV-115", CLOSE, {"note": "Written off"}, "closed", "Written off"),
    ],
)
def test_each_action_updates_the_list_and_the_activity(
    page: Page, invoice_no: str, action: str, asked: dict[str, str], status: str, reason: str
) -> None:
    assert page.act(invoice_no, action, **asked) == (200, {"status": status})

    assert invoice_no not in page.waiting()
    assert page.invoice(invoice_no)["status"] == status
    entry = page.newest(invoice_no)
    assert (entry["actor"], entry["to_status"]) == ("person", status)
    assert reason in entry["reason"]


def test_a_full_payment(page: Page) -> None:
    owed = page.invoice("INV-104")["outstanding_inr"]
    assert page.act("INV-104", PAYMENT, amount_inr=owed) == (200, {"status": "paid"})

    invoice = page.invoice("INV-104")
    assert (invoice["outstanding_inr"], invoice["actions"], invoice["next"]) == (0, [], "")
    assert "INV-104" not in page.waiting()


def test_a_smaller_payment_needs_an_answer_about_the_rest(page: Page) -> None:
    owed = page.invoice("INV-104")["outstanding_inr"]
    before = page.everything()
    code, answer = page.act("INV-104", PAYMENT, amount_inr=owed - 100)
    assert (code, page.everything()) == (409, before)
    assert "still owed" in answer["detail"]

    done = page.act("INV-104", PAYMENT, amount_inr=owed - 100, settles_in_full=False)
    assert done == (200, {"status": "chasing"})
    assert page.invoice("INV-104")["outstanding_inr"] == 100

    done = page.act("INV-104", PAYMENT, amount_inr=60, settles_in_full=True)
    assert done == (200, {"status": "paid"})
    assert "accepted as full payment (Rs 40 short)" in page.newest("INV-104")["reason"]


@pytest.mark.parametrize("amount", [0, -5, 99_999_999, 10.5, None])
def test_impossible_amounts_are_refused(page: Page, amount: object) -> None:
    before = page.everything()
    code, _ = page.act("INV-104", PAYMENT, amount_inr=amount, settles_in_full=True)
    assert code in {409, 422}
    assert page.everything() == before


@pytest.mark.parametrize("note", [None, "", "   "])
def test_closing_without_a_note_is_refused_where_one_is_needed(
    page: Page, note: str | None
) -> None:
    before = page.everything()
    code, answer = page.act("INV-115", CLOSE, note=note)

    assert (code, answer["detail"]) == (409, "Closing this invoice needs a note")
    assert page.everything() == before


@pytest.mark.parametrize(
    ("invoice_no", "action", "asked"),
    [
        ("INV-104", NOT_RECEIVED, {}),
        ("INV-106", RESOLVE, {}),
        ("INV-115", CLOSE, {"note": "Written off"}),
        ("INV-105", PAYMENT, {"amount_inr": 100, "settles_in_full": False}),  # being chased
        ("INV-106", PAYMENT, {"amount_inr": 100, "settles_in_full": False}),  # stays disputed
    ],
)
def test_the_second_click_changes_nothing(
    page: Page, invoice_no: str, action: str, asked: dict[str, Any]
) -> None:
    seen = page.invoice(invoice_no)["seen"]
    assert page.act(invoice_no, action, seen=seen, **asked)[0] == 200
    after_one = page.everything()

    code, answer = page.act(invoice_no, action, seen=seen, **asked)

    assert (code, page.everything()) == (409, after_one)
    assert "nothing was changed" in answer["detail"]


def test_a_decision_made_before_reading_the_newest_reply_is_refused(page: Page) -> None:
    seen = page.waiting()["INV-106"]["seen"]
    page.world.receive("Sorry, ignore that", thread=page.world.thread("INV-106"))

    assert page.act("INV-106", CLOSE, seen=seen)[0] == 409
    assert page.invoice("INV-106")["status"] == "disputed"


def test_an_unknown_invoice_or_action(page: Page) -> None:
    ask = {"seen": 0, "note": "x"}
    assert page.client.post("/api/invoices/INV-999/close", json=ask).status_code == 409
    assert page.client.post("/api/invoices/INV-104/delete", json=ask).status_code == 404
    seen = page.invoice("INV-101")["seen"]
    answer = page.client.post("/api/invoices/INV-101/close", json={"seen": seen, "note": "x"})
    assert (answer.status_code, page.invoice("INV-101")["status"]) == (409, "promised")


# Replies we could not match


def test_a_person_can_choose_the_invoice_for_a_reply(page: Page) -> None:
    page.world.receive("Paid", sender=page.world.address("INV-101"))
    (reply,) = page.get("attention")["replies"]
    assert (reply["text"], reply["invoices"]) == ("Paid", ["INV-101", "INV-102"])
    assert reply["customer"] == page.invoice("INV-101")["customer"]
    assert reply["why"]
    assert reply["received_at"].startswith(
        "2026-12-21T03:3"
    )  # the agent's time, near 9 am in India

    path = f"/api/replies/{reply['message_id']}/choose_invoice"
    ask = {"invoice_no": "INV-102"}
    assert page.client.post(path, json={"invoice_no": "INV-999"}).status_code == 409
    assert page.client.post(path, json=ask).status_code == 204
    assert page.client.post(path, json=ask).status_code == 409

    assert page.get("attention")["replies"] == []
    entry = page.newest("INV-102")
    assert (entry["actor"], entry["action"]) == ("person", "Matched a reply")


def test_a_person_can_dismiss_a_reply_with_a_note(page: Page) -> None:
    page.world.receive("Happy new year", to="agent@local.test", sender="customers@local.test")
    (reply,) = page.get("attention")["replies"]
    assert len(reply["invoices"]) == 43  # it could be anyone

    path = f"/api/replies/{reply['message_id']}/dismiss"
    assert page.client.post(path, json={"note": " "}).status_code == 409
    assert page.client.post(path, json={"note": "Just a greeting"}).status_code == 204
    assert page.client.post(path, json={"note": "Again"}).status_code == 409

    assert page.get("attention")["replies"] == []
    entry = page.get("activity")["entries"][0]
    assert (entry["reason"], entry["customer_words"]) == ("Just a greeting", "Happy new year")


# All invoices


def test_every_invoice_says_what_happens_next(page: Page) -> None:
    rows = page.get("invoices")
    assert len(rows) == 43
    assert all(row["next"] for row in rows)

    following = {row["invoice_no"]: row["next"] for row in rows}
    name = page.world.agent.playbook.steps[1].name
    assert following["INV-105"] == f"{name}, due 24 December 2026"
    assert following["INV-104"] == "Waiting for a person: Says paid"
    assert following["INV-107"].count(" by ") == 2  # two instalments
    assert following["INV-107"].startswith("Waiting for Rs 20,000 by 25 December 2026 and Rs ")


def test_an_invoice_on_hold_says_so(page: Page) -> None:
    page.world.receive("Hello", thread=page.world.thread("INV-105"))
    assert page.invoice("INV-105")["next"].startswith("On hold")


# Activity


def test_activity_can_be_read_to_the_very_beginning(page: Page) -> None:
    ids: list[int] = []
    path = "activity?limit=100"
    while True:
        answer = page.get(path)
        ids += [entry["id"] for entry in answer["entries"]]
        assert all(entry["reason"] for entry in answer["entries"])
        if answer["older"] is None:
            break
        path = f"activity?limit=100&before={answer['older']}"

    saved = page.world.rows("SELECT id FROM activity ORDER BY id DESC")
    assert ids == [row["id"] for row in saved]
    assert len(ids) > 100

    kinds = {row["action"] for row in page.world.rows("SELECT action FROM activity")}
    assert {"Started chasing", "Matched a reply", "Read reply"} <= kinds
    assert any(kind.startswith("Sent email") for kind in kinds)


def test_activity_for_one_invoice(page: Page) -> None:
    answer = page.get("activity?invoice_no=INV-104")
    entries = answer["entries"]
    assert answer["older"] is None  # there is nothing more to ask for
    assert {entry["invoice_no"] for entry in entries} == {"INV-104"}
    assert entries[-1]["action"] == "Started chasing"


# Safety


def test_customer_text_is_returned_as_plain_data(page: Page) -> None:
    page.world.receive(HTML, sender=page.world.address("INV-101"))
    response = page.client.get("/api/attention")

    assert response.headers["content-type"] == "application/json"
    assert response.json()["replies"][0]["text"] == HTML


def test_a_form_on_another_website_cannot_act(page: Page) -> None:
    seen = page.invoice("INV-104")["seen"]
    before = page.everything()
    # A form can send this without the browser asking us first. Real JSON it cannot.
    for path, body in {
        "invoices/INV-104/not_received": f'{{"seen": {seen}}}',
        "agent": '{"paused": true}',
    }.items():
        response = page.client.post(
            f"/api/{path}", content=body, headers={"content-type": "text/plain"}
        )
        assert response.status_code == 422
    assert page.everything() == before
    assert page.get("agent")["paused"] is False


def test_no_answer_contains_a_secret(gmail_settings: Settings) -> None:
    app = create_app(gmail_settings, web_build=Path("none"))
    login = GoogleLogin(gmail_settings, World(gmail_settings).database)
    login._save("refresh-token-value", "agent@gmail.com")
    client = TestClient(app, base_url="http://127.0.0.1")
    paths = [
        path
        for path, methods in app.openapi()["paths"].items()
        if "get" in methods and not path.endswith(("/connect", "/callback"))  # these go to Google
    ]
    assert {"/api/attention", "/api/invoices", "/api/activity", "/api/gmail"} <= set(paths)

    secrets = ["refresh-token-value", "client-secret"]
    assert gmail_settings.token_encryption_key is not None
    secrets.append(gmail_settings.token_encryption_key.get_secret_value())
    for path in paths:
        answer = client.get(path)
        assert answer.status_code == 200
        assert not any(secret in answer.text for secret in secrets), path


# The agent's controls


def test_the_agent_can_be_paused_and_sped_up(page: Page) -> None:
    changed = page.client.post("/api/agent", json={"paused": True}).json()
    assert (changed["paused"], changed["speed"]) == (True, 1)
    changed = page.client.post("/api/agent", json={"speed": 1440}).json()
    assert (changed["paused"], changed["speed"]) == (True, 1440)
    page.client.post("/api/agent", json={"paused": False})
    assert page.get("agent")["paused"] is False

    for speed in (0, -1, 86_401):
        assert page.client.post("/api/agent", json={"speed": speed}).status_code == 422
