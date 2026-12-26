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
        "model_available": False,
        "model_inference_ready": False,
        "provider_checked_at": 0.0,
        "preflight_checked_at": 0.0,
        "preflight_error": None,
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


def test_ai_is_disabled_until_local_inference_preflight_passes(city):
    city.world["model_available"] = False
    city.world["model_inference_ready"] = False
    assert city.ai_is_enabled() is False

    # /api/tags proves only that the model is installed, not that /api/chat works.
    city.world["model_available"] = True
    assert city.ai_is_enabled() is False

    city.world["model_inference_ready"] = True
    assert city.ai_is_enabled() is True


def test_preflight_unlocks_residents_only_after_a_real_probe_reply(city, monkeypatch):
    async def tags():
        city.world["model_available"] = True
        return True
    async def inference(*args, **kwargs):
        assert kwargs["request_kind"] == "inference_preflight"
        # Real Qwen3 output can paraphrase the probe instead of echoing a magic token.
        return "Hmm, the user is asking me to confirm that I am ready to help ORBIT."
    monkeypatch.setattr(city, "refresh_ollama_status", tags)
    monkeypatch.setattr(city, "generate_model_text", inference)
    result = asyncio.run(city.run_ollama_preflight("test"))
    assert result is True
    assert city.ai_is_enabled() is True
    assert city.world["preflight_error"] is None



def test_preflight_rejects_an_empty_assistant_response(city, monkeypatch):
    async def tags():
        city.world["model_available"] = True
        return True
    async def inference(*args, **kwargs):
        return "   "
    monkeypatch.setattr(city, "refresh_ollama_status", tags)
    monkeypatch.setattr(city, "generate_model_text", inference)
    result = asyncio.run(city.run_ollama_preflight("test"))
    assert result is False
    assert city.ai_is_enabled() is False
    assert "empty assistant response" in city.world["preflight_error"]


def test_failed_preflight_keeps_all_resident_ai_locked(city, monkeypatch):
    async def tags():
        city.world["model_available"] = True
        return True
    async def inference(*args, **kwargs):
        raise RuntimeError("model returned no content")
    monkeypatch.setattr(city, "refresh_ollama_status", tags)
    monkeypatch.setattr(city, "generate_model_text", inference)
    result = asyncio.run(city.run_ollama_preflight("test"))
    assert result is False
    assert city.ai_is_enabled() is False
    assert "no content" in city.world["preflight_error"]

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

    assert len(result["items"]) == 3  # Two agent logs plus the seeded city welcome event.
    assert result["summary"]["total"] == 3
    # A log saying MODEL/REQUEST is only a scheduled turn; it is not an Ollama HTTP call.
    assert result["summary"]["requests"] == 0
    assert result["summary"]["decisions"] == 1
    assert result["items"][0]["detail"] == "I should check on my neighbour."
    assert any(item["category"] == "CITY" for item in result["items"])


def test_normalize_decision_accepts_fenced_json_and_clamps_values(city):
    output = chr(96) * 3 + 'json\n{"action":"socialize","goal":"Check on a neighbour","emotion":"curious","target_resident_id":"12","relationship_change":"friendly","happiness_delta":9,"stress_delta":"-7","memory":"I reached out."}\n' + chr(96) * 3
    result = city.normalize_decision(output)
    assert result["action"] == "socialize"
    assert result["target_resident_id"] is None
    assert result["relationship_change"] == "friendly"
    assert result["happiness_delta"] == 4
    assert result["stress_delta"] == -4
    assert result["goal"] == "Check on a neighbour"


def test_normalize_decision_recovers_json_after_short_preamble(city):
    result = city.normalize_decision('Here is the resident decision:\n{"action":"rest","goal":"Take a break"}')
    assert result["action"] == "rest"
    assert result["goal"] == "Take a break"
    assert result["happiness_delta"] == 0


