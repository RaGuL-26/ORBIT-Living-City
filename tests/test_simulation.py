import asyncio
import json

import pytest

from backend import main as sim


@pytest.fixture
def city(tmp_path, monkeypatch):
    db_path = tmp_path / "orbit.sqlite3"
    monkeypatch.setattr(sim, "DB_PATH", db_path)
    sim.world.update({
        "day": 1,
        "minute": 7 * 60,
        "running": False,
        "speed": 1,
        "tick_count": 0,
        "ai_cursor": 0,
        "ai_decisions": 0,
        "last_ai_error": None,
    })
    sim.db_init()
    yield sim


def test_seeds_250_residents_with_distinct_personalities(city):
    with city.connect_db() as conn:
        people = city.load_people(conn)
    assert len(people) == 250
    assert all(p["personality"] for p in people)
    assert all(len(p["friend_ids"]) == 3 for p in people)
    assert len({p["name"] for p in people}) > 200


def test_resident_memories_are_bounded(city):
    person = city.get_person(1)
    for i in range(30):
        city.add_memory(person, f"Memory {i}")
    assert len(person["memories"]) == 24
    assert person["memories"][0]["text"] == "Memory 6"


def test_agent_choice_survives_until_next_hour(city):
    person = city.get_person(1)
    person.update(state="social", goal="Trying to repair a friendship", position=[500, 350], destination=[500, 350])
    with city.connect_db() as conn:
        city.save_person(conn, person)
        conn.commit()

    city.advance_world()  # 07:00 -> 07:05, no routine boundary.
    updated = city.get_person(1)
    assert updated["state"] == "social"
    assert updated["goal"] == "Trying to repair a friendship"


def test_daily_schedule_changes_at_hour_boundary(city):
    city.world["minute"] = 7 * 60 + 59
    person = city.get_person(1)
    person.update(state="home", goal="Breakfast")
    with city.connect_db() as conn:
        city.save_person(conn, person)
        conn.commit()

    city.advance_world()  # 07:59 -> 08:00.
    updated = city.get_person(1)
    assert updated["state"] == "work"


def test_public_resident_record_does_not_leak_private_prompt_context(city):
    person = city.get_person(1)
    person["memories"] = [{"text": "private memory"}]
    person["relationships"] = {"2": {"label": "friend", "trust": 90}}
    record = city.public_person(person, {2: "Mira Iyer"})
    assert record["partner_name"] == "Mira Iyer"
    assert "memories" not in record
    assert "relationships" not in record
    assert "personality" not in record


def test_ai_is_disabled_until_local_ollama_model_is_confirmed(city):
    city.world["model_available"] = False
    assert city.ai_is_enabled() is False

    city.world["model_available"] = True
    assert city.ai_is_enabled() is True

def test_resident_walks_toward_destination_each_world_tick(city):
    person = city.get_person(1)
    person.update(
        state="work",
        goal="Walking to work",
        position=[100.0, 100.0],
        destination=[200.0, 100.0],
    )
    with city.connect_db() as conn:
        city.save_person(conn, person)
        conn.commit()

    city.advance_world()
    updated = city.get_person(1)
    assert 100.0 < updated["position"][0] < 200.0
    assert updated["position"][1] == 100.0
    assert updated["is_moving"] is True


def test_ai_turns_are_scheduled_separately_from_movement(city):
    city.world["tick_count"] = 0
    assert city.advance_world() == []
    selected = []
    for _ in range(city.AI_INTERVAL_TICKS - 1):
        selected = city.advance_world()
    assert len(selected) == city.AI_DECISIONS_PER_TICK


def test_agent_activity_logs_are_persisted_and_summarized(city):
    city.add_agent_log("MODEL", "REQUEST", "Mira Iyer sent a decision request.", resident_id=2, resident_name="Mira Iyer")
    city.add_agent_log("DECISION", "SUCCESS", "Mira Iyer chose to socialize.", resident_id=2, resident_name="Mira Iyer", detail="I should check on my neighbour.")

    result = asyncio.run(city.get_agent_logs(limit=10))

    assert len(result["items"]) == 2
    assert result["summary"]["total"] == 2
    assert result["summary"]["requests"] == 1
    assert result["summary"]["decisions"] == 1
    assert result["items"][0]["detail"] == "I should check on my neighbour."
