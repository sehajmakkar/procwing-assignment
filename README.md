# Follow-up agent

An agent that chases overdue invoices by email, reads what customers reply, acts on each reply, and hands the cases that need a person to a simple workspace.

> **In progress.** The foundation is built: settings, a health check, a status page and automated checks. Sending, reading replies and the workspace come next.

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

Open <http://127.0.0.1:8000>. No credentials are needed: by default the agent is set to use a local mailbox and saved answers.

To change settings, copy `.env.example` to `.env`. If something is missing, the agent stops and names it.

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
