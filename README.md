# Follow-up agent

An agent that chases overdue invoices by email, reads what customers reply, acts on each reply, and hands the cases that need a person to a simple workspace.

> **In progress.** Built so far: settings, a status page, automated checks, Google sign-in, sending and reading email, the rules that decide what happens to each invoice, running the playbook, and matching each reply to its invoice. Understanding replies and the workspace come next.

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

Open <http://127.0.0.1:8000>. No credentials are needed: by default the agent uses a local mailbox, which sends nothing to anyone, and saved answers.

### Change the speed

The playbook takes 7 days, plus 3 days to wait for an answer. To see all of it in about 12 minutes, copy `.env.example` to `.env` and set one day to pass every minute:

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

With the agent running on the local mailbox, this answers its emails with the replies in `sample_replies.md`. Give numbers to send only some of them:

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

The first emails may land in Spam. In the customer inbox, mark one as "Not spam", or add a filter for the agent's address that never sends its mail to Spam.

The agent asks only to send and read email, and it refuses to email any address except `CUSTOMER_INBOX`.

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
