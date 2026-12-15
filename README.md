# EventQRapp Agentic AI

Python service for EventQRapp, built with FastAPI and LangGraph.

## What works today (playbook version 2, phases 1–12)

- **Root graph:** conversation subgraph, then planning subgraph once the requirements are complete, the review of the plan, and the
  execution of an approved one; planning returns to the questions when something has to be put right (at most three times in a run).
- **Validation:** every rule the platform applies is checked by code (`design/ARCHITECTURE.md` 4.1); a problem is asked again with
  its reason.
- **Suggested sessions:** when a number of sessions is asked for without names, "Suggest them" offers names from the model with
  times shared out by rule; used only when accepted.
- **No assumptions:** what the user says is taken and not asked again; everything else is asked as a question with options to pick
  or a box to type in, up to four at a time. Unclear values (a date without a year, "6:00", part of a name, anything only the
  model read) are offered to confirm. Answers are checked by rule. See `design/ARCHITECTURE.md` 2.5.
- **Details asked** (as in Add Event): title, category (and its kind), date, start and end, location, host name, 10-digit contact
  number, invitation type, RSVP and its last date, food preference and choices, one or several sessions, description; optionally
  the number of guests; administrators first name the organizer.
- **Planning:** one typed `EventPlan` built from the answers and the platform's settings, following its rules. Every value records
  whether the user or the platform set it.
- **Platform reads:** as the signed-in user: profile, categories, the administrator's switches, price and GST, organizers.
- **Price:** set only by the administrator and never taken from the user. There are no ticket tiers and no capacity.
- **Restrictions:** the assistant only plans and creates new events. Payments and billing, passwords, personal data, accounts, invitations,
  existing events, staff and settings are refused with the steps to do it yourself. Sensitive details typed by a user are removed
  before anything keeps them, and the backend client can make only a fixed list of calls. See `design/ARCHITECTURE.md` 2.4.
- **Approval:** the plan is shown with each value's source, the price and what approving means, and the decision is asked as a
  question (Approve, Edit, Reject). Approve and Reject count only as the option of that exact version. A change in words (or a picked
  detail) edits the plan, asks only what the change leaves open, and the new version needs its own approval. Old, repeated and other
  users' decisions are refused, and a platform change since the plan was shown makes a new version instead of an approval.
  `require_approval` (`app/graph/review/approvals.py`) is the check every write passes.
- **Write tools** (`app/tools/custom/`): `create_event`, `create_session`, `get_event`, `get_sessions`, as the signed-in user, only for
  an approved plan, sending only what was approved. A repeated call creates nothing twice: the event carries the same
  `Idempotency-Key`, sessions are looked for before they are sent, and every creation is recorded. See
  `design/ARCHITECTURE.md` 6.1, including the two cases only the backend can close.
- **Execution:** approving creates the event and then its sessions in the plan's order, reads them back and compares them with the
  approved plan; only what was read back is reported as created and matching. A failure keeps what was made and asks **Try again**
  (only the rest is sent) or **Stop here**; the same after a restart or a turn that died, and nothing is sent until the user
  chooses. The reply ends with the event id and the next steps in the app (guests, then paying for and sending invitations).
  See `design/ARCHITECTURE.md` 4.2.
- **Persistence:** MongoDB checkpoints and agent records (threads, messages, runs, approvals, writes), one active run per thread.

- **Chat screens:** the web (Event Assistant) and the app (Assistant button on the events list) call this service with the signed-in
  person's token and draw its questions, plan, approval, progress and result. See `design/ARCHITECTURE.md` 10.1.
- **Hardening:** per-person limits, structured JSON logs, message retention, readiness checks, Hindi and Bengali refusals (also in
  Latin letters), and a scenario suite and an evaluation set (`evaluation/`). See `design/ARCHITECTURE.md` 10.

Not built: reading the details of an event written in Hindi or Bengali (the refusals are), and the optional venue lookup.
**Approving a plan creates a real event** on the backend the service points at.

## HTTP API

All agent routes need `Authorization: Bearer <LGPSM access token>`. The token is checked by asking the backend who it belongs to;
it is never stored or logged.

