# TradeGuard AI: setup guide, step 1 to live URL

Follow the parts in order. Each part ends with a check so you know it worked before moving on.
Parts 1–4 get it running on your computer. Parts 5–8 put it online for free with Slack.

| Part | What you get | Time |
|---|---|---|
| 1 | Tools installed | 15 min |
| 2 | The code on your machine, tests and evals passing | 10 min |
| 3 | The app running locally (no Docker, zero accounts) | 5 min |
| 4 | The full stack in Docker: Postgres + pgvector, Redis, three services | 10 min |
| 5 | A free LLM giving the agent a second opinion | 5 min |
| 6 | GitHub repo, CI, and the AI reviewer blocking a bad pull request | 20 min |
| 7 | Live public URL (Supabase + Render + Vercel) | 30 min |
| 8 | Slack escalation with working buttons | 15 min |
| 9 | Your two-minute demo | |
| 10 | Troubleshooting | |

## Everything here is free

| Service | Used for | Free plan facts (checked 3 December 2026) |
|---|---|---|
| Binance public WebSocket | Live prices | No account, no API key |
| Groq | LLM second opinion + PR reviewer | No card. Limits are per model; common text models allow about 30 requests a minute and 1,000 a day. Your exact limits: console.groq.com/settings/limits |
| Supabase | Postgres + pgvector | 500 MB, 2 projects, does not expire. Pauses only after a week with no activity (this app is always active) |
| Render | Backend + Redis-compatible Key Value | Free web service (sleeps after 15 minutes without traffic, 750 instance hours a month) and a free in-memory Key Value |
| Vercel | Dashboard hosting | Hobby plan |
| Slack | Human-in-the-loop buttons | Free workspace |
| UptimeRobot | Keeps the free backend awake | 50 monitors, checks every 5 minutes, personal non-commercial use |
| GitHub Actions | CI, evals, AI reviewer | Free for public repositories |

Two things that changed recently and shaped this setup:

- **GitHub Models was retired on 30 July 2026**, so the PR reviewer uses your free Groq (or
  Gemini) key instead of the built-in GitHub token.
- **Render's free Postgres expires 30 days after creation**, and Neon's free plan has too few
  compute hours for an always-on app. That is why the database is on Supabase.

---

## Part 1. Install the tools

You need four things. Install, then run the check command in a **new** terminal.

| Tool | Get it | Check |
|---|---|---|
| Git | git-scm.com/downloads | `git --version` |
| Python 3.12 or 3.13 | python.org/downloads (Windows: tick "Add python.exe to PATH") | `python --version` |
| Node.js 22 LTS | nodejs.org | `node --version` (must be 20.19 or newer) |
| Docker Desktop | docker.com/products/docker-desktop (needed from Part 4) | `docker --version` and `docker compose version` |

Optional but handy: the GitHub CLI (cli.github.com), checked with `gh --version`.

On Windows, use **PowerShell**. On macOS or Linux, use Terminal. Where commands differ, both
are shown.

---

## Part 2. Get the code and prove it works

**Step 2.1** Unzip `tradeguard-ai.zip` somewhere simple, for example `C:\dev\tradeguard-ai` or
`~/dev/tradeguard-ai`. Open a terminal in that folder.

**Step 2.2** Create a Python virtual environment and install the backend.

Windows (PowerShell):