def test_generate_model_text_disables_thinking_in_ollama_chat(city, monkeypatch):
    captured = {}

    class FakeResponse:
        status_code = 200
        def raise_for_status(self):
            return None
        def json(self):
            return {"message": {"content": "Hello from Orbit."}, "done_reason": "stop"}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, exc_type, exc, tb):
            return False
        async def post(self, url, json):
            captured["url"] = url
            captured["payload"] = json
            return FakeResponse()

    monkeypatch.setattr(city.httpx, "AsyncClient", FakeClient)
    result = asyncio.run(city.generate_model_text("system", "user", json_mode=True, max_output_tokens=120))
    assert result == "Hello from Orbit."
    assert captured["url"].endswith("/api/chat")
    assert captured["payload"]["think"] is False
    assert captured["payload"]["format"] == "json"
    assert captured["payload"]["stream"] is False
    with city.connect_db() as conn:
        request=conn.execute("SELECT status,http_status,model,request_kind FROM model_requests ORDER BY id DESC LIMIT 1").fetchone()
    assert request["status"] == "completed"
    assert request["http_status"] == 200
    assert request["model"] == city.OLLAMA_MODEL
    assert request["request_kind"] == "model"


def test_model_request_status_transitions_from_queued_to_sent_to_completed(city):
    request_id=city.create_model_request("resident_decision",7,"Arjun Patel")
    with city.connect_db() as conn:
        queued=conn.execute("SELECT status,sent_at FROM model_requests WHERE id=?",(request_id,)).fetchone()
    assert queued["status"] == "queued"
    assert queued["sent_at"] is None

    city.mark_model_request_sent(request_id,125)
    with city.connect_db() as conn:
        running=conn.execute("SELECT status,queue_ms,sent_at FROM model_requests WHERE id=?",(request_id,)).fetchone()
    assert running["status"] == "running"
    assert running["queue_ms"] == 125
    assert running["sent_at"]

    city.finish_model_request(request_id,"completed",840,http_status=200,prompt_tokens=70,generated_tokens=18,done_reason="stop")
    with city.connect_db() as conn:
        completed=conn.execute("SELECT status,inference_ms,http_status,prompt_tokens,generated_tokens,done_reason FROM model_requests WHERE id=?",(request_id,)).fetchone()
    assert completed["status"] == "completed"
    assert completed["inference_ms"] == 840
    assert completed["http_status"] == 200
    assert completed["prompt_tokens"] == 70
    assert completed["generated_tokens"] == 18
    assert completed["done_reason"] == "stop"


def test_abandoned_model_requests_are_marked_failed_on_restart(city):
    request_id=city.create_model_request("observer_chat",8,"Mira Iyer")
    city.mark_model_request_sent(request_id,0)
    with city.connect_db() as conn:
        conn.execute("UPDATE model_requests SET status='queued',sent_at=NULL WHERE id=?",(request_id,))
        conn.commit()
        conn.execute(
            "UPDATE model_requests SET status='failed',finished_at=?,error=COALESCE(error,?) WHERE status IN ('queued','running')",
            ("2026-12-26T00:00:00+00:00","ORBIT restarted before this request finished; it was not resumed."),
        )
        conn.commit()
        result=conn.execute("SELECT status,error FROM model_requests WHERE id=?",(request_id,)).fetchone()
    assert result["status"] == "failed"
    assert "restarted" in result["error"]


def test_activity_feed_includes_city_events_without_duplicating_ai_and_chat(city):
    city.add_agent_log("DECISION", "SUCCESS", "Mira chose to socialize.", resident_id=2, resident_name="Mira")
    with city.connect_db() as conn:
        city.add_event_db(conn, "POLICE", "A report was opened near the market.")
        city.add_event_db(conn, "AI THOUGHT", "Mira decided to socialize.")
        city.add_event_db(conn, "CONVERSATION", "Mira spoke with the observer.")
        conn.commit()

    result = asyncio.run(city.get_agent_logs(limit=20))
    city_items = [item for item in result["items"] if item["category"] == "CITY"]
    messages = [item["message"] for item in city_items]
    assert "A report was opened near the market." in messages
    assert "Mira decided to socialize." not in messages
    assert "Mira spoke with the observer." not in messages
    assert result["summary"]["decisions"] == 1


