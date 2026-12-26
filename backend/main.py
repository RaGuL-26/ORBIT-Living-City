from __future__ import annotations

import asyncio
import json
import os
import random
import sqlite3
import time
from contextlib import asynccontextmanager

import httpx
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass
STATIC = ROOT / "frontend"
DB_PATH = Path(os.getenv("ORBIT_DB_PATH", str(ROOT / "data" / "orbit.sqlite3")))
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:1.7b").strip()
# Movement/world updates and AI thinking run on separate clocks.
TICK_SECONDS = max(1, int(os.getenv("ORBIT_TICK_SECONDS", "3")))
AI_INTERVAL_TICKS = max(1, int(os.getenv("ORBIT_AI_INTERVAL_TICKS", "7")))
AI_DECISIONS_PER_TICK = max(1, min(10, int(os.getenv("ORBIT_DECISIONS_PER_TICK", "2"))))
AI_CONCURRENCY = max(1, min(5, int(os.getenv("ORBIT_AI_CONCURRENCY", "2"))))
SOCIAL_INTERVAL_TICKS = max(6, int(os.getenv("ORBIT_SOCIAL_INTERVAL_TICKS", "12")))
SOCIAL_COOLDOWN_TICKS = max(12, int(os.getenv("ORBIT_SOCIAL_COOLDOWN_TICKS", "75")))

FIRST_NAMES = ["Aarav", "Mira", "Kavin", "Ananya", "Ishaan", "Meera", "Arjun", "Nila", "Dev", "Tara", "Rohan", "Diya", "Vikram", "Aditi", "Sanjay", "Priya", "Naveen", "Keerthi", "Aditya", "Janani", "Rahul", "Ira", "Surya", "Lavanya", "Manoj", "Pooja", "Gautham", "Riya", "Ashwin", "Anu", "Kabir", "Sahana", "Varun", "Asha", "Pranav", "Leela"]
LAST_NAMES = ["Sharma", "Iyer", "Kumar", "Rao", "Menon", "Patel", "Nair", "Reddy", "Das", "Kapoor", "Krishnan", "Thomas", "Bose", "Jain", "Pillai", "Singh", "Varma", "Gupta", "Fernandes", "Mohan", "Balan", "Mistry"]
JOBS = ["Teacher", "Nurse", "Software engineer", "Shop owner", "Police officer", "Chef", "Driver", "Artist", "Accountant", "Mechanic", "Student", "Journalist", "Builder", "Designer", "Doctor", "Barista", "Electrician", "Lawyer", "Gardener", "Researcher"]
DISTRICTS = ["Old Quarter", "Market Square", "Riverside", "Tech Park", "Garden Ward", "Harbour", "University Hill", "Central Ward"]
BUILDINGS = [
    {"name": "Old Quarter", "x": 80, "y": 90, "w": 230, "h": 142},
    {"name": "Market Square", "x": 390, "y": 55, "w": 250, "h": 150},
    {"name": "Tech Park", "x": 790, "y": 85, "w": 250, "h": 165},
    {"name": "University", "x": 90, "y": 425, "w": 245, "h": 150},
    {"name": "Hospital", "x": 420, "y": 445, "w": 215, "h": 130},
    {"name": "Botanic Garden", "x": 790, "y": 420, "w": 245, "h": 160},
]

DB_PATH.parent.mkdir(parents=True, exist_ok=True)
db_lock = asyncio.Lock()
world_lock = asyncio.Lock()
world: dict[str, Any] = {"day": 1, "minute": 420, "running": True, "speed": 1, "tick_count": 0, "ai_cursor": 0, "ai_decisions": 0, "last_ai_error": None, "model_available": False, "provider_checked_at": 0.0}
worker_task: asyncio.Task | None = None
rng = random.Random(20261226)


def connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def db_init() -> None:
    with connect_db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS residents (id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL)")
        conn.execute("""CREATE TABLE IF NOT EXISTS agent_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, category TEXT NOT NULL,
            status TEXT NOT NULL, resident_id INTEGER, resident_name TEXT, message TEXT NOT NULL, detail TEXT
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_logs_created ON agent_logs(id DESC)")
        conn.execute("""CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            world_day INTEGER NOT NULL,
            world_time TEXT NOT NULL,
            district TEXT NOT NULL,
            initiator_id INTEGER NOT NULL,
            other_id INTEGER NOT NULL,
            topic TEXT NOT NULL,
            tone TEXT NOT NULL,
            transcript TEXT NOT NULL,
            outcome TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_conversations_people ON conversations(initiator_id,other_id,id DESC)")
        conn.execute("CREATE TABLE IF NOT EXISTS world_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.commit()
    with connect_db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM residents").fetchone()[0]
        if count == 0:
            seed_residents(conn)
        meta = dict(conn.execute("SELECT key, value FROM world_meta").fetchall())
        world["day"] = int(meta.get("day", 1))
        world["minute"] = int(meta.get("minute", 420))
        world["running"] = meta.get("running", "true") == "true"
        world["speed"] = int(meta.get("speed", 1))
        world["tick_count"] = int(meta.get("tick_count", 0))
        world["ai_cursor"] = int(meta.get("ai_cursor", 0))
        world["ai_decisions"] = int(meta.get("ai_decisions", 0))
        migrate_home_layout(conn)
        migrate_autonomous_social_life(conn)
        if conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0:
            add_event_db(conn, "CITY", "Welcome to Orbit. 250 residents have a home, a job and a life to build.")


HOME_ZONES = {
    "Old Quarter": (85, 95, 300, 235),
    "Market Square": (365, 65, 680, 235),
    "Riverside": (350, 270, 760, 420),
    "Tech Park": (760, 75, 1085, 270),
    "Garden Ward": (755, 405, 1085, 605),
    "Harbour": (65, 260, 315, 415),
    "University Hill": (65, 415, 355, 610),
    "Central Ward": (370, 425, 690, 610),
}


def home_for_district(district: str) -> list[int]:
    x1, y1, x2, y2 = HOME_ZONES[district]
    return [rng.randint(x1, x2), rng.randint(y1, y2)]


def migrate_home_layout(conn: sqlite3.Connection) -> None:
    marker = conn.execute("SELECT value FROM world_meta WHERE key='home_layout_v2'").fetchone()
    if marker and marker[0] == "true":
        return
    residents = load_people(conn)
    for person in residents:
        district = person.get("district", "Central Ward")
        old_home = person.get("home", [0, 0])
        # Existing v0.2 databases clustered almost all homes in one corner.
        if old_home[0] < 350 and old_home[1] < 270 and district in HOME_ZONES:
            new_home = home_for_district(district)
            person["home"] = new_home
            if person.get("state") in {"home", "sleep"}:
                person["position"] = new_home
            save_person(conn, person)
    conn.execute("INSERT INTO world_meta(key,value) VALUES('home_layout_v2','true') ON CONFLICT(key) DO UPDATE SET value='true'", ())
    conn.commit()


def migrate_autonomous_social_life(conn: sqlite3.Connection) -> None:
    marker = conn.execute("SELECT value FROM world_meta WHERE key='autonomous_social_v1'").fetchone()
    if marker and marker[0] == "true":
        return
    for person in load_people(conn):
        style = (person.get("personality") or {}).get("social_style", "warm")
        person.setdefault("conversation_count", 0)
        person.setdefault("last_conversation_tick", -9999)
        person.setdefault("conversation_style", {
            "reserved": "chooses words carefully; observant and brief",
            "warm": "kind, attentive and personal",
            "outgoing": "expressive, playful and curious",
            "selective": "witty, discerning and direct",
        }.get(style, "natural and individual"))
        person.setdefault("current_concerns", [])
        save_person(conn, person)
    conn.execute("INSERT INTO world_meta(key,value) VALUES('autonomous_social_v1','true') ON CONFLICT(key) DO UPDATE SET value='true'")
    conn.commit()


def seed_residents(conn: sqlite3.Connection) -> None:
    records = []
    for i in range(250):
        name = f"{FIRST_NAMES[i % len(FIRST_NAMES)]} {LAST_NAMES[(i // len(FIRST_NAMES)) % len(LAST_NAMES)]}"
        job = JOBS[rng.randrange(len(JOBS))]
        district = DISTRICTS[i % len(DISTRICTS)]
        home = home_for_district(district)
        p = {
            "id": i + 1, "name": name, "age": rng.randint(18, 68), "job": job,
            "district": district, "family_id": i // 3 + 1, "partner_id": None,
            "friend_ids": [], "relationships": {}, "memories": [],
            "state": "home", "goal": "Getting ready for the day", "position": home, "home": home,
            "happiness": rng.randint(48, 94), "energy": rng.randint(55, 98),
            "stress": rng.randint(8, 52), "trust": rng.randint(45, 93),
            "money": rng.randint(800, 9000), "case_open": False, "detained_until": 0,
            "personality": {
                "openness": rng.choice(["quietly curious", "adventurous", "cautious", "imaginative"]),
                "temperament": rng.choice(["patient", "quick-witted", "sensitive", "pragmatic", "optimistic"]),
                "social_style": rng.choice(["reserved", "warm", "outgoing", "selective"]),
                "ambition": rng.choice(["career-focused", "family-first", "community-minded", "creative"]),
            },
        }
        records.append(p)
    for i in range(0, 248, 4):
        records[i]["partner_id"] = i + 2
        records[i + 1]["partner_id"] = i + 1
    for p in records:
        possible = [x["id"] for x in records if x["id"] != p["id"]]
        p["friend_ids"] = rng.sample(possible, 3)
        conn.execute("INSERT INTO residents(id, data) VALUES(?, ?)", (p["id"], json.dumps(p)))
    conn.commit()


def add_event_db(conn: sqlite3.Connection, kind: str, message: str) -> None:
    conn.execute("INSERT INTO events(created_at, kind, message) VALUES(?, ?, ?)", (datetime.now(timezone.utc).isoformat(), kind, message))


def add_agent_log(category: str, status: str, message: str, *, resident_id: int | None = None, resident_name: str | None = None, detail: str | None = None) -> None:
    """Persist concise activity; never store prompts or private model reasoning."""
    try:
        with connect_db() as conn:
            conn.execute(
                "INSERT INTO agent_logs(created_at, category, status, resident_id, resident_name, message, detail) VALUES(?, ?, ?, ?, ?, ?, ?)",
                (datetime.now(timezone.utc).isoformat(), category[:24], status[:24], resident_id,
                 (resident_name or "")[:80] or None, message[:500], (detail or "")[:1000] or None),
            )
            conn.commit()
    except sqlite3.Error:
        # Logging must never interrupt a resident's simulation turn.
        pass


def load_people(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [json.loads(row["data"]) for row in conn.execute("SELECT data FROM residents ORDER BY id").fetchall()]


def save_person(conn: sqlite3.Connection, person: dict[str, Any]) -> None:
    conn.execute("UPDATE residents SET data=? WHERE id=?", (json.dumps(person, ensure_ascii=False), person["id"]))


def get_person(person_id: int) -> dict[str, Any] | None:
    with connect_db() as conn:
        row = conn.execute("SELECT data FROM residents WHERE id=?", (person_id,)).fetchone()
    return json.loads(row["data"]) if row else None


def public_person(p: dict[str, Any], partner_names: dict[int, str] | None = None) -> dict[str, Any]:
    partner_name = (partner_names or {}).get(int(p["partner_id"])) if p.get("partner_id") else None
    clean = dict(p)
    clean["partner_name"] = partner_name or "Not partnered"
    clean["memory_count"] = len(p.get("memories", []))
    clean.pop("memories", None)
    clean.pop("personality", None)
    clean.pop("relationships", None)
    return clean


def get_events(limit: int = 18) -> list[dict[str, str]]:
    with connect_db() as conn:
        rows = conn.execute("SELECT created_at, kind, message FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"time": datetime.fromisoformat(r["created_at"]).astimezone(timezone.utc).strftime("%H:%M"), "kind": r["kind"], "message": r["message"]} for r in rows]


def store_meta(conn: sqlite3.Connection) -> None:
    for key in ("day", "minute", "running", "speed", "tick_count", "ai_cursor", "ai_decisions"):
        conn.execute("INSERT INTO world_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(world[key]).lower() if isinstance(world[key], bool) else str(world[key])))


def clock_text() -> str:
    return f"{world['minute'] // 60:02d}:{world['minute'] % 60:02d}"


def set_destination(p: dict[str, Any], state: str, goal: str, destination: list[float] | list[int]) -> None:
    """Choose where a resident is going without teleporting them there."""
    p["state"] = state
    p["goal"] = goal
    p["destination"] = [float(destination[0]), float(destination[1])]
    p.setdefault("position", list(p["home"]))


def routine(p: dict[str, Any]) -> None:
    hour = world["minute"] // 60
    if p.get("detained_until", 0) > world["day"]:
        set_destination(p, "detained", "Held while the investigation is reviewed", [920, 300])
    elif hour >= 23 or hour < 6:
        set_destination(p, "sleep", "Sleeping at home", p["home"])
    elif 6 <= hour < 8:
        set_destination(p, "home", "Getting ready and having breakfast", p["home"])
    elif 8 <= hour < 17:
        b = BUILDINGS[3] if p["job"] == "Student" else BUILDINGS[1 + (p["id"] % 2)]
        destination = [b["x"] + rng.randint(25, b["w"] - 25), b["y"] + rng.randint(35, b["h"] - 20)]
        set_destination(p, "work", f"Commuting to work · {p['job']}", destination)
    elif 17 <= hour < 21 and rng.random() < 0.72:
        set_destination(p, "social", "Heading out to meet people in the neighbourhood", [rng.randint(300, 760), rng.randint(260, 430)])
    else:
        set_destination(p, "home", "Heading home to relax", p["home"])


def advance_resident_movement(p: dict[str, Any]) -> None:
    """Walk a resident toward their current destination on every world tick."""
    position = p.setdefault("position", list(p.get("home", [500, 350])))
    destination = p.setdefault("destination", list(position))
    dx = float(destination[0]) - float(position[0])
    dy = float(destination[1]) - float(position[1])
    distance = (dx * dx + dy * dy) ** 0.5
    step = 11.0 * world["speed"]
    if distance > step:
        position[0] = float(position[0]) + dx / distance * step
        position[1] = float(position[1]) + dy / distance * step
        p["is_moving"] = True
        return

    position[0], position[1] = float(destination[0]), float(destination[1])
    p["is_moving"] = False
    # Once they arrive, residents continue small, local movements instead of standing frozen.
    if world["tick_count"] % 5 != 0:
        return
    state = p.get("state")
    if state == "social":
        p["destination"] = [rng.randint(300, 760), rng.randint(260, 430)]
    elif state == "work":
        b = BUILDINGS[3] if p["job"] == "Student" else BUILDINGS[1 + (p["id"] % 2)]
        p["destination"] = [rng.randint(b["x"] + 18, b["x"] + b["w"] - 18), rng.randint(b["y"] + 32, b["y"] + b["h"] - 18)]
    elif state == "home" and world["tick_count"] % 15 == 0:
        p["destination"] = [p["home"][0] + rng.randint(-18, 18), p["home"][1] + rng.randint(-15, 15)]


def add_memory(p: dict[str, Any], memory: str) -> None:
    if not memory:
        return
    memories = p.setdefault("memories", [])
    memories.append({"day": world["day"], "time": clock_text(), "text": memory[:240]})
    p["memories"] = memories[-24:]


def ai_is_enabled() -> bool:
    return bool(world.get("model_available"))


async def refresh_ollama_status() -> bool:
    """Check whether the local Ollama service and configured model are available."""
    first_check = world.get("provider_checked_at", 0.0) == 0.0
    previous_available = bool(world.get("model_available"))
    try:
        async with httpx.AsyncClient(timeout=4.0) as session:
            response = await session.get(f"{OLLAMA_BASE_URL}/api/tags")
            response.raise_for_status()
            payload = response.json()
        installed = {item.get("name", "") for item in payload.get("models", [])}
        available = OLLAMA_MODEL in installed
        world["model_available"] = available
        world["provider_checked_at"] = time.time()
        if available:
            world["last_ai_error"] = None
        elif installed:
            world["last_ai_error"] = f"Model {OLLAMA_MODEL} is not installed. Run: ollama pull {OLLAMA_MODEL}"
        else:
            world["last_ai_error"] = f"No Ollama models found. Run: ollama pull {OLLAMA_MODEL}"
        if first_check or available != previous_available:
            status = "ONLINE" if available else "OFFLINE"
            message = f"{OLLAMA_MODEL} is ready on the local Ollama service." if available else (world.get("last_ai_error") or "Local model unavailable.")
            add_agent_log("OLLAMA", status, message)
        return available
    except Exception:
        world["model_available"] = False
        world["provider_checked_at"] = time.time()
        world["last_ai_error"] = "Ollama is not reachable. Open the Ollama app or run 'ollama serve'."
        if first_check or previous_available:
            add_agent_log("OLLAMA", "OFFLINE", world["last_ai_error"])
        return False


async def generate_model_text(
    instructions: str,
    input_text: str,
    *,
    json_mode: bool = False,
    max_output_tokens: int = 256,
    temperature: float | None = None,
) -> str:
    """Generate a response from the locally running Ollama model."""
    payload: dict[str, Any] = {
        "model": OLLAMA_MODEL,
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": input_text},
        ],
        "stream": False,
        "think": False,
        "keep_alive": "10m",
        "options": {"temperature": temperature if temperature is not None else (0.2 if json_mode else 0.45), "num_predict": max_output_tokens, "repeat_penalty": 1.12},
    }
    if json_mode:
        payload["format"] = "json"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=5.0)) as session:
            response = await session.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload)
            response.raise_for_status()
            data = response.json()
    except httpx.ConnectError as exc:
        raise RuntimeError("Cannot connect to Ollama. Start the Ollama app and make sure it is running.") from exc
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"Ollama returned HTTP {exc.response.status_code}: {exc.response.text[:220]}") from exc
    message = data.get("message") or {}
    content = message.get("content") or ""
    if not isinstance(content, str) or not content.strip():
        # Keep diagnostics, never expose the model's private thinking text.
        done_reason = data.get("done_reason") or "unknown"
        eval_count = data.get("eval_count")
        thinking_words = len(str(message.get("thinking") or "").split())
        diagnostic = f" Ollama finish reason: {done_reason}."
        if eval_count is not None:
            diagnostic += f" Generated tokens: {eval_count}."
        if thinking_words:
            diagnostic += f" Separate thinking trace returned ({thinking_words} words) but no final answer."
        raise RuntimeError("Ollama returned no final response." + diagnostic)
    return content.strip()