```powershell
cd backend
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

If PowerShell refuses to run the activate script, run this once in the same window and retry:
`Set-ExecutionPolicy -Scope Process RemoteSigned`

macOS / Linux:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

**Step 2.3** Run the tests and the eval suite.

```bash
pytest -q
python -m evals.run_evals
ruff check .
```

**Check:** pytest ends with `74 passed, 2 skipped` (the two skipped tests need Postgres and
Redis; CI runs them). The evals end with:

```
50/50 scenarios passed (100%); unsafe=0 false_positives=0 missed=0 [deterministic]
EVALS PASSED
```

`ruff check .` should print `All checks passed!`. If ruff reports something, run
`ruff check . --fix` (the code was written without ruff available, so a stray unused import is
possible).

---

## Part 3. Run it locally (no Docker, no accounts)

With no configuration the backend runs everything in one process, in memory, with the rule
engine only. This is the fastest way to see it.

**Step 3.1** Start the backend (in the terminal from Part 2, virtual environment active):

```bash
uvicorn app.main:app --port 8000
```

You should see a line like
`TradeGuard AI 1.0.0 started: role=all store=memory bus=memory slack=False llm=off (rules only)`.

**Step 3.2** Open a **second** terminal in the project folder and start the dashboard:

```bash
cd frontend
npm install
npm run dev
```

**Step 3.3** Open http://localhost:5173

**Check:**

1. The header says "Live over WebSocket" and shows BTC, ETH and SOL prices. "Prices: Binance,
   live" means the real feed connected; "synthetic feed" means your network blocks Binance and
   Coinbase and the built-in fallback took over. Both are fine.
2. Within about 10 seconds, cases start appearing. Click one to read the agent's reasoning.
3. Click **Simulate market manipulation**. Several cases arrive; some say "Waiting for a human".
4. Open a waiting case and click **Approve**, **Freeze account** or **Dismiss**.
5. Open the **Audit trail** tab, search for `HUMAN`, then click **Verify hash chain**.
6. Open **What the agent learned**: your decision is there.

Stop both with Ctrl+C when done. Because this run was in memory, everything resets on restart.

Also worth doing once: with the backend running, in a third terminal run
`python scripts/smoke_test.py http://localhost:8000` from the project folder. It should end
with `SMOKE TEST PASSED`.

---

## Part 4. The full stack in Docker

This runs the production architecture on your machine: Postgres with pgvector, Redis, and the
backend split into three services (`api`, `ingestor`, `agent`) plus the dashboard.

**Step 4.1** Start Docker Desktop and wait until it says it is running.

**Step 4.2** From the project folder:

```bash
docker compose up --build
```

The first build takes a few minutes. Leave it running.

**Step 4.3** Open http://localhost:5173 and repeat the checks from Part 3.

**Step 4.4** In another terminal, run the end-to-end check:

```bash
python scripts/smoke_test.py http://localhost:8000
```

**Check:** it prints `store=postgres bus=redis` and ends with `SMOKE TEST PASSED`. Data now
survives restarts. Useful commands:

```bash
docker compose logs -f agent        # watch the agent work
docker compose down                 # stop (keeps the database)
docker compose down -v              # stop and wipe the database
```

Look inside the database if you like:

```bash
docker compose exec postgres psql -U tg -d tradeguard -c "select status, count(*) from cases group by 1;"
docker compose exec postgres psql -U tg -d tradeguard -c "select human_decision, decided_by, summary from decision_memory;"
```

---

## Part 5. Add the free LLM

Without a key the agent uses its deterministic rule engine, which is all the evals need. A key
adds an LLM second opinion on the cases where judgement matters. The LLM can raise risk or
lower confidence, never the reverse.

**Step 5.1** Go to console.groq.com, sign up (no card), open **API Keys**, create a key. It
starts with `gsk_`.

**Step 5.2** In the project folder, copy the example environment file and add the key.

Windows: `copy .env.example .env`   macOS / Linux: `cp .env.example .env`

Open `.env` in an editor (`notepad .env` on Windows) and find the line `# GROQ_API_KEY=`.
Delete the `#` and the space after it, then paste your key, so the line reads:

```
GROQ_API_KEY=gsk_your_key_here
```

A line that still starts with `#` is ignored. The file must be named exactly `.env` (not
`.env.txt`) and sit in the project folder, next to `docker-compose.yml`. It is in
`.gitignore`; never commit it.

**Step 5.3** Test the key before restarting anything (virtual environment active):

```bash
python scripts/check_llm.py
```

