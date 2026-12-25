# Follow-up agent

An agent that chases overdue invoices by email, reads what customers reply, acts on each reply, and hands the cases that need a person to a simple workspace.

> **In progress.** Built so far: settings, a status page, automated checks, Google sign-in, sending and reading email, the rules that decide what happens to each invoice, running the playbook, matching each reply to its invoice, understanding replies, and the workspace. The parts are tested together, also while things fail.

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

## See the rules at work

This plays five of the sample customers through the rules, with no email and no AI:

```bash
uv run python -m scripts.demo_rules
```

## Answer as the customers

With the agent running on the local mailbox, this answers its emails with the replies in `sample_replies.md`. It skips customers who have not had an email yet, and the first 43 emails take about a minute and a half. Give numbers to send only some of them:

```bash
uv run python -m scripts.play_customers all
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

## Work on it

Run the agent as above, and in a second terminal run `npm run dev` inside `web`. Changes to the page then show at once.

| Check | Command |
|---|---|
| Python tests | `uv run pytest` |
| Python code and types | `uv run ruff check . && uv run mypy` |
| Page tests | `npm test` in `web` |
| Page code | `npm run lint` in `web` |

The same checks run on GitHub for every push to `main` and every pull request.

## How it works

- [architecture.md](architecture.md): the parts and how data moves between them
- [design.md](design.md): the main decisions and the reasons for them
- [checklist.md](checklist.md): every line of the brief, and the tests that prove it