def parse_json_object(output: str) -> dict[str, Any]:
    """Accept a JSON object even when the model adds fences or a short preamble."""
    text = str(output or "").strip().lstrip("\ufeff")
    if text.startswith("'''"):
        text = text.split("\n", 1)[-1]
        if text.rstrip().endswith("'''"):
            text = text.rstrip()[:-3].rstrip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except (ValueError, TypeError):
        pass
    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(text[index:])
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            return parsed
    raise RuntimeError("The model did not return a usable JSON decision object.")


def normalize_decision(output: str) -> dict[str, Any]:
    action = parse_json_object(output)
    if isinstance(action.get("decision"), dict):
        action = action["decision"]
    allowed = {"work", "rest", "socialize", "go_home", "shop", "help", "investigate", "avoid", "argue", "reconcile", "report", "wait"}
    if action.get("action") not in allowed:
        action["action"] = "wait"
    for key in ("goal", "emotion", "dialogue", "memory"):
        value = action.get(key)
        action[key] = value.strip() if isinstance(value, str) else ""
    action["goal"] = action["goal"][:100] or "Thinking about what to do next"
    action["emotion"] = action["emotion"][:30] or "steady"
    action["dialogue"] = action["dialogue"][:160]
    action["memory"] = action["memory"][:180]
    target = action.get("target_resident_id")
    if isinstance(target, bool) or not isinstance(target, int):
        action["target_resident_id"] = None
    if action.get("relationship_change") not in {"meet", "friendly", "tense", "mend", "none"}:
        action["relationship_change"] = "none"
    for key in ("happiness_delta", "stress_delta"):
        value = action.get(key, 0)
        try:
            value = int(value) if not isinstance(value, bool) else 0
        except (ValueError, TypeError, OverflowError):
            value = 0
        action[key] = max(-4, min(4, value))
    return action