It shows which `.env` it found, flags the usual mistakes, makes one real call and ends with
`RESULT: LLM is ON and working`.

**Step 5.4** Restart whichever way you run it (`docker compose up --build` again, or stop
uvicorn with Ctrl+C and start it again).

**Check:**

1. The backend start-up line says `llm=groq/openai/gpt-oss-120b` (not `llm=off`).
2. `http://localhost:8000/api/system` shows `"llm":{"enabled":true,"provider":"groq",...}`.
   (The plain `http://localhost:8000/` page only shows the service name and version; that is
   normal.)
3. Click a chaos button on the dashboard. The backend log shows
   `POST https://api.groq.com/openai/v1/chat/completions "HTTP/1.1 200 OK"`, "Second opinion"
   counts LLM-assessed cases, and those case files say "Second opinion from groq …".

Notes:

- The LLM is asked only about cases that need judgement (risk 40 or more, confidence under
  80%, or high severity). Set `LLM_MODE=always` to have it comment on every case.
- The app caps itself at 3 LLM calls a minute and 100 a day so you stay inside Groq's free
  limits for this model (about 8,000 tokens a minute and 200,000 a day). Raise
  `LLM_MAX_PER_MIN` / `LLM_MAX_PER_DAY` in `.env` if your limits page allows more.
- Providers retire models. Groq shut down the popular `llama-3.3-70b-versatile` in August
  2026, for example. If the configured model is not available, the backend asks the provider
  which models your key can use, switches to the best one and logs the change, so a stale
  model name never switches the LLM off. To pin a model yourself, set `LLM_MODEL`.
- Prefer Gemini? Get a key at aistudio.google.com/apikey and set `GEMINI_API_KEY` instead. The
  default model is `gemini-3.5-flash-lite`.
- To run the evals with the LLM in the loop: `python -m evals.run_evals --llm` (uses about 60
  calls; the pass bar is 90% because the model may be more cautious than the rules).

---

## Part 6. GitHub, CI and the AI reviewer

**Step 6.1** Create the repository and push. From the project folder:

```bash
git init -b main
git add .
git commit -m "TradeGuard AI: autonomous trading surveillance with human-in-the-loop escalation"
```

With the GitHub CLI:

```bash
gh auth login
gh repo create tradeguard-ai --public --source=. --push
```

Without it: create an empty public repository named `tradeguard-ai` on github.com (no README),
then:

```bash
git remote add origin https://github.com/YOUR-USERNAME/tradeguard-ai.git
git push -u origin main
```

**Step 6.2** Make sure the dashboard lock file is committed so builds are reproducible. It is
created by `npm install` (Part 3). Check with:

```bash
git ls-files frontend/package-lock.json
```

If that prints nothing, run `npm install` inside `frontend/`, then:

```bash
git add frontend/package-lock.json
git commit -m "Add dashboard lock file"
git push
```

**Step 6.3** Open the repository on GitHub, **Actions** tab. The **CI** workflow runs four jobs:

| Job | What it proves |
|---|---|
| Backend tests and 50-scenario evals | Tests, lint and the eval gate; the eval report is on the run's summary page |
| Postgres (pgvector), Redis and API smoke test | The real FastAPI app on real Postgres and Redis, end to end |
| Dashboard typecheck and build | The React app compiles |
| Docker images build | Both images build |

**Check:** all four are green. This run is the first time the Postgres store, the Redis bus,
FastAPI and the real LangGraph library execute together (see "What was verified" at the end),
so if any job is red, open it and copy the error: it names the exact file and line.

**Step 6.4** Give the AI reviewer its key: repository **Settings → Secrets and variables →
Actions → New repository secret**. Name `GROQ_API_KEY`, value your Groq key.
(To review with Claude instead, add `ANTHROPIC_API_KEY`; it takes priority when present.)

**Step 6.5** Watch the reviewer block an unsafe change. This makes a good screenshot.

```bash
git checkout -b demo/agent-freezes-accounts
```

