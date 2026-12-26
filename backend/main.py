from __future__ import annotations

import asyncio
import json
import os
import random
import re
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
WORLD_YEAR_DAYS = max(10, int(os.getenv("ORBIT_WORLD_YEAR_DAYS", "30")))
MAX_PENDING_AGENT_TURNS = max(2, min(24, int(os.getenv("ORBIT_MAX_PENDING_AGENT_TURNS", "8"))))
SOCIAL_INTERVAL_TICKS = max(6, int(os.getenv("ORBIT_SOCIAL_INTERVAL_TICKS", "12")))
SOCIAL_COOLDOWN_TICKS = max(12, int(os.getenv("ORBIT_SOCIAL_COOLDOWN_TICKS", "75")))

FIRST_NAMES = ["Aarav", "Mira", "Kavin", "Ananya", "Ishaan", "Meera", "Arjun", "Nila", "Dev", "Tara", "Rohan", "Diya", "Vikram", "Aditi", "Sanjay", "Priya", "Naveen", "Keerthi", "Aditya", "Janani", "Rahul", "Ira", "Surya", "Lavanya", "Manoj", "Pooja", "Gautham", "Riya", "Ashwin", "Anu", "Kabir", "Sahana", "Varun", "Asha", "Pranav", "Leela"]
LAST_NAMES = ["Sharma", "Iyer", "Kumar", "Rao", "Menon", "Patel", "Nair", "Reddy", "Das", "Kapoor", "Krishnan", "Thomas", "Bose", "Jain", "Pillai", "Singh", "Varma", "Gupta", "Fernandes", "Mohan", "Balan", "Mistry"]
JOBS = ["Teacher", "Nurse", "Software engineer", "Shop owner", "Police officer", "Chef", "Driver", "Artist", "Accountant", "Mechanic", "Student", "Journalist", "Builder", "Designer", "Doctor", "Barista", "Electrician", "Lawyer", "Gardener", "Researcher", "Judge", "Paramedic", "Firefighter", "Security guard"]
DISTRICTS = ["Old Quarter", "Market Square", "Riverside", "Tech Park", "Garden Ward", "Harbour", "University Hill", "Central Ward"]
BUILDINGS = [
    {"name": "Old Quarter", "x": 80, "y": 90, "w": 230, "h": 142},
    {"name": "Market Square", "x": 390, "y": 55, "w": 250, "h": 150},
    {"name": "Tech Park", "x": 790, "y": 85, "w": 250, "h": 165},
    {"name": "University", "x": 90, "y": 425, "w": 245, "h": 150},
    {"name": "Hospital", "x": 420, "y": 445, "w": 215, "h": 130},
    {"name": "Botanic Garden", "x": 790, "y": 420, "w": 245, "h": 160},
    {"name": "Police Headquarters", "x": 1055, "y": 72, "w": 110, "h": 132},
    {"name": "Courthouse", "x": 1055, "y": 430, "w": 110, "h": 140},
]