def decision_schema_prompt(p: dict[str, Any], nearby: list[dict[str, Any]]) -> str:
    memories = p.get("memories", [])[-8:]
    relationships = p.get("relationships", {})
    rel_lines = []
    for rid, rel in list(relationships.items())[-8:]:
        rel_lines.append(f"Citizen {rid}: {rel.get('label','acquaintance')}, trust {rel.get('trust',50)}")
    return f"""You are the private decision-making mind of one resident in a persistent life simulation.
You are NOT the narrator or city controller. Think from this resident's own limited knowledge, priorities and feelings.
Never invent knowledge about events they did not witness or people they have not met.
Return one JSON object with exactly these keys:
action (one of work, rest, socialize, go_home, shop, help, investigate, avoid, argue, reconcile, report, wait),
goal (short first-person intention, max 100 chars),
emotion (one or two words),
dialogue (optional sentence this person might say, max 160 chars),
target_resident_id (integer or null),
relationship_change (one of meet, friendly, tense, mend, none),
memory (one concise first-person memory to keep, max 180 chars),
happiness_delta (integer from -4 to 4),
stress_delta (integer from -4 to 4).
Resident profile:
{json.dumps({k:p.get(k) for k in ['id','name','age','job','district','personality','happiness','energy','stress','trust','money','state','goal','partner_id','friend_ids']}, ensure_ascii=False)}
Current world time: day {world['day']}, {clock_text()}.
Recent personal memories (these are this resident's own memories):
{json.dumps(memories, ensure_ascii=False)}
Known relationship notes:
{json.dumps(rel_lines, ensure_ascii=False)}
Nearby people they may interact with:
{json.dumps(nearby, ensure_ascii=False)}
Make a plausible, modest decision consistent with this person's life. Choices should have trade-offs and continuity. They cannot know another person's private thoughts."""


async def call_resident_brain(p: dict[str, Any], people: list[dict[str, Any]]) -> dict[str, Any]:
    if not ai_is_enabled():
        raise RuntimeError("Local Ollama model is unavailable. Start Ollama and install the configured model.")
    x, y = p.get("position", [0, 0])
    nearby = [
        {"id": q["id"], "name": q["name"], "state": q["state"], "known": str(q["id"]) in p.get("relationships", {})}
        for q in people if q["id"] != p["id"] and q["state"] != "detained"
        and abs(q.get("position", [9999, 9999])[0] - x) + abs(q.get("position", [9999, 9999])[1] - y) < 120
    ][:8]
    output = await generate_model_text(
        "You are a grounded, continuity-aware simulated person. Return only valid JSON matching the requested fields.",
        decision_schema_prompt(p, nearby),
        json_mode=True,
        max_output_tokens=350,
    )
    return normalize_decision(output)