| Request | Purpose |
|---|---|
| `POST /api/agent/threads` `{"message": "...", "organizer_id": "..."}` | Start a conversation (`organizer_id` is optional, administrators only) |
| `POST /api/agent/threads/{thread_id}/messages` `{"answers": {"start_time": "18:00"}, "message": "..."}` | Answer the questions (by id), type a message, or both; or ask something new |
| `GET /api/agent/threads` | Your own saved conversations, newest first (while their messages are kept) |
| `GET /api/agent/threads/{thread_id}` | Where it stands, with the messages |
| `GET /api/agent/approvals/{approval_id}` | One plan version and its status |
| `POST /api/agent/approvals/{approval_id}` `{"decision": "approve"}`, or `"reject"`, or `{"decision": "edit", "change": "..."}` | Decide on that exact version (same effect as answering the question) |
| `GET /api/health` | Liveness: the process is up |
| `GET /api/health/ready` | Readiness: 200 when the agent's database and the platform answer (the model is reported, not required), else 503 |
| `POST /api/chat` | Old plain model chat, without sign-in or restrictions. **Off** unless `AGENT_ENABLE_PLAIN_CHAT=true`; local development only |

The reply holds `thread_id`, `status`, `reply` (text to show), `intent`, `collected` (what is known so far), `questions`,
`missing_fields`, `plan`, `approval` (`approval_id`, `revision`, `status`), `event_id`, `execution` (while and after creating: `steps`
with their status and attempts, `differences`, and `checked`, whether it was read back), `error` and `restricted`. Each question is:

```json
{"id": "start_time", "header": "Start time", "type": "time", "text": "What time does it start?",
 "options": [{"value": "10:00", "label": "10:00 AM"}], "allow_custom": true, "required": true}
```

Send an option's `value`, or the typed text, under the question's `id`.

**Tasks on existing events** (edit, cancel, delete, guests, staff) use the same calls: the questions come with status `needs_input`, the
confirmation is the question `task_confirm`, and the task ends with status `task_done` and what happened in `reply`.
Errors: 401 sign in again, 403 not allowed (check-in staff cannot create events), 404 not your conversation, 409 a decision for an earlier version or already made, previous message
still running or answers sent when nothing was asked, 422 invalid request or an answer to a question that was not asked, 429 too many requests, 503 backend or database unavailable.

**Browsers:** only the addresses in `AGENT_CORS_ORIGINS` may call this service. **Limits:** 20 messages a minute and 15 new
conversations an hour for each person (429 with `Retry-After`; counted per process).

**Where the backend is:** `AGENT_LGPSM_BACKEND_BASE_URL`. The default is the deployed server; point it at a local or test backend
while developing, because users' tokens are sent there and approving a plan creates events there.

## Design documents

- `design/ARCHITECTURE.md`: business rules, layers, workflow, backend calls, open decisions.
- `design/PLAYBOOK.md`: phases, acceptance gates and prompts.
- `python design/build_documents.py` makes the Word and PDF copies in `docs/` (ignored by git; needs pandoc and Google Chrome).

When the platform's rules change, update these two files in the same change as the code.

While `status` is `awaiting_approval`, send the chosen option's `value` as the answer to `approval` (it names the plan version), or a
change as `message`. A typed "yes" or "approve" decides nothing.

While `status` is `execution_paused`, send the chosen option's `value` as the answer to `execution` (Try again or Stop here). When it
carries no question (the turn that was creating it failed), send any message to be asked. A reading made while a run is creating
says `in_progress`.

## Using the service from code

```python
from app.services.agent_service import agent_service

result = agent_service.invoke({"thread_id": "t1", "user_id": "<authenticated user id>", "user_request": "Host an AI Summit in Goa"})
```

Without a `platform` argument the agent cannot ask the backend: the category stays unmatched and the price is marked as assumed.

| `status` | Meaning |
|---|---|
| `needs_input` | Paused; `__interrupt__[0].value` holds `questions`, `collected`, `missing_fields` and `question` (as text). Reply on the same thread with `answers={...}` and/or `user_request`. |
| `awaiting_approval` | Paused on a plan; `__interrupt__[0].value` holds `plan`, `approval`, the question (`approval`, or `edit_request` after Edit) and the summary as text. |
| `completed` | The event and sessions are on the platform and were read back matching the plan; `event_id` holds the event. |
| `completed_with_differences` | Created and read back, but something differs; the reply and `execution.differences` say what. |
| `execution_paused` | A step failed or was interrupted; `__interrupt__[0].value` holds the question `execution` (Try again, Stop here). |
| `execution_stopped` | Ended before everything was created and checked; the reply says what is on the platform. |
| `approved` | Approved without a signed-in `platform` (code, notebooks): nothing was created. |
| `rejected` | The plan was discarded. |
| `planning_failed` | `planning_error` holds `code`, `message`, `fields`, `details`: a problem remained after three returns to the questions, or the data was unusable. |
| `general_query_handled`, `update_event_deferred`, `manage_sessions_deferred` | Not an event-creation request. |
| `max_iterations_reached` | Four rounds in a row added nothing, or thirty rounds passed. |
| `not_permitted` | The request is something the assistant does not do; `reply` says why and gives the steps. |