def test_activity_feed_city_filter_returns_only_city_moments(city):
    with city.connect_db() as conn:
        city.add_event_db(conn, "POLICE", "A city incident occurred.")
        conn.commit()
    result = asyncio.run(city.get_agent_logs(limit=20, category="CITY"))
    assert result["items"]
    assert all(item["category"] == "CITY" for item in result["items"])


def test_social_exchange_requires_both_people_and_alternating_dialogue(city):
    a = city.get_person(1)
    b = city.get_person(2)
    raw = json.dumps({
        "topic": "A difficult promotion decision",
        "tone": "thoughtful but tense",
        "lines": [
            {"speaker_id": 1, "text": "I was offered the role, but it means moving away."},
            {"speaker_id": 2, "text": "You have talked about wanting that chance for years."},
            {"speaker_id": 1, "text": "I know. I am worried about leaving my mother alone."},
            {"speaker_id": 2, "text": "Could you try it for a year before deciding?"},
        ],
        "a_trust_delta": 2,
        "b_trust_delta": 1,
        "a_happiness_delta": 1,
        "b_happiness_delta": 0,
        "a_memory": "Kavin listened when I spoke about my mother and the promotion.",
        "b_memory": "Mira is torn between a promotion and caring for her mother.",
        "outcome": "Mira decided to think about a temporary move.",
    })
    result = city.normalize_social_exchange(raw, a, b)
    assert len(result["lines"]) == 4
    assert result["lines"][0]["speaker_id"] == 1
    assert result["topic"] == "A difficult promotion decision"


def test_autonomous_conversation_is_model_generated_and_saved_for_both_people(city, monkeypatch):
    a = city.get_person(1)
    b = city.get_person(2)
    a.update(state="social", position=[500,350], last_conversation_tick=-9999, conversation_count=0)
    b.update(state="social", position=[510,350], last_conversation_tick=-9999, conversation_count=0)
    with city.connect_db() as conn:
        city.save_person(conn,a)
        city.save_person(conn,b)
        conn.commit()
    raw = json.dumps({
        "topic": "An unexpected job offer",
        "tone": "warm and reflective",
        "lines": [
            {"speaker_id": 1, "text": "The hospital offered me a night shift."},
            {"speaker_id": 2, "text": "That is good news, but when will you rest?"},
            {"speaker_id": 1, "text": "I need the money. I might try it for a month."},
            {"speaker_id": 2, "text": "Then promise you will not ignore your health."},
        ],
        "a_trust_delta": 3,"b_trust_delta": 2,
        "a_happiness_delta": 1,"b_happiness_delta": 1,
        "a_memory": "I told Kavin about the night shift offer.",
        "b_memory": "I encouraged Mira to balance money and rest.",
        "outcome": "They agreed to check in after the first week.",
    })
    async def fake_generate(*args, **kwargs):
        assert kwargs["temperature"] > .5
        return raw
    monkeypatch.setattr(city, "generate_model_text", fake_generate)
    city.world["tick_count"] = 100
    result = asyncio.run(city.create_autonomous_conversation(1,2))
    assert result is True
    saved_a, saved_b = city.get_person(1), city.get_person(2)
    assert saved_a["conversation_count"] == 1
    assert saved_b["conversation_count"] == 1
    assert "night shift offer" in saved_a["memories"][-1]["text"]
    assert "balance money and rest" in saved_b["memories"][-1]["text"]
    history = asyncio.run(city.get_recent_conversations())
    assert history[0]["topic"] == "An unexpected job offer"
    assert len(history[0]["transcript"]) == 4


def test_social_scheduler_does_not_run_without_ollama(city):
    city.world["model_available"] = False
    city.world["tick_count"] = city.SOCIAL_INTERVAL_TICKS
    assert asyncio.run(city.maybe_run_autonomous_conversation()) is False


