
import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
import main

client = TestClient(main.app)

@pytest.fixture(autouse=True)
def clean():
    client.post("/reset")
    yield
    client.post("/reset")

def call(tool, caller="ST001", role="teen", **args):
    return client.post("/tools/"+tool,json={"caller_id":caller,"role":role,"args":args}).json()

def test_samples():
    samples=json.loads((main.DATA/"sample_calls.json").read_text())
    for s in samples:
        client.post("/reset")
        actual=client.post("/tools/"+s["tool"],json=s["request"]).json()
        assert actual==s["response"], s["tool"]

def test_scope():
    assert [s["student_id"] for s in call("list_students","P004","parent")["data"]["students"]]==["ST005","ST006"]
    assert call("get_roadmap","P001","parent",student_id="ST002")["error"]["code"]=="forbidden"
    assert call("list_students","P001","teen")["error"]["code"]=="forbidden"
    assert call("get_progress","C01","coach",student_id="ST003")["error"]["code"]=="forbidden"
    for p in ["P006","P007"]:
        assert call("get_roadmap",p,"parent",student_id="ST008")["ok"]
    assert not call("list_students","P001","parent",name="Diya")["data"]["students"]

def test_missing_and_private():
    assert call("get_roadmap","ST015","teen",student_id="ST015")["error"]["code"]=="not_found"
    r=call("list_sessions",student_id="ST001")["data"]["sessions"]
    assert all("internal_note" not in s and "mentor_id" not in s for s in r)
    r=call("list_sessions","ST012","teen",student_id="ST012")["data"]["sessions"]
    assert sum(s["session_id"]=="S057" for s in r)==1
    assert not call("search_faqs",query="retention discount")["data"]["results"]

def test_dates():
    r=call("list_sessions","ST002","teen",student_id="ST002",status="upcoming")["data"]["sessions"]
    assert "S006" not in [s["session_id"] for s in r]
    r=call("get_progress","ST002","teen",student_id="ST002",**{"from":"2026-12-17","to":"2026-12-17"})["data"]["entries"]
    assert any(x["log_id"]=="L006" for x in r)
    r=call("get_progress","ST003","teen",student_id="ST003")["data"]["entries"]
    assert any(x["log_id"]=="L010" for x in r)
    assert call("get_progress",student_id="ST001",**{"from":"2027-01-01","to":"2026-01-01"})["error"]["code"]=="invalid_request"

def test_faq():
    r=call("search_faqs",query="How do I reschedule a session?")["data"]["results"]
    assert r[0]["faq_id"]=="F017"
    assert "F002" not in [x["faq_id"] for x in r]
    r=call("search_faqs",query="refund policy")["data"]["results"]
    assert r[0]["faq_id"]=="F018"

def test_actions_and_reset():
    args={"session_id":"S005","new_datetime":"2026-12-28T17:30:00+05:30"}
    assert call("reschedule_session","P014","parent",**args)["ok"]
    r=call("list_sessions","P014","parent",student_id="ST014",status="upcoming")["data"]["sessions"]
    assert next(s for s in r if s["session_id"]=="S005")["start"]==args["new_datetime"]
    assert call("escalate_to_coach",student_id="ST001",reason="help",summary="Need support")["data"]["task"]["coach_id"]=="C01"
    assert call("log_feedback",student_id="ST001",text="Please help")["data"]["feedback"]["feedback_id"]=="FB-0001"
    assert len(main.LOG.read_text().splitlines())==3
    client.post("/reset")
    assert main.LOG.read_text()==""
    r=call("list_sessions","P014","parent",student_id="ST014",status="upcoming")["data"]["sessions"]
    assert next(s for s in r if s["session_id"]=="S005")["start"]!="2026-12-28T17:30:00+05:30"

@pytest.mark.parametrize("caller,role,session,target",[
    ("ST001","teen","S005","2026-12-28T17:30:00+05:30"),
    ("ST004","teen","S009","2026-12-28T17:30:00+05:30"),
    ("ST002","teen","S006","2026-12-28T17:30:00+05:30"),
    ("ST001","teen","S001","2026-12-21T15:00:00+05:30"),
    ("ST001","teen","S001","2026-12-31T17:00:00+05:30"),
    ("ST001","teen","S001","2026-12-23T17:00:00"),
    ("ST001","teen","S014","2026-12-28T17:30:00+05:30"),
])
def test_reject_action(caller,role,session,target):
    assert not call("reschedule_session",caller,role,session_id=session,new_datetime=target)["ok"]
    assert main.LOG.read_text()==""

def test_invalid_requests():
    assert call("list_sessions",student_id="ST001",status="future")["error"]["code"]=="invalid_request"
    assert call("log_feedback",student_id="ST002",text="test")["error"]["code"]=="forbidden"
    assert call("escalate_to_coach",student_id="ST001",reason="",summary="x")["error"]["code"]=="invalid_request"
    assert main.LOG.read_text()==""
    assert len(client.get("/tools").json()["tools"])==8