Run records are `waiting` (paused for an answer or a decision), `completed` or `failed`. A new request after a finished one starts with empty
requirements. `user_id` is required and must come from authentication, never from the conversation.

## Project layout

- `app/api/`: HTTP routes.
- `app/core/`: application configuration.
- `app/graph/`: state, root graph, `conversation/`, `planning/` (with `validation.py`), `review/` (approval and edits), `execution/`
  (creating, reading back, reporting).
- `app/schemas/`: requirement, plan, chat and persistence models.
- `app/prompts/`: prompts (intent, extraction, description suggestion; the rest are placeholders).
- `app/persistence/`: MongoDB checkpointer, repositories and indexes.
- `app/services/`: model access, platform access, policy and privacy rules, billing rates, API replies, agent, thread and approval services.
- `app/utils/`: date, time and phone reading, errors.
- `app/tools/custom/`: the backend client, read tools and the event and session write tools; `app/tools/mcp/`: placeholders.
- `evaluation/`: the evaluation set, its runner and the saved results.
- `design/`: architecture, playbook and the target workflow.
- `tests/`, `notebooks/`.

## Development

Install `requirements.txt` (Python 3.12), copy `.env.example` to `.env` and adjust it, then run
`uvicorn app.main:app --reload`. API documentation is at `/docs`.

Needs for the real flow: MongoDB (`AGENT_MONGO_URI`) and Ollama with `AGENT_LLM_MODEL`.

**Production model (Google AI):** set `AGENT_LLM_PROVIDER=google`, `AGENT_PRODUCTION_LLM_API_KEY` (in the host's environment, never in a file
in the repository) and `AGENT_LLM_MODEL` (a Google model name; the default is an Ollama one and is refused). The model only reads the
request and suggests wording; each reading is checked by rules against the person's words, and what it is sent has had passwords, card
numbers, codes and ID numbers removed. It is never sent a token, a price or platform data. If a call fails or is out of quota the rules
carry on. Check the Google AI terms on data use before real organizers' requests go to it. `/api/health/ready` reports the model as
configured without calling Google. Check the key and model name with `python -m app.check_model` (it makes one real call): the chat
itself does not show a failed model.

### Tests

```bash
pytest                                                   # no model or database needed
AGENT_TEST_MONGO_URI=mongodb://localhost:27017 pytest    # adds the database tests (throw-away database, dropped afterwards)
# also runs the real backend locally in test mode (its .env is not read): checks the read and write tools and the execution of
# approved plans, with lost answers, turns that die and repeats
AGENT_TEST_BACKEND_DIR=../Project/Backend/LGPSM-backend AGENT_TEST_MONGO_URI=mongodb://localhost:27017 pytest
ruff check app tests evaluation
python -m evaluation.run --model rules                   # the evaluation set, no model (or --model ollama:gemma2:2b)
```

### Try the conversation

```bash
python notebooks/notebook_support.py            # in the terminal, against the stand-in backend; add --model to use Ollama
```

Pick an option by its number or type an answer. Nothing is sent anywhere: an approved plan is created only inside the stand-in.

### Notebooks (visual checks)

Open `notebooks/root_workflow_alignment.ipynb` with the `.venv` kernel; each notebook links to the others. Diagrams are drawn
locally from the compiled graphs (dashed = conditional, orange = loops back). The model is switched off by default so results repeat;
call `use_model(True)` to use Ollama. No MongoDB or internet is needed.

## Persistence notes

- Collections: `agent_threads`, `agent_messages`, `agent_runs`, `agent_run_locks`, `agent_approvals`, `agent_writes`, plus the
  checkpointer's own. Indexes are created on first use (`app/persistence/indexes.py`).
- The agent database is separate from the LGPSM business data; this service never touches the platform's database (events and
  sessions are created through the backend). Give it its own database user.
- **Keep `agent_writes`:** a record that is removed would let the same event or session be created again.
- **Retention:** messages expire after `AGENT_MESSAGE_RETENTION_DAYS` (90); thread locks expire; threads, approvals and write records do not. Messages contain what people typed: shorten the period if the policy asks for it.

## Production Deployment Using Docker on Ubuntu VPS

The service runs as one container (`api`, built from `Dockerfile`, defined in `docker-compose.yml`). MongoDB and Google Gemini are
**external**: there is no database or model container. The container listens on `0.0.0.0:8000` inside Docker, but Compose publishes
it only on the VPS's loopback (`127.0.0.1:8000`), so only the VPS's Nginx can reach it.

