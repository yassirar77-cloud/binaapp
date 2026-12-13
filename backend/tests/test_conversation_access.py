"""A customer's chat belongs to the browser that started it.

Customers chat from published pages without an account. The browser that
starts a conversation is handed a pass for it and shows that pass
afterwards:

  1. A pass opens one conversation, expires on its own, and is renewed
     for a browser that keeps using the chat.
  2. Every way of starting a conversation hands out a pass, and starting
     conversations is paced.
  3. With ``CHAT_PASS_REQUIRED`` on, reading or writing as the customer
     needs the pass; the restaurant and its riders use their logins. A
     phone number alone starts a new conversation.
  4. With it off, pages and browsers from before passes existed carry on
     as they did.
  5. Published pages get the helper that keeps and shows the pass at
     serve time, so they do not have to be published again.
"""
# ruff: noqa: F811 — the db/api fixtures are shared with test_customer_rider_access

import io
import os
import time
import uuid

import pytest
from PIL import Image

from app.api.v1.endpoints import chat as chat_ep
from app.core import scoped_access
from app.middleware import subdomain
from app.services import chat_roles
from tests.test_customer_rider_access import (  # noqa: F401 — fixtures
    CONVERSATION_ID,
    OTHER_ADDRESS,
    OTHER_OWNER,
    OTHER_RIDER,
    OTHER_WEBSITE_ID,
    OWNER,
    OWNER_ID,
    PHONE,
    RIDER,
    WEBSITE_ID,
    api,
    db,
    shared,
)

SECOND_CONVERSATION_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
DAY = 86400


def _pass(conversation_id=CONVERSATION_ID, **kwargs):
    return scoped_access.issue_conversation_pass(conversation_id, **kwargs)


def _with_pass(*conversation_ids):
    return {"Authorization": "Conversation " + ",".join(_pass(c) for c in (conversation_ids or (CONVERSATION_ID,)))}


@pytest.fixture(autouse=True)
def _fresh_limits(monkeypatch):
    monkeypatch.delenv("CHAT_PASS_REQUIRED", raising=False)
    for limit in (chat_ep.conversation_start_limit, chat_ep.conversation_start_daily_limit,
                  chat_ep.conversation_start_address_limit, chat_ep.conversation_start_address_daily_limit,
                  chat_ep.conversation_resume_limit, chat_ep.conversation_resume_daily_limit,
                  chat_ep.conversation_resume_address_limit, chat_ep.conversation_resume_address_daily_limit,
                  chat_ep.chat_upload_limit, chat_ep.chat_upload_daily_limit,
                  chat_ep.chat_upload_address_limit, chat_ep.chat_upload_address_daily_limit):
        limit.reset()
    chat_ep.manager.active_connections.clear()
    yield
    chat_ep.manager.active_connections.clear()


@pytest.fixture
def required(monkeypatch):
    monkeypatch.setenv("CHAT_PASS_REQUIRED", "true")


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 30, 30)).save(out, format="PNG")
    return out.getvalue()


# ---------------------------------------------------------------------------
# 1. The pass itself
# ---------------------------------------------------------------------------

class TestConversationPass:
    def test_a_pass_opens_its_own_conversation_only(self):
        token = _pass()
        assert scoped_access.holds_conversation_pass(token, CONVERSATION_ID)
        assert scoped_access.holds_conversation_pass([token], CONVERSATION_ID.upper())
        assert not scoped_access.holds_conversation_pass(token, SECOND_CONVERSATION_ID)

    def test_any_one_of_several_passes_is_enough(self):
        sent = f"{_pass(SECOND_CONVERSATION_ID)},{_pass()}"
        assert scoped_access.holds_conversation_pass(sent, CONVERSATION_ID)
        assert scoped_access.holds_conversation_pass(sent, SECOND_CONVERSATION_ID)

    def test_it_expires(self):
        now = time.time()
        token = _pass(now=now)
        assert scoped_access.holds_conversation_pass(token, CONVERSATION_ID, now=now + 29 * DAY)
        assert not scoped_access.holds_conversation_pass(token, CONVERSATION_ID, now=now + 31 * DAY)

    def test_a_changed_pass_is_refused(self):
        prefix, expires, signature = _pass().split(".")
        later = f"{prefix}.{int(expires) + 999999}.{signature}"
        flipped = f"{prefix}.{expires}.{signature[:-2]}{'AA' if not signature.endswith('AA') else 'BB'}"
        for token in (later, flipped, f"v2.{expires}.{signature}", f"{prefix}.{expires}"):
            assert not scoped_access.holds_conversation_pass(token, CONVERSATION_ID)

    @pytest.mark.parametrize("junk", [None, "", 0, 12, {}, {"a": 1}, [None, 3, {}], "x" * 5000, "a.b.c", "..", "v1.x.y",
                                      ["v1.99999999999." + "A" * 43] * 50])
    def test_junk_is_never_a_pass_and_never_an_error(self, junk):
        assert scoped_access.holds_conversation_pass(junk, CONVERSATION_ID) is False
        assert scoped_access.renewed_conversation_pass(junk, CONVERSATION_ID) is None

    def test_only_a_few_passes_are_looked_at(self):
        assert len(scoped_access.as_passes(",".join(["x"] * 40))) == scoped_access.MAX_PASSES_PER_REQUEST

    def test_a_pass_is_renewed_in_the_second_half_of_its_life(self):
        now = time.time()
        token = _pass(now=now)
        assert scoped_access.renewed_conversation_pass(token, CONVERSATION_ID, now=now + 5 * DAY) is None
        renewed = scoped_access.renewed_conversation_pass(token, CONVERSATION_ID, now=now + 20 * DAY)
        assert renewed and scoped_access.holds_conversation_pass(renewed, CONVERSATION_ID, now=now + 45 * DAY)
        assert scoped_access.renewed_conversation_pass(token, CONVERSATION_ID, now=now + 31 * DAY) is None
        assert scoped_access.renewed_conversation_pass(token, SECOND_CONVERSATION_ID, now=now + 20 * DAY) is None

    def test_reading_the_header(self):
        token = _pass()
        assert scoped_access.passes_from_authorization(f"Conversation {token}") == [token]
        assert scoped_access.passes_from_authorization(f"conversation {token}, {token}") == [token, token]
        for other in (None, "", f"Bearer {token}", f"Customer {token}", token, "Conversation"):
            assert scoped_access.passes_from_authorization(other) == []

    def test_a_customer_proof_is_not_a_conversation_pass(self):
        proof = scoped_access.issue_customer_proof(WEBSITE_ID, PHONE, "Aisyah", "12 Jalan Mawar")
        assert not scoped_access.holds_conversation_pass(proof, CONVERSATION_ID)