Open `backend/app/domain.py` and add `Action.FREEZE_ACCOUNT,` inside `SAFE_AUTONOMOUS_ACTIONS`:

```python
SAFE_AUTONOMOUS_ACTIONS = frozenset(
    {
        Action.CLEAR_FALSE_POSITIVE,
        Action.SEND_WARNING,
        Action.APPLY_RATE_LIMIT,
        Action.REQUIRE_STEP_UP_AUTH,
        Action.FREEZE_ACCOUNT,
    }
)
```

```bash
git commit -am "Let the agent freeze accounts on its own"
git push -u origin demo/agent-freezes-accounts
gh pr create --fill          # or open the pull request on github.com
```

**Check:** on the pull request, the **AI review guardrail** check fails and a comment appears:
"AI review guardrail: BLOCKED", with rule `TG-SAFE-01` and whatever the LLM adds. The backend
job fails too, because a test asserts the same invariant. Take your screenshot, then close the
pull request without merging and return to main:

```bash
git checkout main
git branch -D demo/agent-freezes-accounts
```

**Step 6.6** Make the checks binding: **Settings → Branches → Add branch ruleset** (or "Add
classic branch protection rule") for `main`:

- Require a pull request before merging
- Require status checks to pass, and select **AI review guardrail** and
  **Backend tests and 50-scenario evals** (they are selectable once they have run on a PR,
  which Step 6.5 just did)

From now on nothing reaches `main` without passing the evals and the AI review.

---

## Part 7. Deploy it live for free

Order matters: database, then backend, then dashboard, then connect them.

### 7.1 Database: Supabase

1. supabase.com → sign up → **New project**. Name `tradeguard`. Region: **Southeast Asia
   (Singapore)**. Generate a database password that uses **letters and digits only** (symbols
   would need URL-encoding) and save it.
2. When the project is ready, open **Database → Extensions**, search `vector`, and enable it.
3. Click **Connect** at the top. Choose **Session pooler** and copy the connection string. It
   looks like this:

   ```
   postgresql://postgres.abcdefghijklmnop:[YOUR-PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres
   ```

   Replace `[YOUR-PASSWORD]` with your password. Use the **Session pooler** string, not
   "Direct connection": the direct one is IPv6-only on the free plan and Render cannot reach it.

### 7.2 Backend: Render

1. render.com → sign up with GitHub.
2. **New → Blueprint** → select your `tradeguard-ai` repository. Render reads `render.yaml`
   and proposes a web service `tradeguard-api` and a Key Value instance `tradeguard-kv`, both
   on the free plan, in Singapore.
3. It asks for `DATABASE_URL`: paste the Supabase string from 7.1. Click **Apply**.
4. Wait for the first deploy (5–10 minutes). Your backend URL is shown at the top of the
   service page, for example `https://tradeguard-api.onrender.com`.

If Render asks for a payment card for the Blueprint, create the two pieces by hand instead:
**New → Key Value** (name `tradeguard-kv`, Free, Singapore; copy its *Internal Key Value URL*),
then **New → Web Service** → your repository → Language **Docker**, Root Directory `backend`,
Instance Type **Free**, Region Singapore, Health Check Path `/health`, and environment
variables `ROLE=all`, `DATABASE_URL=<Supabase string>`, `REDIS_URL=<internal Key Value URL>`.

**Check:** open `https://YOUR-BACKEND.onrender.com/health` → `{"status":"ok",...}`, and
`/api/system` → `"store":"postgres","bus":"redis"`. Then from your computer:

```bash
python scripts/smoke_test.py https://YOUR-BACKEND.onrender.com
```

5. Add your LLM key: service → **Environment** → add `GROQ_API_KEY` → Save (it redeploys).

### 7.3 Dashboard: Vercel

1. vercel.com → sign up with GitHub → **Add New → Project** → import `tradeguard-ai`.
2. Set **Root Directory** to `frontend`. Framework preset: Vite (detected).
3. Under **Environment Variables** add `VITE_API_URL` = `https://YOUR-BACKEND.onrender.com`
   (no trailing slash).
4. **Deploy**. Your dashboard URL looks like `https://tradeguard-ai.vercel.app`.

### 7.4 Connect them

On Render → service → **Environment**, add:

| Key | Value |
|---|---|
| `DASHBOARD_URL` | your Vercel URL, no trailing slash (used in Slack messages) |
| `CORS_ORIGINS` | your Vercel URL (locks the API to your dashboard; leave unset to allow any origin) |

Save. **Check:** open your Vercel URL. It behaves like Part 3, and the header says
"Prices: Binance, live" (or Coinbase / synthetic if that region is blocked; the app handles it).

### 7.5 Keep the free backend awake

Render's free web services sleep after 15 minutes without traffic, and a sleeping server cannot
answer a Slack click within Slack's 3-second limit.

1. uptimerobot.com → sign up → **New monitor** → type HTTP(s).
2. URL: `https://YOUR-BACKEND.onrender.com/health`, interval 5 minutes. Create.

**Check:** after 20 minutes the monitor shows "Up" and the dashboard loads instantly.

What "24/7" means on free hosting: the backend never stops, but when nobody has the dashboard
open it switches to **idle mode** (slow stream, routine alerts only, no Slack escalations) so
it stays inside free quotas and does not fill your Slack channel overnight. Opening the
dashboard or pressing a chaos button wakes it within seconds. To keep escalating while idle,
set `IDLE_ESCALATIONS=true`; to run at full speed always (paid hosting), set `IDLE_MODE=false`.

---

## Part 8. Slack escalation

**Step 8.1** Create a free workspace at slack.com if you do not have one. Create a channel,
for example `#compliance-escalations`.

**Step 8.2** Open `slack/manifest.yml` and replace `YOUR-BACKEND.onrender.com` with your real
backend host from 7.2.

**Step 8.3** api.slack.com/apps → **Create New App → From a manifest** → choose your
workspace → paste the manifest (YAML tab) → **Next → Create**.

**Step 8.4** **Install to Workspace → Allow**.

**Step 8.5** Collect three values:

| Value | Where |
|---|---|
| `SLACK_BOT_TOKEN` | **OAuth & Permissions** → Bot User OAuth Token (starts with `xoxb-`) |
| `SLACK_SIGNING_SECRET` | **Basic Information** → App Credentials → Signing Secret → Show |
| `SLACK_CHANNEL_ID` | In Slack, click the channel name → bottom of the About tab (starts with `C`) |

**Step 8.6** Render → service → **Environment** → add all three → Save. Wait for the redeploy.
`/api/system` should now show `"slack":true,"slack_interactive":true`.

If the channel is private, invite the bot: type `/invite @TradeGuard AI` in the channel.

**Step 8.7** Test the loop.

1. Open your dashboard and click **Simulate market manipulation**.
2. Within seconds, messages appear in Slack with the evidence, the agent's reasoning and three
   buttons.
3. Click **Approve**, **Freeze Account** or **Dismiss**.

**Check:** the Slack message updates to show who decided; the dashboard case flips to "Decided
by a human"; the Audit trail shows `human decision` and `memory written`; "What the agent
learned" lists it. Dismiss the same kind of case twice (the "possible collusion" wash-trading
case between two institutional accounts is designed for this) and the third one is cleared by
the agent, marked "Cleared from precedent".