Where a command runs is marked: **[VPS]** on the Ubuntu server (over SSH), **[LOCAL]** on your own development machine.

Verified from the code: the entry point is `app.main:app`; configuration is read from `AGENT_*` environment variables (and a `.env`
file, which the image does not contain); there is no startup or shutdown hook, and no local file is written, so no volume is
needed; the per-person rate limits are counted in memory per process, so the container deliberately runs **one** Uvicorn worker.

### 1. Docker Engine prerequisites **[VPS]**

Ubuntu 22.04 or 24.04, a user with `sudo`, and outbound internet access (to MongoDB, Google AI and the LGPSM backend).
Install Docker Engine from Docker's official apt repository:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
```

Optional, so `sudo` is not needed for Docker (log out and in again afterwards; note that this gives the user root-equivalent power):

```bash
sudo usermod -aG docker $USER
```

### 2. Verify Docker Compose **[VPS]**

Compose v2 is installed as a plugin by the step above (the command is `docker compose`, with a space).

```bash
docker --version
docker compose version
sudo docker run --rm hello-world
```

### 3. Clone the repository **[VPS]**

```bash
sudo mkdir -p /opt/eventqrapp && sudo chown $USER:$USER /opt/eventqrapp
git clone <YOUR_REPOSITORY_URL> /opt/eventqrapp/EventQRapp_Agentic_AI
cd /opt/eventqrapp/EventQRapp_Agentic_AI
```

### 4. Create and configure `.env` **[VPS]**

`.env` is ignored by git and by `.dockerignore`; it is never part of the image. Compose passes it to the container when it starts.
Never commit it, paste it into chat or e-mail, or put it in a ticket. Use one of the two ways below.

**Option A: create it on the VPS (simplest)** **[VPS]**

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

**Option B: copy a file you prepared on your own machine, over SSH** **[LOCAL]**

```bash
scp .env <vps_user>@<VPS_PUBLIC_IP>:/opt/eventqrapp/EventQRapp_Agentic_AI/.env
```

Then on the **[VPS]**, restrict it so only your user can read it, and check git does not see it:

```bash
chmod 600 /opt/eventqrapp/EventQRapp_Agentic_AI/.env
cd /opt/eventqrapp/EventQRapp_Agentic_AI && git status --short    # .env must not be listed
```

The `.env` for your own machine usually points at Ollama and a local MongoDB; the VPS needs its own file with the production values below.

Set at least these (all names start with `AGENT_`; do not put quotes around values):

| Variable | Production value |
|---|---|
| `AGENT_LLM_PROVIDER` | `google` |
| `AGENT_LLM_MODEL` | a Google model name (the default is an Ollama one and is refused) |
| `AGENT_PRODUCTION_LLM_API_KEY` | your Google AI API key |
| `AGENT_MONGO_URI` | the remote MongoDB connection string (use a database user of its own) |
| `AGENT_MONGO_DATABASE_NAME` | `lgpsm_agent` (or your own name) |
| `AGENT_LGPSM_BACKEND_BASE_URL` | the LGPSM backend. **Approving a plan creates real events there** |
| `AGENT_CORS_ORIGINS` | the exact web addresses allowed to call the service, e.g. `https://app.example.com` |
| `AGENT_ENABLE_PLAIN_CHAT` | `false` (it has no sign-in) |

`AGENT_LLM_BASE_URL` (Ollama) is not used with `google`. Do not use `localhost` in `AGENT_MONGO_URI`: inside the container it means the
container itself, not the VPS. Check the MongoDB provider (e.g. Atlas) allows connections from the VPS's public IP.

### 5. Build the image **[VPS]**

The image is built from `python:3.12-slim` and leaves out the development tools listed in `requirements.txt` (pytest, pytest-asyncio, ipykernel, ruff), which the application does not import. Run the tests and lint from your development environment, not in the container.

```bash
docker compose build
```

### 6. Start the application **[VPS]**

```bash
docker compose up -d
```

### 7. Check container status **[VPS]**

```bash
docker compose ps          # STATUS shows "healthy" after about 20-30 seconds
docker inspect --format '{{.State.Health.Status}}' eventqrapp-agent
```

### 8. View logs **[VPS]**

Logs are JSON lines on standard output; Docker keeps at most 5 files of 10 MB.

```bash
docker compose logs -f --tail=100 api
```

### 9. Test the health endpoints **[VPS]**

```bash
curl -s http://127.0.0.1:8000/api/health
curl -s -i http://127.0.0.1:8000/api/health/ready
```

