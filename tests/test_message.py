import base64
from datetime import UTC, datetime
from email.message import EmailMessage

import pytest

from app.mailbox.base import IncomingEmail, OutgoingEmail
from app.mailbox.message import build, parse, with_tag, without_tag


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