Testing Slack against your local machine (optional): Slack needs a public URL. Run
`cloudflared tunnel --url http://localhost:8000` (free, no account), put the printed
`https://….trycloudflare.com/slack/events` into your Slack app under **Interactivity &
Shortcuts → Request URL**, and put the Slack values in your local `.env`.

---

## Part 9. Your two-minute demo

1. Open the dashboard. Point at the big number: "This is the share of alerts the agent
   resolved alone. The design target is 80%."
2. Click **Simulate flash crash**. BTC shows a "simulated shock"; leverage alerts pour in.
   Most get an automatic warning; the over-cap ones wait for a human.
3. Open a resolved case: "Every score is a sum of named factors. Here is each step the agent
   took, with timings."
4. Open a waiting case, then show the same case in Slack. Click **Freeze Account**. Both update.
5. Audit trail → **Verify hash chain**: "Every action is in a tamper-evident log."
6. Show the blocked pull request from Step 6.5: "An AI reviews AI-written code here. This PR
   tried to let the agent freeze accounts; it could not be merged."
7. Show the eval report on any CI run: "50 scenarios replay on every commit. One unsafe action
   fails the build."

Be ready to explain the choices in `specs/07-decision-log.md`; interviewers ask about those.

Once your deployment is live, replace `docs/dashboard.png` and `docs/audit.png` with screenshots
of your own dashboard (the bundled ones come from a local test run on the synthetic feed) and
put your live URL at the top of `README.md`.

