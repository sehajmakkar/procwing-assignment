"""Checks how real Gmail behaves, before anything depends on it.

1. uv run python -m scripts.gmail_trial send
2. Reply to the email from the customer inbox.
3. uv run python -m scripts.gmail_trial check
"""

import json
import sys
from email import message_from_bytes, policy
from email.utils import make_msgid

from app.config import ROOT, ConfigError, MailboxKind, load_settings
from app.db import Database
from app.google_auth import GoogleLogin
from app.mailbox.base import MailboxError, OutgoingEmail
from app.mailbox.gmail import GmailMailbox
from app.mailbox.message import MARKER_HEADER, with_tag

NOTES = ROOT / "var" / "gmail_trial.json"
MARKER = "trial/INV-101/1/1"


def yes_no(value: bool) -> str:
    return "yes" if value else "NO"


def send(mailbox: GmailMailbox, customer_inbox: str) -> None:
    reply_to = with_tag(mailbox.address(), "inv-101")
    message_id = make_msgid(domain=mailbox.address().partition("@")[2])
    position = mailbox.current_position()
    sent = mailbox.send(
        OutgoingEmail(
            to=with_tag(customer_inbox, "sharma.traders"),
            subject="Payment reminder: INV-101",
            body=(
                "Dear Rakesh Sharma,\n\n"
                "This is a test of the follow-up agent. Please reply to this email with:\n\n"
                "Payment kal tak ho jayega.\n\n"
                "Regards,\nAccounts Receivable"
            ),
            reply_to=reply_to,
            marker=MARKER,
            message_id=message_id,
        )
    )
    stored = message_from_bytes(mailbox.raw_message(sent.id), policy=policy.default)
    NOTES.write_text(
        json.dumps({"position": position, "thread_id": sent.thread_id, "reply_to": reply_to})
    )

    print("Sent one email to the customer inbox.")
    print(f"  Our own marker was kept:   {yes_no(stored[MARKER_HEADER] == MARKER)}")
    print(f"  Our reply address was kept: {yes_no(reply_to in str(stored['Reply-To']))}")
    print(f"  Our Message-ID was kept:    {yes_no(stored['Message-ID'] == message_id)}")
    print("Now reply to it from the customer inbox, then run this again with 'check'.")
    print("Please also note whether it arrived in the inbox or in Spam.")


def check(mailbox: GmailMailbox) -> None:
    if not NOTES.exists():
        sys.exit("Nothing has been sent yet. Run this with 'send' first.")
    notes = json.loads(NOTES.read_text())
    replies = [
        email
        for email in mailbox.fetch_since(notes["position"]).emails
        if email.thread_id == notes["thread_id"] or notes["reply_to"] in email.recipients
    ]
    if not replies:
        sys.exit("No reply yet. Wait a few seconds and try again.")
    for email in replies:
        print("Found a reply.")
        print(f"  Same thread as our email:       {yes_no(email.thread_id == notes['thread_id'])}")
        print(f"  Sent to the invoice's address:  {yes_no(notes['reply_to'] in email.recipients)}")
        print(f"  Sender includes the + part:     {yes_no('+' in email.sender)}")
        print(f"  First line: {email.text.splitlines()[0] if email.text else '(empty)'}")


def main() -> None:
    if sys.argv[1:] not in (["send"], ["check"]):
        sys.exit(__doc__)
    try:
        settings = load_settings()
        if settings.mailbox is not MailboxKind.GMAIL or settings.customer_inbox is None:
            sys.exit("Set MAILBOX=gmail in .env first.")
        login = GoogleLogin(settings, Database(settings.database_path))
        mailbox = GmailMailbox(login, settings.customer_inbox)
        if sys.argv[1] == "send":
            send(mailbox, settings.customer_inbox)
        else:
            check(mailbox)
    except (ConfigError, MailboxError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