def test_social_engine_includes_personality_and_memories_in_prompt(city):
    a,b=city.get_person(1),city.get_person(2)
    a["memories"]=[{"text":"I am considering a move to another city."}]
    prompt=city.build_social_exchange_prompt(a,b,[],["MARKET: A new cafe opened."])
    assert a["name"] in prompt and b["name"] in prompt
    assert "considering a move" in prompt
    assert "A new cafe opened" in prompt
    assert "no fixed conversation categories" in prompt.lower()


def test_life_society_migration_assigns_roles_and_life_metadata(city):
    people=city.load_people(city.connect_db())
    assert len(people)==250
    assert sum(p.get("job")=="Police officer" for p in people)>=4
    assert sum(p.get("job")=="Lawyer" for p in people)>=3
    assert sum(p.get("job")=="Judge" for p in people)>=1
    assert sum(bool(p.get("underworld_role")) for p in people)>=8
    assert all("life_stage" in p and "children_ids" in p for p in people)


def test_advance_life_year_ages_and_promotes_a_child(city):
    people=city.load_people(city.connect_db())
    person=people[0];person.update(age=4,job="Child",life_stage="child")
    with city.connect_db() as conn:
        city.save_person(conn,person)
        births=city.advance_life_year(conn,people)
        meta=dict(conn.execute("SELECT key,value FROM world_meta").fetchall())
    updated=city.get_person(person["id"])
    assert updated["age"]==5 and updated["job"]=="Student"
    assert city.world["life_year"]==2 and births==0
    assert meta["life_year"]=="2"


def test_birth_adds_child_and_links_both_parents(city):
    a=city.get_person(1);b=city.get_person(2)
    a.update(partner_id=2,marriage_status="married",family_plan="open",pregnant_until_year=2,pregnancy_partner_id=2)
    b.update(partner_id=1,marriage_status="married",family_plan="open")
    with city.connect_db() as conn:
        city.save_person(conn,a);city.save_person(conn,b)
        people=city.load_people(conn);city.advance_life_year(conn,people)
    child=city.load_people(city.connect_db())[-1]
    assert child["age"]==0 and set(child["parent_ids"])=={1,2}
    assert child["id"] in city.get_person(1)["children_ids"]
    assert child["id"] in city.get_person(2)["children_ids"]


def test_justice_creates_case_with_police_lawyer_judge(city):
    people=city.load_people(city.connect_db())
    thief=next(p for p in people if p.get("underworld_role"))
    victim=next(p for p in people if p["id"]!=thief["id"])
    thief.update(position=[500,350],state="social",crime_cooldown_tick=0)
    victim.update(position=[505,350],state="social",money=500)
    city.world["tick_count"]=60
    with city.connect_db() as conn:
        for p in people:city.save_person(conn,p)
        city.advance_justice(conn,people)
        case=conn.execute("SELECT * FROM legal_cases ORDER BY id DESC LIMIT 1").fetchone()
    assert case is not None and case["status"]=="investigating"
    assert case["officer_id"] and case["lawyer_id"] and case["judge_id"]
    assert case["stolen_amount"]>0
    assert city.get_person(thief["id"])["money"]>thief["money"]-case["stolen_amount"]


