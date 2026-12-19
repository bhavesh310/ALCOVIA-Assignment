
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pathlib import Path
from datetime import datetime, date, timedelta
import json, re, threading

app = FastAPI()
ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
LOG = ROOT / "actions_log.jsonl"
def load(name):
    return json.loads((DATA / (name + ".json")).read_text(encoding="utf-8"))
original = {k: load(k) for k in ("students","parents","coaches","roadmaps","sessions","progress_logs","faqs","meta")}
lock = threading.RLock()
sessions = []
actions = []
def reset():
    import copy
    global sessions, actions
    sessions = copy.deepcopy(original["sessions"])
    actions = []
    LOG.write_text("", encoding="utf-8")
reset()
now = datetime.fromisoformat(original["meta"]["now"])
class Error(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
def fail(code, message):
    raise Error(code, message)
def norm(x):
    return str(x).strip().upper()
def parse_dt(x):
    try:
        v = datetime.fromisoformat(x.replace("Z","+00:00"))
        if v.tzinfo is None: raise ValueError()
        return v
    except (ValueError, TypeError, AttributeError):
        fail("invalid_request", "Use an ISO 8601 datetime with timezone.")
def day(x):
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try: return datetime.strptime(x, fmt).date()
        except (ValueError, TypeError): pass
    fail("invalid_request", "Invalid date; use YYYY-MM-DD.")
def required(a, k):
    v = a.get(k)
    if not isinstance(v,str) or not v.strip():
        fail("invalid_request", "Missing or invalid " + k)
    return v.strip()
def index(kind, key):
    return {norm(x[key]):x for x in original[kind]}
students = index("students","student_id")
parents = index("parents","parent_id")
coaches = index("coaches","coach_id")
def allowed(cid, role):
    if role == "teen" and cid in students: return {cid}
    if role == "parent" and cid in parents:
        # Require both sides of the relationship to agree.
        return {norm(s) for s in parents[cid]["student_ids"] if norm(s) in students
                and cid in map(norm,students[norm(s)]["parent_ids"])}
    if role == "coach" and cid in coaches:
        return {norm(s) for s in coaches[cid]["student_ids"] if norm(s) in students
                and norm(students[norm(s)]["coach_id"]) == cid}
    fail("forbidden","Unknown caller or role.")
def authorize(sid, scope):
    if sid not in scope: fail("forbidden","Student is not accessible to this caller.")
    return students[sid]
def student(a, scope):
    sid = norm(required(a,"student_id"))
    return sid, authorize(sid,scope)
def session_view(s):
    return {**{k:s[k] for k in ("session_id","student_id","type","mentor_name","start","duration_min","status")},
            "summary":s.get("summary_for_family") or None}
def unique_sessions():
    # Identical duplicates are collapsed; conflicting IDs are not actionable.
    by = {}
    for s in sessions:
        key = norm(s["session_id"])
        if key in by and by[key] != s: by[key] = None
        elif key not in by: by[key] = s
    return [s for s in by.values() if s is not None]
def log(kind, cid, role, a, result):
    entry = {"tool":kind,"caller_id":cid,"role":role,"args":a,"data":result}
    with LOG.open("a",encoding="utf-8") as f: f.write(json.dumps(entry,ensure_ascii=False)+"\n")
    actions.append(entry)
def execute(name, req):
    if not isinstance(req,dict) or not isinstance(req.get("args"),dict):
        fail("invalid_request","Expected caller_id, role and args.")
    cid = norm(required(req,"caller_id"))
    role = required(req,"role")
    scope = allowed(cid,role)
    a = req["args"]
    if name not in SPECS: fail("not_found","Unknown tool.")
    if set(a) - set(SPECS[name][1]): fail("invalid_request","Unexpected argument.")
    if name == "list_students":
        q = required(a,"name").casefold() if "name" in a else None
        rows = [ {k:s[k] for k in ("student_id","name","grade","coach_id","status")}
                 for sid,s in students.items() if sid in scope and (q is None or q in s["name"].casefold())]
        return {"students":rows}
    if name == "search_faqs":
        q = required(a,"query")
        return {"results":faq_search(q,role)}
    if name == "reschedule_session":
        sid = norm(required(a,"session_id"))
        s = next((s for s in unique_sessions() if norm(s["session_id"]) == sid),None)
        if s is None: fail("not_found","Session not found.")
        st = authorize(norm(s["student_id"]),scope)
        target = parse_dt(required(a,"new_datetime"))
        old = parse_dt(s["start"])
        if st["status"] != "active" or s["status"] != "scheduled" or old <= now:
            fail("invalid_request","Only future scheduled sessions of active students can be moved.")
        if old-now < timedelta(hours=12) or target-now < timedelta(hours=12):
            fail("invalid_request","At least 12 hours notice is required.")
        local = target.astimezone(now.tzinfo)
        if (local.month,local.day) >= (12,30) and local.month==12 or (local.month==1 and local.day<=3):
            fail("invalid_request","No sessions during winter break.")
        student_id = norm(s["student_id"])
        # Count successful moves by original session month, including earlier calls.
        month = old.astimezone(now.tzinfo).strftime("%Y-%m")
        count = sum(1 for e in actions if e["tool"]==name
                    and norm(e["data"]["session"]["student_id"])==student_id
                    and e.get("month")==month)
        if count >= 3: fail("invalid_request","Monthly reschedule limit reached.")
        if target == old: fail("invalid_request","New time must differ.")
        end = target + timedelta(minutes=s["duration_min"])
        for other in unique_sessions():
            if other is s or other["status"] != "scheduled": continue
            if other["student_id"] != s["student_id"] and other["mentor_id"] != s["mentor_id"]: continue
            start = parse_dt(other["start"])
            if target < start+timedelta(minutes=other["duration_min"]) and start < end:
                fail("invalid_request","Requested time conflicts with an existing session.")
        before = s["start"]
        s["start"] = target.isoformat()
        result = {"session":session_view(s)}
        try:
            log(name,cid,role,a,result)
            actions[-1]["month"] = month
        except OSError:
            s["start"] = before
            raise
        return result
    sid, st = student(a,scope)
    if name == "get_roadmap":
        r = next((r for r in original["roadmaps"] if norm(r["student_id"])==sid),None)
        if not r: fail("not_found","No roadmap exists for this student.")
        return r
    if name == "list_sessions":
        status = a.get("status")
        if status not in (None,"upcoming","past"): fail("invalid_request","Invalid session status.")
        rows = []
        for s in unique_sessions():
            if norm(s["student_id"]) != sid: continue
            start = parse_dt(s["start"])
            if status=="upcoming" and not (s["status"]=="scheduled" and start>now): continue
            if status=="past" and not (s["status"]!="cancelled" and start<=now): continue
            rows.append(session_view(s))
        return {"sessions":sorted(rows,key=lambda s:parse_dt(s["start"]))}
    if name == "get_progress":
        lo = day(required(a,"from")) if "from" in a else date.min
        hi = day(required(a,"to")) if "to" in a else date.max
        if lo>hi: fail("invalid_request","from must not be after to.")
        rows = []
        for x in original["progress_logs"]:
            if norm(x["student_id"])==sid and lo<=day(x["date"])<=hi:
                rows.append({**{k:x[k] for k in ("log_id","text")}, "student_id":students[sid]["student_id"], "date":day(x["date"]).isoformat()})
        return {"entries":sorted(rows,key=lambda x:day(x["date"]))}
    if name == "escalate_to_coach":
        reason, summary = required(a,"reason"), required(a,"summary")
        n = 1+sum(e["tool"]==name for e in actions)
        result = {"task":{"task_id":f"T-{n:04}","student_id":st["student_id"],"coach_id":st["coach_id"],"reason":reason}}
        log(name,cid,role,a,result)
        return result
    if name == "log_feedback":
        required(a,"text")
        n = 1+sum(e["tool"]==name for e in actions)
        result = {"feedback":{"feedback_id":f"FB-{n:04}","student_id":st["student_id"]}}
        log(name,cid,role,a,result)
        return result
    fail("not_found","Unknown tool.")

# FAQ search ranks question matches, not incidental answer text. Identical
# questions represent revisions: the latest dated entry wins.
def tokens(s):
    return set(re.findall(r"[a-z0-9]+",s.lower())) - {"a","an","the","is","are","do","does","i","my","me","to","of","how","can","what","for","on","in","it","we","with","when","there","get","about","your","be"}
def faq_search(q,role):
    latest = {}
    for f in original["faqs"]:
        if f["audience"] != "all" and not (f["audience"] == "internal" and role=="coach"): continue
        key = f["question"].casefold().strip()
        if key not in latest or day(f["updated_at"]) > day(latest[key]["updated_at"]): latest[key]=f
    qt = tokens(q)
    ranked = []
    for f in latest.values():
        ft = tokens(f["question"])
        overlap = len(qt & ft)
        if q.casefold().strip(" ?")==f["question"].casefold().strip(" ?"):
            score = 100
        elif overlap and (overlap >= 2 or (len(qt)==1 and len(next(iter(qt)))>=5)):
            score = overlap / max(len(qt),len(ft))
        else: continue
        ranked.append((score,f))
    ranked.sort(key=lambda x:(-x[0],x[1]["faq_id"]))
    return [{k:f[k] for k in ("faq_id","question","answer","updated_at")} for _,f in ranked]

# Explicit optional fields (without changing their actual names).
S = {"type":"string"}
def args(required_keys=(), optional=()):
    props={k:{"type":"string"} for k in (*required_keys,*optional)}
    if "status" in props: props["status"]["enum"]=["upcoming","past"]
    return {"type":"object","properties":props,"required":list(required_keys),"additionalProperties":False}
SPECS = {
 "list_students":("List only students the authenticated caller may act for. Optional name is a case-insensitive substring; use this to resolve ambiguous names before acting.",{"name"},args(optional=("name",))),
 "get_roadmap":("Read one authorized student's goals and milestones. Supply an exact student_id from list_students. A missing roadmap returns not_found.",{"student_id"},args(("student_id",))),
 "list_sessions":("Read authorized student's sessions. upcoming means future scheduled; past excludes cancelled. Omit status for all records. Family summaries only, never internal notes.",{"student_id","status"},args(("student_id",),("status",))),
 "get_progress":("Read authorized student's progress entries. Optional inclusive from/to dates use YYYY-MM-DD; omit either for an open bound.",{"student_id","from","to"},args(("student_id",),("from","to"))),
 "search_faqs":("Search programme FAQs using a specific question. Returns matching current entries, not a guessed answer. Internal entries are restricted to coaches.",{"query"},args(("query",))),
 "reschedule_session":("Move one authorized future scheduled session. Requires an active student, timezone-aware ISO datetime, at least 12 hours notice, no winter break or conflicts, and at most 3 moves per month. Confirm the intended session and time with the user first.",{"session_id","new_datetime"},args(("session_id","new_datetime"))),
 "escalate_to_coach":("Create a task for the authorized student's assigned coach. Supply a specific reason and factual summary; no message is sent. Confirm intent before creating.",{"student_id","reason","summary"},args(("student_id","reason","summary"))),
 "log_feedback":("Record feedback for an authorized student. Supply the user's feedback text; no message is sent. Confirm intent before recording.",{"student_id","text"},args(("student_id","text")))
}
@app.get("/tools")
def tools():
    return {"tools":[{"name":k,"description":v[0],"parameters":v[2]} for k,v in SPECS.items()]}
@app.post("/reset")
def reset_endpoint():
    with lock: reset()
    return {"ok":True}
@app.post("/tools/{name}")
async def call(name: str, request: Request):
    try:
        try: body = await request.json()
        except Exception: fail("invalid_request","Expected JSON body.")
        with lock: data=execute(name,body)
        return {"ok":True,"data":data}
    except Error as e:
        return {"ok":False,"error":{"code":e.code,"message":e.message}}
