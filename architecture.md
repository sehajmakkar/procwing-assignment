# Architecture

> **Status:** in progress. Built so far: settings, the status page, the automated checks, Google sign-in, the Gmail and local mailboxes, the clock, the state machine with its activity log, the loop that sends the playbook, matching each reply to its invoice, understanding replies with Gemini, and the workspace page. The parts are tested together, also while things fail.

The follow-up agent chases overdue invoices by email, reads the replies, acts on them, and hands the cases that need a person to a web workspace. For the reasons behind these choices, see [design.md](design.md).

## Overview

It is one Python program with two parts: a loop that does the agent's work, and a small API. The person uses a React page that talks to that API. Everything is stored in one SQLite database.

```mermaid
flowchart LR
    customer([Customer inbox])
    gmail[Gmail API]
    person([Person])
    ui[Workspace<br/>React page]
    gemini[Gemini API]

    subgraph app[Follow-up agent: one Python process]
        loop[Agent loop]
        mailbox[Mailbox]
        reader[Reply reader]
        rules[State machine]
        web[JSON API]
        db[(SQLite)]
    end

    customer <-->|email| gmail
    gmail <-->|send and read| mailbox
    mailbox <--> loop
    loop --> reader
    reader <-->|text in, checked fields out| gemini
    loop --> rules
    person <--> ui
    ui <-->|JSON| web
    web --> rules
    rules --> db
    web --> db
```

The agent and the person both change invoices through the same state machine, so the same rules and the same activity log apply to both.

## Parts

| Part | Job | Does not do |
|---|---|---|
| **Agent loop** | Wakes every few seconds and runs each stage in order | Hold any state in memory that matters |
| **Gmail connection** | Signs in with Google, keeps the login encrypted, notices when it stops working | Show the login to the browser |
| **Mailbox** | Sends and fetches email. Two versions: Gmail API and local | Know what an invoice is |
| **Matcher** | Links a reply to a customer and invoices | Guess when the signals are missing |
| **Reply reader** | Asks Gemini what the reply says. Two versions: Gemini, and answers saved earlier | Decide anything |
| **Field checks** | Refuse any date, amount, reference or invoice the reply does not back up, and turn the rest into one decision per invoice | Trust the model |
| **State machine** | Decides the new status, records why | Call email or the model |
| **Clock** | Gives the current time, at normal or fast speed | – |
| **API** | Gives the page its data, says which actions fit, and passes on what the person chose | Contain its own rules |
| **Workspace** | A React page with the three views and their actions | Decide what an action does |

## Connecting Gmail

The owner of the mailbox signs in with Google. The agent asks for two permissions only: send email and read email. It cannot delete or change anything.

```mermaid
sequenceDiagram
    participant P as Person
    participant W as Workspace
    participant A as Agent API
    participant O as Google

    P->>W: Clicks Connect Gmail
    W->>A: Start login
    A-->>P: Redirect to Google with a one-time state value
    P->>O: Signs in and allows send and read
    O-->>A: Returns a code and the state value
    A->>A: Check the state value matches
    A->>O: Exchange the code for tokens
    A->>A: Encrypt and save the tokens
    A-->>W: Gmail connected
    Note over A,O: If access is later withdrawn or expires,<br/>sending stops and the workspace asks to reconnect
```

- The state value is also kept in a cookie, so sign-in can finish only in the browser that started it.
- Only the long-lived token is stored, and it is encrypted. The key is in `.env`.
- The Gmail mailbox refuses to email any address except the test customer inbox.

## One turn of the loop

The order is deliberate: the agent always reads before it sends, so it does not chase someone who has just replied.

```mermaid
flowchart LR
    A[Fetch new mail] --> B[Match and read replies]
    B --> C[Act on each reply]
    C --> D[Hand over passed promises<br/>and finished playbooks]
    D --> E[Send emails that are due]
    E --> F[Wait a few seconds]
    F --> A
```

- **At most one email goes out per turn.** Mail is therefore checked again right before every email, and the time between turns sets the pace.
- **If mail cannot be read, the turn stops there.** Nothing is sent and nobody is called silent. The next try waits longer each time, up to a minute.
- **Agent time and real time are separate.** Due dates and promises use the agent's clock. The gap between emails, the daily limit and the wait after a crash use real time, because Gmail's limits do.

The page refreshes itself every few seconds, so new handoffs appear without a reload. It is built once into plain files, which the Python program serves. Running the finished app therefore takes one command.

## The journey of a reply

```mermaid
sequenceDiagram
    participant C as Customer
    participant M as Mailbox
    participant L as Agent loop
    participant G as Gemini
    participant S as State machine
    participant D as Database

    C->>M: Replies to a reminder
    L->>M: Fetch new mail
    M-->>L: Raw email
    L->>D: Save it, before anything else
    L->>L: Match to customer and invoices, thread first
    L->>G: New text, the day it was written, the customer's invoices and promises
    Note over L,G: If the first model is busy, a backup model is asked
    G-->>L: Kind, dates, amounts, invoices, reference
    L->>L: Check every field
    alt The answer is valid
        L->>S: Apply to each invoice
        S->>D: Status, handoff and activity, saved together
    else Gemini fails or the answer is invalid
        L->>D: Mark for retry and hold back that customer's emails
        Note over L,D: After 3 bad answers, or about 20 minutes without one,<br/>a person reads the reply instead
    end
```

## Data