async def execute_agent_turn(person_id: int) -> bool:
    def read_snapshot() -> list[dict[str, Any]]:
        with connect_db() as conn:
            return load_people(conn)
    people = await asyncio.to_thread(read_snapshot)
    p = next((x for x in people if x["id"] == person_id), None)
    if not p:
        return False
    add_agent_log("MODEL", "REQUEST", f"{p['name']} sent a decision request to {OLLAMA_MODEL}.", resident_id=p["id"], resident_name=p["name"])
    try:
        decision = await call_resident_brain(p, people)
    except Exception as exc:
        world["last_ai_error"] = str(exc)[:240]
        add_agent_log("MODEL", "ERROR", f"Request for {p['name']} failed: {str(exc)[:300]}", resident_id=p["id"], resident_name=p["name"])
        return False
    action = decision["action"]
    p["goal"] = str(decision.get("goal") or "Thinking about what to do next")[:100]
    p["mood"] = str(decision.get("emotion") or "steady")[:30]
    p["happiness"] = max(0, min(100, p["happiness"] + decision["happiness_delta"]))
    p["stress"] = max(0, min(100, p["stress"] + decision["stress_delta"]))
    target_id = decision.get("target_resident_id")
    target = next((q for q in people if q["id"] == target_id), None) if isinstance(target_id, int) else None
    if action in {"socialize", "help", "argue", "reconcile"} and target and target["id"] != p["id"]:
        relation = p.setdefault("relationships", {}).setdefault(str(target["id"]), {"label": "acquaintance", "trust": 50, "history": []})
        change = decision.get("relationship_change", "none")
        if change in {"meet", "friendly", "tense", "mend"}:
            labels = {"meet": "new acquaintance", "friendly": "friend", "tense": "strained", "mend": "repaired"}
            relation["label"] = labels[change]
            relation["trust"] = max(0, min(100, int(relation.get("trust", 50)) + (5 if change in {"meet", "friendly", "mend"} else -8)))
            relation.setdefault("history", []).append({"day": world["day"], "event": change})
            relation["history"] = relation["history"][-12:]
            target.setdefault("relationships", {}).setdefault(str(p["id"]), {"label": "acquaintance", "trust": 50, "history": []})["label"] = labels[change]
        if action in {"socialize", "help", "reconcile"}:
            set_destination(p, "social", p["goal"], target.get("position", p["position"]))
        elif action == "argue":
            p["stress"] = min(100, p["stress"] + 2)
    if action == "rest":
        set_destination(p, "home", p["goal"] or "Taking a break at home", p["home"])
        p["energy"] = min(100, p["energy"] + 7)
    elif action == "work":
        b = BUILDINGS[3] if p["job"] == "Student" else BUILDINGS[1 + (p["id"] % 2)]
        set_destination(p, "work", p["goal"], [b["x"] + b["w"] // 2, b["y"] + b["h"] // 2])
        p["money"] += 5
        p["energy"] = max(0, p["energy"] - 2)
    elif action == "socialize":
        if not target:
            set_destination(p, "social", p["goal"], [500, 350])
    elif action == "shop":
        if p["money"] >= 30:
            p["money"] -= 30
            p["happiness"] = min(100, p["happiness"] + 1)
            set_destination(p, "social", p["goal"], [515, 130])
    elif action in {"help", "reconcile"}:
        if not target:
            set_destination(p, "social", p["goal"], [500, 350])
    elif action == "go_home":
        set_destination(p, "home", p["goal"], p["home"])
    elif action == "report":
        add_memory(p, "I decided to report a concern to the authorities.")
    elif action == "investigate":
        add_memory(p, "I spent time looking into a concern in the neighbourhood.")
    memory = str(decision.get("memory") or decision.get("dialogue") or "")[:180]
    add_memory(p, memory)
    dialogue = str(decision.get("dialogue") or "").strip()[:160]
    kind = "AI THOUGHT"
    msg = f"{p['name']} decided to {action.replace('_', ' ')}. {p['goal']}"
    if dialogue:
        msg += f' “{dialogue}”'
    if target:
        msg = f"{p['name']} · {action.replace('_', ' ')} · {target['name']}. {p['goal']}"
    decision_log = f"{p['name']} chose to {action.replace('_', ' ')}"
    if target and action in {"socialize", "help", "argue", "reconcile"}:
        decision_log += f" with {target['name']}"
    decision_log += f". {p['goal']}"
    add_agent_log("DECISION", "SUCCESS", decision_log, resident_id=p["id"], resident_name=p["name"], detail=dialogue or None)
    async with db_lock:
        with connect_db() as conn:
            save_person(conn, p)
            if target:
                save_person(conn, target)
            add_event_db(conn, kind, msg)
            world["ai_decisions"] += 1
            world["last_ai_error"] = None
            store_meta(conn)
            conn.commit()
    return True


def nearby_pair(a: dict[str, Any], b: dict[str, Any], radius: float = 180) -> bool:
    ax, ay = a.get("position", a.get("home", [0, 0]))
    bx, by = b.get("position", b.get("home", [0, 0]))
    return (float(ax) - float(bx)) ** 2 + (float(ay) - float(by)) ** 2 <= radius ** 2


def _relationship_context(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    left = (a.get("relationships") or {}).get(str(b["id"]), {})
    right = (b.get("relationships") or {}).get(str(a["id"]), {})
    return {
        "a_knows_b_as": left.get("label", "stranger"),
        "a_trusts_b": int(left.get("trust", 35)),
        "b_knows_a_as": right.get("label", "stranger"),
        "b_trusts_a": int(right.get("trust", 35)),
        "are_partners": a.get("partner_id") == b["id"] and b.get("partner_id") == a["id"],
    }


def build_social_exchange_prompt(a: dict[str, Any], b: dict[str, Any], recent: list[dict[str, Any]], city_context: list[str]) -> str:
    def profile(p: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": p["id"], "name": p["name"], "age": p.get("age"),
            "job": p.get("job"), "district": p.get("district"),
            "personality": p.get("personality", {}),
            "conversation_style": p.get("conversation_style", "natural"),
            "ambition": (p.get("personality") or {}).get("ambition"),
            "current_goal": p.get("goal"), "current_mood": p.get("mood", "steady"),
            "happiness": p.get("happiness"), "stress": p.get("stress"),
            "money": p.get("money"), "partner_id": p.get("partner_id"),
            "recent_memories": (p.get("memories") or [])[-4:],
            "current_concerns": (p.get("current_concerns") or [])[-3:],
        }
    return f"""Create a genuinely individual, natural conversation between two simulated people who have just crossed paths in their living city.
This is not a scripted scene and there are no fixed conversation categories. Invent a topic from THEIR specific personalities, jobs, current goals, relationship, recent memories and the local context. It may be ordinary, funny, awkward, emotional, romantic, tense, practical, surprising or thoughtful. Do not force drama. Do not repeat a recent topic, opening line or conversational pattern.
Both people have their own agency. They can disagree, misunderstand, change the subject, tease, ask questions, share news, decline an invitation, reveal a worry or end the conversation. Do not make them automatically agree. Never give either person knowledge they could not reasonably have.
Give each person a distinct voice matching their personality. Avoid generic AI phrases, repetitive greetings and narrator exposition. Write dialogue that sounds like two real people, not summaries.
Return one JSON object with these fields:
topic: short specific topic label;
tone: short description of the interaction;
lines: 4 to 7 alternating dialogue objects, each with speaker_id (one of {a['id']} or {b['id']}) and text (a natural sentence, max 150 chars);
a_trust_delta and b_trust_delta: integer from -4 to 4, reflecting how each person feels about the other after the exchange;
a_happiness_delta and b_happiness_delta: integer from -3 to 3;
a_memory and b_memory: a short first-person memory each person would personally remember, max 150 chars;
outcome: a short description of what changed or what happens next, max 120 chars.
Person A:
{json.dumps(profile(a), ensure_ascii=False)}
Person B:
{json.dumps(profile(b), ensure_ascii=False)}
How they currently see each other:
{json.dumps(_relationship_context(a,b), ensure_ascii=False)}
Recent conversations involving either person (avoid repeating them):
{json.dumps(recent[-6:], ensure_ascii=False)}
Recent public city context (only use if relevant):
{json.dumps(city_context[-5:], ensure_ascii=False)}
World time: day {world['day']}, {clock_text()}.
The speakers are {a['name']} (ID {a['id']}) and {b['name']} (ID {b['id']}). Alternate speakers. Return JSON only."""


def normalize_social_exchange(raw: str, a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    data = parse_json_object(raw)
    valid_ids = {int(a["id"]), int(b["id"])}
    lines = data.get("lines")
    if not isinstance(lines, list):
        raise RuntimeError("The model returned no dialogue lines.")
    normalized = []
    previous_speaker = None
    for line in lines:
        if not isinstance(line, dict):
            continue
        try:
            speaker_id = int(line.get("speaker_id"))
        except (TypeError, ValueError):
            continue
        text = line.get("text")
        if speaker_id not in valid_ids or not isinstance(text, str) or not text.strip():
            continue
        normalized.append({"speaker_id": speaker_id, "text": text.strip()[:150]})
        previous_speaker = speaker_id
    if len(normalized) < 4 or len({row["speaker_id"] for row in normalized}) < 2:
        raise RuntimeError("The model did not produce a complete two-person conversation.")
    result = {
        "topic": str(data.get("topic") or "A conversation").strip()[:70],
        "tone": str(data.get("tone") or "natural").strip()[:40],
        "lines": normalized[:7],
        "outcome": str(data.get("outcome") or "They went their separate ways with something to think about.").strip()[:120],
    }
    for prefix in ("a", "b"):
        for suffix in ("trust_delta", "happiness_delta"):
            key = f"{prefix}_{suffix}"
            try:
                value = int(data.get(key, 0))
            except (TypeError, ValueError, OverflowError):
                value = 0
            result[key] = max(-4, min(4, value))
        memory = data.get(f"{prefix}_memory")
        result[f"{prefix}_memory"] = memory.strip()[:150] if isinstance(memory, str) else ""
    return result


async def create_autonomous_conversation(person_a_id: int, person_b_id: int) -> bool:
    with connect_db() as conn:
        people = load_people(conn)
        by_id = {int(p["id"]): p for p in people}
        a, b = by_id.get(int(person_a_id)), by_id.get(int(person_b_id))
        if not a or not b or a["id"] == b["id"]:
            return False
        if a.get("state") != "social" or b.get("state") != "social":
            return False
        if not nearby_pair(a, b, 180):
            return False
        if world["tick_count"] - int(a.get("last_conversation_tick", -9999)) < SOCIAL_COOLDOWN_TICKS:
            return False
        if world["tick_count"] - int(b.get("last_conversation_tick", -9999)) < SOCIAL_COOLDOWN_TICKS:
            return False
        a["last_conversation_tick"] = world["tick_count"]
        b["last_conversation_tick"] = world["tick_count"]
        save_person(conn, a)
        save_person(conn, b)
        recent_rows = conn.execute(
            "SELECT topic, tone, transcript FROM conversations WHERE initiator_id IN (?,?) OR other_id IN (?,?) ORDER BY id DESC LIMIT 6",
            (a["id"], b["id"], a["id"], b["id"])
        ).fetchall()
        city_rows = conn.execute(
            "SELECT kind, message FROM events WHERE kind NOT IN ('AI THOUGHT','CONVERSATION') ORDER BY id DESC LIMIT 5"
        ).fetchall()
        conn.commit()
    recent = []
    for row in recent_rows:
        try:
            transcript = json.loads(row["transcript"])
        except (TypeError, ValueError):
            transcript = []
        recent.append({"topic": row["topic"], "tone": row["tone"], "transcript": transcript[-4:]})
    city_context = [f"{row['kind']}: {row['message']}" for row in reversed(city_rows)]
    initiator = a if rng.random() < .5 else b
    other = b if initiator is a else a
    add_agent_log("SOCIAL", "REQUEST", f"{initiator['name']} started talking with {other['name']}.", resident_id=initiator["id"], resident_name=initiator["name"])
    try:
        raw = await generate_model_text(
            "You write natural, context-sensitive dialogue between two distinct people. Return valid JSON only.",
            build_social_exchange_prompt(a, b, recent, city_context),
            json_mode=True,
            max_output_tokens=520,
            temperature=0.72,
        )
        exchange = normalize_social_exchange(raw, a, b)
    except Exception as exc:
        with connect_db() as conn:
            for person in (a, b):
                person["last_conversation_tick"] = world["tick_count"] - SOCIAL_COOLDOWN_TICKS + 15
                save_person(conn, person)
            conn.commit()
        add_agent_log("SOCIAL", "ERROR", f"Conversation between {a['name']} and {b['name']} failed: {str(exc)[:260]}", resident_id=initiator["id"], resident_name=initiator["name"])
        return False

    names = {int(a["id"]): a["name"], int(b["id"]): b["name"]}
    transcript = [{"speaker": names[line["speaker_id"]], "speaker_id": line["speaker_id"], "text": line["text"]} for line in exchange["lines"]]
    rendered = "\n".join(f"{line['speaker']}: {line['text']}" for line in transcript)
    for person, prefix, other_person in ((a, "a", b), (b, "b", a)):
        rel = person.setdefault("relationships", {}).setdefault(str(other_person["id"]), {"label": "acquaintance", "trust": 40, "history": []})
        rel["trust"] = max(0, min(100, int(rel.get("trust", 40)) + exchange[f"{prefix}_trust_delta"]))
        if rel["trust"] >= 70:
            rel["label"] = "friend"
            if int(other_person["id"]) not in person.setdefault("friend_ids", []):
                person["friend_ids"].append(int(other_person["id"]))
        elif rel["trust"] < 22 and rel.get("label") in {"friend", "acquaintance"}:
            rel["label"] = "strained"
        rel.setdefault("history", []).append({"day": world["day"], "event": exchange["topic"][:45]})
        rel["history"] = rel["history"][-12:]
        person["happiness"] = max(0, min(100, int(person.get("happiness", 50)) + exchange[f"{prefix}_happiness_delta"]))
        own_memory = exchange[f"{prefix}_memory"] or f"I spoke with {other_person['name']} about {exchange['topic']}."
        add_memory(person, own_memory)
        person["conversation_count"] = int(person.get("conversation_count", 0)) + 1
        person["last_conversation_topic"] = exchange["topic"]
        person["last_conversation_outcome"] = exchange["outcome"]
    with connect_db() as conn:
        for person in (a, b):
            save_person(conn, person)
        conn.execute(
            "INSERT INTO conversations(created_at,world_day,world_time,district,initiator_id,other_id,topic,tone,transcript,outcome) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (datetime.now(timezone.utc).isoformat(), world["day"], clock_text(), a.get("district", "City"), initiator["id"], other["id"],
             exchange["topic"], exchange["tone"], json.dumps(transcript, ensure_ascii=False), exchange["outcome"])
        )
        add_event_db(conn, "SOCIAL", f"{a['name']} and {b['name']} talked about {exchange['topic']} in {a.get('district','the city')}.")
        conn.commit()
    add_agent_log(
        "SOCIAL", "SUCCESS",
        f"{a['name']} and {b['name']} had a conversation in {a.get('district','the city')}: {exchange['topic']}. {exchange['outcome']}",
        resident_id=initiator["id"], resident_name=initiator["name"], detail=rendered
    )
    return True


async def maybe_run_autonomous_conversation() -> bool:
    if not ai_is_enabled() or world["tick_count"] % SOCIAL_INTERVAL_TICKS != 0:
        return False
    with connect_db() as conn:
        people = load_people(conn)
    candidates = [
        p for p in people if int(p.get("age", 18)) >= 13 and p.get("state") == "social"
        and world["tick_count"] - int(p.get("last_conversation_tick", -9999)) >= SOCIAL_COOLDOWN_TICKS
    ]
    rng.shuffle(candidates)
    for person in candidates:
        options = [
            q for q in candidates if q["id"] != person["id"] and nearby_pair(person, q, 180)
            and world["tick_count"] - int(q.get("last_conversation_tick", -9999)) >= SOCIAL_COOLDOWN_TICKS
        ]
        if options:
            other = min(options, key=lambda q: (q["position"][0]-person["position"][0])**2 + (q["position"][1]-person["position"][1])**2)
            return await create_autonomous_conversation(int(person["id"]), int(other["id"]))
    return False


async def get_recent_conversations(limit: int = 12) -> list[dict[str, Any]]:
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT id,created_at,world_day,world_time,district,initiator_id,other_id,topic,tone,transcript,outcome "
            "FROM conversations ORDER BY id DESC LIMIT ?", (max(1,min(50,limit)),)
        ).fetchall()
    results=[]
    for row in rows:
        item=dict(row)
        try:item["transcript"]=json.loads(item["transcript"])
        except (TypeError,ValueError):item["transcript"]=[]
        results.append(item)
    return results


def advance_world() -> list[int]:
    """Advance movement and needs frequently; schedule AI on its own slower cadence."""
    old_day = world["day"]
    old_hour = world["minute"] // 60
    world["tick_count"] += 1
    world["minute"] += 1 * world["speed"]
    while world["minute"] >= 1440:
        world["minute"] -= 1440
        world["day"] += 1
    new_hour = world["minute"] // 60
    hour_changed = old_day != world["day"] or old_hour != new_hour
    with connect_db() as conn:
        people = load_people(conn)
        for p in people:
            if hour_changed or not p.get("state"):
                routine(p)
            advance_resident_movement(p)
            if p["state"] == "sleep":
                p["energy"] = min(100, p["energy"] + 0.4 * world["speed"])
                p["stress"] = max(0, p["stress"] - .1 * world["speed"])
            elif p["state"] == "work":
                p["energy"] = max(0, p["energy"] - .07 * world["speed"])
                p["stress"] = min(100, p["stress"] + .024 * world["speed"])
                p["money"] += 0.2 * world["speed"]
            elif p["state"] == "social":
                p["energy"] = max(0, p["energy"] - .016 * world["speed"])
                p["stress"] = max(0, p["stress"] - .03 * world["speed"])
            else:
                p["energy"] = min(100, p["energy"] + .05 * world["speed"])
                p["stress"] = max(0, p["stress"] - .016 * world["speed"])
            p["happiness"] = max(0, min(100, p["happiness"] + (0.01 if p["state"] == "social" else 0)))
            save_person(conn, p)

        selected: list[int] = []
        if world["tick_count"] % AI_INTERVAL_TICKS == 0:
            start = world["ai_cursor"] % len(people)
            selected = [people[(start + i) % len(people)]["id"] for i in range(min(AI_DECISIONS_PER_TICK, len(people)))]
            world["ai_cursor"] = (start + len(selected)) % len(people)
        store_meta(conn)
        conn.commit()
    return selected


async def simulation_loop() -> None:
    while True:
        await asyncio.sleep(TICK_SECONDS)
        if not world["running"]:
            continue
        if time.time() - world.get("provider_checked_at", 0.0) > 30:
            await refresh_ollama_status()
        async with world_lock:
            selected = await asyncio.to_thread(advance_world)
        if ai_is_enabled() and selected:
            semaphore = asyncio.Semaphore(AI_CONCURRENCY)
            async def limited(pid: int) -> None:
                async with semaphore:
                    await execute_agent_turn(pid)
            await asyncio.gather(*(limited(pid) for pid in selected), return_exceptions=True)
        if world["running"] and world["tick_count"] % SOCIAL_INTERVAL_TICKS == 0:
            await maybe_run_autonomous_conversation()
        async with db_lock:
            with connect_db() as conn:
                store_meta(conn)
                conn.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global worker_task
    await asyncio.to_thread(db_init)
    await refresh_ollama_status()
    add_agent_log("SYSTEM", "ONLINE", "ORBIT simulation server started.")
    worker_task = asyncio.create_task(simulation_loop())
    yield
    add_agent_log("SYSTEM", "OFFLINE", "ORBIT simulation server stopped.")
    if worker_task:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="ORBIT Living City API", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_credentials=False,
    allow_methods=["GET", "POST"], allow_headers=["*"],
)


class ControlRequest(BaseModel):
    running: bool | None = None
    speed: int | None = Field(default=None, ge=1, le=8)


class InteractRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)


