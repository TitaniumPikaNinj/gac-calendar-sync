import datetime
import json
import os
import tempfile
import uuid
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from app.engine import (
    SCOPES,
    build_gcal_body,
    extract_schedule_items,
    filter_candidates_by_months,
    find_overlapping_events,
    parse_duration_minutes,
    parse_gcal_interval,
    parse_hhmm,
    resolve_calendar_map,
)

APP_TITLE = "GAC Calendar Sync"
SESSION_SECRET = os.environ.get("SESSION_SECRET", "dev-insecure-session-secret")
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "http://localhost:8000/auth/callback")

ENV_CALENDAR_KEYS = {
    "English Service": "CALENDAR_ID_ENGLISH",
    "Vietnamese Service": "CALENDAR_ID_VIETNAMESE",
    "Joint Service": "CALENDAR_ID_JOINT",
    "CẦU NGUYỆN": "CALENDAR_ID_PRAYER",
}

app = FastAPI(title=APP_TITLE)
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    same_site="lax",
    https_only=GOOGLE_REDIRECT_URI.startswith("https://"),
)

# Replace with encrypted DB/Redis storage for multi-user or persistent hosting.
TOKEN_STORE: dict[str, dict[str, Any]] = {}
PLAN_STORE: dict[str, dict[str, Any]] = {}


class JointOverrideInput(BaseModel):
    date: str
    start_time: str | None = None
    duration: str = "60"
    skip: bool = False


class DecisionInput(BaseModel):
    candidate_id: str
    action: Literal["overwrite", "create", "skip"] = "overwrite"
    target_event_id: str | None = None


class ApplyRequest(BaseModel):
    plan_id: str
    dry_run: bool = False
    decisions: list[DecisionInput] = []


def _env_calendar_map() -> dict[str, str]:
    resolved: dict[str, str] = {}
    missing: list[str] = []
    for category, env_key in ENV_CALENDAR_KEYS.items():
        val = os.environ.get(env_key, "").strip()
        if not val:
            missing.append(env_key)
        else:
            resolved[category] = val
    if missing:
        raise HTTPException(
            status_code=500,
            detail=f"Missing required calendar ID environment variable(s): {', '.join(missing)}",
        )
    return resolved


def _client_config() -> dict[str, Any]:
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        raise HTTPException(status_code=500, detail="GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET must be set.")
    return {
        "web": {
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [GOOGLE_REDIRECT_URI],
        }
    }


def _get_session_id(request: Request) -> str:
    sid = request.session.get("sid")
    if not sid:
        sid = str(uuid.uuid4())
        request.session["sid"] = sid
    return sid


def _get_credentials(request: Request) -> Credentials | None:
    sid = request.session.get("sid")
    if not sid or sid not in TOKEN_STORE:
        return None
    stored = TOKEN_STORE[sid]
    return Credentials(
        token=stored.get("token"),
        refresh_token=stored.get("refresh_token"),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        scopes=stored.get("scopes", SCOPES),
    )


