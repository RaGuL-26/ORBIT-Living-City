# ORBIT — Living City

ORBIT is a persistent town simulation prototype with individual resident minds. The frontend is a live city dashboard; the backend stores residents, relationships, events, memories and world state in SQLite. When an OpenAI API key is configured, residents receive individual model-driven decision turns through the OpenAI Responses API.

## The important difference in v0.2

The first prototype used browser-side random rules. This version moves simulation state to a Python server and adds a real model integration. The map uses animated 2D canvas characters (not 3D meshes):

- **Individual agent turns:** each resident gets a separate model request with their own profile, needs, current situation, relationship notes and recent memories.
- **Persistent memory:** each resident has a bounded personal memory log saved to SQLite.
- **Relationships:** model decisions can create or change relationship records, which affect later context.
- **Consequences:** decisions can affect needs, money, relationship trust, state and the city event timeline.
- **Resident conversations:** use “Talk to them” to send a message to one resident's individual character prompt.
- **Live simulation:** the server advances world time and schedules residents in a rotating queue.
- **Animated resident avatars:** small shaded, round-faced characters with varied hair, face and clothing colours, breathing/blinking idle motion, tiny walking cycles and smooth interpolation when a resident changes location.
- **Spread-out neighbourhoods:** homes are distributed across the eight districts; existing v0.2 databases are migrated once so the city is not clustered into one corner.
- **Game-like interface:** city map, resident dossier, searchable directory, event timeline, AI status and speed/pause controls.

## Run locally

Requires Python 3.11 or newer.

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate
pip install -r requirements.txt
```

Copy `.env.example` to `.env`, add your API key, then load the environment variables before starting the server. On Windows PowerShell:

```powershell
Copy-Item .env.example .env
$env:OPENAI_API_KEY="your-key-here"
$env:ORBIT_MODEL="gpt-6-luna"
uvicorn backend.main:app --reload
```

Open http://127.0.0.1:8000.

You can run the world with no key in disconnected/demo mode, but model-driven decisions and resident conversations will remain disabled. The UI says so explicitly; it will not pretend rule-based behavior is AI.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | empty | Server-side key; never put this in frontend code or commit it |
| `ORBIT_MODEL` | `gpt-6-luna` | Model name accessible to your API project |
| `ORBIT_DECISIONS_PER_TICK` | `2` | How many separate residents receive a model turn per cycle |
| `ORBIT_AI_CONCURRENCY` | `2` | Maximum concurrent resident requests |
| `ORBIT_TICK_SECONDS` | `3` | Real seconds per movement / world update |
| `ORBIT_AI_INTERVAL_TICKS` | `7` | World updates between AI batches (default AI cadence ≈ 21 seconds) |
| `ORBIT_DB_PATH` | `./data/orbit.sqlite3` | SQLite database file location |

Each AI turn is a billable model request. With 250 agents, cost and rate limits matter. ORBIT staggers residents through a rotating queue instead of sending 250 requests every tick. Raise the number of AI decisions per tick only after checking your model pricing and rate limits.

## API endpoints

- `GET /api/health` — server and AI connection status
- `GET /api/state` — world, metrics, residents and latest events
- `GET /api/residents/{id}` — private resident record, including memory and relationship details
- `POST /api/control` — pause/resume and set speed
- `POST /api/residents/{id}/interact` — talk to a resident using their character prompt
- `POST /api/agents/{id}/think` — trigger an individual resident decision immediately

## Persistence and hosting

SQLite is persistent on a normal local machine. For cloud hosting, mount a persistent disk/volume and set `ORBIT_DB_PATH` to a file on that volume. Without a persistent volume, many hosting providers may reset the database on redeploy or restart. Keep `OPENAI_API_KEY` in the host's secret/environment settings, not in GitHub.

The server must stay running for the town to advance. A static GitHub Pages deployment can host only the frontend; it cannot run this Python simulation worker or securely hold the API key. Deploy the Python app as a web service (or use the included Dockerfile) for the live world.

## Current limits — honest roadmap

This is still an early AI-agent foundation, not a finished society simulator. Resident decisions are real model calls when configured, but the model is scheduled gradually and does not run 250 minds continuously in parallel. Families and relationship records are seeded and can evolve, but marriage, long-term family formation, legal procedure, police evidence chains, a full economy, pathfinding and interior spaces still need dedicated systems. The SQLite service is a single-world prototype; multi-user access, backups, authentication and production hardening are not yet included.