DB_PATH.parent.mkdir(parents=True, exist_ok=True)
db_lock = asyncio.Lock()
world_lock = asyncio.Lock()
model_request_semaphore = asyncio.Semaphore(AI_CONCURRENCY)
background_tasks: set[asyncio.Task] = set()
pending_agent_turns: set[int] = set()
social_conversation_running = False
preflight_lock = asyncio.Lock()
world: dict[str, Any] = {"day": 1, "minute": 420, "running": True, "speed": 1, "tick_count": 0, "ai_cursor": 0, "ai_decisions": 0, "life_year": 1, "last_ai_error": None, "model_available": False, "model_inference_ready": False, "provider_checked_at": 0.0, "preflight_checked_at": 0.0, "preflight_error": None}
worker_task: asyncio.Task | None = None
preflight_retry_task: asyncio.Task | None = None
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
        conn.execute("""CREATE TABLE IF NOT EXISTS legal_cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created_day INTEGER NOT NULL, opened_tick INTEGER NOT NULL,
            suspect_id INTEGER NOT NULL, victim_id INTEGER NOT NULL, officer_id INTEGER NOT NULL,
            lawyer_id INTEGER NOT NULL, judge_id INTEGER NOT NULL, offense TEXT NOT NULL, district TEXT NOT NULL,
            stolen_amount REAL NOT NULL DEFAULT 0, evidence INTEGER NOT NULL DEFAULT 0,
            investigation_steps INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, next_tick INTEGER NOT NULL,
            outcome TEXT, sentence_days INTEGER NOT NULL DEFAULT 0
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_legal_cases_active ON legal_cases(status,next_tick)")
        conn.execute("""CREATE TABLE IF NOT EXISTS case_details (
            case_id INTEGER PRIMARY KEY, incident_summary TEXT NOT NULL, motive TEXT NOT NULL,
            suspect_context TEXT NOT NULL, victim_impact TEXT NOT NULL, witness_ids TEXT NOT NULL DEFAULT '[]'
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS case_timeline (
            id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL, created_at TEXT NOT NULL,
            world_day INTEGER NOT NULL, world_time TEXT NOT NULL, kind TEXT NOT NULL,
            headline TEXT NOT NULL, detail TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_case_timeline_case ON case_timeline(case_id,id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS model_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL, sent_at TEXT, finished_at TEXT,
            request_kind TEXT NOT NULL, resident_id INTEGER, resident_name TEXT,
            model TEXT NOT NULL, status TEXT NOT NULL,
            queue_ms INTEGER, inference_ms INTEGER, http_status INTEGER,
            prompt_tokens INTEGER, generated_tokens INTEGER, done_reason TEXT, error TEXT
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_model_requests_status ON model_requests(status,id DESC)")
        conn.execute("CREATE TABLE IF NOT EXISTS world_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(
            "UPDATE model_requests SET status='failed',finished_at=?,error=COALESCE(error,?) WHERE status IN ('queued','running')",
            (datetime.now(timezone.utc).isoformat(),"ORBIT restarted before this request finished; it was not resumed."),
        )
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
        world["life_year"] = int(meta.get("life_year", max(1,(world["day"]-1)//WORLD_YEAR_DAYS+1)))
        migrate_home_layout(conn)
        migrate_autonomous_social_life(conn)
        migrate_life_society(conn)
        migrate_resident_minds(conn)
        migrate_case_journal(conn)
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


def life_stage_for_age(age: int | float) -> str:
    years=int(age or 0)
    if years<2:return "infant"
    if years<13:return "child"
    if years<18:return "teen"
    if years>=65:return "elder"
    return "adult"


def migrate_life_society(conn: sqlite3.Connection) -> None:
    marker=conn.execute("SELECT value FROM world_meta WHERE key='life_society_v1'").fetchone()
    if marker and marker[0]=="true":return
    people=load_people(conn)
    by_id={int(p["id"]):p for p in people}
    for p in people:
        p.setdefault("life_stage",life_stage_for_age(p.get("age",18)))
        p.setdefault("children_ids",[]);p.setdefault("parent_ids",[])
        p.setdefault("pregnant_until_year",None);p.setdefault("pregnancy_partner_id",None)
        p.setdefault("family_plan","not_now")
        p.setdefault("marriage_status","dating" if p.get("partner_id") else "single")
        p.setdefault("relationship_score",55 if p.get("partner_id") else 0)
        p.setdefault("marriage_day",None);p.setdefault("criminal_record",[])
        p.setdefault("case_ids",[]);p.setdefault("underworld_role","")
        p.setdefault("civic_role","");p.setdefault("case_open",False)
        if p.get("job")=="Police officer":p["civic_role"]="police"
        elif p.get("job")=="Lawyer":p["civic_role"]="lawyer"
        elif p.get("job")=="Judge":p["civic_role"]="judge"
    for p in people:
        partner=by_id.get(int(p.get("partner_id") or -1))
        if partner and int(partner.get("partner_id") or -1)==int(p["id"]):
            if p["id"]<partner["id"]:
                preference=rng.choice(["open","open","not_now","not_now"])
                p["family_plan"]=partner["family_plan"]=preference
            p.setdefault("relationships",{}).setdefault(str(partner["id"]),{"label":"partner","trust":55,"history":[]})["label"]="partner"
        else:
            p["partner_id"]=None;p["marriage_status"]="single";p["relationship_score"]=0
    def ensure_role(job: str, minimum: int) -> None:
        count=sum(p.get("job")==job for p in people)
        candidates=[p for p in people if p.get("job") not in {"Police officer","Lawyer","Judge"}]
        rng.shuffle(candidates)
        for p in candidates[:max(0,minimum-count)]:
            p["job"]=job
            p["civic_role"]={"Police officer":"police","Lawyer":"lawyer","Judge":"judge"}.get(job,"")
    ensure_role("Police officer",4)
    ensure_role("Lawyer",4)
    if not any(p.get("job")=="Judge" for p in people):
        candidates=[p for p in people if p.get("job")=="Lawyer"]
        if candidates:
            judge=max(candidates,key=lambda p:int(p.get("age",18)))
            judge["job"]="Judge";judge["civic_role"]="judge"
    for p in people:
        if p.get("job")=="Police officer":p["civic_role"]="police"
        elif p.get("job")=="Lawyer":p["civic_role"]="lawyer"
        elif p.get("job")=="Judge":p["civic_role"]="judge"
    known=[p for p in people if p.get("underworld_role")]
    candidates=sorted(
        [p for p in people if p.get("job") not in {"Police officer","Lawyer","Judge"} and not p.get("underworld_role")],
        key=lambda p:(float(p.get("money",0)),int(p["id"]))
    )
    for p in candidates[:max(0,8-len(known))]:p["underworld_role"]="pickpocket"
    for p in people:save_person(conn,p)
    conn.execute("INSERT INTO world_meta(key,value) VALUES('life_society_v1','true') ON CONFLICT(key) DO UPDATE SET value='true'")
    conn.commit()


def workplace_for(p: dict[str, Any]) -> dict[str, Any]:
    job=p.get("job")
    if job=="Police officer":return BUILDINGS[6]
    if job in {"Lawyer","Judge"}:return BUILDINGS[7]
    if job in {"Student","Teacher","Child"} or int(p.get("age",18))<18:return BUILDINGS[3]
    if job in {"Nurse","Doctor","Paramedic"}:return BUILDINGS[4]
    if job in {"Shop owner","Barista","Chef"}:return BUILDINGS[1]
    if job=="Retired":return BUILDINGS[5]
    return BUILDINGS[1+(int(p["id"])%2)]


def default_life_goal(person: dict[str,Any]) -> str:
    ambition=(person.get("personality") or {}).get("ambition","community-minded")
    job=person.get("job","resident")
    if person.get("underworld_role"):
        return "Find financial security and decide what kind of person I want to become."
    if job=="Police officer":return "Keep my neighbourhood safe and earn the community's trust."
    if job=="Lawyer":return "Build a respected legal career while defending people fairly."
    if job=="Judge":return "Become a fair judge whose decisions earn public confidence."
    if ambition=="family-first":return "Build a safe, close family life and be there for the people I love."
    if ambition=="career-focused":return f"Grow into a respected {job.lower()} and become financially secure."
    if ambition=="creative":return "Create something meaningful and find people who understand my work."
    return "Build a meaningful life and make my neighbourhood a better place."


def migrate_resident_minds(conn: sqlite3.Connection) -> None:
    marker=conn.execute("SELECT value FROM world_meta WHERE key='resident_minds_v2'").fetchone()
    if marker and marker[0]=="true":return
    for person in load_people(conn):
        person.setdefault("life_goal",default_life_goal(person))
        person.setdefault("plan_step","Make steady progress toward my long-term goal.")
        person.setdefault("plan_progress",0)
        person.setdefault("decision_count",0)
        person.setdefault("decision_history",[])
        person.setdefault("last_decision",None)
        person.setdefault("reputation",50)
        person.setdefault("skills",{})
        person.setdefault("current_concerns",[])
        person.setdefault("crime_intent",False)
        save_person(conn,person)
    conn.execute("INSERT INTO world_meta(key,value) VALUES('resident_minds_v2','true') ON CONFLICT(key) DO UPDATE SET value='true'")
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


def record_case_event(conn: sqlite3.Connection, case_id: int, kind: str, headline: str, detail: str) -> None:
    """Persist a readable case timeline entry and expose a linked headline in the city feed."""
    created_at = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO case_timeline(case_id,created_at,world_day,world_time,kind,headline,detail) VALUES(?,?,?,?,?,?,?)",
        (int(case_id), created_at, int(world["day"]), clock_text(), kind[:32], headline[:180], detail[:1200]),
    )
    add_event_db(conn, kind.upper(), f"Case #{int(case_id)} · {headline}")


def migrate_case_journal(conn: sqlite3.Connection) -> None:
    """Add life status and a case journal to existing saves without replacing resident data."""
    for person in load_people(conn):
        if "life_status" not in person:
            person["life_status"] = "alive"
            save_person(conn, person)
    for row in conn.execute("SELECT * FROM legal_cases").fetchall():
        case_id = int(row["id"])
        offense = str(row["offense"] or "Incident")
        amount = float(row["stolen_amount"] or 0)
        if offense.lower() == "theft":
            motive = "Possible financial gain; investigators have not confirmed the suspect's intent."
            impact = f"The victim lost ₹{amount:,.0f}. The loss remains part of the case record."
            summary = f"A theft was reported in {row['district']}. Police opened a case and are reviewing the available evidence."
        else:
            motive = "The motive has not been established. Investigators are examining the circumstances."
            impact = "The incident's impact is being documented as the investigation proceeds."
            summary = f"A {offense.lower()} incident was reported in {row['district']}."
        conn.execute(
            "INSERT OR IGNORE INTO case_details(case_id,incident_summary,motive,suspect_context,victim_impact,witness_ids) VALUES(?,?,?,?,?,?)",
            (case_id, summary, motive, "The named person is a suspect, not proven guilty. Presence and available evidence are being assessed.", impact, "[]"),
        )
        exists = conn.execute("SELECT 1 FROM case_timeline WHERE case_id=? LIMIT 1", (case_id,)).fetchone()
        if not exists:
            record_case_event(conn, case_id, "RECORD", "Existing case imported", f"This case was already present in your saved city. Current status: {row['status']}; evidence: {row['evidence']}%. Earlier step-by-step notes were not available in the old save.")
    conn.commit()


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


def create_model_request(request_kind: str, resident_id: int | None, resident_name: str | None) -> int:
    created_at=datetime.now(timezone.utc).isoformat()
    with connect_db() as conn:
        cursor=conn.execute(
            "INSERT INTO model_requests(created_at,request_kind,resident_id,resident_name,model,status) VALUES(?,?,?,?,?,'queued')",
            (created_at,request_kind[:40],resident_id,(resident_name or "")[:80] or None,OLLAMA_MODEL),
        )
        conn.commit()
        return int(cursor.lastrowid)


def mark_model_request_sent(request_id: int, queue_ms: int) -> None:
    with connect_db() as conn:
        conn.execute(
            "UPDATE model_requests SET status='running',sent_at=?,queue_ms=? WHERE id=?",
            (datetime.now(timezone.utc).isoformat(),max(0,int(queue_ms)),request_id),
        )
        conn.commit()


def finish_model_request(
    request_id: int, status: str, inference_ms: int, *,
    http_status: int | None = None, prompt_tokens: int | None = None,
    generated_tokens: int | None = None, done_reason: str | None = None,
    error: str | None = None,
) -> None:
    with connect_db() as conn:
        conn.execute(
            "UPDATE model_requests SET status=?,finished_at=?,inference_ms=?,http_status=?,prompt_tokens=?,generated_tokens=?,done_reason=?,error=? WHERE id=?",
            (status,datetime.now(timezone.utc).isoformat(),max(0,int(inference_ms)),http_status,
             prompt_tokens,generated_tokens,(done_reason or "")[:80] or None,(error or "")[:500] or None,request_id),
        )
        conn.commit()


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
    clean.setdefault("life_status","alive")
    clean["memory_count"] = len(p.get("memories", []))
    clean["life_stage"] = p.get("life_stage", life_stage_for_age(p.get("age",18)))
    clean["children_count"] = len(p.get("children_ids", []))
    clean["criminal_record_count"] = len(p.get("criminal_record", []))
    clean.pop("memories", None)
    clean.pop("personality", None)
    clean.pop("relationships", None)
    return clean


def get_events(limit: int = 18) -> list[dict[str, str]]:
    with connect_db() as conn:
        rows = conn.execute("SELECT created_at, kind, message FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"time": datetime.fromisoformat(r["created_at"]).astimezone(timezone.utc).strftime("%H:%M"), "kind": r["kind"], "message": r["message"]} for r in rows]


def store_meta(conn: sqlite3.Connection) -> None:
    for key in ("day", "minute", "running", "speed", "tick_count", "ai_cursor", "ai_decisions", "life_year"):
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
    hour=world["minute"]//60
    if p.get("detained_until",0)>world["day"]:
        set_destination(p,"detained","In custody while the case is resolved",[1100,300])
    elif int(p.get("age",18))<2:
        set_destination(p,"home","Staying close to family",p["home"])
    elif hour>=23 or hour<6:
        set_destination(p,"sleep","Sleeping at home",p["home"])
    elif 6<=hour<8:
        set_destination(p,"home","Getting ready for the day",p["home"])
    elif 8<=hour<17:
        building=workplace_for(p)
        destination=[building["x"]+rng.randint(12,max(13,building["w"]-12)),building["y"]+rng.randint(22,max(23,building["h"]-12))]
        if p.get("job")=="Police officer":goal="Patrolling the district and responding to calls"
        elif p.get("job")=="Lawyer":goal="Reviewing cases and preparing a defence"
        elif p.get("job")=="Judge":goal="Reviewing evidence and hearing cases"
        elif int(p.get("age",18))<18:goal="At school · learning and meeting friends"
        elif p.get("job")=="Retired":goal="Spending time in the garden and with family"
        else:goal=f"Working as a {p.get('job','resident')}"
        set_destination(p,"work",goal,destination)
    elif 17<=hour<22 and rng.random()<.78:
        set_destination(p,"social","Out in the neighbourhood · meeting people",[rng.randint(300,760),rng.randint(260,430)])
    else:
        set_destination(p,"home","Heading home to family and rest",p["home"])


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


def add_memory(p: dict[str, Any], memory: str, importance: int = 2) -> None:
    if not memory or not memory.strip():
        return
    text=memory.strip()[:240]
    if any(word in text.lower() for word in ("married","pregnant","born","child","arrest","convicted","fired","promoted","betrayed","apolog","promise","died","debt","robbed")):
        importance=max(importance,4)
    memories=p.setdefault("memories",[])
    if memories and memories[-1].get("text","").casefold()==text.casefold() and world["day"]-int(memories[-1].get("day",0))<2:
        return
    memories.append({"day":world["day"],"time":clock_text(),"text":text,"importance":max(1,min(5,int(importance)))})
    p["memories"]=memories[-24:]


def recall_relevant_memories(person: dict[str,Any], limit: int = 8) -> list[dict[str,Any]]:
    memories=person.get("memories",[])
    goal_words=set(re.findall(r"[a-z]{4,}",(person.get("life_goal","")+" "+person.get("plan_step","")+" "+person.get("goal","")).lower()))
    important=("family","partner","friend","child","marriage","job","work","money","debt","promise","argument","trust","fear","dream","move","crime","police","court","school","health","home")
    scored=[]
    for index,memory in enumerate(memories):
        text=str(memory.get("text",""))
        words=set(re.findall(r"[a-z]{4,}",text.lower()))
        overlap=len(goal_words & words)
        special=sum(1 for word in important if word in text.lower())
        recency=(index+1)/max(1,len(memories))
        score=float(memory.get("importance",2))*2.2+overlap*1.7+special*.7+recency
        scored.append((score,index,memory))
    chosen=sorted(scored,key=lambda row:(row[0],row[1]),reverse=True)[:max(1,limit)]
    return [dict(row[2]) for row in sorted(chosen,key=lambda row:row[1]) ]


def ai_is_enabled() -> bool:
    """AI work is enabled only after Ollama completes a real inference probe."""
    return bool(world.get("model_inference_ready"))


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
        if not available:
            world["model_inference_ready"] = False
            world["preflight_error"] = world.get("last_ai_error")
        elif available:
            world["last_ai_error"] = None
        elif installed:
            world["last_ai_error"] = f"Model {OLLAMA_MODEL} is not installed. Run: ollama pull {OLLAMA_MODEL}"
        else:
            world["last_ai_error"] = f"No Ollama models found. Run: ollama pull {OLLAMA_MODEL}"
        if first_check or available != previous_available:
            status = "ONLINE" if available else "OFFLINE"
            message = f"{OLLAMA_MODEL} is installed; waiting for a successful /api/chat inference probe." if available else (world.get("last_ai_error") or "Local model unavailable.")
            add_agent_log("OLLAMA", status, message)
        return available
    except Exception:
        world["model_available"] = False
        world["model_inference_ready"] = False
        world["provider_checked_at"] = time.time()
        world["preflight_error"] = "Ollama is not reachable. Open the Ollama app or run 'ollama serve'."
        world["last_ai_error"] = world["preflight_error"]
        if first_check or previous_available:
            add_agent_log("OLLAMA", "OFFLINE", world["last_ai_error"])
        return False


async def run_ollama_preflight(reason: str = "startup") -> bool:
    """Verify model discovery AND a real /api/chat response before any residents can think."""
    async with preflight_lock:
        world["model_inference_ready"] = False
        world["preflight_checked_at"] = time.time()
        world["preflight_error"] = None
        if not await refresh_ollama_status():
            message=world.get("last_ai_error") or "Configured Ollama model is unavailable."
            world["model_inference_ready"]=False
            world["preflight_error"]=message
            add_agent_log("OLLAMA","PREFLIGHT_FAILED",f"Ollama preflight failed ({reason}): {message}")
            return False
        try:
            reply=await generate_model_text(
                "You are checking that a local language model is responding. Give a brief, natural acknowledgement.",
                "Please confirm that you are ready to help ORBIT.",
                max_output_tokens=32,
                temperature=0.0,
                request_kind="inference_preflight",
            )
            # A successful HTTP 200 with non-empty assistant content proves inference works.
            # Do not require an exact sentinel: small local instruct models may paraphrase it.
            if not isinstance(reply,str) or not reply.strip():
                raise RuntimeError("Ollama returned an empty assistant response.")
        except Exception as exc:
            message=f"Ollama inference preflight failed: {str(exc)[:300]}"
            world["model_inference_ready"]=False
            world["preflight_error"]=message
            world["last_ai_error"]=message
            world["preflight_checked_at"]=time.time()
            add_agent_log("OLLAMA","PREFLIGHT_FAILED",message)
            return False
        world["model_inference_ready"]=True
        world["preflight_error"]=None
        world["last_ai_error"]=None
        world["preflight_checked_at"]=time.time()
        add_agent_log("OLLAMA","READY",f"{OLLAMA_MODEL} passed a real /api/chat inference test ({reason}). Resident AI is enabled.")
        return True


async def generate_model_text(
    instructions: str,
    input_text: str,
    *,
    json_mode: bool = False,
    max_output_tokens: int = 256,
    temperature: float | None = None,
    request_kind: str = "model",
    resident_id: int | None = None,
    resident_name: str | None = None,
) -> str:
    """Send one tracked request to local Ollama and record its complete lifecycle."""
    request_id=create_model_request(request_kind,resident_id,resident_name)
    queued_at=time.perf_counter()
    sent_at: float | None=None
    http_status: int | None=None
    data: dict[str,Any]={}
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
        async with model_request_semaphore:
            sent_at=time.perf_counter()
            mark_model_request_sent(request_id,int((sent_at-queued_at)*1000))
            async with httpx.AsyncClient(timeout=httpx.Timeout(240.0, connect=5.0)) as session:
                response = await session.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload)
                http_status=response.status_code
                response.raise_for_status()
                data = response.json()
        message = data.get("message") or {}
        content = message.get("content") or ""
        if not isinstance(content, str) or not content.strip():
            done_reason = data.get("done_reason") or "unknown"
            eval_count = data.get("eval_count")
            thinking_words = len(str(message.get("thinking") or "").split())
            diagnostic = f" Ollama finish reason: {done_reason}."
            if eval_count is not None:
                diagnostic += f" Generated tokens: {eval_count}."
            if thinking_words:
                diagnostic += f" Separate thinking trace returned ({thinking_words} words) but no final answer."
            raise RuntimeError("Ollama returned no final response." + diagnostic)
        inference_ms=int((time.perf_counter()-(sent_at or queued_at))*1000)
        finish_model_request(
            request_id,"completed",inference_ms,http_status=http_status,
            prompt_tokens=data.get("prompt_eval_count"),generated_tokens=data.get("eval_count"),
            done_reason=data.get("done_reason"),
        )
        return content.strip()
    except asyncio.CancelledError:
        finish_model_request(
            request_id,"failed",int((time.perf_counter()-(sent_at or queued_at))*1000),
            http_status=http_status,error="Request cancelled before an Ollama response was received.",
        )
        raise
    except httpx.ConnectError as exc:
        error="Cannot connect to Ollama. Start the Ollama app and make sure it is running."
        finish_model_request(request_id,"failed",int((time.perf_counter()-(sent_at or queued_at))*1000),http_status=http_status,error=error)
        raise RuntimeError(error) from exc
    except httpx.HTTPStatusError as exc:
        error=f"Ollama returned HTTP {exc.response.status_code}: {exc.response.text[:220]}"
        finish_model_request(request_id,"failed",int((time.perf_counter()-(sent_at or queued_at))*1000),http_status=exc.response.status_code,error=error)
        raise RuntimeError(error) from exc
    except Exception as exc:
        finish_model_request(request_id,"failed",int((time.perf_counter()-(sent_at or queued_at))*1000),http_status=http_status,error=str(exc)[:500])
        raise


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
    action=parse_json_object(output)
    if isinstance(action.get("decision"),dict):action=action["decision"]
    allowed={"work","rest","socialize","go_home","shop","help","investigate","avoid","argue","reconcile",
             "report","date","propose","care_for_child","study","steal","defend_case","review_case","wait"}
    if action.get("action") not in allowed:action["action"]="wait"
    text_limits={"goal":100,"life_goal":140,"plan_step":120,"reason":140,"emotion":30,"dialogue":160,"memory":180}
    for key,limit in text_limits.items():
        value=action.get(key)
        action[key]=value.strip()[:limit] if isinstance(value,str) else ""
    action["goal"]=action["goal"] or "Deciding what matters most right now."
    action["life_goal"]=action["life_goal"] or ""
    action["plan_step"]=action["plan_step"] or action["goal"]
    action["emotion"]=action["emotion"] or "steady"
    action["reason"]=action["reason"] or "I chose what seemed most important right now."
    target=action.get("target_resident_id")
    if isinstance(target,bool) or not isinstance(target,int):action["target_resident_id"]=None
    if action.get("relationship_change") not in {"meet","friendly","tense","mend","none"}:action["relationship_change"]="none"
    for key,low,high in (("happiness_delta",-4,4),("stress_delta",-4,4),("plan_progress_delta",0,8)):
        try:value=int(action.get(key,0)) if not isinstance(action.get(key),bool) else 0
        except (TypeError,ValueError,OverflowError):value=0
        action[key]=max(low,min(high,value))
    return action

def decision_schema_prompt(p: dict[str, Any], nearby: list[dict[str, Any]], people: list[dict[str,Any]] | None = None) -> str:
    memories=recall_relevant_memories(p,8)
    by_id={int(person["id"]):person for person in (people or [])}
    relationship_notes=[]
    for rid,rel in list((p.get("relationships") or {}).items())[-12:]:
        other=by_id.get(int(rid)) if str(rid).isdigit() else None
        relationship_notes.append({
            "person":other.get("name") if other else f"Citizen {rid}",
            "job":other.get("job") if other else None,
            "relationship":rel.get("label","acquaintance"),
            "trust":int(rel.get("trust",50)),
            "recent_history":(rel.get("history") or [])[-3:]
        })
    family=[]
    family_ids=set((p.get("children_ids") or [])+(p.get("parent_ids") or []))
    if p.get("partner_id"):family_ids.add(int(p["partner_id"]))
    for family_id in sorted(family_ids)[:8]:
        member=by_id.get(int(family_id))
        if member:family.append({"name":member["name"],"age":member.get("age"),"job":member.get("job"),"relation":"partner" if member["id"]==p.get("partner_id") else "family"})
    context={
        "life_goal":p.get("life_goal") or default_life_goal(p),
        "current_plan":p.get("plan_step"),
        "plan_progress":int(p.get("plan_progress",0)),
        "previous_decision":p.get("last_decision"),
        "recent_decisions":(p.get("decision_history") or [])[-4:],
        "current_concerns":(p.get("current_concerns") or [])[-4:],
        "recent_memories":memories,
        "relationships":relationship_notes,
        "family":family,
        "skills":p.get("skills",{}),
        "reputation":p.get("reputation",50),
        "criminal_record":p.get("criminal_record",[])[-3:]
    }
    profile={key:p.get(key) for key in (
        "id","name","age","job","district","personality","happiness","energy","stress",
        "trust","money","state","goal","partner_id","friend_ids","life_stage",
        "marriage_status","underworld_role","civic_role","children_ids"
    )}
    return f"""You control ONE resident in a persistent life simulation. You are that person's decision-making mind, not a narrator.
Act like an individual with a history, a future and limited knowledge. Do not behave like a helpful assistant.
Think about what this person actually wants, what happened to them, what they can afford, who they trust, their duties and what they can realistically do next.
INTELLIGENCE RULES:
- Preserve continuity. Do not forget their long-term goal or recent decisions without a believable reason.
- Do not repeat the same action or conversation pattern every turn. Check their recent decisions and memories.
- Choose actions that advance a real goal, solve a current problem or meet a need. Sometimes rest, hesitation or doing nothing is realistic, but do not choose wait by default.
- Personality, age, job, energy, stress, money, relationships and family responsibilities must affect decisions.
- Police officers focus on public safety and active investigations; lawyers on clients and evidence; judges on fair hearings; students on learning; parents on children; thieves may take risks but can also regret or leave crime.
- Respect the resident's knowledge. Nearby people are not automatically friends. Do not know private thoughts or unseen events.
- Be capable of disagreeing, changing plans, making mistakes and learning from consequences.
- Do not invent actions that the simulation cannot perform. Use the allowed actions below.
Return a JSON object with these fields:
action: one of work, rest, socialize, go_home, shop, help, investigate, avoid, argue, reconcile, report, date, propose, care_for_child, study, steal, defend_case, review_case, wait.
goal: immediate first-person intention, max 100 characters.
life_goal: their enduring personal ambition; keep it unless a genuine life change justifies changing it, max 140 characters.
plan_step: one concrete next step toward the life goal, max 120 characters.
plan_progress_delta: integer 0-8; only award progress if this action genuinely advances the plan.
reason: one brief sentence explaining the choice, max 140 characters. This is a concise decision summary, not hidden chain-of-thought.
emotion: one or two words.
dialogue: optional natural sentence this person might say, max 160 characters.
target_resident_id: ID of a relevant known or nearby person, otherwise null.
relationship_change: one of meet, friendly, tense, mend, none.
memory: one specific first-person memory worth remembering, max 180 characters.
happiness_delta and stress_delta: integers from -4 to 4.
Resident:
{json.dumps(profile,ensure_ascii=False)}
Personal life context:
{json.dumps(context,ensure_ascii=False)}
Nearby people (their visible names, jobs and current activity):
{json.dumps(nearby,ensure_ascii=False)}
World time: day {world["day"]}, {clock_text()}, life year {world.get("life_year",1)}.
Make a distinct, plausible decision. Return JSON only."""


async def call_resident_brain(p: dict[str, Any], people: list[dict[str, Any]]) -> dict[str, Any]:
    if not ai_is_enabled():
        raise RuntimeError("Local Ollama model is unavailable. Start Ollama and install the configured model.")
    x, y = p.get("position", [0, 0])
    nearby = [
        {"id": q["id"], "name": q["name"], "job": q.get("job"), "state": q["state"], "known": str(q["id"]) in p.get("relationships", {}), "relationship": (p.get("relationships",{}).get(str(q["id"]),{}) or {}).get("label","stranger"), "trust": (p.get("relationships",{}).get(str(q["id"]),{}) or {}).get("trust",0)}
        for q in people if q["id"] != p["id"] and q.get("life_status","alive")!="deceased" and q["state"] != "detained"
        and abs(q.get("position", [9999, 9999])[0] - x) + abs(q.get("position", [9999, 9999])[1] - y) < 120
    ][:8]
    output = await generate_model_text(
        "You are a grounded, continuity-aware simulated person. Return only valid JSON matching the requested fields.",
        decision_schema_prompt(p, nearby, people),
        json_mode=True,
        max_output_tokens=350,
        request_kind="resident_decision",
        resident_id=int(p["id"]),
        resident_name=p.get("name"),
    )
    return normalize_decision(output)


async def execute_agent_turn(person_id: int) -> bool:
    with connect_db() as conn:
        snapshot=load_people(conn)
    original=next((person for person in snapshot if int(person["id"])==int(person_id)),None)
    if not original or original.get("life_status","alive")=="deceased":return False
    add_agent_log("MODEL","REQUEST",f"{original['name']} is considering their next move.",resident_id=original["id"],resident_name=original["name"])
    try:
        decision=await call_resident_brain(original,snapshot)
    except Exception as exc:
        world["last_ai_error"]=str(exc)[:240]
        add_agent_log("MODEL","ERROR",f"Decision for {original['name']} failed: {str(exc)[:300]}",resident_id=original["id"],resident_name=original["name"])
        return False

    # Ollama may take seconds. Never write back the old movement/needs snapshot it saw.
    # Wait only for the short state-application section, not for model inference.
    async with world_lock:
        with connect_db() as conn:
            current_people=load_people(conn)
            by_id={int(person["id"]):person for person in current_people}
            p=by_id.get(int(person_id))
            if not p or p.get("life_status","alive")=="deceased":return False
            action=decision["action"]
            p["goal"]=decision["goal"]
            p["life_goal"]=decision["life_goal"] or p.get("life_goal") or default_life_goal(p)
            p["plan_step"]=decision["plan_step"]
            p["plan_progress"]=max(0,min(100,int(p.get("plan_progress",0))+decision["plan_progress_delta"]))
            p["mood"]=decision["emotion"]
            p["happiness"]=max(0,min(100,int(p.get("happiness",50))+decision["happiness_delta"]))
            p["stress"]=max(0,min(100,int(p.get("stress",0))+decision["stress_delta"]))
            p["decision_count"]=int(p.get("decision_count",0))+1
            p["last_decision"]={"day":world["day"],"time":clock_text(),"action":action,"reason":decision["reason"]}
            history=p.setdefault("decision_history",[])
            history.append({"day":world["day"],"time":clock_text(),"action":action,"goal":p["goal"],"reason":decision["reason"]})
            p["decision_history"]=history[-12:]
            target_id=decision.get("target_resident_id")
            target=by_id.get(int(target_id)) if isinstance(target_id,int) else None
            if target and target["id"]==p["id"]:target=None
            if action in {"socialize","help","argue","reconcile","avoid"} and target:
                left=p.setdefault("relationships",{}).setdefault(str(target["id"]),{"label":"acquaintance","trust":40,"history":[]})
                right=target.setdefault("relationships",{}).setdefault(str(p["id"]),{"label":"acquaintance","trust":40,"history":[]})
                change=decision["relationship_change"]
                trust_change={"meet":3,"friendly":6,"tense":-9,"mend":5,"none":0}.get(change,0)
                left["trust"]=max(0,min(100,int(left.get("trust",40))+trust_change))
                right["trust"]=max(0,min(100,int(right.get("trust",40))+trust_change))
                labels={"meet":"acquaintance","friendly":"friend","tense":"strained","mend":"repaired"}
                if change in labels:left["label"]=right["label"]=labels[change]
                for relation in (left,right):
                    relation.setdefault("history",[]).append({"day":world["day"],"event":change or action})
                    relation["history"]=relation["history"][-12:]
                if left.get("label")=="friend" and int(target["id"]) not in p.setdefault("friend_ids",[]):p["friend_ids"].append(int(target["id"]))
                if right.get("label")=="friend" and int(p["id"]) not in target.setdefault("friend_ids",[]):target["friend_ids"].append(int(p["id"]))
                if action in {"socialize","help","reconcile"}:
                    set_destination(p,"social",p["goal"],target.get("position",p["position"]))
                    add_memory(target,f"{p['name']} {action}ed with me. I need to decide how I feel about it.",importance=2)
                elif action=="argue":
                    p["stress"]=min(100,p["stress"]+3);target["stress"]=min(100,int(target.get("stress",0))+2)
                    add_memory(target,f"I had a disagreement with {p['name']} about {decision['goal']}.",importance=3)
                elif action=="avoid":
                    set_destination(p,"home","Taking some space from "+target["name"],p["home"])
            elif action=="socialize":
                set_destination(p,"social",p["goal"],[500,350])
            if action=="rest":
                set_destination(p,"home",p["goal"],p["home"]);p["energy"]=min(100,int(p.get("energy",50))+10)
            elif action=="work":
                building=workplace_for(p)
                set_destination(p,"work",p["goal"],[building["x"]+building["w"]//2,building["y"]+building["h"]//2])
                p["money"]=float(p.get("money",0))+5;p["energy"]=max(0,int(p.get("energy",50))-2)
                p.setdefault("skills",{})[str(p.get("job","work"))]=min(100,int(p.get("skills",{}).get(str(p.get("job","work")),0))+1)
            elif action=="shop" and float(p.get("money",0))>=30:
                p["money"]-=30;p["happiness"]=min(100,p["happiness"]+2);set_destination(p,"social",p["goal"],[515,130])
            elif action=="go_home":
                set_destination(p,"home",p["goal"],p["home"])
            elif action=="date":
                partner=by_id.get(int(p.get("partner_id") or -1))
                if partner and p.get("marriage_status")=="dating":
                    score=min(100,int(p.get("relationship_score",50))+5)
                    p["relationship_score"]=partner["relationship_score"]=score
                    set_destination(p,"social","Spending time with "+partner["name"],partner.get("position",p["position"]))
                    add_memory(partner,"I spent time with "+p["name"]+".",importance=2)
                else:
                    set_destination(p,"social","Meeting people and looking for a connection",[520,350])
            elif action=="propose":
                partner=by_id.get(int(p.get("partner_id") or -1))
                if partner and p.get("marriage_status")=="dating" and int(p.get("relationship_score",0))>=72:
                    p["marriage_status"]=partner["marriage_status"]="married"
                    p["marriage_day"]=partner["marriage_day"]=world["day"]
                    p.setdefault("relationships",{}).setdefault(str(partner["id"]),{"label":"spouse","trust":70,"history":[]})["label"]="spouse"
                    partner.setdefault("relationships",{}).setdefault(str(p["id"]),{"label":"spouse","trust":70,"history":[]})["label"]="spouse"
                    add_event_db(conn,"MARRIAGE",f"{p['name']} proposed to {partner['name']} and they got married.")
                    add_memory(p,"I married "+partner["name"]+".",importance=5);add_memory(partner,"I married "+p["name"]+".",importance=5)
            elif action=="care_for_child":
                children=[q for q in current_people if p["id"] in q.get("parent_ids",[])]
                if children:
                    child=children[0]
                    set_destination(p,"home","Spending time with "+child["name"],child.get("home",p["home"]))
                    add_memory(p,"I spent time caring for "+child["name"]+".",importance=3)
                    add_memory(child,p["name"]+" spent time caring for me.",importance=3)
                    save_person(conn,child)
            elif action=="study":
                building=BUILDINGS[3]
                set_destination(p,"work","Studying toward my future",[building["x"]+building["w"]//2,building["y"]+building["h"]//2])
                p.setdefault("skills",{})["education"]=min(100,int(p.get("skills",{}).get("education",0))+2)
            elif action=="steal":
                if p.get("underworld_role") and not p.get("case_open"):
                    p["crime_intent"]=True;p["crime_cooldown_tick"]=0
                    add_memory(p,"I decided to take a risk for money. I know there may be consequences.",importance=3)
                else:
                    p["goal"]="I thought about taking a shortcut, but decided against it."
            elif action=="investigate":
                if p.get("job")=="Police officer":
                    cursor=conn.execute("UPDATE legal_cases SET evidence=MIN(100,evidence+14),next_tick=? WHERE status='investigating' AND officer_id=?",(world["tick_count"]+1,p["id"]))
                    add_memory(p,"I followed up on an active police investigation.",importance=3)
                    if cursor.rowcount==0:set_destination(p,"work","Patrolling my district",[BUILDINGS[6]["x"]+50,BUILDINGS[6]["y"]+50])
                else:add_memory(p,"I looked into a concern in my neighbourhood.",importance=2)
            elif action=="defend_case":
                if p.get("job")=="Lawyer":
                    conn.execute("UPDATE legal_cases SET evidence=MAX(0,evidence-10),next_tick=? WHERE status='trial' AND lawyer_id=?",(world["tick_count"]+1,p["id"]))
                    add_memory(p,"I prepared a defence for a client.",importance=3)
            elif action=="review_case":
                if p.get("job")=="Judge":
                    add_memory(p,"I reviewed a case and considered whether the evidence was fair.",importance=3)
            elif action=="report":
                add_memory(p,"I decided to report a concern to the authorities.",importance=2)
                add_event_db(conn,"REPORT",p["name"]+" reported a concern to the authorities.")
            memory=decision.get("memory") or decision.get("dialogue")
            add_memory(p,memory,importance=3 if action in {"propose","care_for_child","investigate","defend_case","review_case","steal"} else 2)
            if target and action in {"socialize","help","argue","reconcile","avoid"}:save_person(conn,target)
            save_person(conn,p)
            msg=f"{p['name']} decided to {action.replace('_',' ')}. {p['goal']}"
            if target:msg=f"{p['name']} · {action.replace('_',' ')} · {target['name']}. {p['goal']}"
            add_event_db(conn,"AI THOUGHT",msg)
            add_agent_log("DECISION","SUCCESS",f"{p['name']} chose to {action.replace('_',' ')}. {decision['reason']}",resident_id=p["id"],resident_name=p["name"],detail=decision["dialogue"] or decision["reason"])
            world["ai_decisions"]+=1;world["last_ai_error"]=None
            store_meta(conn);conn.commit()
    return True


async def run_scheduled_agent_turn(person_id: int) -> None:
    try:
        await execute_agent_turn(person_id)
    finally:
        pending_agent_turns.discard(int(person_id))


def track_background_task(coroutine) -> asyncio.Task:
    task=asyncio.create_task(coroutine)
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)
    return task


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
            request_kind="social_conversation",
            resident_id=int(initiator["id"]),
            resident_name=initiator.get("name"),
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

    with connect_db() as conn:
        latest={int(person["id"]):person for person in load_people(conn)}
        fresh_a,fresh_b=latest.get(int(person_a_id)),latest.get(int(person_b_id))
        if not fresh_a or not fresh_b:return False
        a,b=fresh_a,fresh_b
        initiator=a if initiator["id"]==a["id"] else b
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
    romance_event=None
    a_rel=a.setdefault("relationships",{}).setdefault(str(b["id"]),{"label":"acquaintance","trust":40,"history":[]})
    b_rel=b.setdefault("relationships",{}).setdefault(str(a["id"]),{"label":"acquaintance","trust":40,"history":[]})
    if a.get("partner_id")==b["id"] and b.get("partner_id")==a["id"] and a.get("marriage_status")=="dating":
        score=min(100,int(a.get("relationship_score",55))+max(0,exchange["a_trust_delta"])+max(0,exchange["b_trust_delta"])+1)
        a["relationship_score"]=b["relationship_score"]=score
        if score>=82 and rng.random()<.10:
            a["marriage_status"]=b["marriage_status"]="married"
            a["marriage_day"]=b["marriage_day"]=world["day"]
            a_rel["label"]=b_rel["label"]="spouse"
            romance_event=f"{a['name']} and {b['name']} got married after their relationship grew stronger."
    elif not a.get("partner_id") and not b.get("partner_id") and int(a.get("age",18))>=18 and int(b.get("age",18))>=18:
        if int(a_rel.get("trust",0))>=62 and int(b_rel.get("trust",0))>=62 and rng.random()<.08:
            a["partner_id"]=int(b["id"]);b["partner_id"]=int(a["id"])
            a["marriage_status"]=b["marriage_status"]="dating"
            score=min(75,(int(a_rel["trust"])+int(b_rel["trust"]))//2)
            a["relationship_score"]=b["relationship_score"]=score
            preference="open" if rng.random()<.3 else "not_now"
            a["family_plan"]=b["family_plan"]=preference
            a_rel["label"]=b_rel["label"]="dating"
            romance_event=f"{a['name']} and {b['name']} started dating after getting to know each other."
    with connect_db() as conn:
        for person in (a, b):
            save_person(conn, person)
        if romance_event:
            add_event_db(conn,"MARRIAGE" if "got married" in romance_event else "ROMANCE",romance_event)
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


def create_child(conn: sqlite3.Connection, parent_a: dict[str,Any], parent_b: dict[str,Any]) -> dict[str,Any]:
    child_id=int(conn.execute("SELECT COALESCE(MAX(id),0)+1 FROM residents").fetchone()[0])
    name=f"{rng.choice(FIRST_NAMES)} {parent_a['name'].split()[-1]}"
    home=list(parent_a.get("home",[500,350]))
    child={
        "id":child_id,"name":name,"age":0,"job":"Child","district":parent_a.get("district","Central Ward"),
        "family_id":int(parent_a.get("family_id",child_id)),"partner_id":None,"friend_ids":[],
        "relationships":{},"memories":[],"state":"home","goal":"Growing up with family",
        "position":list(home),"home":list(home),"destination":list(home),"happiness":rng.randint(65,95),
        "energy":95,"stress":4,"trust":70,"money":0,"case_open":False,"detained_until":0,
        "personality":{"openness":rng.choice(["curious","imaginative","cautious","adventurous"]),
            "temperament":rng.choice(["patient","playful","sensitive","optimistic"]),
            "social_style":rng.choice(["reserved","warm","outgoing"]),
            "ambition":rng.choice(["family-first","creative","community-minded","career-focused"])},
        "life_stage":"infant","children_ids":[],"parent_ids":[int(parent_a["id"]),int(parent_b["id"])],
        "pregnant_until_year":None,"pregnancy_partner_id":None,"family_plan":"not_now",
        "marriage_status":"single","relationship_score":0,"marriage_day":None,
        "criminal_record":[],"case_ids":[],"underworld_role":"","civic_role":"",
        "conversation_count":0,"last_conversation_tick":world["tick_count"],"last_conversation_topic":""
    }
    conn.execute("INSERT INTO residents(id,data) VALUES(?,?)",(child_id,json.dumps(child,ensure_ascii=False)))
    for parent in (parent_a,parent_b):
        parent.setdefault("children_ids",[]).append(child_id)
        add_memory(parent,f"Our child {name} was born.")
        save_person(conn,parent)
    add_event_db(conn,"BIRTH",f"{parent_a['name']} and {parent_b['name']} welcomed {name} into their family.")
    return child


def advance_life_year(conn: sqlite3.Connection, people: list[dict[str,Any]]) -> int:
    world["life_year"]=int(world.get("life_year",1))+1
    by_id={int(p["id"]):p for p in people}
    births=0
    pending_births=[]
    original_people=list(people)
    for p in original_people:
        if p.get("life_status","alive")=="deceased":continue
        due=p.get("pregnant_until_year")
        if due and int(due)<=world["life_year"]:
            partner=by_id.get(int(p.get("pregnancy_partner_id") or -1))
            if partner:
                pending_births.append((p,partner))
            p["pregnant_until_year"]=None;p["pregnancy_partner_id"]=None
    for p in original_people:
        if p.get("life_status","alive")=="deceased":continue
        p["age"]=int(p.get("age",0))+1
        p["life_stage"]=life_stage_for_age(p["age"])
        if p["age"]>=5 and p.get("job")=="Child":
            p["job"]="Student";p["goal"]="Starting school and meeting friends"
        elif p["age"]>=18 and p.get("job") in {"Child","Student"}:
            p["job"]=rng.choice(["Teacher","Nurse","Software engineer","Shop owner","Chef","Driver","Artist","Accountant","Mechanic","Journalist","Builder","Designer","Barista","Electrician","Researcher"])
            p["goal"]="Starting adult life and choosing a career"
        elif p["age"]>=65 and p.get("job") not in {"Police officer","Lawyer","Judge","Retired"}:
            p["job"]="Retired";p["goal"]="Enjoying retirement and spending time with family"
        save_person(conn,p)
    for parent,partner in pending_births:
        child=create_child(conn,parent,partner)
        people.append(child);by_id[int(child["id"])]=child;births+=1
    for p in people:
        if p.get("life_status","alive")=="deceased":continue
        partner=by_id.get(int(p.get("partner_id") or -1))
        if not partner or partner.get("life_status","alive")=="deceased" or int(p["id"])>=int(partner["id"]):continue
        if p.get("marriage_status")!="married" or partner.get("marriage_status")!="married":continue
        if p.get("family_plan")!="open" or partner.get("family_plan")!="open":continue
        if p.get("pregnant_until_year") or partner.get("pregnant_until_year"):continue
        if not (20<=int(p.get("age",18))<=42 and 20<=int(partner.get("age",18))<=55):continue
        if rng.random()<.12:
            parent=p if rng.random()<.5 else partner
            other=partner if parent is p else p
            parent["pregnant_until_year"]=world["life_year"]+1
            parent["pregnancy_partner_id"]=int(other["id"])
            add_memory(parent,"I am expecting a child with my partner.")
            save_person(conn,parent)
            add_event_db(conn,"FAMILY",f"{parent['name']} and {other['name']} are expecting a child.")
    add_event_db(conn,"YEAR",f"Orbit entered life year {world['life_year']}. Residents aged and families changed.")
    store_meta(conn)
    return births


def advance_justice(conn: sqlite3.Connection, people: list[dict[str,Any]]) -> None:
    by_id={int(p["id"]):p for p in people}
    living=[p for p in people if p.get("life_status","alive")!="deceased"]
    officers=[p for p in living if p.get("job")=="Police officer"]
    lawyers=[p for p in living if p.get("job")=="Lawyer"]
    judges=[p for p in living if p.get("job")=="Judge"]
    if world["tick_count"]%60==0 and officers and lawyers and judges:
        thieves=[p for p in living if p.get("underworld_role") and not p.get("case_open")
                 and int(p.get("crime_cooldown_tick",0))<=world["tick_count"] and int(p.get("age",18))>=16]
        rng.shuffle(thieves)
        for suspect in thieves:
            existing_cases=int(conn.execute("SELECT COUNT(*) FROM legal_cases").fetchone()[0])
            # Keep the first incident in a fresh town simple; later towns can develop rarer serious crimes.
            offense="Theft" if existing_cases==0 else rng.choices(["Theft","Assault","Murder"],weights=[88,9,3],k=1)[0]
            victims=[q for q in living if q["id"]!=suspect["id"] and not q.get("case_open")
                     and q.get("state")!="detained"
                     and (offense!="Theft" or float(q.get("money",0))>=50)
                     and nearby_pair(suspect,q,260)]
            if not victims:continue
            victim=rng.choice(victims)
            amount=min(float(victim.get("money",0)),float(rng.randint(30,150))) if offense=="Theft" else 0.0
            if offense=="Theft" and amount<=0:continue
            if offense=="Theft":
                victim["money"]=max(0,float(victim.get("money",0))-amount)
                suspect["money"]=float(suspect.get("money",0))+amount
                motive="Possible financial gain. Investigators are checking whether money pressure or opportunity played a part; intent is not yet proven."
                impact=f"The victim lost ₹{amount:,.0f}. The financial loss is recorded in the case."
                summary=f"{victim['name']} reported a theft in {victim.get('district','the city')}."
            elif offense=="Assault":
                victim["stress"]=min(100,float(victim.get("stress",0))+24)
                victim["happiness"]=max(0,float(victim.get("happiness",50))-12)
                add_memory(victim,"I was involved in a frightening confrontation. I am trying to recover and feel safe.",importance=5)
                motive="A personal dispute is one possible line of inquiry. Investigators have not established a motive."
                impact="The victim survived and is recovering; stress and wellbeing were affected."
                summary=f"A reported assault involving {victim['name']} and a suspect occurred in {victim.get('district','the city')}."
            else:
                motive="The motive is unknown. Detectives are examining the circumstances and any prior connection between the people involved."
                impact="The victim died. The death is recorded in the city population and remains under investigation."
                summary=f"A fatal incident involving {victim['name']} was reported in {victim.get('district','the city')}."
            suspect["case_open"]=victim["case_open"]=True
            suspect["crime_cooldown_tick"]=world["tick_count"]+(480 if offense=="Murder" else 240)
            officer,lawyer,judge=rng.choice(officers),rng.choice(lawyers),rng.choice(judges)
            witnesses=[q for q in living if q["id"] not in {suspect["id"],victim["id"]}
                       and nearby_pair(victim,q,145)][:4]
            cursor=conn.execute(
                "INSERT INTO legal_cases(created_day,opened_tick,suspect_id,victim_id,officer_id,lawyer_id,judge_id,offense,district,stolen_amount,evidence,investigation_steps,status,next_tick) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (world["day"],world["tick_count"],suspect["id"],victim["id"],officer["id"],lawyer["id"],judge["id"],offense,victim.get("district","Central Ward"),amount,rng.randint(12,22),0,"investigating",world["tick_count"]+15)
            )
            case_id=int(cursor.lastrowid)
            suspect.setdefault("case_ids",[]).append(case_id);victim.setdefault("case_ids",[]).append(case_id)
            officer.setdefault("case_ids",[]).append(case_id)
            suspect_context="The suspect was selected for investigation based on their presence and the available lead. An allegation is not proof of guilt."
            conn.execute(
                "INSERT INTO case_details(case_id,incident_summary,motive,suspect_context,victim_impact,witness_ids) VALUES(?,?,?,?,?,?)",
                (case_id,summary,motive,suspect_context,impact,json.dumps([int(q["id"]) for q in witnesses])),
            )
            if offense=="Murder":
                victim["life_status"]="deceased"
                victim["death_day"]=world["day"]
                victim["death_case_id"]=case_id
                victim["death_cause"]="Homicide"
                victim["state"]="deceased"
                victim["goal"]="Remembered by the people whose lives I was part of."
                victim["is_moving"]=False
                add_memory(victim,"I died in a homicide incident. My case remains under investigation.",importance=5)
                # The people closest to the victim remember the loss and carry its emotional effect.
                related_ids=set(int(x) for x in (victim.get("friend_ids") or []) if str(x).isdigit())
                related_ids.update(int(x) for x in (victim.get("children_ids") or []) if str(x).isdigit())
                related_ids.update(int(x) for x in (victim.get("parent_ids") or []) if str(x).isdigit())
                if victim.get("partner_id"):related_ids.add(int(victim["partner_id"]))
                related_ids.update(int(x) for x in (victim.get("relationships") or {}).keys() if str(x).isdigit())
                for related_id in related_ids:
                    loved_one=by_id.get(related_id)
                    if not loved_one or loved_one.get("life_status","alive")=="deceased":continue
                    loved_one["happiness"]=max(0,float(loved_one.get("happiness",50))-22)
                    loved_one["stress"]=min(100,float(loved_one.get("stress",0))+28)
                    loved_one.setdefault("current_concerns",[]).append(f"Grieving the death of {victim['name']}.")
                    loved_one["current_concerns"]=loved_one["current_concerns"][-8:]
                    add_memory(loved_one,f"{victim['name']} died in a homicide case. I am grieving and want answers.",importance=5)
                    save_person(conn,loved_one)
            elif offense=="Assault":
                add_memory(victim,f"I was assaulted in an incident now recorded as case #{case_id}.",importance=5)
            add_memory(suspect,f"Police opened investigation #{case_id} involving me. I am a suspect, and the outcome is not decided.",importance=4)
            for person in (suspect,victim,officer):save_person(conn,person)
            record_case_event(conn,case_id,"OPENED",f"{offense} investigation opened",f"{summary} Assigned officer: {officer['name']}. Suspect: {suspect['name']}. Victim: {victim['name']}. {len(witnesses)} possible witness(es) are listed. The suspect is not presumed guilty.")
            break
    cases=conn.execute("SELECT * FROM legal_cases WHERE status IN ('investigating','trial') AND next_tick<=? ORDER BY id",(world["tick_count"],)).fetchall()
    for case in cases:
        suspect=by_id.get(int(case["suspect_id"]));victim=by_id.get(int(case["victim_id"]))
        officer=by_id.get(int(case["officer_id"]));lawyer=by_id.get(int(case["lawyer_id"]));judge=by_id.get(int(case["judge_id"]))
        if not suspect or not victim:continue
        if case["status"]=="investigating":
            evidence=min(100,int(case["evidence"])+rng.randint(22,34))
            steps=int(case["investigation_steps"])+1
            if steps>=2 and evidence>=50:
                if suspect.get("life_status","alive")!="deceased":
                    suspect["detained_until"]=world["day"]+(4 if case["offense"]=="Murder" else 3)
                    suspect["state"]="detained";suspect["goal"]="Arrested after police gathered evidence; awaiting a hearing"
                conn.execute("UPDATE legal_cases SET evidence=?,investigation_steps=?,status='trial',next_tick=? WHERE id=?",(evidence,steps,world["tick_count"]+15,case["id"]))
                record_case_event(conn,int(case["id"]),"ARREST",f"{suspect['name']} arrested",f"Officer {officer['name'] if officer else 'Police'} arrested {suspect['name']} after {steps} investigation steps. Evidence recorded: {evidence}%. The case has moved to trial.")
            elif steps>=3:
                suspect["case_open"]=False;victim["case_open"]=False
                conn.execute("UPDATE legal_cases SET evidence=?,investigation_steps=?,status='closed',outcome='insufficient evidence' WHERE id=?",(evidence,steps,case["id"]))
                record_case_event(conn,int(case["id"]),"CLOSED","Case closed for insufficient evidence",f"After {steps} investigation steps, the evidence did not support sending {suspect['name']} to trial. The case was closed without a finding of guilt.")
            else:
                conn.execute("UPDATE legal_cases SET evidence=?,investigation_steps=?,next_tick=? WHERE id=?",(evidence,steps,world["tick_count"]+15,case["id"]))
                record_case_event(conn,int(case["id"]),"EVIDENCE",f"Evidence review {steps} completed",f"Officer {officer['name'] if officer else 'Police'} completed an investigation step. Evidence is now {evidence}%. The next review is scheduled.")
            save_person(conn,suspect);save_person(conn,victim)
        elif case["status"]=="trial":
            evidence=int(case["evidence"])
            if lawyer and rng.random()<.22:evidence=max(0,evidence-rng.randint(8,18))
            convicted=evidence>=55 and rng.random()<.78
            if convicted:
                sentence=rng.randint(30,60) if case["offense"]=="Murder" else rng.randint(2,6)
                suspect["detained_until"]=world["day"]+sentence
                suspect["state"]="detained";suspect["goal"]="Serving a sentence after the court found me guilty"
                suspect.setdefault("criminal_record",[]).append({"case_id":int(case["id"]),"offense":case["offense"],"outcome":"guilty","day":world["day"]})
                conn.execute("UPDATE legal_cases SET evidence=?,status='convicted',outcome='guilty',sentence_days=? WHERE id=?",(evidence,sentence,case["id"]))
                record_case_event(conn,int(case["id"]),"COURT","Court found the suspect guilty",f"Judge {judge['name'] if judge else 'the court'} convicted {suspect['name']} of {case['offense'].lower()}. Defence counsel: {lawyer['name'] if lawyer else 'not assigned'}. Sentence: {sentence} world days.")
            else:
                suspect["detained_until"]=0;suspect["state"]="home";suspect["goal"]="Released after the court found insufficient proof"
                suspect.setdefault("criminal_record",[]).append({"case_id":int(case["id"]),"offense":case["offense"],"outcome":"acquitted","day":world["day"]})
                conn.execute("UPDATE legal_cases SET evidence=?,status='acquitted',outcome='not proven' WHERE id=?",(evidence,case["id"]))
                record_case_event(conn,int(case["id"]),"COURT","Suspect acquitted",f"Judge {judge['name'] if judge else 'the court'} acquitted {suspect['name']}. The evidence did not establish guilt beyond the court's standard.")
            suspect["case_open"]=False;victim["case_open"]=False
            save_person(conn,suspect);save_person(conn,victim)


def society_summary() -> dict[str,int]:
    with connect_db() as conn:
        people=load_people(conn)
        active=conn.execute("SELECT COUNT(*) FROM legal_cases WHERE status IN ('investigating','trial')").fetchone()[0]
        convicted=conn.execute("SELECT COUNT(*) FROM legal_cases WHERE status='convicted'").fetchone()[0]
    living=[p for p in people if p.get("life_status","alive")!="deceased"]
    deceased=[p for p in people if p.get("life_status","alive")=="deceased"]
    return {"population":len(living),"deceased":len(deceased),"children":sum(int(p.get("age",18))<18 for p in living),
        "dating":sum(p.get("marriage_status")=="dating" for p in living)//2,
        "married":sum(p.get("marriage_status")=="married" for p in living)//2,
        "police":sum(p.get("job")=="Police officer" for p in living),
        "lawyers":sum(p.get("job")=="Lawyer" for p in living),
        "judges":sum(p.get("job")=="Judge" for p in living),
        "thieves":sum(bool(p.get("underworld_role")) for p in living),
        "active_cases":int(active),"convictions":int(convicted)}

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
    year_boundary = old_day != world["day"] and world["day"] % WORLD_YEAR_DAYS == 0
    with connect_db() as conn:
        people = load_people(conn)
        if year_boundary:
            advance_life_year(conn,people)
        for p in people:
            if p.get("life_status","alive")=="deceased":
                p["is_moving"]=False
                continue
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

        advance_justice(conn,people)
        selected: list[int] = []
        living = [p for p in people if p.get("life_status","alive")!="deceased"]
        if world["tick_count"] % AI_INTERVAL_TICKS == 0 and living:
            start = world["ai_cursor"] % len(living)
            selected = [living[(start + i) % len(living)]["id"] for i in range(min(AI_DECISIONS_PER_TICK, len(living)))]
            world["ai_cursor"] = (start + len(selected)) % len(living)
        store_meta(conn)
        conn.commit()
    return selected


async def simulation_loop() -> None:
    global social_conversation_running, preflight_retry_task
    while True:
        await asyncio.sleep(TICK_SECONDS)
        if not world["running"]:continue
        if not ai_is_enabled() and time.time()-world.get("preflight_checked_at",0.0)>30:
            if preflight_retry_task is None or preflight_retry_task.done():
                preflight_retry_task=track_background_task(run_ollama_preflight("automatic retry"))
        elif time.time()-world.get("provider_checked_at",0.0)>30:
            await refresh_ollama_status()
        async with world_lock:
            selected=await asyncio.to_thread(advance_world)
        # Queue small batches of minds without waiting for Ollama. The map, clock and needs keep ticking.
        if ai_is_enabled() and selected:
            for person_id in selected:
                if person_id in pending_agent_turns or len(pending_agent_turns)>=MAX_PENDING_AGENT_TURNS:continue
                pending_agent_turns.add(int(person_id))
                track_background_task(run_scheduled_agent_turn(int(person_id)))
        # Conversations also run in the model queue, never on the simulation's critical path.
        if world["running"] and ai_is_enabled() and world["tick_count"]%SOCIAL_INTERVAL_TICKS==0 and not social_conversation_running:
            social_conversation_running=True
            async def social_job():
                global social_conversation_running
                try:
                    await maybe_run_autonomous_conversation()
                finally:
                    social_conversation_running=False
            track_background_task(social_job())
        async with db_lock:
            with connect_db() as conn:
                store_meta(conn)
                conn.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global worker_task
    await asyncio.to_thread(db_init)
    preflight_ok=await run_ollama_preflight("startup")
    add_agent_log("SYSTEM", "ONLINE", "ORBIT simulation server started." + (" Local AI passed preflight." if preflight_ok else " Local AI is locked until the inference preflight succeeds."))
    worker_task = asyncio.create_task(simulation_loop())
    yield
    add_agent_log("SYSTEM", "OFFLINE", "ORBIT simulation server stopped.")
    if worker_task:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass
    for task in list(background_tasks):task.cancel()
    if background_tasks:await asyncio.gather(*background_tasks,return_exceptions=True)
    background_tasks.clear();pending_agent_turns.clear()
    preflight_retry_task=None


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
        "ai_enabled": ai_is_enabled(),
        "ollama_connected": available,
        "inference_ready": ai_is_enabled(),
        "preflight_error": world.get("preflight_error"),
        "last_preflight_at": world.get("preflight_checked_at"),
        "model": OLLAMA_MODEL,
        "ollama_url": OLLAMA_BASE_URL,
        "detail": world.get("last_ai_error"),
        "version": "0.3.0",
    }


@app.post("/api/ollama-test")
async def ollama_test():
    started=time.perf_counter()
    success=await run_ollama_preflight("manual test")
    elapsed=int((time.perf_counter()-started)*1000)
    if not success:
        raise HTTPException(502,world.get("preflight_error") or "Ollama failed the inference preflight.")
    return {"ok":True,"model":OLLAMA_MODEL,"elapsed_ms":elapsed,"reply":"ORBIT_READY","ai_enabled":True}


@app.get("/api/state")
async def get_state():
    with connect_db() as conn:
        people = load_people(conn)
    partner_names = {p["id"]: p["name"] for p in people}
    living = [p for p in people if p.get("life_status","alive")!="deceased"]
    deceased = len(people)-len(living)
    count = len(living)
    working = sum(p["state"] == "work" for p in living)
    open_cases = sum(bool(p.get("case_open")) for p in people)
    average = lambda key: round(sum(float(p.get(key, 0)) for p in living) / max(1, count))
    memory_count = sum(bool(p.get("memories")) for p in living)
    return {
        "day": world["day"], "clock": clock_text(), "running": world["running"], "speed": world["speed"],
        "ai": {"enabled": ai_is_enabled(), "provider": "ollama-local", "model": OLLAMA_MODEL,
               "detail": world.get("last_ai_error"),
               "decisions_per_tick": AI_DECISIONS_PER_TICK,
               "turn_interval_seconds": TICK_SECONDS * AI_INTERVAL_TICKS,
               "last_error": world.get("last_ai_error")},
        "metrics": {"population": count, "deceased": deceased, "happiness": average("happiness"), "working": working,
                    "open_cases": open_cases, "trust": average("trust"), "ai_decisions": world["ai_decisions"],
                    "residents_with_memories": memory_count},
        "residents": [public_person(p, partner_names) for p in people],
        "events": get_events(18),
        "life_year": world["life_year"],
        "society": society_summary(),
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
            "SUM(CASE WHEN category='DECISION' AND status='SUCCESS' THEN 1 ELSE 0 END) AS decisions, "
            "SUM(CASE WHEN category='CHAT' THEN 1 ELSE 0 END) AS chats, "
            "SUM(CASE WHEN status='ERROR' THEN 1 ELSE 0 END) AS errors "
            "FROM agent_logs"
        ).fetchone()
        latest_error=conn.execute(
            "SELECT created_at,message FROM agent_logs WHERE category='MODEL' AND status='ERROR' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        request_counts={row["status"]:int(row["count"]) for row in conn.execute(
            "SELECT status,COUNT(*) AS count FROM model_requests GROUP BY status"
        ).fetchall()}
        request_rows=[dict(row) for row in conn.execute(
            "SELECT id,created_at,sent_at,finished_at,request_kind,resident_id,resident_name,model,status,queue_ms,inference_ms,http_status,prompt_tokens,generated_tokens,done_reason,error "
            "FROM model_requests ORDER BY id DESC LIMIT 35"
        ).fetchall()]
        model_total=int(conn.execute("SELECT COUNT(*) FROM model_requests").fetchone()[0])
        conversation_count=conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
    items = [dict(row) for row in rows]
    for item in items:
        match=re.search(r"(?:case|investigation)\s*#(\d+)",str(item.get("message",""))+" "+str(item.get("detail","")),re.I)
        item["case_id"]=int(match.group(1)) if match else None
    for row in city_rows:
        match=re.search(r"(?:case|investigation)\s*#(\d+)",str(row["message"]),re.I)
        items.append({
            "id":"city-"+str(row["id"]),"created_at":row["created_at"],"category":"CITY","status":"EVENT",
            "resident_id":None,"resident_name":None,"message":row["message"],"detail":None,
            "case_id":int(match.group(1)) if match else None,
        })
    items.sort(key=lambda item:item["created_at"],reverse=True)
    items=items[:limit]
    return {
        "items":items,
        "summary":{
            "total":int(totals["total"] or 0)+int(city_total),
            "requests":model_total,
            "decisions":int(totals["decisions"] or 0),
            "chats":int(totals["chats"] or 0),
            "errors":int(totals["errors"] or 0),
            "queued":request_counts.get("queued",0),
            "running":request_counts.get("running",0),
            "completed":request_counts.get("completed",0),
            "failed":request_counts.get("failed",0),
        },
        "request_pipeline":request_rows,
        "model":OLLAMA_MODEL,"enabled":ai_is_enabled(),"connected":bool(world.get("model_available")),
        "preflight_error":world.get("preflight_error"),"last_model_error":dict(latest_error) if latest_error else None,
        "ai_decisions":world["ai_decisions"],"tick_count":world["tick_count"],
        "conversation_count":int(conversation_count),
    }


@app.get("/api/society")
async def get_society():
    with connect_db() as conn:
        cases=[dict(row) for row in conn.execute(
            "SELECT id,created_day,suspect_id,victim_id,officer_id,lawyer_id,judge_id,offense,district,stolen_amount,evidence,status,outcome,sentence_days FROM legal_cases ORDER BY id DESC LIMIT 25"
        ).fetchall()]
    return {"life_year":world["life_year"],"summary":society_summary(),"recent_cases":cases}


@app.get("/api/cases/{case_id}")
async def case_detail(case_id: int):
    with connect_db() as conn:
        row=conn.execute("SELECT * FROM legal_cases WHERE id=?",(case_id,)).fetchone()
        if not row:raise HTTPException(404,"Case not found")
        case=dict(row)
        detail_row=conn.execute("SELECT * FROM case_details WHERE case_id=?",(case_id,)).fetchone()
        timeline=[dict(item) for item in conn.execute(
            "SELECT created_at,world_day,world_time,kind,headline,detail FROM case_timeline WHERE case_id=? ORDER BY id",
            (case_id,),
        ).fetchall()]
        people={int(p["id"]):p for p in load_people(conn)}
    details=dict(detail_row) if detail_row else {}
    try:witness_ids=[int(value) for value in json.loads(details.get("witness_ids","[]"))]
    except (TypeError,ValueError):witness_ids=[]
    def person_card(person_id: int | None):
        if person_id is None:return None
        person=people.get(int(person_id))
        if not person:return {"id":int(person_id),"name":"Unknown resident","job":"Unknown","age":None,"life_status":"unknown"}
        return {"id":int(person["id"]),"name":person["name"],"age":person.get("age"),"job":person.get("job"),
                "district":person.get("district"),"life_status":person.get("life_status","alive"),
                "death_day":person.get("death_day")}
    return {
        "case":case,
        "details":{"incident_summary":details.get("incident_summary",f"{case['offense']} reported in {case['district']}."),
                   "motive":details.get("motive","Motive not established."),
                   "suspect_context":details.get("suspect_context","The named person is a suspect, not proven guilty."),
                   "victim_impact":details.get("victim_impact","Victim impact not recorded."),
                   "witness_count":len(witness_ids)},
        "people":{"suspect":person_card(case["suspect_id"]),"victim":person_card(case["victim_id"]),
                  "officer":person_card(case["officer_id"]),"lawyer":person_card(case["lawyer_id"]),
                  "judge":person_card(case["judge_id"]),"witnesses":[person_card(value) for value in witness_ids]},
        "timeline":timeline,
    }


@app.get("/cases/{case_id}")
async def case_report_page(case_id: int):
    return FileResponse(STATIC / "case.html")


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
            request_kind="observer_chat",
            resident_id=int(p["id"]),
            resident_name=p.get("name"),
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