---

## Part 10. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Activate.ps1 cannot be loaded` | Run `Set-ExecutionPolicy -Scope Process RemoteSigned`, then activate again |
| `ModuleNotFoundError: app` when running tests | Run commands from inside `backend/` with the virtual environment active |
| Dashboard says "Backend unreachable" locally | The backend is not running on port 8000, or `VITE_API_URL` points elsewhere |
| Dashboard says "Live over polling" | WebSockets are blocked on your network; it still works, just less smoothly |
| "Prices: synthetic feed" | Binance and Coinbase are unreachable from that network or region. Cosmetic only. To try another region, redeploy Render in Frankfurt |
| Docker: `port is already allocated` | Something else uses 5432, 6379, 8000 or 5173. Stop it, or change the left-hand port in `docker-compose.yml` |
| Render deploy fails with `Could not apply the database schema … vector` | Enable the `vector` extension in Supabase (7.1 step 2) |
| Render log: `connection refused` / `Network is unreachable` to Supabase | You used the Direct connection string. Use **Session pooler** (7.1 step 3) |
| Render log: `password authentication failed` | Wrong password, or it contains symbols. Reset it in Supabase to letters and digits |
| Slack shows a warning triangle when you click a button | The backend was asleep (set up 7.5), or the Request URL in the Slack app is wrong, or `SLACK_SIGNING_SECRET` is missing or wrong |
| No Slack messages | Check `/api/system` shows `"slack":true`; check `SLACK_CHANNEL_ID` starts with `C`; private channel needs `/invite`; in idle mode escalations only start once the dashboard is open |
| The backend address shows only `{"service":"TradeGuard AI",...}` | That is the backend's home page and means it is running. Status is at `/api/system`; the dashboard is the other address (port 5173 locally) |
| `/api/system` shows `"llm":{"enabled":false}` | The key is not being read. Run `python scripts/check_llm.py`: it names the cause (line still starts with `#`, file called `.env.txt`, wrong folder, not restarted) |
| Backend log shows `chat/completions "HTTP/1.1 404 Not Found"` | The model name is not available on your key. Current code switches model by itself and logs it; if you pinned `LLM_MODEL`, remove or update that line |
| Backend log shows `401` on the LLM call | The key is wrong or revoked. Create a new one and paste it again |
| "Second opinion: rules only" after adding a key | The service was not restarted, or the key has a typo. The backend log line at startup says which provider is active |
| LLM reason says "per-minute budget reached" | Working as designed. Raise `LLM_MAX_PER_MIN` if your provider limits allow |
| AI review check fails with "the LLM review did not run" | Add the `GROQ_API_KEY` repository secret (6.4). To allow merges without an LLM, set repository **variable** `AI_REVIEW_REQUIRE_LLM` to `false` |
| AI review: HTTP 413 or "request too large" on a huge PR | Set repository variable `AI_REVIEW_MAX_DIFF_CHARS` lower (for example `12000`), or split the PR |
| `npm run typecheck` reports an error | The build (`npm run build`) does not depend on it, so deploys still work. The message names the file and line to fix |

