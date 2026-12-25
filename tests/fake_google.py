"""A small imitation of Google, used in place of the network."""

import base64
import json
from email import message_from_bytes, policy
from typing import Any
from urllib.parse import parse_qs, urlparse

import httplib2

AGENT = "agent@gmail.com"
PAGE_SIZE = 2  # small, so the tests cover reading several pages


class FakeGoogle:
    def __init__(self) -> None:
        self.messages: dict[str, dict[str, Any]] = {}
        self.history: list[tuple[int, str]] = []
        self.renewals = 0
        self.valid_access_token = ""
        self.login_withdrawn = False
        self.fail_next: tuple[int, str] | None = None
        self.lose_next_answer = False
        self.received_at_ms = 1798200000000

    def http(self) -> "FakeGoogle":
        return self

    def deliver(self, raw: bytes, thread_id: str, labels: tuple[str, ...] = ("INBOX",)) -> str:
        id = f"m{len(self.messages) + 1}"
        self.messages[id] = {
            "id": id,
            "threadId": thread_id or f"t-{id}",
            "labelIds": list(labels),
            "internalDate": str(self.received_at_ms),
            "raw": base64.urlsafe_b64encode(raw).decode(),
            "payload": {
                "headers": [
                    {"name": name, "value": value}
                    for name, value in message_from_bytes(raw, policy=policy.default).items()
                ]
            },
        }
        self.history.append((100 + len(self.history) + 1, id))
        return id

    def request(
        self, uri: str, method: str = "GET", body: Any = None, headers: Any = None, **_: Any
    ) -> tuple[httplib2.Response, bytes]:
        url = urlparse(uri)
        query = {name: values[0] for name, values in parse_qs(url.query).items()}
        if url.path == "/token":
            return self._renew()
        if self.fail_next:
            status, reason = self.fail_next
            self.fail_next = None
            return self._error(status, reason)
        if (headers or {}).get("authorization") != f"Bearer {self.valid_access_token}":
            return self._error(401, "authError")

        path = url.path.removeprefix("/gmail/v1/users/me/")
        if path == "profile":
            return self._answer({"emailAddress": AGENT, "historyId": str(100 + len(self.history))})
        if path == "messages/send":
            raw = base64.urlsafe_b64decode(json.loads(body)["raw"])
            message = self.messages[self.deliver(raw, thread_id="", labels=("SENT",))]
            if self.lose_next_answer:
                self.lose_next_answer = False
                raise ConnectionResetError("the connection dropped after Google sent the email")
            return self._answer({"id": message["id"], "threadId": message["threadId"]})
        if path == "history":
            return self._changes(int(query["startHistoryId"]), int(query.get("pageToken", 0)))
        if path == "messages":
            return self._list(query)
        if path.startswith("messages/"):
            found = self.messages.get(path.removeprefix("messages/"))
            return self._answer(found) if found else self._error(404, "notFound")
        raise AssertionError(f"unexpected request: {method} {uri}")

    def _list(self, query: dict[str, str]) -> tuple[httplib2.Response, bytes]:
        words = query["q"].split()
        after = int(words[0].removeprefix("after:")) * 1000
        excluded = {word.removeprefix("-in:").upper().rstrip("S") for word in words[1:]}
        offset = int(query.get("pageToken", 0))
        found = [
            {"id": message["id"], "threadId": message["threadId"]}
            for message in reversed(self.messages.values())
            if query.get("labelIds", message["labelIds"][0]) in message["labelIds"]
            and not excluded & set(message["labelIds"])
            and ("SPAM" not in message["labelIds"] or query.get("includeSpamTrash") == "true")
            and int(message["internalDate"]) >= after
        ]
        answer: dict[str, Any] = {"messages": found[offset : offset + PAGE_SIZE]}
        if offset + PAGE_SIZE < len(found):
            answer["nextPageToken"] = str(offset + PAGE_SIZE)
        return self._answer(answer)

    def _renew(self) -> tuple[httplib2.Response, bytes]:
        if self.login_withdrawn:
            return self._answer({"error": "invalid_grant"}, status=400)
        self.renewals += 1
        self.valid_access_token = f"access-{self.renewals}"
        return self._answer({"access_token": self.valid_access_token, "expires_in": 3600})

    def _changes(self, start: int, offset: int) -> tuple[httplib2.Response, bytes]:
        if start < 100:
            return self._error(404, "notFound")
        changes = [(number, id) for number, id in self.history if number > start]
        page = changes[offset : offset + PAGE_SIZE]
        answer: dict[str, Any] = {"historyId": str(100 + len(self.history))}
        if page:  # like Gmail, leave "history" out when nothing changed
            answer["history"] = [
                {
                    "id": str(number),
                    "messagesAdded": [
                        {
                            "message": {
                                "id": id,
                                "labelIds": self.messages.get(id, {}).get("labelIds", []),
                            }
                        }
                    ],
                }
                for number, id in page
            ]
        if offset + PAGE_SIZE < len(changes):
            answer["nextPageToken"] = str(offset + PAGE_SIZE)
        return self._answer(answer)

    def _error(self, status: int, reason: str) -> tuple[httplib2.Response, bytes]:
        details = {"code": status, "message": reason, "errors": [{"reason": reason}]}
        return self._answer({"error": details}, status)

    @staticmethod
    def _answer(content: Any, status: int = 200) -> tuple[httplib2.Response, bytes]:
        headers = {"status": str(status), "content-type": "application/json"}
        return httplib2.Response(headers), json.dumps(content).encode()