@app.get("/api/health")
async def health():
    available = await refresh_ollama_status()
    return {
        "status": "ok",
        "provider": "ollama-local",
        "ai_enabled": available,
        "model": OLLAMA_MODEL,
        "ollama_url": OLLAMA_BASE_URL,
        "detail": world.get("last_ai_error"),
        "version": "0.3.0",
    }


@app.get("/api/state")
async def get_state():
    with connect_db() as conn:
        people = load_people(conn)
    partner_names = {p["id"]: p["name"] for p in people}
    count = len(people)
    working = sum(p["state"] == "work" for p in people)
    open_cases = sum(bool(p.get("case_open")) for p in people)
    average = lambda key: round(sum(float(p.get(key, 0)) for p in people) / max(1, count))
    memory_count = sum(bool(p.get("memories")) for p in people)
    return {
        "day": world["day"], "clock": clock_text(), "running": world["running"], "speed": world["speed"],
        "ai": {"enabled": ai_is_enabled(), "provider": "ollama-local", "model": OLLAMA_MODEL,
               "detail": world.get("last_ai_error"),
               "decisions_per_tick": AI_DECISIONS_PER_TICK,
               "turn_interval_seconds": TICK_SECONDS * AI_INTERVAL_TICKS,
               "last_error": world.get("last_ai_error")},
        "metrics": {"population": count, "happiness": average("happiness"), "working": working,
                    "open_cases": open_cases, "trust": average("trust"), "ai_decisions": world["ai_decisions"],
                    "residents_with_memories": memory_count},
        "residents": [public_person(p, partner_names) for p in people],
        "events": get_events(18),
    }