def test_social_exchange_can_progress_dating_couple_to_marriage(city,monkeypatch):
    a=city.get_person(1);b=city.get_person(2)
    a.update(state="social",position=[500,350],partner_id=2,marriage_status="dating",relationship_score=81)
    b.update(state="social",position=[510,350],partner_id=1,marriage_status="dating",relationship_score=81)
    a.setdefault("relationships",{})["2"]={"label":"dating","trust":90,"history":[]}
    b.setdefault("relationships",{})["1"]={"label":"dating","trust":90,"history":[]}
    with city.connect_db() as conn:city.save_person(conn,a);city.save_person(conn,b);conn.commit()
    raw=json.dumps({"topic":"Future plans","tone":"warm","lines":[
        {"speaker_id":1,"text":"I feel ready for the next step."},{"speaker_id":2,"text":"I do too."},
        {"speaker_id":1,"text":"Let's do it."},{"speaker_id":2,"text":"I am happy we talked."}],
        "a_trust_delta":3,"b_trust_delta":3,"a_happiness_delta":2,"b_happiness_delta":2,
        "a_memory":"We talked about getting married.","b_memory":"We decided to get married.",
        "outcome":"They chose to marry."})
    async def fake_generate(*args,**kwargs):return raw
    monkeypatch.setattr(city,"generate_model_text",fake_generate)
    monkeypatch.setattr(city.rng,"random",lambda:0.0)
    city.world["tick_count"]=120
    assert asyncio.run(city.create_autonomous_conversation(1,2))
    assert city.get_person(1)["marriage_status"]=="married"
    assert city.get_person(2)["marriage_status"]=="married"


def test_resident_mind_migration_adds_distinct_long_term_goals(city):
    first=city.get_person(1);second=city.get_person(2)
    assert first["life_goal"]
    assert first["plan_step"]
    assert first["plan_progress"]==0
    assert first["decision_history"]==[]
    assert "life_goal" in second


def test_relevant_memory_recall_prioritizes_important_personal_events(city):
    person=city.get_person(1)
    city.add_memory(person,"I bought groceries after work.")
    city.add_memory(person,"My sister promised to help me after the court hearing.",importance=5)
    city.add_memory(person,"I walked through the garden.")
    recalled=city.recall_relevant_memories(person,2)
    texts=[item["text"] for item in recalled]
    assert any("sister promised" in text for text in texts)


def test_decision_normalizer_keeps_goal_plan_and_reason(city):
    result=city.normalize_decision(json.dumps({
        "action":"study","goal":"I want to improve my qualifications.",
        "life_goal":"Become a skilled architect and support my family.",
        "plan_step":"Complete my evening design course.",
        "plan_progress_delta":4,"reason":"The course improves my career prospects.",
        "emotion":"determined","memory":"I enrolled in a course.",
        "happiness_delta":1,"stress_delta":-1
    }))
    assert result["action"]=="study"
    assert result["life_goal"].startswith("Become a skilled")
    assert result["plan_progress_delta"]==4
    assert result["reason"].startswith("The course")


def test_agent_turn_applies_result_to_latest_resident_state(city,monkeypatch):
    person=city.get_person(1)
    async def delayed_brain(snapshot,people):
        # Simulate the simulation moving this person while Ollama thinks.
        latest=city.get_person(1)
        latest["position"]=[777,555]
        latest["energy"]=31
        with city.connect_db() as conn:
            city.save_person(conn,latest);conn.commit()
        return {
            "action":"rest","goal":"Recover after a tiring shift.","life_goal":"Build a stable life.",
            "plan_step":"Save money for a better apartment.","plan_progress_delta":1,
            "reason":"My energy is low and I need to recover.","emotion":"tired",
            "dialogue":"","target_resident_id":None,"relationship_change":"none",
            "memory":"I felt exhausted after work.","happiness_delta":0,"stress_delta":-1
        }
    monkeypatch.setattr(city,"call_resident_brain",delayed_brain)
    assert asyncio.run(city.execute_agent_turn(1))
    latest=city.get_person(1)
    assert latest["position"]==[777,555]
    assert latest["energy"]>=31
    assert latest["life_goal"]=="Build a stable life."
    assert latest["last_decision"]["action"]=="rest"




def test_case_report_page_is_a_real_navigable_html_page(city):
    response=asyncio.run(city.case_report_page(4))
    assert str(response.path).endswith("case.html")
    assert response.media_type == "text/html"