`/api/health` answers `{"status":"ok",...}` while the process is up. `/api/health/ready` returns 200 with `"status":"ready"` when MongoDB and
the LGPSM backend answer (the model is reported, not required), otherwise 503 `not_ready` with the failing check (`database`,
`platform`). The health check in `docker-compose.yml` uses only `/api/health`, so a short outage elsewhere does not mark the container
unhealthy. These calls write nothing. Do not test by creating events.

Confirm the port is not public (from your **[LOCAL]** machine; this should fail or time out):

```bash
curl --max-time 5 http://<VPS_PUBLIC_IP>:8000/api/health
```

### 10. Restart the application **[VPS]**

```bash
docker compose restart api
```

After editing `.env`, recreate the container instead (a restart does not re-read it):

```bash
docker compose up -d --force-recreate
```

`restart: unless-stopped` restarts the container if the process dies and after a VPS reboot (Docker is enabled at boot). To test it:
`docker kill eventqrapp-agent`, then `docker compose ps` shows it start again within seconds. A container you stopped on purpose with `docker compose stop` stays stopped.

### 11. Update after Git changes

On your **[LOCAL]** machine, push the change:

```bash
git push origin main
```

Then on the **[VPS]**:

```bash
cd /opt/eventqrapp/EventQRapp_Agentic_AI
git pull
docker compose up -d --build
docker image prune -f
curl -s http://127.0.0.1:8000/api/health/ready
```

### 12. Stop the application **[VPS]**

```bash
docker compose stop      # stop, keep the container
docker compose down      # stop and remove the container (nothing is lost: state is in MongoDB)
```

### 13. Troubleshooting common Docker errors **[VPS]**

| Symptom | Likely cause and fix |
|---|---|
| `permission denied ... /var/run/docker.sock` | The user is not in the `docker` group: use `sudo`, or add the user and log in again. |
| `env file .../.env not found` | Create it: `cp .env.example .env`. |
| `Bind for 127.0.0.1:8000 failed: port is already allocated` | Something else uses port 8000: `sudo ss -ltnp \| grep 8000`. Stop it, or change the left-hand port in `docker-compose.yml` (and in Nginx). |
| Container restarts in a loop | `docker compose logs --tail=100 api`. A `ValidationError` names a bad `AGENT_*` value (e.g. a number out of range). |
| `/api/health/ready` is 503, `database` false | `AGENT_MONGO_URI` wrong, user/password wrong, or the VPS IP is not allowed in the provider's network access list. `localhost` will not work. |
| `/api/health/ready` is 503, `platform` false | The LGPSM backend address is wrong or the backend is down. |
| `model` false in `/ready` | With `google`, the API key is empty or `AGENT_LLM_MODEL` is still the Ollama default. |
| Browser calls fail with a CORS error | Add the exact origin (scheme and host, no trailing path) to `AGENT_CORS_ORIGINS`, then `docker compose up -d --force-recreate`. |
| `.env` change has no effect | Recreate the container: `docker compose up -d --force-recreate`. |
| Build fails while installing packages | Check the network and disk (`df -h`); retry `docker compose build --no-cache`. |
| Disk fills with images | `docker image prune -f` (and `docker builder prune -f`). |

### 14. Nginx reverse proxy configuration **[VPS]**

This repository does not change your Nginx. Add a server block like the following (e.g. `/etc/nginx/sites-available/eventqrapp-agent`,
linked into `sites-enabled`), replacing the domain name:

```nginx
server {
    listen 80;
    server_name agent.example.com;

    client_max_body_size 5m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;

        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # a run can make several model calls
        proxy_connect_timeout 10s;
        proxy_send_timeout    300s;
        proxy_read_timeout    300s;
    }
}
```

Do not add CORS headers in Nginx: the application already sets them from `AGENT_CORS_ORIGINS`. Then:

```bash
sudo nginx -t
sudo systemctl reload nginx
```

### 15. HTTPS guidance **[VPS]**

Point the domain's DNS `A` record at the VPS, open ports 80 and 443 in the firewall (and keep 8000 closed), then use Let's Encrypt:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw enable
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d agent.example.com
sudo certbot renew --dry-run
```

Certbot adds the `listen 443 ssl` block and the redirect from HTTP to HTTPS. Access tokens travel in the `Authorization` header, so the
service must only be reached over HTTPS. Afterwards set the web app's API address to `https://agent.example.com`, and keep
`AGENT_CORS_ORIGINS` to the exact `https://` addresses of the website. Docker publishes ports through its own firewall rules that `ufw` does not
filter, which is why the Compose file binds to `127.0.0.1`: do not change it to `8000:8000`.
