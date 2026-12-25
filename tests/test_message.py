import base64
from datetime import UTC, datetime
from email.message import EmailMessage

import pytest

from app.mailbox.base import Delivery, IncomingEmail, OutgoingEmail
from app.mailbox.message import build, parse, with_tag, without_tag
from app.quotes import new_text


def read(raw: bytes) -> IncomingEmail:
    return parse(raw, id="1", thread_id="t", received_at=datetime(2026, 12, 22, tzinfo=UTC))


def test_reads_a_plain_reply() -> None:
    email = read(
        b"From: Rakesh <Rakesh@Example.com>\r\nTo: Agent <agent+inv-101@gmail.com>\r\n"
        b"Subject: Re: Payment reminder: INV-101\r\n\r\nWill pay.\r\nThanks\r\n"
    )

    assert email.sender == "rakesh@example.com"
    assert email.recipients == ("agent+inv-101@gmail.com",)
    assert email.subject == "Re: Payment reminder: INV-101"
    assert email.text == "Will pay.\nThanks"


def test_reads_an_html_only_reply_without_styles_or_scripts() -> None:
    message = EmailMessage()
    message.set_content(
        "<html><head><title>T</title><style>p {color: red}</style></head><body>"
        "<p>Payment done &amp; sent.</p><script>alert(1)</script>UTR:<br>12345</body></html>",
        subtype="html",
    )

    text = read(message.as_bytes()).text

    assert "Payment done & sent." in text
    assert "UTR:\n12345" in text
    assert "alert" not in text
    assert "color" not in text


@pytest.mark.parametrize("charset", ["utf-8", "utf-16"])
def test_reads_hindi(charset: str) -> None:
    # Encoded by hand, because Python's own email writer damages UTF-16 text.
    subject = base64.b64encode("भुगतान".encode()).decode()
    body = base64.encodebytes("भुगतान कल तक हो जाएगा".encode(charset)).decode()

    email = read(
        f"Subject: =?utf-8?b?{subject}?=\r\nContent-Type: text/plain; charset={charset}\r\n"
        f"Content-Transfer-Encoding: base64\r\n\r\n{body}".encode()
    )

    assert email.subject == "भुगतान"
    assert email.text == "भुगतान कल तक हो जाएगा"


def test_prefers_plain_text_and_ignores_attachments() -> None:
    message = EmailMessage()
    message.set_content("This was paid on 18 Nov. Attaching screenshot.")
    message.add_alternative("<b>html version</b>", subtype="html")
    message.add_attachment("secret notes", filename="notes.txt")

    assert read(message.as_bytes()).text == "This was paid on 18 Nov. Attaching screenshot."


def test_survives_an_unknown_character_set_and_an_empty_message() -> None:
    broken = b"Content-Type: text/plain; charset=made-up\r\n\r\nPaid."

    assert read(broken).text == "Paid."
    assert read(b"").text == ""


def test_text_that_does_not_name_its_character_set_is_read_as_utf_8() -> None:
    assert read("Subject: x\r\n\r\nabove -18°C, भुगतान".encode()).text == "above -18°C, भुगतान"


def test_a_line_break_cannot_add_a_header() -> None:
    email = OutgoingEmail(
        to="a@gmail.com",
        subject="Hello\nBcc: stranger@example.com",
        body="",
        reply_to="b@gmail.com",
        marker="m",
    )

    with pytest.raises(ValueError, match="linefeed"):
        build(email, sender="b@gmail.com")


def test_address_tags() -> None:
    assert with_tag("agent@gmail.com", "inv-101") == "agent+inv-101@gmail.com"
    assert without_tag(" Agent+inv-101@Gmail.com ") == "agent@gmail.com"


def test_quoted_text_in_an_html_only_reply_is_marked() -> None:
    message = EmailMessage()
    message.set_content(
        "<div>Paid.</div><div>On 24 Dec 2026, Agent &lt;agent@gmail.com&gt; wrote:</div>"
        "<blockquote><p>Invoice INV-101 is due</p><blockquote>older</blockquote></blockquote>"
        "<div>Thanks</div>",
        subtype="html",
    )

    text = read(message.as_bytes()).text

    assert "\n> Invoice INV-101 is due" in text
    assert "\n> older" in text
    assert new_text(text) == "Paid.\n\nThanks"


def bounce(action: str) -> bytes:
    return (
        "From: Mail Delivery Subsystem <mailer-daemon@googlemail.com>\r\n"
        "Subject: Delivery Status Notification\r\n"
        'Content-Type: multipart/report; report-type=delivery-status; boundary="b"\r\n\r\n'
        "--b\r\nContent-Type: text/plain\r\n\r\nAddress not found\r\n"
        "--b\r\nContent-Type: message/delivery-status\r\n\r\n"
        "Reporting-MTA: dns; googlemail.com\r\n\r\n"
        f"Final-Recipient: rfc822; nobody@gmail.com\r\nAction: {action}\r\nStatus: 5.1.1\r\n"
        "--b--\r\n"
    ).encode()


def test_notices_from_mail_servers_are_not_taken_for_replies() -> None:
    assert read(bounce("failed")).delivery is Delivery.FAILED
    assert read(bounce("delayed")).delivery is Delivery.DELAYED
    assert read(b"From: postmaster@x.com\r\n\r\nUndeliverable").delivery is Delivery.FAILED
    assert read(b"From: rakesh@x.com\r\n\r\nPaid").delivery is None


def test_an_email_that_breaks_the_parser_is_kept_without_its_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_: object, **__: object) -> None:
        raise IndexError("a bug in the parser")

    monkeypatch.setattr("app.mailbox.message.message_from_bytes", fail)
    email = read(b"From: a@b.com\r\n\r\nPaid")

    assert (email.id, email.thread_id, email.text) == ("1", "t", "")