@app.get("/api/logs")
async def get_agent_logs(limit: int = 150, category: str | None = None):
    limit = max(1, min(500, limit))
    params: list[Any] = []
    where = ""
    if category and category.upper() != "ALL":
        where = " WHERE category = ?"
        params.append(category.upper())
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT id, created_at, category, status, resident_id, resident_name, message, detail "
            "FROM agent_logs" + where + " ORDER BY id DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        city_rows = []
        if not category or category.upper() in {"ALL", "CITY"}:
            city_rows = conn.execute(
                "SELECT id, created_at, kind, message FROM events "
                "WHERE kind NOT IN ('AI THOUGHT', 'CONVERSATION', 'SOCIAL') ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        city_total = conn.execute(
            "SELECT COUNT(*) FROM events WHERE kind NOT IN ('AI THOUGHT', 'CONVERSATION', 'SOCIAL')"
        ).fetchone()[0]
        totals = conn.execute(
            "SELECT COUNT(*) AS total, "
            "SUM(CASE WHEN category='MODEL' AND status='REQUEST' THEN 1 ELSE 0 END) AS requests, "
            "SUM(CASE WHEN category='DECISION' THEN 1 ELSE 0 END) AS decisions, "
            "SUM(CASE WHEN category='CHAT' THEN 1 ELSE 0 END) AS chats, "
            "SUM(CASE WHEN status='ERROR' THEN 1 ELSE 0 END) AS errors "
            "FROM agent_logs"
        ).fetchone()
    items = [dict(row) for row in rows]
    items.extend({
        "id": "city-" + str(row["id"]),
        "created_at": row["created_at"],
        "category": "CITY",
        "status": "EVENT",
        "resident_id": None,
        "resident_name": None,
        "message": row["message"],
        "detail": None,
    } for row in city_rows)
    items.sort(key=lambda item: item["created_at"], reverse=True)
    items = items[:limit]
    return {
        "items": items,
        "summary": {**{key: int(totals[key] or 0) for key in ("total", "requests", "decisions", "chats", "errors")},
                    "total": int(totals["total"] or 0) + int(city_total)},
        "model": OLLAMA_MODEL, "enabled": ai_is_enabled(), "detail": world.get("last_ai_error"),
        "ai_decisions": world["ai_decisions"], "tick_count": world["tick_count"],
        "conversation_count": conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0],
    }


