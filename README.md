# Follow-up agent

An agent that chases overdue invoices by email, reads what customers reply, acts on each reply, and hands the cases that need a person to a simple workspace.

**The model reads. Code decides. A person confirms.** Gemini turns a customer's words into fields, plain code checks those fields and applies the rules, and only a person can say that money arrived.

- **It sends** a reminder on day 0, a follow-up on day 3 and a final notice on day 7, for 43 invoices from 20 customers.
- **It reads each reply** and links it to the right invoice. A promise makes it wait for that date. A dispute or "already paid" stops the emails and goes to a person. Anything else is logged, and the emails continue.
- **The workspace** shows what needs a person and why, every invoice, and everything that happened.

## Run it

You need [uv](https://docs.astral.sh/uv/) and Node 24. uv installs the right Python by itself.

Build the page:

```bash
cd web && npm ci && npm run build && cd ..
```

Start the agent:

```bash
uv run python -m app
```

Open <http://127.0.0.1:8000>. No credentials are needed: by default the agent uses a local mailbox, which sends nothing to anyone, and saved answers. Its calendar then starts on 21 December 2026, because the sample replies were written around that date.

Or use Docker, which needs neither uv nor Node:

```bash
docker build -t followup-agent .
```

```bash
docker run --rm --name followup-agent -p 127.0.0.1:8000:8000 -v followup-data:/app/var followup-agent
```

The page has three views: **Needs attention**, where a person decides, **All invoices** and **Activity**. An invoice number opens the history of that invoice.

### Change the speed

The playbook takes 7 days, plus 3 days to wait for an answer. To see all of it in about 12 minutes, choose **A day a minute** at the top of the page. To start at that speed every time, copy `.env.example` to `.env` and set:

```ini
CLOCK_SPEED=1440
```

To start again from day 0, stop the agent and run:

```bash
uv run python -m scripts.reset
```

## Try it in five minutes

1. Start the agent as above and leave it running. Emails start to go out to the local mailbox.
2. After about two minutes, answer them all from a second terminal:

   ```bash
   uv run python -m scripts.play_customers all
   ```

   With Docker, use `docker exec followup-agent python -m scripts.play_customers all`.
3. Cases appear under **Needs attention**, each with the reason and the customer's words. Decide a few.
4. Choose **A day a minute** at the top of the page. Follow-ups go out, promises pass, and customers who stay silent are handed over.
5. Open an invoice number to see why each thing happened.

`play_customers` uses the replies in `sample_replies.md` and skips customers who have not had an email yet. Give numbers, such as `1 5 12`, to send only some of them.

## See the rules at work

This plays five of the sample customers through the rules, with no email and no AI:

```bash
uv run python -m scripts.demo_rules
```

## Connect Gmail

1. In Google Cloud, enable the Gmail API and create a **Web application** client. Google's [Personal mode](https://console.cloud.google.com/auth/overview/personal) is the simplest choice, and it can only be picked when the project is first set up. Sign in with the account the agent will send from.
2. Add `http://127.0.0.1:8000/api/gmail/callback` as a redirect URI.
3. Copy `.env.example` to `.env`. Set `MAILBOX=gmail`, the client ID and secret, and `CUSTOMER_INBOX`, a second inbox you control that plays every customer.
4. Create the key that protects the saved login:

   ```bash
   uv run python -m scripts.create_key
   ```

5. Start the agent, open the page and choose **Connect Gmail**. Nothing is sent yet.
6. If you tried the local mailbox first, stop the agent and run `uv run python -m scripts.reset`. It keeps the Gmail login.
7. Set `SENDING=on` and start the agent again. It now emails every invoice in `INVOICES_FILE`.

For a small trial first, this sends one full cycle for two customers, 6 emails in about 4 minutes, without touching the agent's own records:

```bash
uv run python -m scripts.live_cycle
```

To see everything on real email, this starts the normal program and page with five invoices at one day a minute. It prints what to answer from the customer inbox, and ends after about 11 minutes. It needs a Gemini key (see below) and keeps its own records:

```bash
uv run python -m scripts.live_run
```

The first emails may land in Spam. In the customer inbox, mark one as "Not spam", or add a filter for the agent's address that never sends its mail to Spam.

The agent asks only to send and read email, and it refuses to email any address except `CUSTOMER_INBOX`.

## Use Gemini

Without a key, the agent can read only the 41 sample replies, using answers Gemini gave earlier. To read any reply:

1. Create a key in [Google AI Studio](https://aistudio.google.com/apikey).
2. In `.env`, set `READER=gemini` and `GEMINI_API_KEY`.

The agent sends Gemini the reply text, invoice numbers and amounts, but no names or addresses. On the free tier, Google may use that text to improve its products.

The accuracy is in [evals/report.md](evals/report.md). To measure it again with another model:

```bash
uv run python -m scripts.score_replies ask gemini-3.6-flash
```

```bash
uv run python -m scripts.score_replies report
```

## Other settings

To change other settings, copy `.env.example` to `.env`. If something is missing, the agent stops and names it.

With Docker, add `--env-file .env` to the `docker run` command, before the image name, and leave `PORT` at 8000.

## Work on it

Run the agent as above, and in a second terminal run `npm run dev` inside `web`. Changes to the page then show at once.

| Check | Command |
|---|---|
| Python tests | `uv run pytest` |
| Python code and types | `uv run ruff check . && uv run mypy` |
| Page tests | `npm test` in `web` |
| Page code | `npm run lint` in `web` |

The same checks run on GitHub for every push to `main` and every pull request. GitHub also builds the Docker image, starts it and waits for its first email.

## Known limits

- **One company, one mailbox, one computer.** The workspace has no login, so it is reachable only from the computer it runs on.
- **It cannot see the bank.** An invoice is paid only when a person says so.
- **The model can misread.** It got all 41 samples and 20 new replies right in one run and missed one in another, and that is a small test. Code checks every date, amount and invoice against the customer's own words, and an answer that fails goes to a person.
- **An email could, very rarely, go out twice.** After a crash in the middle of a send, the agent looks in the Sent folder before it tries again. Email cannot promise more than that.
- **Attachments are not read.** Only the text of a reply is.
- **Gemini's free tier** may use the text it receives to improve Google's products. Real customer email needs the paid tier.
- **Strangers cannot connect their Gmail yet.** That needs Google's review of the app. Until then, use your own Google Cloud project as described above.

## How it works

- [architecture.md](architecture.md): the parts and how data moves between them
- [design.md](design.md): the main decisions and the reasons for them
- [checklist.md](checklist.md): every line of the brief, and the tests that prove it