def _fetch_calendar_events(
    service,
    calendar_id: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    page_token = None
    time_min = start_dt.astimezone(datetime.timezone.utc).isoformat()
    time_max = end_dt.astimezone(datetime.timezone.utc).isoformat()

    while True:
        resp = (
            service.events()
            .list(
                calendarId=calendar_id,
                timeMin=time_min,
                timeMax=time_max,
                singleEvents=True,
                orderBy="startTime",
                maxResults=250,
                pageToken=page_token,
            )
            .execute()
        )
        for ev in resp.get("items", []):
            if ev.get("status") != "cancelled":
                events.append(ev)
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return events


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/auth/status")
def auth_status(request: Request):
    creds = _get_credentials(request)
    return {"authenticated": creds is not None, "redirect_uri": GOOGLE_REDIRECT_URI}


@app.get("/auth/login")
def auth_login(request: Request):
    sid = _get_session_id(request)
    flow = Flow.from_client_config(_client_config(), scopes=SCOPES, redirect_uri=GOOGLE_REDIRECT_URI)
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    request.session["oauth_state"] = state
    request.session["oauth_sid"] = sid
    if getattr(flow, "code_verifier", None):
        request.session["code_verifier"] = flow.code_verifier
    return RedirectResponse(url=auth_url, status_code=302)


@app.get("/auth/callback")
def auth_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    if error:
        raise HTTPException(status_code=400, detail=f"OAuth error: {error}")
    if not code or not state or state != request.session.get("oauth_state"):
        raise HTTPException(status_code=400, detail="Invalid OAuth state.")

    flow = Flow.from_client_config(
        _client_config(),
        scopes=SCOPES,
        state=state,
        redirect_uri=GOOGLE_REDIRECT_URI,
    )
    if request.session.get("code_verifier"):
        flow.code_verifier = request.session["code_verifier"]

    flow.fetch_token(code=code)
    creds = flow.credentials
    sid = request.session.get("oauth_sid") or _get_session_id(request)
    existing = TOKEN_STORE.get(sid, {})
    TOKEN_STORE[sid] = {
        "token": creds.token,
        "refresh_token": creds.refresh_token or existing.get("refresh_token"),
        "scopes": list(creds.scopes or SCOPES),
    }
    return RedirectResponse(url="/", status_code=302)


@app.post("/auth/logout")
def auth_logout(request: Request):
    sid = request.session.get("sid")
    if sid:
        TOKEN_STORE.pop(sid, None)
    request.session.clear()
    return {"status": "logged_out"}


@app.post("/api/plan")
async def create_plan(
    request: Request,
    file: UploadFile = File(...),
    years: str = Form("2026,2027"),
    months: str = Form("all"),
    calendar_map_json: str = Form(""),
    joint_overrides_json: str = Form("[]"),
):
    creds = _get_credentials(request)
    if creds is None:
        raise HTTPException(status_code=401, detail="Not authenticated with Google Calendar.")

    year_list = [y.strip() for y in years.split(",") if y.strip()]
    month_list = [m.strip() for m in months.split(",") if m.strip()] if months.strip() else None

    calendar_map = _env_calendar_map()
    if calendar_map_json.strip():
        try:
            parsed_map = json.loads(calendar_map_json)
            if not isinstance(parsed_map, dict):
                raise ValueError("calendar_map_json must be a JSON object")
            for k, v in parsed_map.items():
                if isinstance(v, str) and v.strip():
                    calendar_map[k] = v.strip()
            calendar_map = resolve_calendar_map(calendar_map)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid calendar_map_json: {exc}")

    overrides_map: dict[str, dict[str, Any]] = {}
    if joint_overrides_json.strip():
        try:
            raw_overrides = json.loads(joint_overrides_json)
            for item in raw_overrides:
                ov = JointOverrideInput(**item)
                if ov.skip:
                    overrides_map[ov.date] = {"skip": True}
                elif ov.start_time:
                    overrides_map[ov.date] = {
                        "time_hm": parse_hhmm(ov.start_time),
                        "duration_minutes": parse_duration_minutes(ov.duration),
                    }
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid joint_overrides_json: {exc}")

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
            tmp.write(await file.read())
            tmp_path = tmp.name

        candidates, standby_items = extract_schedule_items(
            xlsx_path=tmp_path,
            years=year_list,
            calendar_map=calendar_map,
            non_sunday_joint_overrides=overrides_map,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)

    filtered = filter_candidates_by_months(candidates, month_list)
    available_months = sorted({c["date"].strftime("%Y-%m") for c in candidates})

    service = build("calendar", "v3", credentials=creds)
    events_by_cal: dict[str, list[dict[str, Any]]] = {}
    if filtered:
        range_start = min(c["start_dt"] for c in filtered) - datetime.timedelta(days=1)
        range_end = max(c["end_dt"] for c in filtered) + datetime.timedelta(days=1)
        for cal_id in sorted({c["calendar_id"] for c in filtered}):
            events_by_cal[cal_id] = _fetch_calendar_events(service, cal_id, range_start, range_end)

    plan_items: list[dict[str, Any]] = []
    for cand in filtered:
        overlaps = find_overlapping_events(
            events_by_cal.get(cand["calendar_id"], []),
            cand["start_dt"],
            cand["end_dt"],
        )
        overlap_summaries = []
        for ev in overlaps:
            interval = parse_gcal_interval(ev)
            overlap_summaries.append(
                {
                    "id": ev.get("id"),
                    "summary": ev.get("summary", "(No title)"),
                    "description": ev.get("description", ""),
                    "start": interval[0].isoformat() if interval else None,
                    "end": interval[1].isoformat() if interval else None,
                }
            )
        plan_items.append(
            {
                "candidate_id": cand["id"],
                "date": cand["date"].isoformat(),
                "month": cand["date"].strftime("%Y-%m"),
                "start": cand["start_dt"].isoformat(),
                "end": cand["end_dt"].isoformat(),
                "category": cand["category"],
                "calendar_id": cand["calendar_id"],
                "summary_title": cand["summary_title"],
                "verses": cand["verses"],
                "speaker": cand["speaker"],
                "service_label": cand["service_label"],
                "has_overlap": bool(overlap_summaries),
                "overlaps": overlap_summaries,
                "default_action": "skip" if overlap_summaries else "create",
                "default_target_event_id": overlap_summaries[0]["id"] if overlap_summaries else None,
            }
        )

    plan_id = str(uuid.uuid4())
    sid = _get_session_id(request)
    PLAN_STORE[plan_id] = {
        "sid": sid,
        "candidates": {c["id"]: c for c in filtered},
    }

    return {
        "plan_id": plan_id,
        "available_months": available_months,
        "selected_count": len(plan_items),
        "overlap_count": sum(1 for item in plan_items if item["has_overlap"]),
        "standby_items": standby_items,
        "items": plan_items,
    }


@app.post("/api/apply")
def apply_plan(request: Request, payload: ApplyRequest):
    creds = _get_credentials(request)
    if creds is None:
        raise HTTPException(status_code=401, detail="Not authenticated with Google Calendar.")

    plan = PLAN_STORE.get(payload.plan_id)
    if not plan or plan["sid"] != _get_session_id(request):
        raise HTTPException(status_code=404, detail="Plan not found or expired.")

    candidates_by_id: dict[str, dict[str, Any]] = plan["candidates"]
    decision_map = {d.candidate_id: d for d in payload.decisions}
    service = None if payload.dry_run else build("calendar", "v3", credentials=creds)

    results: list[dict[str, Any]] = []
    for cand_id, cand in candidates_by_id.items():
        dec = decision_map.get(cand_id)
        action = dec.action if dec else "create"
        body = build_gcal_body(cand)
        cal_id = cand["calendar_id"]

        if action == "skip":
            results.append({"candidate_id": cand_id, "action": "SKIPPED", "title": cand["summary_title"]})
        elif action == "overwrite":
            if not dec or not dec.target_event_id:
                raise HTTPException(status_code=400, detail=f"Missing target_event_id for overwrite of {cand_id}.")
            if not payload.dry_run:
                service.events().patch(calendarId=cal_id, eventId=dec.target_event_id, body=body).execute()
            results.append(
                {
                    "candidate_id": cand_id,
                    "action": "WOULD_OVERWRITE" if payload.dry_run else "OVERWRITTEN",
                    "target_event_id": dec.target_event_id,
                    "title": cand["summary_title"],
                }
            )
        else:
            if not payload.dry_run:
                service.events().insert(calendarId=cal_id, body=body).execute()
            results.append(
                {
                    "candidate_id": cand_id,
                    "action": "WOULD_INSERT" if payload.dry_run else "INSERTED",
                    "title": cand["summary_title"],
                }
            )

    return {"dry_run": payload.dry_run, "results": results}


@app.get("/", response_class=HTMLResponse)
def index():
    return """
<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>GAC Calendar Sync</title>
  <style>
    body { font-family: system-ui, sans-serif; max-width: 960px; margin: 2rem auto; padding: 0 1rem; }
    table { width: 100%; border-collapse: collapse; margin-top: 1rem; }
    th, td { border: 1px solid #ddd; padding: 0.5rem; text-align: left; vertical-align: top; }
    .overlap { background: #fff8e1; }
  </style>
</head>
<body>
  <h1>GAC Calendar Sync</h1>
  <p id="auth-status">Checking Google auth...</p>
  <a href="/auth/login"><button>Sign in with Google</button></a>
  <form id="plan-form" style="margin-top: 1.5rem;">
    <label>Schedule XLSX: <input type="file" name="file" accept=".xlsx" required /></label><br /><br />
    <label>Years: <input type="text" name="years" value="2026,2027" /></label>
    <label>Months: <input type="text" name="months" value="all" /></label><br /><br />
    <button type="submit">Plan & Check Overlaps</button>
  </form>
  <div id="plan-output"></div>
  <script>
    let currentPlan = null;
    async function refreshAuth() {
      const res = await fetch('/auth/status');
      const data = await res.json();
      document.getElementById('auth-status').textContent =
        data.authenticated ? 'Signed in to Google Calendar.' : 'Not signed in.';
    }
    refreshAuth();

    document.getElementById('plan-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const res = await fetch('/api/plan', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) { alert(data.detail || 'Plan failed'); return; }
      currentPlan = data;
      renderPlan(data);
    });

    function renderPlan(data) {
      const rows = data.items.map((item, idx) => {
        const overlapOptions = item.overlaps.map(o => `<option value="${o.id}">${o.summary} (${o.start})</option>`).join('');
        return `
          <tr class="${item.has_overlap ? 'overlap' : ''}">
            <td>${item.date}</td>
            <td>${item.category}</td>
            <td>${item.summary_title}</td>
            <td>${item.has_overlap ? `
              <select data-idx="${idx}" class="action">
                <option value="skip" selected>Skip</option>
                <option value="overwrite">Overwrite</option>
                <option value="create">Create new</option>
              </select>
              <select data-idx="${idx}" class="target">${overlapOptions}</select>
            ` : 'New event'}</td>
          </tr>`;
      }).join('');
      document.getElementById('plan-output').innerHTML = `
        <p>Plan ID: ${data.plan_id} | Events: ${data.selected_count} | Overlaps: ${data.overlap_count}</p>
        <button onclick="applyPlan(true)">Dry Run Apply</button>
        <button onclick="applyPlan(false)">Apply Changes</button>
        <table><thead><tr><th>Date</th><th>Category</th><th>Title</th><th>Action</th></tr></thead><tbody>${rows}</tbody></table>
        <pre id="apply-result"></pre>`;
    }

    async function applyPlan(dryRun) {
      const decisions = currentPlan.items.map((item, idx) => {
        const actionEl = document.querySelector(`select.action[data-idx="${idx}"]`);
        const targetEl = document.querySelector(`select.target[data-idx="${idx}"]`);
        return {
          candidate_id: item.candidate_id,
          action: actionEl ? actionEl.value : 'create',
          target_event_id: targetEl ? targetEl.value : item.default_target_event_id,
        };
      });
      const res = await fetch('/api/apply', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ plan_id: currentPlan.plan_id, dry_run: dryRun, decisions }),
      });
      const data = await res.json();
      document.getElementById('apply-result').textContent = JSON.stringify(data, null, 2);
    }
  </script>
</body>
</html>
"""