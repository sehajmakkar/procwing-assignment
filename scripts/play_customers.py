"""Answers the agent's emails as the customers would, using sample_replies.md.

uv run python -m scripts.play_customers all
uv run python -m scripts.play_customers 1 8 21

Only for the local mailbox, while the agent is running. With Gmail, reply from the customer inbox.
Each answer quotes our email and comes from the shared test inbox, as real ones do.
"""

import sys
from email.message import EmailMessage

from app.config import ConfigError, MailboxKind, load_settings
from app.db import Database
from app.loop import LOCAL_CUSTOMER_INBOX
from app.mailbox.local import ADDRESS, LocalMailbox
from app.mailbox.message import with_tag
from scripts.samples import Sample, read_samples


def answer(database: Database, sample: Sample) -> bool:
    """Replies to the newest email about the sample's first invoice. False if there is none."""
    invoice_no = sample.invoices[0]
    with database.transaction() as db:
        ours = db.execute(
            "SELECT outbound_email.*, contact_name FROM outbound_email"
            " JOIN invoice USING (invoice_no) JOIN customer ON customer.id = customer_id"
            " WHERE invoice_no = ? AND state = 'sent' ORDER BY outbound_email.id DESC LIMIT 1",
            (invoice_no,),
        ).fetchone()
    if ours is None:
        return False
    quoted = "\n".join(f"> {line}".rstrip() for line in ours["body"].split("\n"))
    message = EmailMessage()
    message["From"] = f"{ours['contact_name']} <{LOCAL_CUSTOMER_INBOX}>"
    message["To"] = with_tag(ADDRESS, invoice_no.lower())
    message["Subject"] = f"Re: {ours['subject']}"
    # The answers saved for the samples are for these exact words, so they must stay as they are.
    message.set_content(
        f"{sample.text}\n\nOn Mon, 21 Dec 2026 at 09:00, <{ADDRESS}> wrote:\n\n{quoted}\n"
    )
    LocalMailbox(database).receive(message.as_bytes(), ours["thread_id"])
    return True


def main() -> None:
    samples = {str(sample.number): sample for sample in read_samples()}
    wanted = list(samples) if sys.argv[1:] == ["all"] else sys.argv[1:]
    if not wanted or not set(wanted) <= set(samples):
        sys.exit(__doc__)
    try:
        settings = load_settings()
    except ConfigError as error:
        sys.exit(str(error))
    if settings.mailbox is not MailboxKind.LOCAL:
        sys.exit("This works only with MAILBOX=local. With Gmail, reply from the customer inbox.")

    database = Database(settings.database_path)
    for number in wanted:
        sample = samples[number]
        sent = answer(database, sample)
        result = "replied" if sent else "skipped, because we have not emailed them yet"
        print(f"{number:>2}. {sample.customer}, {', '.join(sample.invoices)}: {result}")


if __name__ == "__main__":
    main()
