# Alcovia tool service

Python 3.10+; from this directory:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn main:app --host 0.0.0.0 --port 8000
```

`GET /tools` lists descriptions and argument schemas. POST JSON
`{"caller_id":"P001","role":"parent","args":{}}` to `/tools/list_students`.
Run tests with `python -m pytest -q`. `POST /reset` restores the in-memory
snapshot and clears `actions_log.jsonl`. Use one worker: state is process-local.
The app assumes the upstream app authenticates caller_id and role; this demo
does not authenticate HTTP clients. Reset is a test-only endpoint and must be
protected or disabled in production.

## Data and decisions

- 15 students, 15 parents, 3 coaches; P004 has two children, ST008 has two
  parents. Access requires matching links on both sides. Return only a student
  summary, never contact details or session internal notes.
- ST015 has no roadmap; ST013 is paused. Missing roadmaps return not_found;
  paused students remain readable but cannot move sessions.
- S006 is scheduled in the past: classify by time, not status alone. S009 is
  cancelled; S057 is duplicated. Collapse identical session IDs; conflicting
  duplicates are excluded. Compare timezone-aware timestamps against meta.now.
  Past includes non-cancelled records before now; unfiltered includes all.
- Progress dates include DD/MM/YYYY and IDs with inconsistent case. Normalize
  dates and IDs, use inclusive bounds, and omit internal author metadata.
- F002/F017 and F003/F018 conflict: use the latest update per identical
  question. FAQ matching is conservative lexical search; internal FAQs are
  available only to coaches. No match returns an empty results list.
- Assume latest FAQ F017 governs rescheduling: 12 hours' notice on both old
  and new time, maximum three successful moves per student per month (month
  of the original session, local time). Reject past, cancelled, paused,
  conflicting mentor/student bookings and winter-break dates (Dec 30–Jan 3).
  Only successful actions are logged; no notifications are sent. Action
  counters and state reset together. Confirm intent in the assistant before
  invoking actions; the API cannot independently verify conversational consent.