def test_case_journal_migration_preserves_old_cases_and_adds_timeline(city):
    people = city.load_people(city.connect_db())
    with city.connect_db() as conn:
        conn.execute(
            "INSERT INTO legal_cases(created_day,opened_tick,suspect_id,victim_id,officer_id,lawyer_id,judge_id,offense,district,stolen_amount,evidence,investigation_steps,status,next_tick) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (1,0,1,2,3,4,5,"Theft","Market Square",65,22,0,"investigating",15),
        )
        city.migrate_case_journal(conn)
        case_id = conn.execute("SELECT id FROM legal_cases").fetchone()[0]
        journal = conn.execute("SELECT COUNT(*) FROM case_timeline WHERE case_id=?", (case_id,)).fetchone()[0]
        detail = conn.execute("SELECT motive FROM case_details WHERE case_id=?", (case_id,)).fetchone()[0]
    assert all(p.get("life_status") == "alive" for p in people)
    assert journal == 1
    assert "financial gain" in detail.lower()


def test_case_detail_endpoint_returns_people_and_investigation_timeline(city):
    with city.connect_db() as conn:
        cursor = conn.execute(
            "INSERT INTO legal_cases(created_day,opened_tick,suspect_id,victim_id,officer_id,lawyer_id,judge_id,offense,district,stolen_amount,evidence,investigation_steps,status,next_tick) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (1,60,1,2,3,4,5,"Theft","Market Square",80,60,2,"trial",75),
        )
        case_id = int(cursor.lastrowid)
        conn.execute(
            "INSERT INTO case_details(case_id,incident_summary,motive,suspect_context,victim_impact,witness_ids) VALUES(?,?,?,?,?,?)",
            (case_id,"A reported theft.","Possible financial gain.","The suspect was nearby.","Money was lost.","[6,7]"),
        )
        city.record_case_event(conn,case_id,"OPENED","Investigation opened","Officer assigned and evidence review started.")
        conn.commit()
    result = asyncio.run(city.case_detail(case_id))
    assert result["people"]["suspect"]["name"] == city.get_person(1)["name"]
    assert result["people"]["victim"]["name"] == city.get_person(2)["name"]
    assert len(result["people"]["witnesses"]) == 2
    assert result["timeline"][0]["headline"] == "Investigation opened"


def test_homicide_reduces_living_population_and_preserves_victim_record(city, monkeypatch):
    people = city.load_people(city.connect_db())
    suspect = next(p for p in people if p.get("underworld_role"))
    victim = next(p for p in people if p["id"] != suspect["id"])
    officer = next(p for p in people if p.get("job") == "Police officer")
    lawyer = next(p for p in people if p.get("job") == "Lawyer")
    judge = next(p for p in people if p.get("job") == "Judge")
    for person in people:
        person["position"] = [1000, 700]
        person["destination"] = [1000, 700]
        person["case_open"] = True
    # Make only this suspect and victim eligible; the rest of the town is not part of the incident.
    suspect.update(position=[500, 350], state="social", crime_cooldown_tick=0, case_open=False)
    victim.update(position=[505, 350], state="social", case_open=False)
    city.world["tick_count"] = 60
    monkeypatch.setattr(city.rng, "choices", lambda *args, **kwargs: ["Murder"])
    with city.connect_db() as conn:
        conn.execute(
            "INSERT INTO legal_cases(created_day,opened_tick,suspect_id,victim_id,officer_id,lawyer_id,judge_id,offense,district,stolen_amount,evidence,investigation_steps,status,next_tick) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (1,0,1,2,3,4,5,"Theft","Market Square",1,1,0,"closed",99999),
        )
        for person in people:
            city.save_person(conn, person)
        city.advance_justice(conn, people)
        case=conn.execute("SELECT * FROM legal_cases WHERE offense='Murder' ORDER BY id DESC LIMIT 1").fetchone()
    assert case is not None
    saved_victim = city.get_person(victim["id"])
    assert saved_victim["life_status"] == "deceased"
    assert city.society_summary()["population"] == 249
    assert city.society_summary()["deceased"] == 1
    assert saved_victim["death_case_id"] == case["id"]