@app.get("/api/conversations")
async def conversations(limit: int = 12):
    return {"items": await get_recent_conversations(limit)}


@app.get("/api/residents/{person_id}")
async def resident_detail(person_id: int):
    person = get_person(person_id)
    if not person:
        raise HTTPException(404, "Resident not found")
    return person


@app.post("/api/control")
async def simulation_control(payload: ControlRequest):
    if payload.running is not None:
        world["running"] = payload.running
    if payload.speed is not None:
        world["speed"] = payload.speed
    with connect_db() as conn:
        store_meta(conn)
        conn.commit()
    add_agent_log("SYSTEM", "INFO", ("Simulation resumed." if world["running"] else "Simulation paused.") + f" Speed: {world['speed']}×.")
    return {"running": world["running"], "speed": world["speed"]}


@app.post("/api/residents/{person_id}/interact")
async def interact(person_id: int, payload: InteractRequest):
    if not ai_is_enabled():
        await refresh_ollama_status()
    if not ai_is_enabled():
        raise HTTPException(503, world.get("last_ai_error") or "Local Ollama model is unavailable.")
    p = get_person(person_id)
    if not p:
        raise HTTPException(404, "Resident not found")
    add_agent_log("CHAT", "REQUEST", f"Observer sent a message to {p['name']}.", resident_id=p["id"], resident_name=p["name"])
    known_ids = set((p.get("friend_ids") or [])[:8]) | {int(rid) for rid in p.get("relationships", {}).keys() if str(rid).isdigit()}
    if p.get("partner_id"):
        known_ids.add(int(p["partner_id"]))
    known_people = []
    for rid in sorted(known_ids)[:10]:
        other = get_person(rid)
        if other:
            relation = p.get("relationships", {}).get(str(rid), {})
            known_people.append({"name": other.get("name"), "relationship": relation.get("label", "friend"), "trust": relation.get("trust", 60)})
    try:
        reply = await generate_model_text(
            (
                "Roleplay as this specific simulated resident, not as an assistant. Speak naturally in first person. "
                "Only know facts in the supplied profile, memories and known relationships. Do not claim to be an AI. "
                "Treat observer advice as a suggestion, never an order: you may agree, hesitate, question it or disagree "
                "according to your own personality, needs and goals. Do not blindly accept every suggestion. Keep under 90 words. "
                "Return plain text, not JSON."
            ),
            json.dumps({
                "resident": {k: p.get(k) for k in ("name", "age", "job", "district", "personality", "state", "goal", "happiness", "stress", "trust", "money", "partner_id")},
                "known_relationships": known_people,
                "personal_memories": p.get("memories", [])[-10:],
                "message_from_observer": payload.message,
            }, ensure_ascii=False),
            max_output_tokens=160,
        )
    except Exception as exc:
        add_agent_log("CHAT", "ERROR", f"Conversation with {p['name']} failed: {str(exc)[:300]}", resident_id=p["id"], resident_name=p["name"])
        raise HTTPException(502, f"Model request failed: {str(exc)[:220]}") from exc
    add_agent_log("CHAT", "SUCCESS", f"{p['name']} replied to the observer.", resident_id=p["id"], resident_name=p["name"], detail=reply)
    add_memory(p, f"Observer said: {payload.message[:100]} — I replied: {reply[:100]}")
    with connect_db() as conn:
        save_person(conn, p)
        add_event_db(conn, "CONVERSATION", f"{p['name']} spoke with the city observer.")
        conn.commit()
    return {"resident_id": person_id, "reply": reply}


@app.post("/api/agents/{person_id}/think")
async def think_now(person_id: int):
    if not ai_is_enabled():
        await refresh_ollama_status()
    if not ai_is_enabled():
        raise HTTPException(503, world.get("last_ai_error") or "Local Ollama model is unavailable.")
    p = get_person(person_id)
    if not p:
        raise HTTPException(404, "Resident not found")
    succeeded = await execute_agent_turn(person_id)
    if not succeeded:
        raise HTTPException(502, world.get("last_ai_error") or "Resident decision failed. Check /logs for details.")
    return {"resident": public_person(get_person(person_id) or p), "ai_decisions": world["ai_decisions"]}


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/logs")
async def logs_page():
    return FileResponse(STATIC / "logs.html")


app.mount("/", StaticFiles(directory=STATIC, html=True), name="frontend")