# ---------------------------------------------------------------------------
# 2. Starting a conversation
# ---------------------------------------------------------------------------

def _start(api, headers=None, **overrides):
    body = {"website_id": WEBSITE_ID, "customer_name": "Aisyah", "customer_phone": "0111111111"}
    body.update(overrides)
    return api.post("/api/v1/chat/conversations/create", json=body, headers=headers or {})


def _open_by_phone(api, headers=None, **overrides):
    body = {"website_id": WEBSITE_ID, "customer_name": "Aisyah", "customer_phone": PHONE}
    body.update(overrides)
    return api.post("/api/v1/chat/conversations", json=body, headers=headers or {})


class TestStartingAConversation:
    def test_the_widget_route_hands_out_a_pass(self, api, db):
        body = _start(api).json()
        assert body["status"] == "created"
        assert scoped_access.holds_conversation_pass(body["conversation_token"], body["conversation_id"])

    def test_the_phone_route_hands_out_a_pass_for_a_new_conversation(self, api, db):
        body = _open_by_phone(api, customer_phone="0122222222").json()
        assert body["success"] and body["conversation_id"] == body["id"] != CONVERSATION_ID
        assert body["customer_id"] == "customer_0122222222"
        assert scoped_access.holds_conversation_pass(body["conversation_token"], body["conversation_id"])

    def test_the_older_route_hands_out_a_pass(self, api, db):
        body = api.post("/api/chat/conversations", json={
            "website_id": WEBSITE_ID, "customer_name": "Aisyah", "customer_phone": "0133333333"}).json()
        assert body["success"]
        assert scoped_access.holds_conversation_pass(body["conversation_token"], body["conversation_id"])

    def test_a_reply_carries_ids_not_the_stored_record(self, api, db):
        db.tables["chat_conversations"][0].update(customer_name="Aisyah binti Ali", customer_id="customer_x")
        body = _open_by_phone(api).json()
        assert body["conversation_id"] == CONVERSATION_ID
        assert set(body) <= {"success", "conversation_id", "id", "customer_id", "website_id", "status",
                             "conversation_token"}

    def test_starting_many_conversations_is_slowed_down(self, api, db):
        codes = [_start(api, customer_phone=f"01{n:08d}").status_code for n in range(22)]
        assert codes[:20] == [200] * 20 and codes[20:] == [429, 429]

    def test_the_other_routes_share_that_pace(self, api, db):
        for n in range(20):
            assert _start(api, customer_phone=f"01{n:08d}").status_code == 200
        assert _open_by_phone(api, customer_phone="0199999999").status_code == 429
        assert api.post("/api/chat/conversations", json={
            "website_id": WEBSITE_ID, "customer_name": "A", "customer_phone": "0188888888"}).status_code == 429

    def test_visitors_of_another_restaurant_behind_the_same_address_are_not_affected(self, shared, db):
        cap = chat_ep.conversation_start_limit.cap
        assert [_start(shared, customer_phone=f"01{n:08d}").status_code for n in range(cap)] == [200] * cap
        assert _start(shared, customer_phone="0199999999").status_code == 429
        assert _start(shared, website_id=OTHER_WEBSITE_ID, customer_phone="0199999999").status_code == 200
        assert _open_by_phone(shared, website_id=OTHER_WEBSITE_ID, customer_phone="0188888888").status_code == 200
        assert shared.post("/api/chat/conversations", json={
            "website_id": OTHER_WEBSITE_ID, "customer_name": "A", "customer_phone": "0177777777"}).status_code == 200

    def test_one_address_still_has_a_ceiling_across_restaurants(self, shared, db):
        ceiling = chat_ep.conversation_start_address_limit.cap
        per_site = chat_ep.conversation_start_limit.cap
        sites = [str(uuid.uuid4()) for _ in range(ceiling // per_site + 1)]
        for site in sites:
            db.tables["websites"].append({"id": site, "user_id": OWNER_ID, "business_name": "Kedai"})
        codes = [_start(shared, website_id=sites[n // per_site], customer_phone=f"01{n:08d}").status_code
                 for n in range(ceiling + 1)]
        assert codes[:-1] == [200] * ceiling and codes[-1] == 429
        assert _start(shared, OTHER_ADDRESS, website_id=sites[-1], customer_phone="0166666666").status_code == 200

    def test_naming_restaurants_that_do_not_exist_earns_no_extra_allowance(self, shared, db):
        ceiling = chat_ep.conversation_start_address_limit.cap
        codes = [_start(shared, website_id=str(uuid.uuid4())).status_code for _ in range(ceiling + 1)]
        assert codes[:-1] == [404] * ceiling and codes[-1] == 429
        assert len(db.tables["chat_conversations"]) == 1

    def test_an_unknown_restaurant_gets_no_conversation(self, api, db):
        assert _open_by_phone(api, website_id=str(uuid.uuid4()), customer_phone="0144444444").status_code == 404
        assert _open_by_phone(api, website_id="not-an-id", customer_phone="0144444444").status_code == 400
        assert _start(api, website_id=str(uuid.uuid4())).status_code == 404
        assert len(db.tables["chat_conversations"]) == 1


# ---------------------------------------------------------------------------
# 3. Coming back by phone number
# ---------------------------------------------------------------------------

class TestComingBackByPhone:
    def test_the_pass_holder_carries_on_in_the_same_conversation(self, api, db, required):
        body = _open_by_phone(api, _with_pass()).json()
        assert body["conversation_id"] == CONVERSATION_ID
        assert len(db.tables["chat_conversations"]) == 1

    def test_without_the_pass_a_new_conversation_is_started(self, api, db, required):
        body = _open_by_phone(api).json()
        assert body["success"] and body["conversation_id"] != CONVERSATION_ID
        assert scoped_access.holds_conversation_pass(body["conversation_token"], body["conversation_id"])
        assert not scoped_access.holds_conversation_pass(body["conversation_token"], CONVERSATION_ID)
        assert len(db.tables["chat_conversations"]) == 2

    def test_a_pass_for_some_other_conversation_does_not_help(self, api, db, required):
        body = _open_by_phone(api, _with_pass(SECOND_CONVERSATION_ID)).json()
        assert body["conversation_id"] != CONVERSATION_ID

    def test_the_new_conversation_is_then_the_one_this_browser_returns_to(self, api, db, required):
        first = _open_by_phone(api).json()
        again = _open_by_phone(api, {"Authorization": f"Conversation {first['conversation_token']}"}).json()
        assert again["conversation_id"] == first["conversation_id"]
        assert len(db.tables["chat_conversations"]) == 2

    def test_a_pass_about_to_run_out_is_renewed_on_return(self, api, db, required):
        old = _pass(now=time.time() - 20 * DAY)
        body = _open_by_phone(api, {"Authorization": f"Conversation {old}"}).json()
        assert body["conversation_id"] == CONVERSATION_ID
        assert body["conversation_token"] != old
        assert scoped_access.holds_conversation_pass(body["conversation_token"], CONVERSATION_ID)

    def test_before_passes_are_required_the_number_still_finds_its_conversation(self, api, db):
        body = _open_by_phone(api).json()
        assert body["conversation_id"] == CONVERSATION_ID and "conversation_token" not in body
        assert len(db.tables["chat_conversations"]) == 1

    def test_before_passes_are_required_walking_through_numbers_is_slowed_down(self, api, db):
        for n in range(8):
            db.tables["chat_conversations"].append({
                "id": str(uuid.uuid4()), "website_id": WEBSITE_ID, "customer_phone": f"017000000{n}",
                "status": "active"})
        codes = [_open_by_phone(api, customer_phone=f"017000000{n}").status_code for n in range(7)]
        assert codes == [200] * 5 + [429] * 2
        # The same number again is never slowed down.
        assert [_open_by_phone(api, customer_phone="0170000000").status_code for _ in range(10)] == [200] * 10

    def _returning_customers(self, db, website_id, prefix, count):
        phones = [f"{prefix}{n:04d}" for n in range(count)]
        for phone in phones:
            db.tables["chat_conversations"].append({
                "id": str(uuid.uuid4()), "website_id": website_id, "customer_phone": phone, "status": "active"})
        return phones

    def test_returning_customers_of_two_restaurants_behind_one_address(self, shared, db):
        cap = chat_ep.conversation_resume_limit.cap
        here = self._returning_customers(db, WEBSITE_ID, "017100", cap + 1)
        there = self._returning_customers(db, OTHER_WEBSITE_ID, "017200", cap)
        assert [_open_by_phone(shared, customer_phone=p).status_code for p in here] == [200] * cap + [429]
        # The other restaurant's customers still get back in, and no
        # second conversation is opened for them.
        before = len(db.tables["chat_conversations"])
        assert [_open_by_phone(shared, website_id=OTHER_WEBSITE_ID, customer_phone=p).status_code
                for p in there] == [200] * cap
        assert len(db.tables["chat_conversations"]) == before

    def test_walking_through_numbers_across_restaurants_meets_the_address_ceiling(self, shared, db):
        ceiling = chat_ep.conversation_resume_address_limit.cap
        per_site = chat_ep.conversation_resume_limit.cap
        sites = [str(uuid.uuid4()) for _ in range(ceiling // per_site + 1)]
        tries = []
        for i, site in enumerate(sites):
            db.tables["websites"].append({"id": site, "user_id": OWNER_ID})
            tries += [(site, p) for p in self._returning_customers(db, site, f"0173{i:02d}", per_site)]
        codes = [_open_by_phone(shared, website_id=site, customer_phone=p).status_code
                 for site, p in tries[:ceiling + 1]]
        assert codes[:-1] == [200] * ceiling and codes[-1] == 429
        # Another address is not affected.
        site, phone = tries[ceiling]
        assert _open_by_phone(shared, OTHER_ADDRESS, website_id=site, customer_phone=phone).status_code == 200


# ---------------------------------------------------------------------------
# 4. Reading
# ---------------------------------------------------------------------------

READS = [
    "/api/v1/chat/conversations/{id}",
    "/api/v1/chat/conversations/{id}/messages",
    "/api/chat/conversations/{id}",
]


def _read(api, route, headers=None, conversation_id=CONVERSATION_ID):
    return api.get(route.format(id=conversation_id), headers=headers or {})


@pytest.fixture
def chatted(db):
    db.tables.setdefault("chat_messages", []).append({
        "id": str(uuid.uuid4()), "conversation_id": CONVERSATION_ID, "sender_type": "customer",
        "message_text": "Alamat saya 12 Jalan Mawar", "message_type": "text", "is_read": False,
        "created_at": "2026-12-01T10:00:00+00:00"})
    return db


@pytest.mark.parametrize("route", READS)
class TestReading:
    def test_the_pass_holder_reads_the_conversation(self, api, chatted, required, route):
        res = _read(api, route, _with_pass())
        assert res.status_code == 200 and "12 Jalan Mawar" in res.text

    def test_without_a_pass_there_is_nothing_to_read(self, api, chatted, required, route):
        res = _read(api, route)
        assert res.status_code == 404 and "Jalan Mawar" not in res.text

    def test_the_answer_is_the_same_as_for_a_conversation_that_does_not_exist(self, api, chatted, required, route):
        refused = _read(api, route)
        unknown = _read(api, route, conversation_id=str(uuid.uuid4()))
        assert (refused.status_code, refused.json()) == (unknown.status_code, unknown.json())

    @pytest.mark.parametrize("headers", [
        {"Authorization": "Conversation " + "v1.99999999999." + "A" * 43},
        {"Authorization": "Conversation "},
        {"Authorization": "Bearer not.a.token"},
        {"Authorization": "Customer c1.1.a.b"},
    ])
    def test_a_made_up_pass_or_login_reads_nothing(self, api, chatted, required, route, headers):
        assert _read(api, route, headers).status_code == 404

    def test_a_pass_for_another_conversation_reads_nothing(self, api, chatted, required, route):
        assert _read(api, route, _with_pass(SECOND_CONVERSATION_ID)).status_code == 404

    def test_the_restaurant_reads_its_own_conversations_with_its_login(self, api, chatted, required, route):
        assert _read(api, route, OWNER).status_code == 200
        assert _read(api, route, RIDER).status_code == 200

    def test_another_restaurant_or_its_rider_reads_nothing(self, api, chatted, required, route):
        assert _read(api, route, OTHER_OWNER).status_code == 404
        assert _read(api, route, OTHER_RIDER).status_code == 404

    def test_before_passes_are_required_reading_works_as_it_did(self, api, chatted, route):
        assert _read(api, route).status_code == 200
        assert _read(api, route, OWNER).status_code == 200
        assert _read(api, route, conversation_id=str(uuid.uuid4())).status_code == 404
        assert _read(api, route, conversation_id="not-an-id").status_code == 404


class TestRenewalWhileReading:
    def test_a_fresh_pass_is_not_replaced(self, api, chatted, required):
        body = _read(api, READS[0], _with_pass()).json()
        assert "conversation_token" not in body

    def test_an_ageing_pass_is_replaced(self, api, chatted, required):
        old = _pass(now=time.time() - 20 * DAY)
        body = _read(api, READS[0], {"Authorization": f"Conversation {old}"}).json()
        assert body["conversation_id"] == CONVERSATION_ID
        assert scoped_access.holds_conversation_pass(body["conversation_token"], CONVERSATION_ID)

    def test_a_login_is_never_handed_a_pass(self, api, chatted, required):
        assert "conversation_token" not in _read(api, READS[0], OWNER).json()


# ---------------------------------------------------------------------------
# 5. Writing as the customer
# ---------------------------------------------------------------------------

def _send(api, headers=None, **overrides):
    body = {"conversation_id": CONVERSATION_ID, "sender_type": "customer", "sender_id": "customer_1",
            "message_text": "Hai"}
    body.update(overrides)
    return api.post("/api/v1/chat/messages/send", json=body, headers=headers or {})


class TestWritingAsTheCustomer:
    def test_the_pass_holder_sends_a_message(self, api, db, required):
        assert _send(api, _with_pass()).status_code == 200
        assert [(m["sender_type"], m["message_text"]) for m in db.messages()] == [("customer", "Hai")]

    def test_without_a_pass_nothing_is_sent(self, api, db, required):
        assert _send(api).status_code == 404
        assert _send(api, _with_pass(SECOND_CONVERSATION_ID)).status_code == 404
        assert _send(api, OTHER_OWNER).status_code == 404
        assert db.messages() == []

    def test_the_simple_and_older_routes_follow_the_same_rule(self, api, db, required):
        simple = {"conversation_id": CONVERSATION_ID, "sender_type": "customer", "message_text": "Hai"}
        assert api.post("/api/v1/chat/messages", json=simple).status_code == 404
        older = f"/api/chat/conversations/{CONVERSATION_ID}/messages"
        assert api.post(older, json={"message_text": "Hai"}).status_code == 404
        assert db.messages() == []
        assert api.post("/api/v1/chat/messages", json=simple, headers=_with_pass()).status_code == 200
        assert api.post(older, json={"message_text": "Hai lagi"}, headers=_with_pass()).status_code == 200
        assert len(db.messages()) == 2

    def test_marking_as_read_needs_the_pass_too(self, api, db, required):
        body = {"conversation_id": CONVERSATION_ID, "user_type": "customer"}
        assert api.post("/api/v1/chat/messages/mark-read", json=body).status_code == 404
        assert api.post("/api/v1/chat/messages/mark-read", json=body, headers=_with_pass()).status_code == 200

    def test_the_restaurant_and_rider_keep_using_their_logins(self, api, db, required):
        assert _send(api, OWNER, sender_type="owner", message_text="Baik").status_code == 200
        assert _send(api, RIDER, sender_type="rider", message_text="OTW").status_code == 200
        assert _send(api, _with_pass(), sender_type="owner", message_text="x").status_code == 403
        assert [m["sender_type"] for m in db.messages()] == ["owner", "rider"]

    def test_before_passes_are_required_a_customer_sends_as_before(self, api, db):
        assert _send(api).status_code == 200
        assert _send(api, _with_pass()).status_code == 200
        assert len(db.messages()) == 2


class TestUploadsAsTheCustomer:
    @pytest.fixture(autouse=True)
    def _storage(self, monkeypatch):
        monkeypatch.setattr(chat_ep, "CLOUDINARY_CLOUD_NAME", "demo")

        async def stored(data, folder):
            return "https://res.cloudinary.com/demo/image/upload/x.png"

        monkeypatch.setattr(chat_ep, "_store_on_cloudinary", stored)

    def _image(self, api, headers=None):
        return api.post(
            "/api/v1/chat/messages/upload-image",
            data={"conversation_id": CONVERSATION_ID, "sender_type": "customer", "sender_id": "c", "sender_name": "A"},
            files={"file": ("a.png", _png(), "image/png")}, headers=headers or {})

    def _payment(self, api, headers=None):
        return api.post(
            "/api/v1/chat/messages/upload-payment",
            data={"conversation_id": CONVERSATION_ID, "sender_id": "c", "sender_name": "A", "order_id": "o"},
            files={"file": ("a.png", _png(), "image/png")}, headers=headers or {})

    def test_the_pass_holder_uploads(self, api, db, required):
        assert self._image(api, _with_pass()).status_code == 200
        assert self._payment(api, _with_pass()).status_code == 200
        assert [m["message_type"] for m in db.messages()] == ["image", "payment"]

    def test_without_a_pass_nothing_is_stored(self, api, db, required):
        assert self._image(api).status_code == 404
        assert self._payment(api).status_code == 404
        assert self._payment(api, _with_pass(SECOND_CONVERSATION_ID)).status_code == 404
        assert db.messages() == []

    def test_before_passes_are_required_uploads_work_as_before(self, api, db):
        assert self._image(api).status_code == 200
        assert self._payment(api).status_code == 200


# ---------------------------------------------------------------------------
# 6. The live socket
# ---------------------------------------------------------------------------

def _socket(role="customer", who="customer_1"):
    return f"/api/v1/chat/ws/{CONVERSATION_ID}/{role}/{who}"


def _listening():
    return sorted(chat_ep.manager.active_connections.get(CONVERSATION_ID, {}))


class TestSocketWithPasses:
    def test_nothing_is_delivered_before_the_pass_is_shown(self, api, db, required):
        with api.websocket_connect(_socket()) as ws:
            assert _listening() == []
            ws.send_json({"type": "message", "message_text": "Hai"})
            assert ws.receive_json() == {"type": "error", "code": "auth_required"}
            ws.send_json({"type": "typing", "is_typing": True})
            assert ws.receive_json() == {"type": "error", "code": "auth_required"}
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}
            assert _listening() == []
        assert db.messages() == []

    def test_the_pass_holder_joins_and_chats(self, api, db, required):
        with api.websocket_connect(_socket()) as ws:
            ws.send_json({"type": "auth", "access": [_pass(SECOND_CONVERSATION_ID), _pass()]})
            assert ws.receive_json() == {"type": "auth_result", "ok": True}
            assert _listening() == ["customer_customer_1"]
            ws.send_json({"type": "message", "message_text": "Hai"})
            assert ws.receive_json()["type"] == "new_message"
        assert [(m["sender_type"], m["message_text"]) for m in db.messages()] == [("customer", "Hai")]
        assert _listening() == []

    @pytest.mark.parametrize("access", [None, "", "v1.1.x", ["v1.99999999999." + "A" * 43], {"a": 1}, 7])
    def test_a_wrong_pass_joins_nothing(self, api, db, required, access):
        with api.websocket_connect(_socket()) as ws:
            ws.send_json({"type": "auth", "access": access})
            assert ws.receive_json() == {"type": "auth_result", "ok": False}
            assert _listening() == []

    def test_a_pass_for_another_conversation_joins_nothing(self, api, db, required):
        with api.websocket_connect(_socket()) as ws:
            ws.send_json({"type": "auth", "access": _pass(SECOND_CONVERSATION_ID)})
            assert ws.receive_json() == {"type": "auth_result", "ok": False}
            assert _listening() == []

    def test_the_restaurant_joins_with_its_login(self, api, db, required):
        token = OWNER["Authorization"].split(" ", 1)[1]
        with api.websocket_connect(_socket("owner", OWNER_ID)) as ws:
            assert _listening() == []
            ws.send_json({"type": "auth", "token": token})
            assert ws.receive_json() == {"type": "auth_result", "ok": True}
            assert _listening() == [f"owner_{OWNER_ID}"]

    def test_another_restaurant_joins_nothing(self, api, db, required):
        token = OTHER_OWNER["Authorization"].split(" ", 1)[1]
        with api.websocket_connect(_socket("owner", "x")) as ws:
            ws.send_json({"type": "auth", "token": token})
            assert ws.receive_json() == {"type": "auth_result", "ok": False}
            assert _listening() == []

    def test_a_refused_connection_cannot_push_out_the_real_one(self, api, db, required):
        with api.websocket_connect(_socket()) as real:
            real.send_json({"type": "auth", "access": _pass()})
            assert real.receive_json()["ok"] is True
            with api.websocket_connect(_socket()) as other:
                other.send_json({"type": "ping"})
                assert other.receive_json() == {"type": "pong"}
            real.send_json({"type": "ping"})
            assert real.receive_json() == {"type": "pong"}
            assert _listening() == ["customer_customer_1"]

    def test_odd_frames_do_not_end_the_connection(self, api, db, required):
        with api.websocket_connect(_socket()) as ws:
            ws.send_json(["not", "an", "object"])
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}

    def test_before_passes_are_required_a_customer_joins_at_once(self, api, db):
        with api.websocket_connect(_socket()) as ws:
            assert _listening() == ["customer_customer_1"]
            ws.send_json({"type": "auth", "access": _pass()})
            assert ws.receive_json() == {"type": "auth_result", "ok": True}
            ws.send_json({"type": "message", "message_text": "Hai"})
            assert ws.receive_json()["type"] == "new_message"
        assert len(db.messages()) == 1


# ---------------------------------------------------------------------------
# 7. The switch
# ---------------------------------------------------------------------------

class TestTheSwitch:
    @pytest.mark.parametrize("value,expected", [
        (None, False), ("", False), ("false", False), ("0", False), ("no", False),
        ("true", True), ("TRUE", True), ("1", True), ("on", True), (" yes ", True),
    ])
    def test_reading_the_setting(self, monkeypatch, value, expected):
        if value is None:
            monkeypatch.delenv("CHAT_PASS_REQUIRED", raising=False)
        else:
            monkeypatch.setenv("CHAT_PASS_REQUIRED", value)
        assert chat_roles.pass_required() is expected

    def test_a_valid_pass_is_always_accepted(self, required):
        assert chat_roles.customer_admitted(CONVERSATION_ID, _pass())
        assert not chat_roles.customer_admitted(CONVERSATION_ID, None)
        assert not chat_roles.customer_admitted(CONVERSATION_ID, _pass(SECOND_CONVERSATION_ID))


# ---------------------------------------------------------------------------
# 8. Published pages
# ---------------------------------------------------------------------------

API = "https://binaapp-backend.onrender.com"
PAGE_WITH_CHAT = (
    '<html><head><title>Kedai</title></head><body><h1>Kedai</h1>'
    '<button id="binaapp-inline-chat-btn">Chat</button>'
    "<script>const API_URL = '" + API + "/api/v1';"
    "function openChat() { return fetch(API_URL + '/chat/conversations', {method: 'POST'}); }</script>"
    '</body></html>'
)


class TestServedPages:
    def test_a_page_with_its_own_chat_gets_the_helper_first(self):
        html = subdomain._inject_chat_access(PAGE_WITH_CHAT)
        assert html.count('id="binaapp-chat-access"') == 1
        assert html.index('id="binaapp-chat-access"') < html.index("<title>") < html.index("API_URL")
        assert f'data-api="{subdomain.settings.BACKEND_URL}"' in html

    def test_adding_it_twice_changes_nothing(self):
        once = subdomain._inject_chat_access(PAGE_WITH_CHAT)
        assert subdomain._inject_chat_access(once) == once

    def test_a_page_without_its_own_chat_is_left_alone(self):
        plain = "<html><head></head><body><h1>Kedai</h1></body></html>"
        assert subdomain._inject_chat_access(plain) == plain

    def test_a_page_without_a_head_still_gets_it_before_its_scripts(self):
        html = subdomain._inject_chat_access("<div>x</div><script>fetch(API_URL + '/chat/conversations')</script>")
        assert html.index("binaapp-chat-access") < html.index("fetch(API_URL")

    def test_the_helper_can_sit_inside_a_page(self):
        source = subdomain._chat_access_script()
        assert "</script" not in source.lower() and "<!--" not in source
        assert "__binaappChatAccess" in source

    def test_the_whole_serving_step_adds_it(self):
        html = subdomain._inject_widgets(PAGE_WITH_CHAT, WEBSITE_ID, "food", "ms", "kedai")
        assert html.count('id="binaapp-chat-access"') == 1
        again = subdomain._inject_widgets(html, WEBSITE_ID, "food", "ms", "kedai")
        assert again.count('id="binaapp-chat-access"') == 1

    def test_the_served_widget_keeps_and_shows_its_pass(self):
        widget = (subdomain._CHAT_ACCESS_FILE.parent / "chat-widget.js").read_text(encoding="utf-8")
        assert "conversation_token" in widget and "'Conversation ' + conversationPass" in widget


# ---------------------------------------------------------------------------
# 9. A published page's own chat, in a browser
# ---------------------------------------------------------------------------

PAGE_URL = "https://kedai.binaapp.my/"
CORS = {"access-control-allow-origin": "*", "access-control-allow-headers": "*",
        "access-control-allow-methods": "*"}


def _published_page() -> str:
    """A page as it is stored after publishing (ordering and chat built
    in), then put through the serving step."""
    from app.services.templates import template_service

    base = "<html><head><title>Kedai Ali</title></head><body><h1>Kedai Ali</h1></body></html>"
    stored = template_service.inject_ordering_system(
        base,
        menu_items=[{"id": "1", "name": "Nasi Lemak", "price": 10.0, "category": "Makanan"}],
        delivery_zones=[],
        business_info={"name": "Kedai Ali", "phone": "60123456789"},
        business_type="food",
        website_id=WEBSITE_ID,
    )
    return subdomain._inject_widgets(stored, WEBSITE_ID, "food", "ms", "kedai")


async def _run_published_chat(page_html: str):
    """Opens the page's own chat as a customer would and records what the
    page sent to the API."""
    import json as jsonlib

    from playwright.async_api import async_playwright

    seen = {"requests": [], "frames": [], "errors": []}
    conversation = str(uuid.uuid4())
    token = scoped_access.issue_conversation_pass(conversation)

    async with async_playwright() as pw:
        kwargs = {"headless": True, "args": ["--no-sandbox"]}
        if os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
            kwargs["executable_path"] = os.environ["PLAYWRIGHT_CHROMIUM_EXECUTABLE"]
        browser = await pw.chromium.launch(**kwargs)
        context = await browser.new_context(viewport={"width": 390, "height": 844})
        page = await context.new_page()
        page.on("pageerror", lambda err: seen["errors"].append(str(err)))

        async def handle(route):
            request = route.request
            url = request.url
            if url == PAGE_URL:
                return await route.fulfill(status=200, content_type="text/html", body=page_html)
            if not url.startswith(API) and "other.example" not in url:
                return await route.abort()
            if request.method == "OPTIONS":
                return await route.fulfill(status=204, headers=CORS)
            seen["requests"].append((request.method, url, await request.header_value("authorization")))
            if request.method == "POST" and url.endswith("/api/v1/chat/conversations"):
                body = {"success": True, "conversation_id": conversation, "id": conversation,
                        "customer_id": "customer_0123456789", "conversation_token": token}
            elif url.endswith(f"/api/v1/chat/conversations/{conversation}"):
                body = {"conversation": {"id": conversation}, "messages": [], "participants": []}
            else:
                body = {"ok": True}
            await route.fulfill(status=200, headers={**CORS, "content-type": "application/json"},
                                body=jsonlib.dumps(body))

        await context.route("**/*", handle)

        def on_socket(ws):
            seen["socket_url"] = ws.url
            ws.on_message(lambda message: seen["frames"].append(message))

        await page.route_web_socket("wss://binaapp-backend.onrender.com/**", on_socket)

        await page.goto(PAGE_URL)
        await page.click("#binaapp-inline-chat-btn")
        await page.fill("#binaapp-chat-name", "Aisyah")
        await page.fill("#binaapp-chat-phone", "0123456789")
        await page.evaluate("() => window.submitCustomerInfoChat()")
        await page.wait_for_function("() => document.getElementById('chat-section')"
                                     " && document.getElementById('chat-section').style.display === 'block'",
                                     timeout=5000)
        await page.wait_for_timeout(400)
        # Requests that are not chat, and chat-shaped requests elsewhere.
        await page.evaluate(
            "async () => {"
            f" await fetch('{API}/api/v1/delivery/zones/x').catch(() => null);"
            " await fetch('https://other.example/api/v1/chat/conversations', {method: 'POST'}).catch(() => null);"
            "}"
        )
        seen["socket_ok"] = await page.evaluate(
            "() => WebSocket.OPEN === 1 && WebSocket.CLOSED === 3 && new WebSocket("
            f"'wss://binaapp-backend.onrender.com/api/v1/chat/ws/{conversation}/customer/x') instanceof WebSocket"
        )
        seen["stored"] = await page.evaluate("() => localStorage.getItem('binaapp_chat_access')")
        seen["conversation"], seen["token"] = conversation, token
        await browser.close()
    return seen


REFUSAL = "Format tidak disokong. Gunakan JPG, PNG atau WebP."


async def _refused_upload_on_a_published_page(page_html: str, status: int, body: dict):
    """Sends a chat photo from the page while the API refuses it; returns
    what the customer was shown."""
    import json as jsonlib

    from playwright.async_api import async_playwright

    shown = {"dialogs": [], "errors": []}
    async with async_playwright() as pw:
        kwargs = {"headless": True, "args": ["--no-sandbox"]}
        if os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
            kwargs["executable_path"] = os.environ["PLAYWRIGHT_CHROMIUM_EXECUTABLE"]
        browser = await pw.chromium.launch(**kwargs)
        page = await browser.new_page(viewport={"width": 390, "height": 844})
        page.on("pageerror", lambda err: shown["errors"].append(str(err)))

        async def on_dialog(dialog):
            shown["dialogs"].append(dialog.message)
            await dialog.dismiss()

        page.on("dialog", on_dialog)

        async def handle(route):
            request = route.request
            if request.url == PAGE_URL:
                return await route.fulfill(status=200, content_type="text/html", body=page_html)
            if request.method == "OPTIONS":
                return await route.fulfill(status=204, headers=CORS)
            if "/messages/upload-" in request.url:
                return await route.fulfill(status=status, headers={**CORS, "content-type": "application/json"},
                                           body=jsonlib.dumps(body))
            await route.abort()

        await page.route("**/*", handle)
        await page.goto(PAGE_URL)
        shown["page_sees_status"] = await page.evaluate(
            "async () => { const form = new FormData(); form.append('file', new Blob(['%PDF-1.4']), 'resit.pdf');"
            f" const res = await fetch('{API}/api/v1/chat/messages/upload-payment', {{method: 'POST', body: form}});"
            " return res.status; }")
        await page.wait_for_timeout(300)
        shown["chat_text"] = await page.evaluate(
            "() => (document.getElementById('chat-messages') || document.body).innerText")
        await browser.close()
    return shown


@pytest.mark.asyncio
@pytest.mark.parametrize("status,body,expected", [
    (415, {"detail": REFUSAL}, REFUSAL),
    (413, {"detail": "Saiz fail melebihi 10MB."}, "Saiz fail melebihi 10MB."),
    (415, {"detail": "<img src=x onerror=alert(1)>"}, "img src=x onerror=alert(1)"),
    (500, {"detail": "Traceback ..."}, None),       # not a refusal: nothing extra is shown
    (415, {"detail": [{"msg": "x"}]}, None),         # not plain text: nothing extra is shown
])
async def test_a_published_page_says_why_a_photo_was_refused(status, body, expected):
    try:
        import playwright.async_api  # noqa: F401
    except Exception:
        pytest.skip("playwright not installed")
    try:
        shown = await _refused_upload_on_a_published_page(_published_page(), status, body)
    except Exception as err:
        if "Executable doesn't exist" in str(err) or "BrowserType.launch" in str(err):
            pytest.skip(f"no browser: {err}")
        raise
    assert shown["errors"] == []
    assert shown["page_sees_status"] == status  # the page's own handling is untouched
    told = shown["dialogs"] + [shown["chat_text"]]
    if expected is None:
        assert shown["dialogs"] == [] and "Traceback" not in shown["chat_text"]
    else:
        assert any(expected in text for text in told), told
        assert not any("<img" in text for text in told)


@pytest.mark.asyncio
async def test_a_published_page_shows_its_pass_without_being_published_again():
    try:
        import playwright.async_api  # noqa: F401
    except Exception:
        pytest.skip("playwright not installed")
    page_html = _published_page()
    assert "binaapp-inline-chat-btn" in page_html and 'id="binaapp-chat-access"' in page_html
    try:
        seen = await _run_published_chat(page_html)
    except Exception as err:
        if "Executable doesn't exist" in str(err) or "BrowserType.launch" in str(err):
            pytest.skip(f"no browser: {err}")
        raise

    assert seen["errors"] == []
    by_url = {(method, url): auth for method, url, auth in seen["requests"]}
    conversation, token = seen["conversation"], seen["token"]

    # The first request has no pass yet; the answer hands one out.
    assert by_url[("POST", f"{API}/api/v1/chat/conversations")] is None
    # The page's very next chat request already carries it.
    assert by_url[("GET", f"{API}/api/v1/chat/conversations/{conversation}")] == f"Conversation {token}"
    # It is kept for the next visit.
    assert token in seen["stored"]
    # The live socket shows it first, before anything else the page sends.
    assert f"/api/v1/chat/ws/{conversation}/customer/" in seen["socket_url"]
    assert '"type":"auth"' in seen["frames"][0].replace(" ", "") and token in seen["frames"][0]
    # Other requests are untouched, and the pass never leaves for another host.
    assert by_url[("GET", f"{API}/api/v1/delivery/zones/x")] is None
    assert by_url[("POST", "https://other.example/api/v1/chat/conversations")] is None
    # The page's own use of WebSocket still works as before.
    assert seen["socket_ok"] is True


# ---------------------------------------------------------------------------
# 10. The served chat widget, in a browser
# ---------------------------------------------------------------------------

WIDGET_URL = f"{API}/static/widgets/chat-widget.js"


async def _run_widget_chat(refuse_reads_after: int = 99):
    """Starts a chat in the served widget, sends a message, and records
    what the widget sent to the API."""
    import json as jsonlib

    from playwright.async_api import async_playwright

    seen = {"requests": [], "errors": [], "reads": 0}
    conversation = str(uuid.uuid4())
    token = scoped_access.issue_conversation_pass(conversation)
    widget = (subdomain._CHAT_ACCESS_FILE.parent / "chat-widget.js").read_text(encoding="utf-8")
    page_html = subdomain._inject_widgets(
        "<html><head><title>Kedai</title></head><body><h1>Kedai</h1></body></html>",
        WEBSITE_ID, "food", "ms", "kedai",
    )
    assert "chat-widget.js" in page_html and "binaapp-chat-access" not in page_html

    async with async_playwright() as pw:
        kwargs = {"headless": True, "args": ["--no-sandbox"]}
        if os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
            kwargs["executable_path"] = os.environ["PLAYWRIGHT_CHROMIUM_EXECUTABLE"]
        browser = await pw.chromium.launch(**kwargs)
        context = await browser.new_context(viewport={"width": 390, "height": 844})
        page = await context.new_page()
        page.on("pageerror", lambda err: seen["errors"].append(str(err)))

        async def handle(route):
            request = route.request
            url = request.url
            if url == PAGE_URL:
                return await route.fulfill(status=200, content_type="text/html", body=page_html)
            if url.split("?")[0] == WIDGET_URL:
                return await route.fulfill(status=200, content_type="application/javascript", body=widget)
            if not url.startswith(API):
                return await route.abort()
            if request.method == "OPTIONS":
                return await route.fulfill(status=204, headers=CORS)
            path = url[len(API):]
            status, body = 200, {"ok": True}
            if "/validate-widget/" in path:
                body = {"valid": True, "website_id": WEBSITE_ID}
            elif "/api/v1/chat/" in path:
                seen["requests"].append((request.method, path, await request.header_value("authorization")))
                if path.endswith("/conversations/create"):
                    body = {"conversation_id": conversation, "customer_id": "customer_0123456789",
                            "conversation_token": token, "status": "created"}
                elif path.endswith(f"/conversations/{conversation}"):
                    seen["reads"] += 1
                    if seen["reads"] > refuse_reads_after:
                        status, body = 404, {"detail": "Perbualan tidak dijumpai"}
                    else:
                        body = {"conversation": {"id": conversation}, "messages": [], "participants": []}
            await route.fulfill(status=status, headers={**CORS, "content-type": "application/json"},
                                body=jsonlib.dumps(body))

        await context.route("**/*", handle)
        await page.goto(PAGE_URL)
        await page.wait_for_selector("#binaapp-chat-btn", timeout=5000)
        await page.click("#binaapp-chat-btn")
        await page.fill("#binaapp-name", "Aisyah")
        await page.fill("#binaapp-phone", "0123456789")
        await page.click("#binaapp-start-btn")
        await page.wait_for_selector("#binaapp-chat-input", state="visible", timeout=5000)
        await page.fill("#binaapp-msg-input", "Hai")
        await page.click("#binaapp-send-btn")
        await page.wait_for_timeout(500)
        seen["stored"] = await page.evaluate(f"() => localStorage.getItem('binaapp_conv_pass_{WEBSITE_ID}')")
        if refuse_reads_after < 99:
            # The next refresh is refused: the widget starts over.
            await page.evaluate("() => document.getElementById('binaapp-chat-btn').click()")
            await page.evaluate("() => document.getElementById('binaapp-chat-btn').click()")
            await page.wait_for_selector("#binaapp-name-form", state="visible", timeout=8000)
            seen["stored_after_refusal"] = await page.evaluate(
                f"() => [localStorage.getItem('binaapp_conv_pass_{WEBSITE_ID}'),"
                f" localStorage.getItem('binaapp_conv_{WEBSITE_ID}')]")
        seen["conversation"], seen["token"] = conversation, token
        await browser.close()
    return seen


async def _widget_or_skip(**kwargs):
    try:
        import playwright.async_api  # noqa: F401
    except Exception:
        pytest.skip("playwright not installed")
    try:
        return await _run_widget_chat(**kwargs)
    except Exception as err:
        if "Executable doesn't exist" in str(err) or "BrowserType.launch" in str(err):
            pytest.skip(f"no browser: {err}")
        raise


@pytest.mark.asyncio
async def test_the_served_widget_shows_its_pass_on_every_chat_request():
    seen = await _widget_or_skip()
    assert seen["errors"] == []
    conversation, token = seen["conversation"], seen["token"]
    requests = seen["requests"]
    assert requests[0] == ("POST", "/api/v1/chat/conversations/create", None)
    later = requests[1:]
    assert ("GET", f"/api/v1/chat/conversations/{conversation}", f"Conversation {token}") in later
    assert ("POST", "/api/v1/chat/messages/send", f"Conversation {token}") in later
    assert all(auth == f"Conversation {token}" for _method, _path, auth in later)
    assert seen["stored"] == token


@pytest.mark.asyncio
async def test_the_served_widget_starts_over_when_its_conversation_is_refused():
    seen = await _widget_or_skip(refuse_reads_after=1)
    assert seen["errors"] == []
    assert seen["stored_after_refusal"] == [None, None]
