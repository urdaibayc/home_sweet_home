from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from .config import Settings
from .fixtures import load_fixtures
from .storage import make_store
from .telemetry import write_telemetry_batch

DEFAULT_THEME = {
    "accent": "#00d4ff",
    "accent_2": "#7c5cff",
    "bg": "#070b14",
    "panel": "#101a2c",
    "panel_2": "#17233a",
    "text": "#e9efff",
    "muted": "#9aa9c8",
    "ok": "#48e0a4",
    "warn": "#ffc857",
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TELEMETRY_BLOCKED_KEYS = {"password", "passphrase", "value", "input", "email", "text", "secret"}


class ClientSignals(BaseModel):
    timezone: str | None = None
    screen: str | None = None
    language: str | None = None


class CocPayload(BaseModel):
    accepted: bool = True
    version: str = Field(default="v1", max_length=40)


class DemoLogin(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class LeadPayload(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    phone: str | None = Field(default=None, max_length=60)
    message: str | None = Field(default=None, max_length=4000)
    consent: bool
    website: str | None = Field(default=None, max_length=200)
    utm: dict[str, str] = Field(default_factory=dict)


class TelemetryPayload(BaseModel):
    session_id: str | None = None
    events: list[dict[str, Any]] = Field(default_factory=list)


def hostname(request: Request) -> str:
    settings: Settings = request.app.state.settings
    if not settings.is_local and request.headers.get("x-origin-secret") == settings.origin_secret:
        forwarded_host = request.headers.get("x-forwarded-host", "")
        if forwarded_host:
            value = forwarded_host.split(",")[0].strip().split(":")[0]
            return value.lower().strip("[]")
    value = request.url.hostname or request.headers.get("host", "")
    return value.strip().lower().strip("[]")


def resolve_tenant(host: str, tenants: dict[str, Any]) -> dict[str, Any] | None:
    for tenant in tenants.values():
        if host in {item.lower() for item in tenant.get("hosts", [])}:
            return tenant
    return None


def tenant_for(request: Request) -> dict[str, Any]:
    tenants = request.app.state.fixtures["tenants"]
    tenant = resolve_tenant(hostname(request), tenants)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Unknown tenant host")
    return tenant


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        request.headers.get("cf-connecting-ip")
        or request.headers.get("x-real-ip")
        or (forwarded.split(",")[0].strip() if forwarded else None)
        or (request.client.host if request.client else "0.0.0.0")
    ).strip()


def hash_ip(secret: str, ip: str) -> str:
    return hmac.new(secret.encode("utf-8"), ip.encode("utf-8"), hashlib.sha256).hexdigest()


def hash_headers(secret: str, request: Request, payload: ClientSignals | None) -> str:
    material = {
        "user_agent": request.headers.get("user-agent", ""),
        "accept_language": request.headers.get("accept-language", ""),
        "platform": request.headers.get("sec-ch-ua-platform", ""),
        "timezone": payload.timezone if payload else "",
        "screen": payload.screen if payload else "",
        "language": payload.language if payload else "",
    }
    raw = json.dumps(material, sort_keys=True, separators=(",", ":"))
    return hmac.new(secret.encode("utf-8"), b"headers:" + raw.encode("utf-8"), hashlib.sha256).hexdigest()


def geo_from_headers(request: Request) -> dict[str, str]:
    return {
        "country": (request.headers.get("cf-ipcountry") or "UNKNOWN").upper(),
        "city": request.headers.get("cf-ipcity") or "UNKNOWN",
    }


def familiarity_score(visitor: dict[str, Any] | None, ip_hash: str, headers_hash: str, geo: dict[str, str]) -> int:
    if visitor is None:
        return 0
    score = 50
    if visitor["ip_hash"] == ip_hash:
        score += 25
    if visitor["headers_hash"] == headers_hash:
        score += 15
    if visitor["country"] == geo["country"] and visitor["city"] == geo["city"]:
        score += 10
    return min(score, 100)


def bucket_for(score: int) -> str:
    if score >= 60:
        return "Likely Returning"
    if score > 20:
        return "Familiar"
    return "Stranger"


def greeting_for(tenant: dict[str, Any]) -> str:
    greetings = tenant.get("greeting") or ["Hello", "Hello", "Hello"]
    hour = datetime.now().hour
    if hour < 12:
        return greetings[0]
    if hour < 19:
        return greetings[1 % len(greetings)]
    return greetings[2 % len(greetings)]


def public_tenant(tenant: dict[str, Any]) -> dict[str, Any]:
    keys = {
        "id",
        "name",
        "short_name",
        "domain",
        "locale",
        "theme",
        "greeting",
        "tagline",
        "description",
        "whatsapp",
        "email",
        "address",
        "status_badge",
        "rooms",
    }
    return {key: tenant[key] for key in keys if key in tenant}


def set_session_cookies(response: JSONResponse, visitor_id: str, session_id: str, settings: Settings) -> None:
    secure = not settings.is_local
    response.set_cookie(
        "urdaibay_vid",
        visitor_id,
        max_age=365 * 24 * 60 * 60,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        "urdaibay_sid",
        session_id,
        max_age=7 * 24 * 60 * 60,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )


def session_payload(request: Request, session: dict[str, Any], tenant: dict[str, Any], first_visit: bool) -> dict[str, Any]:
    store: Store = request.app.state.store
    settings: Settings = request.app.state.settings
    user = store.get_user(session["user_id"]) if session.get("user_id") else None
    authenticated = bool(session["authenticated"])
    return {
        "session_id": session["session_id"],
        "tenant": public_tenant(tenant),
        "greeting": greeting_for(tenant),
        "familiarity_score": int(session["familiarity_score"]),
        "predicted_bucket": session["predicted_bucket"],
        "authenticated": authenticated,
        "has_read_coc": bool(session["has_read_coc"]),
        "coc_version": session.get("coc_version"),
        "status_badge": "Member" if authenticated else tenant.get("status_badge", "Visitor"),
        "user": (
            {
                "user_id": user["user_id"],
                "display_name": user["display_name"],
                "email": user["email"],
                "role": user["role"],
            }
            if user
            else None
        ),
        "first_visit": first_visit,
        "demo_mode": settings.demo_mode,
    }


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    if not settings.is_local and (not settings.origin_secret or not settings.ip_hash_secret):
        raise RuntimeError("ORIGIN_SECRET and IP_HASH_SECRET are required outside ENV=local")

    fixtures = load_fixtures(settings)
    store = make_store(settings)
    store.init(fixtures["tenants"], fixtures["demo_users"])

    templates = Jinja2Templates(directory=str(settings.base_dir / "app" / "templates"))
    app = FastAPI(title="home_sweet_home", version="0.1.0")
    app.state.settings = settings
    app.state.fixtures = fixtures
    app.state.store = store
    app.mount("/static", StaticFiles(directory=str(settings.base_dir / "app" / "static")), name="static")

    @app.middleware("http")
    async def verify_origin_proxy(request: Request, call_next):
        if settings.is_local or request.url.path == "/health":
            return await call_next(request)
        if request.headers.get("x-origin-secret") != settings.origin_secret:
            return JSONResponse(status_code=403, content={"detail": "Direct origin access denied"})
        return await call_next(request)

    def render(request: Request, name: str, tenant: dict[str, Any] | None, **extra: Any) -> HTMLResponse:
        theme = tenant["theme"] if tenant else DEFAULT_THEME
        context = {
            "request": request,
            "tenant": tenant,
            "theme": theme,
            "demo_banner": settings.is_local,
            **extra,
        }
        return templates.TemplateResponse(request, name, context)

    @app.get("/health")
    def health(request: Request):
        return {
            "status": "ok",
            "env": settings.env,
            "demo_mode": settings.demo_mode,
            "tenants": sorted(fixtures["tenants"].keys()),
            "db": "ok" if store.ping() else "error",
        }

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        host = hostname(request)
        tenant = resolve_tenant(host, fixtures["tenants"])
        if tenant is None:
            if host in {"localhost", "127.0.0.1", "::1"}:
                return render(request, "index.html", None, title="home_sweet_home · demo")
            raise HTTPException(status_code=404, detail="Unknown tenant host")
        return render(
            request,
            "landing.html",
            tenant,
            title=f"{tenant['name']} · demo",
            description=tenant.get("description", ""),
        )

    @app.get("/terminal", response_class=HTMLResponse)
    def terminal(request: Request):
        tenant = tenant_for(request)
        return render(
            request,
            "terminal.html",
            tenant,
            title=f"Terminal · {tenant['name']}",
            description=tenant.get("tagline", ""),
        )

    @app.get("/portal", response_class=HTMLResponse)
    def portal(request: Request):
        tenant = tenant_for(request)
        return render(
            request,
            "portal.html",
            tenant,
            title=f"Portal · {tenant['name']}",
            description=tenant.get("tagline", ""),
        )

    @app.post("/api/session/init")
    def session_init(request: Request, payload: ClientSignals | None = None):
        tenant = tenant_for(request)
        visitor_id = request.cookies.get("urdaibay_vid")
        first_visit = not visitor_id
        if not visitor_id:
            visitor_id = f"vid_{uuid.uuid4().hex}"

        ip_hash = hash_ip(settings.ip_hash_secret, client_ip(request))
        headers_hash = hash_headers(settings.ip_hash_secret, request, payload)
        geo = geo_from_headers(request)
        visitor = store.get_visitor(visitor_id)
        score = familiarity_score(visitor, ip_hash, headers_hash, geo)
        bucket = bucket_for(score)
        store.upsert_visitor(visitor_id, ip_hash, headers_hash, geo["country"], geo["city"])

        session_id = request.cookies.get("urdaibay_sid")
        session = store.get_session(session_id) if session_id else None
        if session is None or session["tenant_id"] != tenant["id"]:
            session_id = f"ses_{uuid.uuid4().hex}"
            session = store.create_session(session_id, tenant["id"], visitor_id, score, bucket)
        else:
            store.touch_session(session_id, score, bucket)
            session = store.get_session(session_id)

        response = JSONResponse(session_payload(request, session, tenant, first_visit))
        set_session_cookies(response, visitor_id, session_id, settings)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/session/coc")
    def accept_coc(request: Request, payload: CocPayload):
        session_id = request.cookies.get("urdaibay_sid")
        session = store.get_session(session_id) if session_id else None
        if session is None:
            raise HTTPException(status_code=400, detail="Session not initialized")
        tenant_for(request)
        if not payload.accepted:
            raise HTTPException(status_code=400, detail="Code of conduct must be accepted")
        store.accept_coc(session["session_id"], payload.version)
        session = store.get_session(session["session_id"])
        return {"ok": True, "has_read_coc": bool(session["has_read_coc"]), "coc_version": session["coc_version"]}

    @app.post("/api/demo/login")
    def demo_login(request: Request, payload: DemoLogin):
        if not settings.demo_mode:
            raise HTTPException(status_code=404, detail="Demo login is disabled")
        tenant = tenant_for(request)
        if not EMAIL_RE.match(payload.email):
            raise HTTPException(status_code=422, detail="Invalid email")

        session_id = request.cookies.get("urdaibay_sid")
        session = store.get_session(session_id) if session_id else None
        if session is None:
            raise HTTPException(status_code=400, detail="Call /api/session/init first")
        if session["tenant_id"] != tenant["id"]:
            raise HTTPException(status_code=400, detail="Session tenant mismatch")

        email = payload.email.lower()
        user = store.get_user_by_email(tenant["id"], email)
        if user is None:
            if not settings.is_local:
                raise HTTPException(status_code=403, detail="Solo cuentas demo autorizadas")
            display = email.split("@")[0].replace(".", " ").replace("_", " ").title()
            user = store.upsert_user(tenant["id"], email, display or "Demo User", "member")
        store.authenticate_session(session["session_id"], user["user_id"])
        session = store.get_session(session["session_id"])
        session["user_id"] = user["user_id"]
        session["authenticated"] = 1
        return {"ok": True, "user": user, "session": session_payload(request, session, tenant, False)}

    @app.get("/api/tasks")
    def tasks(request: Request):
        tenant = tenant_for(request)
        session_id = request.cookies.get("urdaibay_sid")
        session = store.get_session(session_id) if session_id else None
        if session is None or not session["authenticated"]:
            raise HTTPException(status_code=401, detail="Login required")
        if session["tenant_id"] != tenant["id"]:
            raise HTTPException(status_code=403, detail="Tenant mismatch")
        return {"tenant_id": tenant["id"], "tasks": store.get_tasks(tenant["id"])}

    @app.get("/api/charts")
    def charts(request: Request):
        tenant = tenant_for(request)
        session_id = request.cookies.get("urdaibay_sid")
        session = store.get_session(session_id) if session_id else None
        if session is None or not session["authenticated"]:
            raise HTTPException(status_code=401, detail="Login required")
        if session["tenant_id"] != tenant["id"]:
            raise HTTPException(status_code=403, detail="Tenant mismatch")
        items = list(fixtures["charts"].get(tenant["id"], []))
        if tenant["id"] == "migracion":
            corridors = fixtures["corridors"].get("corridors", [])
            items.append(
                {
                    "id": "corridors",
                    "title": "Corredores principales",
                    "type": "bar",
                    "labels": [f"{c['origin']} → {c['destination']}" for c in corridors],
                    "values": [c["volume"] for c in corridors],
                    "unit": "personas",
                }
            )
        return {"tenant_id": tenant["id"], "charts": items}

    @app.post("/api/leads", status_code=201)
    def create_lead(request: Request, payload: LeadPayload):
        tenant = tenant_for(request)
        if payload.website:
            return {"ok": True, "ignored": True}
        if not payload.consent:
            raise HTTPException(status_code=422, detail="Consent is required")
        if not EMAIL_RE.match(payload.email):
            raise HTTPException(status_code=422, detail="Invalid email")

        session_id = request.cookies.get("urdaibay_sid")
        lead_id = store.add_lead(
            tenant_id=tenant["id"],
            name=payload.name.strip(),
            email=payload.email.lower().strip(),
            phone=(payload.phone or "").strip() or None,
            message=(payload.message or "").strip() or None,
            consent=payload.consent,
            utm_source=payload.utm.get("utm_source"),
            utm_medium=payload.utm.get("utm_medium"),
            utm_campaign=payload.utm.get("utm_campaign"),
            utm_content=payload.utm.get("utm_content"),
            utm_term=payload.utm.get("utm_term"),
            session_id=session_id,
            ip_hash=hash_ip(settings.ip_hash_secret, client_ip(request)),
        )
        return {"ok": True, "lead_id": lead_id, "tenant_id": tenant["id"]}

    @app.post("/api/telemetry", status_code=202)
    def telemetry(request: Request, payload: TelemetryPayload):
        tenant = tenant_for(request)
        session_id = payload.session_id or request.cookies.get("urdaibay_sid")
        session = store.get_session(session_id) if session_id else None
        if session is None:
            raise HTTPException(status_code=401, detail="Session not initialized")
        if session["tenant_id"] != tenant["id"]:
            raise HTTPException(status_code=403, detail="Tenant mismatch")
        if not payload.events:
            raise HTTPException(status_code=400, detail="No events")
        if len(payload.events) > 500:
            raise HTTPException(status_code=413, detail="Too many events")
        if len(json.dumps(payload.events, ensure_ascii=False)) > 200_000:
            raise HTTPException(status_code=413, detail="Telemetry payload too large")

        clean_events = []
        for event in payload.events:
            if not isinstance(event, dict):
                continue
            clean_events.append(
                {
                    key: value
                    for key, value in event.items()
                    if key.lower() not in TELEMETRY_BLOCKED_KEYS
                }
            )

        batch_id = f"tel_{uuid.uuid4().hex[:16]}"
        path = write_telemetry_batch(settings.data_dir, tenant["id"], session["session_id"], clean_events)
        store.add_telemetry_batch(batch_id, session["session_id"], tenant["id"], path, len(clean_events))
        return {"ok": True, "batch_id": batch_id, "path": path, "event_count": len(clean_events)}

    return app