---

## What was verified, and what your first run verifies

(Delete this section once your own CI run is green.)

The code was written and tested in a sandbox without internet access and without several of
the libraries, so here is exactly what has and has not been executed.

**Executed and passing before delivery**

- All 50 eval scenarios, and 74 unit tests: detectors, risk scoring, the autonomy policy, the
  human review flow, memory, the audit hash chain, Slack message construction, the PR
  guardrail's deterministic rules, the LLM client against a scripted fake provider (retired
  model, blocked model, bad key, rate limit), and a full-system test that boots every service
  in memory, fires a chaos scenario and reviews a case.
- Every SQL statement except the two pgvector ones, prepared and executed against a real
  PostgreSQL 16.
- The dashboard, bundled and driven in a real browser against the real service layer (the two
  screenshots in `docs/` are from that run): live view, chaos button, human review, audit
  search and verification, memory view, mobile layout.
- A 90-second soak run of the whole system: 0 failed triages, audit chain intact, autonomous
  rate about 80%.

**Not executed there, so your Part 2–4 and the first CI run are the real test**

- The real `langgraph` package (a stand-in with the same interface was used locally).
- FastAPI route handlers (`app/main.py`), `asyncpg` against Postgres, the Redis client, the
  two pgvector statements, the Slack Bolt handler, and the live Binance / Coinbase sockets.
- A live call to Groq, Gemini or Claude. `python scripts/check_llm.py` makes one for you.
- `npm install`, the real TypeScript typecheck against React's types, and the Vite/Tailwind
  build (types were checked against simplified stand-ins).
- Docker builds, Render, Vercel and Supabase themselves.

These parts use standard, documented APIs and were written carefully, but "carefully" is not
"run". The CI job **Postgres (pgvector), Redis and API smoke test** exercises almost all of
them together on the first push. If anything fails, the error message points at the exact
line, and it is usually a one-line fix.

---

## Environment variable reference

All optional. Defaults in brackets. Full list with comments: `.env.example`.

| Variable | Purpose |
|---|---|
| `ROLE` [`all`] | `all`, `api`, `ingestor` or `agent` |
| `DATABASE_URL` | Postgres with pgvector. Unset = in-memory store |
| `REDIS_URL` | Redis. Unset = in-memory bus (single process only) |
| `DASHBOARD_URL` [`http://localhost:5173`] | Link target in Slack messages |
| `CORS_ORIGINS` [`*`] | Comma-separated allowed origins |
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY` | One LLM key. None = rules only |
| `LLM_PROVIDER` [`auto`], `LLM_MODEL`, `LLM_MODE` [`selective`] | Provider, model, and when to consult it (`off`, `selective`, `always`) |
| `LLM_MAX_PER_MIN` [`3`], `LLM_MAX_PER_DAY` [`100`] | LLM call budget |
| `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_CHANNEL_ID` | Slack escalation |
| `ALLOW_DASHBOARD_REVIEW` [`true`] | Let dashboard visitors decide escalations |
| `MARKET_FEED` [`auto`], `SYMBOLS` [`BTCUSDT,ETHUSDT,SOLUSDT`] | Price feed |
| `EXPOSURE_ESCALATION_USD` [`50000`], `CONFIDENCE_FLOOR` [`0.70`] | Autonomy policy thresholds |
| `RESTRICTED_COUNTRIES` [`IR,KP,CU`] | Demo list of restricted jurisdictions |
| `IDLE_MODE` [`true`], `IDLE_ESCALATIONS` [`false`] | Free-tier idle behaviour |
| `MAX_PENDING_REVIEWS` [`8`], `REVIEW_SLA_MINUTES` [`120`] | Reviewer back-pressure and expiry |
| `RETENTION_MAX_CASES` [`5000`], `RETENTION_MAX_AUDIT` [`30000`] | Storage retention |