```mermaid
erDiagram
    CUSTOMER ||--o{ INVOICE : has
    INVOICE ||--o{ OUTBOUND_EMAIL : "is chased by"
    INVOICE ||--o{ REPLY : "is answered by"
    INVOICE ||--o{ PROMISE : "has instalments"
    INVOICE ||--o{ PAYMENT : "has claims"
    INVOICE ||--o{ HANDOFF : "needs a person"
    INVOICE ||--o{ ACTIVITY : "is explained by"

    INVOICE {
        string invoice_no PK
        int amount_inr
        string status
        int round
        int next_step
        datetime next_action_at
    }
    OUTBOUND_EMAIL {
        int round
        int step
        string marker
        string state
        string message_id
        string thread_id
    }
    REPLY {
        string message_id PK
        string thread_id
        string text
        string new_text
        string matched_by
        string match_reason
        datetime said_at
        string answer
        string read_by
        string state
    }
    PROMISE {
        date due_on
        int amount_inr
        int received_inr
        string state
    }
    PAYMENT {
        int claimed_inr
        int confirmed_inr
        string reference
        string state
    }
    HANDOFF {
        string reason
        string customer_words
        string resolution
    }
    ACTIVITY {
        datetime at
        string actor
        string action
        string from_status
        string to_status
        string reason
        string customer_words
    }
```

- Amounts are whole rupees, as in the CSV.
- An invoice can have only one email per round and step, apart from ones that were never sent. The database enforces this.
- An invoice can have only one open handoff, and only one payment claim waiting to be checked.
- An invoice being chased always has a next action date. The database refuses one without it.
- A reply belongs to the invoice our email was about. What it says about other invoices is recorded in their activity.
- The model's exact answer and the model's name are kept with each reply, so any decision can be traced.
- Two small tables are not shown: the encrypted Gmail login, with the point last read up to, and the clock's position.

## Layout

```text
app/
  __main__.py        starts the program
  config.py          settings, and clear errors when one is missing
  main.py            builds the API and serves the built page
  loop.py            the order of work
  invoices_file.py   reads and checks invoices.csv
  playbook.py        reads and checks playbook.json
  inbox.py           fetches and saves new mail
  quotes.py          finds the new words in a reply
  outbox.py          sends each email once, and recovers after a crash
  emails.py          writes the email for a playbook step
  formats.py         rupees and dates
  state_machine.py   every status change
  clock.py           normal and fast time
  matcher.py         reply to customer and invoice
  replies.py         where each reply goes: an invoice, a person, or nowhere
  reader.py          the Gemini prompt and answer format, and saved answers
  checks.py          checks every field, and makes one decision per invoice
  understanding.py   reads waiting replies in order, with retries and pacing
  db.py              tables and queries
  google_auth.py     login, encrypted tokens, reconnecting
  mailbox/           base.py, message.py, gmail.py, local.py
  workspace.py       what the page shows, and the person's actions
web/                 React workspace: TypeScript, Vite, Tailwind
scripts/             private-file check, encryption key, Gmail trial, live run with five invoices, demo of the rules, reset, live checks, sample customers, scoring the model
evals/               expected results, saved Gemini answers and the accuracy report
tests/               base, flow and live tests
.github/workflows/   checks run on every push
checklist.md         every line of the brief, and the tests that prove it
invoices.csv, playbook.json, sample_replies.md
```

## A person's decision

```mermaid
sequenceDiagram
    participant P as Person
    participant W as Workspace
    participant A as Agent API
    participant S as State machine

    W->>A: What needs attention?
    A-->>W: Each case, the actions that fit, and the number of its newest activity
    P->>W: Chooses an action
    W->>A: The action, with that number
    alt Nothing has happened since
        A->>S: Apply it
        S-->>A: New status, saved with its reason
        A-->>W: Done, and every view refreshes
    else A reply arrived, or someone already acted
        A-->>W: Refused, with the reason. Nothing changes
    end
```

The number makes a second click harmless. It also stops a decision based on a page that is out of date.

## When something goes wrong

| Problem | What happens |
|---|---|
| `invoices.csv` or `playbook.json` has a mistake | Nothing is loaded, and every problem is listed with its row |
| A change cannot be written to the activity log | The change is undone too |
| The program stops, or the answer is lost, halfway through a send | After a minute it looks for that email in the Sent folder. It writes it again only if it is not there |
| Gmail refuses one email | That invoice goes to a person, and the others continue |
| The same reply is fetched twice | Its Gmail ID is already saved, so it is ignored |
| Gemini is busy or over its limit | The backup model is asked. If that fails too, the reply is tried again for about 20 minutes, and that customer gets no email meanwhile |
| Gemini's answer does not match the reply | It is asked again, up to 3 times, and then a person reads the reply |
| The Gemini key is wrong | The page says so. Replies wait, and none is given up |
| A reply names another customer's invoice, or has no text | It goes to a person without asking Gemini |
| A reply matches no invoice | It goes to a person, who picks the invoice or dismisses it |
| One of our emails bounces | The invoice goes to a person, because the customer never saw it |
| Unrelated mail arrives | It is ignored, and only its ID is kept |
| One email cannot be processed, even because of a mistake in our code | It goes to a person, and the others continue |
| Gmail is unreachable | Nothing is sent, because the agent could not check for replies first. The page says why |
| The daily email limit is reached | Sending waits until older emails are more than 24 hours old |
| Something unexpected fails in a turn | The error is logged and the loop tries again |
| The Gmail login expires or is withdrawn | Sending stops and the workspace shows Reconnect Gmail |
| The agent was off too long for Gmail's change list | It checks all mail since the last check instead, and skips what it already has |

## Limits

- It is built for one company, one mailbox and one machine.
- The workspace has no login and is reachable only from the computer it runs on. Other websites open in the same browser cannot use it.
- It cannot see a bank account. A payment counts as received only when a person says so.
