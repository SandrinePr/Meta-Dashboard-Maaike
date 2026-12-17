"""JSON API for Maaike's dashboard.

Start from the project root:

    .venv\\Scripts\\python.exe -m uvicorn maaike_web.app:app --host 127.0.0.1 --port 8000 --no-access-log

The access log stays off so an OAuth code in the callback URL is not written to the log.
"""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from urllib.parse import quote

from pathlib import Path

import base64
import os
import secrets
from datetime import datetime, timezone

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from starlette.middleware.base import BaseHTTPMiddleware

from maaike.ai_status import public_ai_status
from maaike.config import MaaikeConfigError, database_path, project_root
from maaike.db import initialize_database, transaction
from maaike.comparison_service import (
    add_competitor as comparison_add_competitor,
    comparison_state,
    remove_competitor as comparison_remove_competitor,
    save_period as comparison_save_period,
)
from maaike.filter_posts import filter_search_payload, sync_totals
from maaike.feed import (
    FEED_PAGE_SIZE,
    feed_payload,
    overview_payload,
    post_detail,
)
from maaike.original_performance import performance_month_payload
from maaike.meta_connect import (
    LOGIN_SCOPES,
    MetaConnectError,
    build_login_url,
    collect_pages,
    confirm_selected_page,
    readiness,
    recheck_stored_link,
    record_failed_attempt,
)
from maaike.post_fetch import fetch_client_posts
from maaike.presentation import (
    COLUMN_LABELS,
    OVERVIEW_COLUMNS,
    RATING_PENDING,
    format_sync_moment,
    overview_record,
)
from maaike.repository import (
    UNSET_LABEL,
    Client,
    ClientInputError,
    LegendInputError,
    add_client,
    add_format,
    add_hook,
    add_pillar,
    connection_label,
    delete_client,
    disconnect_meta_link,
    get_client,
    is_verified_link,
    latest_sync_at,
    list_clients,
    list_formats,
    list_hooks,
    list_pillars,
    list_posts,
    load_page_secret,
    rename_client,
    save_editorial,
    update_format,
    update_hook,
    update_pillar,
)
from maaike_web.session import (
    COOKIE_NAME,
    arm_login,
    clear_pending,
    cookie_value,
    ensure_session,
    pages_public,
    pending_for,
    popup_for_state,
    read_session_id,
    selectable_page,
    store_pending,
    take_callback,
    take_popup_flag,
)
from maaike_web.settings import WebSettings, load_settings

_COOKIE_MAX_AGE = 8 * 60 * 60
_FRONTEND_DIST = project_root() / "frontend" / "dist"
_PROCESS_STARTED_AT = datetime.now(tz=timezone.utc).isoformat()


class _HamsterAccessMiddleware(BaseHTTPMiddleware):
    """Resolve who opened the app. Feature use is the same for every identity.

    /api/health stays open for Render. Meta OAuth callback stays open so Facebook
    can redirect back.
    """

    async def dispatch(self, request: Request, call_next):
        from maaike_web.access import PUBLIC_PATHS, resolve_identity

        resolved = resolve_identity(request)
        if isinstance(resolved, Response):
            return resolved
        request.state.identity = resolved

        path = request.url.path
        cleaned_public = path.rstrip("/") or "/"
        if cleaned_public in PUBLIC_PATHS or cleaned_public == "/api/health":
            return await call_next(request)
        return await call_next(request)


class NameBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str


class LegendBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    explanation: str = ""
    example_url: str = ""


class EditorialBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    format_id: int | None = None
    pillar_id: int | None = None
    hook: str = ""
    figma_url: str | None = None


class ConfirmBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    page_index: int


class StartMetaBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    popup: bool = False


def create_app() -> FastAPI:
    settings = load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            initialize_database()
        except MaaikeConfigError as exc:
            raise RuntimeError(str(exc)) from exc
        try:
            with transaction() as conn:
                persist_boot: dict = {"restored": False, "reason": "not_attempted"}
                try:
                    from maaike.persist_remote import (
                        restore_from_remote_if_needed,
                        should_run_hamster_seed,
                    )

                    persist_boot = restore_from_remote_if_needed(conn)
                except Exception as exc:
                    persist_boot = {
                        "restored": False,
                        "reason": "restore_exception",
                        "error": exc.__class__.__name__,
                        "seed_should_skip": True,
                    }
                try:
                    from maaike.hamster_seed import restore_hamster_seed_if_empty
                    from maaike.persist_remote import should_run_hamster_seed as _should_seed

                    if _should_seed(persist_boot):
                        restore_hamster_seed_if_empty(conn)
                except Exception:
                    pass
                try:
                    from maaike.token_vault import restore_token_vault_if_missing

                    restore_token_vault_if_missing(conn)
                except Exception:
                    pass
                try:
                    from maaike.thumbnails import ensure_seed_thumbs_extracted

                    ensure_seed_thumbs_extracted()
                except Exception:
                    pass
        except Exception:
            # Persist/seed are best-effort; boot even if restore fails.
            pass
        try:
            from maaike.competitor_scheduler import start_competitor_scheduler

            start_competitor_scheduler()
        except Exception:
            # Dashboard must still boot if the scheduler fails to start.
            pass
        try:
            from maaike.report_planning import start_report_planning_scheduler

            start_report_planning_scheduler()
        except Exception:
            pass
        try:
            from maaike.monthly_trend_scheduler import start_monthly_trend_scheduler

            start_monthly_trend_scheduler()
        except Exception:
            pass
        try:
            from maaike.weekly_post_feedback import start_weekly_post_feedback

            start_weekly_post_feedback()
        except Exception:
            pass
        yield

    app = FastAPI(title="Maaike", lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )
    app.add_middleware(_HamsterAccessMiddleware)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        if isinstance(exc, HTTPException):
            detail = exc.detail if isinstance(exc.detail, str) else "De aanvraag is mislukt."
            return JSONResponse(status_code=exc.status_code, content={"detail": detail})
        return JSONResponse(status_code=500, content={"detail": "Er ging iets mis. Probeer het opnieuw."})

    @app.get("/api/session")
    def session_info(request: Request) -> dict:
        from maaike_web.access import identity_from_request, session_payload

        return session_payload(identity_from_request(request))

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {
            "status": "ok",
            "process_started_at": _PROCESS_STARTED_AT,
        }

    @app.get("/api/ai-status")
    def ai_status() -> dict:
        from maaike.report_planning import task_ai_providers

        payload = public_ai_status()
        payload["task_providers"] = task_ai_providers()
        try:
            from maaike.persist_remote import public_persist_status

            payload["persist"] = public_persist_status()
            from maaike.token_vault import public_vault_status

            payload["token_vault"] = public_vault_status()
        except Exception as exc:
            payload["persist"] = {
                "enabled": False,
                "error": exc.__class__.__name__,
                "error_detail": str(exc)[:240],
                "missing": ["persist_status_error"],
            }
        payload["oauth_redirect_uri"] = settings.oauth_redirect_uri
        payload["backend_url"] = settings.backend_url
        payload["frontend_url"] = settings.frontend_url
        payload["render_git_commit"] = os.getenv("RENDER_GIT_COMMIT", "")[:12]
        return payload

    @app.get("/api/persist-status")
    def persist_status() -> dict:
        try:
            from maaike.persist_remote import public_persist_status

            return public_persist_status()
        except Exception as exc:
            return {
                "enabled": False,
                "error": exc.__class__.__name__,
                "missing": ["persist_status_error"],
            }

    @app.post("/api/persist/push")
    def persist_push() -> dict:
        from maaike.persist_remote import push_if_changed

        with transaction() as conn:
            return push_if_changed(conn)

    @app.get("/api/prompt-settings")
    def read_prompt_settings() -> dict:
        from maaike.prompt_settings import list_prompt_settings

        with transaction() as conn:
            return list_prompt_settings(conn)

    def _safe_persist_push(conn) -> dict:
        try:
            from maaike.persist_remote import durable_persist_result, push_if_changed

            return durable_persist_result(push_if_changed(conn))
        except Exception as exc:
            from maaike.persist_remote import durable_persist_result

            return durable_persist_result(
                {
                    "pushed": False,
                    "reason": "persist_unavailable",
                    "error": exc.__class__.__name__,
                }
            )

    @app.put("/api/prompt-settings/{prompt_key}")
    def put_prompt_settings(prompt_key: str, body: dict) -> dict:
        from maaike.prompt_settings import save_prompt_override

        try:
            with transaction() as conn:
                result = save_prompt_override(
                    conn,
                    prompt_key,
                    body_text=str((body or {}).get("body_text") or ""),
                    version_tag=str((body or {}).get("version_tag") or ""),
                    updated_by=str((body or {}).get("updated_by") or ""),
                )
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/prompt-settings/{prompt_key}")
    def delete_prompt_settings(prompt_key: str) -> dict:
        from maaike.prompt_settings import reset_prompt_override

        try:
            with transaction() as conn:
                result = reset_prompt_override(conn, prompt_key)
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/report-planning")
    def read_report_planning() -> dict:
        from maaike.report_planning import planning_overview

        with transaction() as conn:
            return planning_overview(conn)

    @app.put("/api/report-planning")
    def save_report_planning(body: dict) -> dict:
        from maaike.report_planning import planning_overview, update_plan

        try:
            with transaction() as conn:
                update_plan(conn, body or {})
                result = planning_overview(conn)
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/report-planning/monthly-trend")
    def read_monthly_trend_schedule() -> dict:
        from maaike.monthly_trend_scheduler import monthly_trend_schedule_status

        with transaction() as conn:
            payload = monthly_trend_schedule_status(conn)
            payload["process_started_at"] = _PROCESS_STARTED_AT
            return payload

    @app.post("/api/report-planning/monthly-trend/simulate")
    def simulate_monthly_trend_schedule(body: dict | None = None) -> dict:
        """Simulate the 1st-of-the-month automatic general trend report without paid AI."""
        from maaike.monthly_trend_scheduler import (
            ensure_monthly_trend_report,
            monthly_trend_schedule_status,
        )

        payload = body or {}
        try:
            sim_dt = payload.get("simulated_datetime") or payload.get("now_amsterdam")
            year_raw = payload.get("year")
            month_raw = payload.get("month")
            only_first = bool(payload.get("only_on_first_of_month", False))
            with transaction() as conn:
                result = ensure_monthly_trend_report(
                    conn,
                    now_amsterdam=sim_dt,
                    year=int(year_raw) if year_raw not in (None, "") else None,
                    month=int(month_raw) if month_raw not in (None, "") else None,
                    simulate_without_paid_ai=True,
                    only_on_first_of_month=only_first,
                    allow_catchup_after_first=not only_first,
                    enforce_due_time=bool(sim_dt and year_raw in (None, "") and month_raw in (None, "")),
                    trigger_source="ui_simulate",
                )
                result["schedule"] = monthly_trend_schedule_status(conn)
                result["persist"] = _safe_persist_push(conn)
                return result
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/planning/sunday-fetch")
    def get_sunday_fetch() -> dict:
        from maaike.sunday_fetch import schedule_view

        with transaction() as conn:
            return schedule_view(conn)

    @app.put("/api/planning/sunday-fetch")
    def put_sunday_fetch(body: dict | None = None) -> dict:
        from maaike.sunday_fetch import add_extra, save_schedule

        payload = body or {}
        with transaction() as conn:
            if payload.get("label"):
                view = add_extra(
                    conn,
                    label=str(payload.get("label") or ""),
                    weekday=int(payload.get("weekday") or 6),
                    time_local=str(payload.get("time") or "09:00"),
                )
            else:
                view = save_schedule(
                    conn,
                    time_local=str(payload["time"]) if payload.get("time") else None,
                    paused=payload.get("paused") if "paused" in payload else None,
                )
            return view

    @app.post("/api/planning/sunday-fetch/run")
    def post_sunday_fetch(body: dict | None = None) -> dict:
        from maaike.sunday_fetch import run_fetch
        from datetime import datetime

        payload = body or {}
        moment = None
        if payload.get("test_clock"):
            moment = datetime.fromisoformat(str(payload["test_clock"]))
        with transaction() as conn:
            return run_fetch(
                conn,
                now=moment,
                block_seconds=int(payload.get("block_seconds") or 3600),
                page_budget=payload.get("page_budget"),
                local_pages=payload.get("local_pages"),
                force=bool(payload.get("force")),
            )

    @app.post("/api/planning/sync/trigger")
    def trigger_sync_schedule(request: Request, body: dict | None = None) -> dict:
        """Wake entry for GitHub Actions. Does not call Meta while ENABLE_SCHEDULER is off."""
        from maaike.sync_schedule import run_due_sync

        expected_secret = os.getenv("MAAIKE_CRON_SECRET", "").strip()
        if not expected_secret:
            raise HTTPException(status_code=503, detail="MAAIKE_CRON_SECRET niet ingesteld op de server.")
        provided = (request.headers.get("x-cron-secret") or "").strip()
        if not provided:
            auth_hdr = (request.headers.get("authorization") or "").strip()
            if auth_hdr.lower().startswith("bearer "):
                provided = auth_hdr[7:].strip()
        if not provided or not secrets.compare_digest(provided, expected_secret):
            raise HTTPException(status_code=401, detail="Ongeldige of ontbrekende cron-authenticatie.")

        payload = body or {}
        moment = None
        if payload.get("simulated_datetime"):
            moment = datetime.fromisoformat(str(payload["simulated_datetime"]))

        def fetch_client(client_id: int) -> dict:
            from maaike.post_fetch import fetch_client_posts

            fetch_client_posts(client_id)
            return {"ok": True}

        def crawl(client_id: int, username: str) -> dict:
            from maaike.competitor_scheduler import crawl_one_competitor

            result = crawl_one_competitor(conn, client_id, username, max_pages=1)
            if result.get("status") == "failed":
                return {"error": "; ".join(result.get("errors") or ["Ophalen niet gelukt."])}
            return {"ok": True}

        with transaction() as conn:
            result = run_due_sync(
                conn,
                moment,
                fetch_client=fetch_client,
                crawl_competitor=crawl,
                owner=str(payload.get("trigger_source") or "github_actions")[:80],
            )
        result["paid_ai_called"] = False
        return result

    @app.post("/api/report-planning/monthly-trend/trigger")
    def trigger_monthly_trend_schedule(request: Request, body: dict | None = None) -> dict:
        """Secured external cron/wake-up endpoint (e.g. GitHub Actions -> Render).

        Authenticated via MAAIKE_CRON_SECRET using X-Cron-Secret, X-Maaike-Cron-Secret,
        or Authorization: Bearer <secret>.
        """
        from maaike.monthly_trend_scheduler import (
            monthly_trend_schedule_status,
            run_monthly_trend_trigger,
        )

        expected_secret = os.getenv("MAAIKE_CRON_SECRET", "").strip()
        if not expected_secret:
            raise HTTPException(
                status_code=503,
                detail="MAAIKE_CRON_SECRET niet ingesteld op de server.",
            )

        provided = (
            (request.headers.get("x-cron-secret") or "").strip()
            or (request.headers.get("x-maaike-cron-secret") or "").strip()
        )
        if not provided:
            auth_hdr = (request.headers.get("authorization") or "").strip()
            if auth_hdr.lower().startswith("bearer "):
                provided = auth_hdr[7:].strip()

        if not provided or not secrets.compare_digest(provided, expected_secret):
            raise HTTPException(
                status_code=401,
                detail="Ongeldige of ontbrekende cron-authenticatie.",
            )

        payload = body or {}
        mode = str(payload.get("mode") or "production").strip().lower()
        sim_dt = payload.get("simulated_datetime") or payload.get("now_amsterdam")
        year_raw = payload.get("year")
        month_raw = payload.get("month")
        trigger_source = str(payload.get("trigger_source") or "github_actions").strip()[:80]

        # Optional QA cleanup for temporary simulation test periods only (never deletes non-mock reports!)
        if payload.get("cleanup_simulation_periods") and mode == "simulation":
            periods = payload.get("cleanup_simulation_periods") or []
            removed_reports = 0
            removed_runs = 0
            with transaction() as conn:
                for item in periods:
                    py = int(item["year"])
                    pm = int(item["month"])
                    sim_rows = conn.execute(
                        """
                        SELECT id FROM client_reports
                        WHERE report_type = 'trend' AND period_year = ? AND period_month = ?
                          AND (is_mock = 1 OR status = 'mock_completed')
                        """,
                        (py, pm),
                    ).fetchall()
                    for sr in sim_rows:
                        rid = int(sr["id"])
                        conn.execute("DELETE FROM client_report_sources WHERE report_id = ?", (rid,))
                        conn.execute("DELETE FROM client_report_reviews WHERE report_id = ?", (rid,))
                        conn.execute("DELETE FROM client_reports WHERE id = ? AND is_mock = 1", (rid,))
                        removed_reports += 1
                    cur = conn.execute(
                        """
                        DELETE FROM monthly_trend_schedule_runs
                        WHERE period_year = ? AND period_month = ? AND run_scope = 'simulation'
                        """,
                        (py, pm),
                    )
                    removed_runs += int(cur.rowcount or 0)
                sched = monthly_trend_schedule_status(conn)
                persist_res = _safe_persist_push(conn)
            return {
                "cleaned": True,
                "removed_simulation_reports": removed_reports,
                "removed_simulation_runs": removed_runs,
                "paid_ai_called": False,
                "process_started_at": _PROCESS_STARTED_AT,
                "schedule": sched,
                "persist": persist_res,
            }

        try:
            result = run_monthly_trend_trigger(
                mode=mode,
                now_amsterdam=sim_dt,
                year=int(year_raw) if year_raw not in (None, "") else None,
                month=int(month_raw) if month_raw not in (None, "") else None,
                trigger_source=trigger_source,
                record_external_audit=True,
            )
            with transaction() as conn:
                result["schedule"] = monthly_trend_schedule_status(conn)
            result["process_started_at"] = _PROCESS_STARTED_AT
            return result
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/report-planning/ready-concepts")
    def read_ready_concepts(client_id: int | None = None) -> dict:
        from maaike.report_planning import list_ready_concepts

        with transaction() as conn:
            return {"concepts": list_ready_concepts(conn, client_id=client_id)}

    @app.get("/api/report-planning/runs/{run_id}")
    def read_report_plan_run(run_id: int) -> dict:
        from maaike.report_planning import get_run

        try:
            with transaction() as conn:
                return get_run(conn, run_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/report-planning/runs")
    def start_report_plan_run(body: dict | None = None) -> dict:
        """QA / manual dry path: assess data + prepare concepts. Never paid AI. Never live auto."""
        from maaike.report_planning import start_or_resume_run

        payload = body or {}
        try:
            with transaction() as conn:
                result = start_or_resume_run(
                    conn,
                    planned_date=payload.get("planned_date"),
                    prepare_concepts=bool(payload.get("prepare_concepts", True)),
                    allow_meta_refresh=False,
                )
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/ai-trial")
    def read_ai_trial(client_id: int) -> dict:
        from maaike.ai_trial import get_trial

        with transaction() as conn:
            _require_client(conn, client_id)
            return get_trial(conn, client_id)

    @app.post("/api/clients/{client_id}/ai-trial/prepare")
    def prepare_ai_trial(client_id: int) -> dict:
        from maaike.ai_trial import prepare_redrock_trial

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return prepare_redrock_trial(conn, client_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/ai-trial/posts/{post_id}/feedback")
    def ai_trial_feedback(client_id: int, post_id: int, body: dict) -> dict:
        from maaike.ai_trial_feedback import save_feedback

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = save_feedback(conn, client_id, post_id, body or {})
                if isinstance(result, dict):
                    result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/ai-trial/posts/{post_id}/logs-preview")
    def ai_trial_logs_preview(client_id: int, post_id: int) -> dict:
        from maaike.ai_trial_feedback import logs_adopt_preview

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return logs_adopt_preview(conn, client_id, post_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/ai-trial/posts/{post_id}/adopt-logs")
    def ai_trial_adopt_logs(client_id: int, post_id: int, body: dict) -> dict:
        from maaike.ai_trial_feedback import adopt_to_logs

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return adopt_to_logs(conn, client_id, post_id, body or {})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/posts/{post_id}/cover")
    def read_post_cover(client_id: int, post_id: int):
        """Same-origin cover JPEG (cached). Avoids expired Meta CDN 403 in the browser."""
        from fastapi.responses import FileResponse, Response

        from maaike.thumbnails import ensure_cover_file

        with transaction() as conn:
            _require_client(conn, client_id)
            path = ensure_cover_file(conn, client_id, post_id)
        if path is None:
            return Response(status_code=404, content=b"", media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        return FileResponse(
            path,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/api/clients/{client_id}/posts/{post_id}/media-file/{index}")
    def read_post_media_file(client_id: int, post_id: int, index: int):
        """Same-origin carousel/reel preview JPEG by slide index."""
        from fastapi.responses import FileResponse, Response

        from maaike.thumbnails import ensure_slide_file

        with transaction() as conn:
            _require_client(conn, client_id)
            path = ensure_slide_file(conn, client_id, post_id, index)
        if path is None:
            return Response(status_code=404, content=b"", media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        return FileResponse(
            path,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/api/clients/{client_id}/posts/{post_id}/media")
    def list_post_media_assets(client_id: int, post_id: int) -> dict:
        from maaike.post_media_upload import list_post_media

        with transaction() as conn:
            _require_client(conn, client_id)
            owned = conn.execute(
                "SELECT id FROM posts WHERE id = ? AND client_id = ?",
                (post_id, client_id),
            ).fetchone()
            if owned is None:
                raise HTTPException(status_code=404, detail="Dit bericht hoort niet bij deze klant.")
            return {"post_id": post_id, "assets": list_post_media(conn, client_id, post_id)}

    @app.post("/api/clients/{client_id}/posts/{post_id}/media")
    async def upload_post_media(
        client_id: int,
        post_id: int,
        files: list[UploadFile] = File(default=[]),
        replace: str = "",
    ) -> dict:
        from maaike.post_media_upload import save_uploaded_files

        files_out: list[dict] = []
        for upload in files or []:
            filename = upload.filename or ""
            if not filename:
                continue
            content = await upload.read()
            files_out.append(
                {
                    "filename": filename,
                    "content": content,
                    "content_type": upload.content_type or "",
                }
            )
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return save_uploaded_files(
                    conn,
                    client_id,
                    post_id,
                    files_out,
                    replace=str(replace or "").lower() in {"1", "true", "yes"},
                )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/posts/{post_id}/media/reorder")
    def reorder_post_media_assets(client_id: int, post_id: int, body: dict) -> dict:
        from maaike.post_media_upload import reorder_post_media

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                ordered = [int(x) for x in (body or {}).get("ordered_ids") or []]
                assets = reorder_post_media(conn, client_id, post_id, ordered)
                return {"post_id": post_id, "assets": assets}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/ai-trial/posts/{post_id}/accept")
    def ai_trial_accept(client_id: int, post_id: int, body: dict) -> dict:
        from maaike.ai_trial import accept_ai_proposal

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return accept_ai_proposal(conn, client_id, post_id, body or {})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/ai-trial/guard-start")
    def ai_trial_guard_start(client_id: int) -> dict:
        """Mark trial running to block duplicate starts. Does not call a paid API."""
        from maaike.ai_trial import begin_paid_execution_guard

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return begin_paid_execution_guard(conn, client_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/ai-trial/execute")
    def ai_trial_execute(client_id: int) -> dict:
        """Run the prepared trial (max 3 paid calls, USD 0.10). Not triggered by page load."""
        from maaike.ai_trial_execute import execute_prepared_trial

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return execute_prepared_trial(conn, client_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/ai-trial/posts/{post_id}/mock")
    def ai_trial_mock(client_id: int, post_id: int, body: dict | None = None) -> dict:
        """Store a mock AI result for flow tests. Never calls a paid provider."""
        from maaike.ai_trial import apply_mock_ai_result

        payload = body or {}
        result = payload.get("result") or {
            "observations": [
                {
                    "evidence_ref": "caption/media",
                    "fact": "Simulatiewaarneming — geen echt modelresultaat.",
                }
            ],
            "proposed_format_code": payload.get("proposed_format_code")
            or "Geen passend bestaand format",
            "format_rationale": payload.get("format_rationale")
            or "Mock: no paid analysis was run.",
            "format_uncertainty": "hoog",
            "proposed_pillar": payload.get("proposed_pillar") or "Niet vast te stellen",
            "proposed_hook": payload.get("proposed_hook") or "Niet vast te stellen",
            "ai_insight": payload.get("ai_insight")
            or "Simulatie-inzicht: alleen opslag- en schermtest.",
            "ai_action": payload.get("ai_action") or "Simulatie-actie: geen productieadvies.",
            "hypotheses": [],
            "unassessable": ["Geen echte modelanalyse in deze simulatie."],
        }
        usage = payload.get("usage") or {
            "status": "mock_completed",
            "cost_known": False,
            "notes": "Mock; tokens unknown (not stored as 0).",
        }
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return apply_mock_ai_result(conn, client_id, post_id, result, usage=usage)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/reports")
    def list_client_reports(client_id: int, report_type: str | None = None) -> dict:
        from maaike.reports import list_reports

        with transaction() as conn:
            _require_client(conn, client_id)
            return list_reports(
                conn,
                client_id,
                report_type=report_type or None,
                include_shared_trends=True,
            )

    @app.get("/api/clients/{client_id}/reports/{report_id}")
    def read_client_report(client_id: int, report_id: int) -> dict:
        from maaike.reports import get_report

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return get_report(conn, client_id, report_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/report-schedule")
    def read_report_schedule() -> dict:
        from maaike.report_day import schedules_from_prompts

        with transaction() as conn:
            return schedules_from_prompts(conn)

    @app.get("/api/clients/{client_id}/reports/{report_id}/chat")
    def read_report_chat(client_id: int, report_id: int) -> dict:
        from maaike.report_feedback import list_chat

        with transaction() as conn:
            _require_client(conn, client_id)
            return {"messages": list_chat(conn, report_id)}

    @app.post("/api/clients/{client_id}/reports/{report_id}/chat")
    def chat_about_report(client_id: int, report_id: int, body: dict | None = None) -> dict:
        """Sharpen the saved prompt from feedback. Paid AI stays off."""
        from maaike.report_feedback import apply_feedback

        payload = body or {}
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = apply_feedback(
                    conn,
                    client_id,
                    report_id,
                    message=str(payload.get("message") or ""),
                    update_pdf=bool(payload.get("update_pdf")),
                )
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/reports/{report_id}/regenerate")
    def regenerate_client_report(client_id: int, report_id: int) -> dict:
        """Store a new version without a paid AI call. The previous version stays."""
        from maaike.report_feedback import regenerate_report

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = regenerate_report(conn, client_id, report_id)
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/reports/{report_id}/pdf")
    def download_client_report_pdf(client_id: int, report_id: int) -> Response:
        """Export saved client report as PDF. No AI call / no credits."""
        from maaike.client_report_pdf import render_client_report_pdf

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                pdf_bytes, presentation = render_client_report_pdf(conn, client_id, report_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        client_slug = re.sub(
            r"[^a-zA-Z0-9_-]+",
            "-",
            str(presentation.get("client_name") or f"client-{client_id}"),
        ).strip("-")[:40] or f"client-{client_id}"
        period = re.sub(r"[^0-9A-Za-z_-]+", "-", str(presentation.get("period_label") or "period"))[:32]
        filename = f"client-report-{client_slug}-{period}-v{presentation.get('version') or report_id}.pdf"
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Report-Id": str(report_id),
                "X-PDF-No-AI": "1",
            },
        )

    @app.post("/api/clients/{client_id}/reports/trend/prepare")
    def prepare_trend(client_id: int, body: dict | None = None) -> dict:
        from maaike.reports import prepare_trend_report

        payload = body or {}
        try:
            budget_raw = payload.get("max_budget_usd")
            budget = float(budget_raw) if budget_raw not in (None, "") else None
            with transaction() as conn:
                _require_client(conn, client_id)
                result = prepare_trend_report(
                    conn,
                    client_id,
                    run_year=int(payload.get("run_year")),
                    run_month=int(payload.get("run_month")),
                    sources=payload.get("sources") or [],
                    research_mode=str(payload.get("research_mode") or "manual"),
                    max_budget_usd=budget,
                    title=payload.get("title"),
                )
                result["persist"] = _safe_persist_push(conn)
                return result
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/reports/{report_id}/sources")
    def add_report_sources(client_id: int, report_id: int, body: dict | None = None) -> dict:
        from maaike.reports import add_trend_sources

        payload = body or {}
        fetch_raw = payload.get("fetch_content", True)
        if isinstance(fetch_raw, str):
            fetch_raw = fetch_raw.lower() not in {"0", "false", "no"}
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = add_trend_sources(
                    conn,
                    client_id,
                    report_id,
                    payload.get("sources") or [],
                    fetch_content=bool(fetch_raw),
                )
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/reports/client/inspect")
    def inspect_client_report(
        client_id: int,
        period_year: int | None = None,
        period_month: int | None = None,
        start: str | None = None,
        end: str | None = None,
        compare_start: str | None = None,
        compare_end: str | None = None,
        linked_trend_report_id: int | None = None,
    ) -> dict:
        """Inspect client-report figures + prompt input. No AI, nothing persisted."""
        from maaike.reports import inspect_client_report_data

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return inspect_client_report_data(
                    conn,
                    client_id,
                    period_year=period_year,
                    period_month=period_month,
                    start=start,
                    end=end,
                    compare_start=compare_start,
                    compare_end=compare_end,
                    linked_trend_report_id=linked_trend_report_id,
                )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/reports/client/prepare")
    def prepare_client(client_id: int, body: dict | None = None) -> dict:
        from maaike.reports import prepare_client_report

        payload = body or {}
        try:
            budget_raw = payload.get("max_budget_usd")
            budget = float(budget_raw) if budget_raw not in (None, "") else None
            with transaction() as conn:
                _require_client(conn, client_id)
                trend_id = payload.get("linked_trend_report_id")
                result = prepare_client_report(
                    conn,
                    client_id,
                    period_year=int(payload.get("period_year")),
                    period_month=int(payload.get("period_month")),
                    linked_trend_report_id=int(trend_id) if trend_id not in (None, "") else None,
                    allow_partial_without_trend=bool(payload.get("allow_partial_without_trend")),
                    max_budget_usd=budget,
                    start=payload.get("start") or None,
                    end=payload.get("end") or None,
                    compare_start=payload.get("compare_start") or None,
                    compare_end=payload.get("compare_end") or None,
                    title=payload.get("title"),
                    maaike_planning_notes=payload.get("maaike_planning_notes") or None,
                )
                result["persist"] = _safe_persist_push(conn)
                return result
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/clients/{client_id}/reports/{report_id}/title")
    def patch_report_title(client_id: int, report_id: int, body: dict | None = None) -> dict:
        from maaike.reports import update_report_title

        payload = body or {}
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = update_report_title(
                    conn, client_id, report_id, str(payload.get("title") or "")
                )
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/reports/{report_id}/mock")
    def mock_client_report(client_id: int, report_id: int, body: dict | None = None) -> dict:
        """Mock generate only — never a paid AI/search call."""
        from maaike.report_execute import apply_execution_mock
        from maaike.reports import apply_mock_report

        payload = body or {}
        scenario = str(payload.get("scenario") or "").strip()
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                if scenario:
                    result = apply_execution_mock(
                        conn, client_id, report_id, scenario=scenario
                    )
                else:
                    result = apply_mock_report(conn, client_id, report_id)
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/reports/{report_id}/execution-preview")
    def report_execution_preview(client_id: int, report_id: int, max_budget_usd: float | None = None) -> dict:
        """Preview provider/model/budget/context — no paid call."""
        from maaike.report_execute import execution_preview

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return execution_preview(
                    conn, client_id, report_id, max_budget_usd=max_budget_usd
                )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/reports/{report_id}/model-input-preview")
    def report_model_input_preview(client_id: int, report_id: int) -> dict:
        """Exact execute model input + per-section presence checklist. No AI call."""
        from maaike.report_execute import (
            build_execute_model_input,
            model_input_presence_checklist,
        )
        from maaike.reports import get_report

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                payload = get_report(conn, client_id, report_id)
                report = payload["report"]
                snap = report["input_snapshot"]
                model_input = build_execute_model_input(report, snap)
                return {
                    "report_id": report_id,
                    "client_id": client_id,
                    "paid_call": False,
                    "model_input": model_input,
                    "checklist": model_input_presence_checklist(model_input)
                    if report["report_type"] == "client"
                    else [],
                    "note": (
                        "Identiek aan de JSON die execute als gebruikersbericht meestuurt. "
                        "Geen betaalde AI-aanroep."
                    ),
                }
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/reports/{report_id}/execute")
    def execute_client_report(client_id: int, report_id: int, body: dict | None = None) -> dict:
        """Execute report. Default dry_run_paid=true blocks real paid calls in this step."""
        from maaike.report_execute import execute_report

        payload = body or {}
        dry_run = payload.get("dry_run_paid", True)
        if isinstance(dry_run, str):
            dry_run = dry_run.lower() not in {"0", "false", "no"}
        budget_raw = payload.get("max_budget_usd")
        try:
            budget = float(budget_raw) if budget_raw not in (None, "") else None
            with transaction() as conn:
                _require_client(conn, client_id)
                result = execute_report(
                    conn,
                    client_id,
                    report_id,
                    max_budget_usd=budget,
                    dry_run_paid=bool(dry_run),
                )
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/reports/{report_id}/guard-start")
    def report_guard_start(client_id: int, report_id: int) -> dict:
        from maaike.reports import begin_report_execution_guard

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return begin_report_execution_guard(conn, client_id, report_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/reports/{report_id}/review")
    def save_client_report_review(client_id: int, report_id: int, body: dict | None = None) -> dict:
        """Save human review / final version / explicit approval for one report execution."""
        from maaike.report_review import save_report_review

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = save_report_review(conn, client_id, report_id, body or {})
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients")
    def read_clients() -> dict:
        with transaction() as conn:
            clients = list_clients(conn)
            payload = []
            for client in clients:
                item = _client_out(client, conn)
                payload.append(item)
        return {
            "database_name": database_path().name,
            "clients": payload,
        }

    @app.post("/api/clients", status_code=201)
    def create_client(body: NameBody) -> dict:
        from maaike.repository import DuplicateClientName

        try:
            with transaction() as conn:
                client_id = add_client(conn, body.name)
                client = get_client(conn, client_id)
                persist = _safe_persist_push(conn)
                already = False
        except DuplicateClientName:
            with transaction() as conn:
                wanted = body.name.strip().casefold()
                client = next(
                    (item for item in list_clients(conn) if item.name.strip().casefold() == wanted),
                    None,
                )
                persist = {"pushed": False, "durable": True, "reason": "already_exists"}
                already = True
        except ClientInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if client is None:
            raise HTTPException(status_code=400, detail="De klant kon niet worden toegevoegd.")
        payload = _client_out(client)
        payload["persist"] = persist
        payload["already_exists"] = already
        return payload

    @app.patch("/api/clients/{client_id}")
    def update_client(client_id: int, body: NameBody) -> dict:
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                rename_client(conn, client_id, body.name)
                client = get_client(conn, client_id)
                persist = _safe_persist_push(conn)
        except ClientInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if client is None:
            raise HTTPException(status_code=404, detail="Deze klant staat niet in de lijst.")
        payload = _client_out(client)
        payload["persist"] = persist
        return payload

    @app.delete("/api/clients/{client_id}")
    def remove_client(client_id: int) -> dict:
        """Delete one client and all data that belongs only to that client."""
        try:
            with transaction() as conn:
                result = delete_client(conn, client_id)
                result["persist"] = _safe_persist_push(conn)
        except ClientInputError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "deleted": True,
            "client_id": result["client_id"],
            "name": result["name"],
            "message": f"Klant “{result['name']}” is verwijderd.",
            "removed": result.get("removed_kinds") or [],
            "counts": {
                "posts": result.get("posts"),
                "comments": result.get("comments"),
                "reports": result.get("reports"),
                "targets": result.get("targets"),
                "figma_items": result.get("figma_items"),
                "competitors": result.get("competitors"),
                "had_meta_secrets": result.get("had_meta_secrets"),
                "had_strategy": result.get("had_strategy"),
            },
            "persist": result.get("persist"),
        }

    @app.get("/api/clients/{client_id}/legend")
    def read_legend(client_id: int) -> dict:
        with transaction() as conn:
            _require_client(conn, client_id)
            return _legend_out(conn, client_id)

    @app.post("/api/clients/{client_id}/formats", status_code=201)
    def create_format(client_id: int, body: LegendBody) -> dict:
        return _add_legend(client_id, "format", body)

    @app.patch("/api/clients/{client_id}/formats/{item_id}")
    def patch_format(client_id: int, item_id: int, body: LegendBody) -> dict:
        return _update_legend(client_id, "format", item_id, body)

    @app.post("/api/clients/{client_id}/pillars", status_code=201)
    def create_pillar(client_id: int, body: LegendBody) -> dict:
        return _add_legend(client_id, "pillar", body)

    @app.patch("/api/clients/{client_id}/pillars/{item_id}")
    def patch_pillar(client_id: int, item_id: int, body: LegendBody) -> dict:
        return _update_legend(client_id, "pillar", item_id, body)

    @app.post("/api/clients/{client_id}/hooks", status_code=201)
    def create_hook(client_id: int, body: LegendBody) -> dict:
        return _add_legend(client_id, "hook", body)

    @app.patch("/api/clients/{client_id}/hooks/{item_id}")
    def patch_hook(client_id: int, item_id: int, body: LegendBody) -> dict:
        return _update_legend(client_id, "hook", item_id, body)

    @app.get("/api/clients/{client_id}/overview")
    def read_overview(client_id: int) -> dict:
        with transaction() as conn:
            _require_client(conn, client_id)
            try:
                return overview_payload(conn, client_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/feed")
    def read_feed(
        client_id: int,
        q: str = "",
        platform: str = "",
        kind: str = "",
        date_from: str = "",
        date_to: str = "",
        sort: str = "published_desc",
        offset: int = 0,
        limit: int = FEED_PAGE_SIZE,
    ) -> dict:
        platforms = [part for part in platform.split(",") if part.strip()]
        kinds = [part for part in kind.split(",") if part.strip()]
        with transaction() as conn:
            _require_client(conn, client_id)
            try:
                return feed_payload(
                    conn,
                    client_id,
                    query=q,
                    platforms=platforms,
                    kinds=kinds,
                    date_from=date_from or None,
                    date_to=date_to or None,
                    sort=sort,
                    offset=offset,
                    limit=limit,
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/filter-posts")
    def read_filter_posts(
        client_id: int,
        q: str = "",
        platforms: str = "instagram,facebook",
        types: str = "comment,tag,hashtag,caption",
        date_from: str = "",
        date_to: str = "",
        offset: int = 0,
        limit: int = FEED_PAGE_SIZE,
    ) -> dict:
        from datetime import date as date_cls

        platform_set = {part.strip() for part in platforms.split(",") if part.strip()}
        type_set = {part.strip() for part in types.split(",") if part.strip()}
        start = date_cls.fromisoformat(date_from) if date_from else None
        end = date_cls.fromisoformat(date_to) if date_to else None
        with transaction() as conn:
            _require_client(conn, client_id)
            try:
                return filter_search_payload(
                    conn,
                    client_id,
                    query=q,
                    platforms=platform_set,
                    match_types=type_set,
                    date_from=start,
                    date_to=end,
                    offset=offset,
                    limit=limit,
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/sync-totals")
    def read_sync_totals(client_id: int) -> dict:
        with transaction() as conn:
            _require_client(conn, client_id)
            try:
                return sync_totals(conn, client_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/posts")
    def read_posts(client_id: int) -> dict:
        return _posts_payload(client_id)

    @app.get("/api/clients/{client_id}/posts/{post_id}")
    def read_post_detail(client_id: int, post_id: int) -> dict:
        with transaction() as conn:
            _require_client(conn, client_id)
            item = post_detail(conn, client_id, post_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Dit bericht hoort niet bij de geselecteerde klant.")
        return item

    @app.get("/api/clients/{client_id}/posts/{post_id}/analysis-panel")
    def read_post_analysis_panel(client_id: int, post_id: int) -> dict:
        from maaike.post_analysis_workflow import analysis_panel

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return analysis_panel(conn, client_id, post_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/posts/{post_id}/analysis/prepare")
    def prepare_post_analysis_route(client_id: int, post_id: int) -> dict:
        """Prepare media + prompt inventory for one post. Does not call a paid model."""
        from maaike.post_analysis_workflow import prepare_post_analysis

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return prepare_post_analysis(conn, client_id, post_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/clients/{client_id}/posts/{post_id}/analysis/insight")
    def save_post_analysis_insight(client_id: int, post_id: int, body: dict) -> dict:
        from maaike.post_analysis_workflow import save_reviewed_insight

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = save_reviewed_insight(conn, client_id, post_id, body or {})
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/posts/{post_id}/analysis/execute")
    def execute_post_analysis_route(client_id: int, post_id: int, body: dict | None = None) -> dict:
        """Paid Claude post feedback. Requires confirm=true; not started by prepare/open."""
        from maaike.post_analysis_workflow import execute_prepared_post_analysis

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = execute_prepared_post_analysis(conn, client_id, post_id, body or {})
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/posts/{post_id}/analysis/mock")
    def mock_post_analysis_route(client_id: int, post_id: int, body: dict | None = None) -> dict:
        """Mock Claude post feedback. Never calls a paid provider."""
        from maaike.post_analysis_workflow import apply_mock_post_analysis

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = apply_mock_post_analysis(conn, client_id, post_id, body or {})
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/performance")
    def read_performance(
        client_id: int,
        year: int | None = None,
        month: int | None = None,
        platforms: str = "instagram,facebook",
        months_span: int = 1,
    ) -> dict:
        platform_set = {part.strip() for part in platforms.split(",") if part.strip()}
        with transaction() as conn:
            _require_client(conn, client_id)
            try:
                return performance_month_payload(
                    conn,
                    client_id,
                    year=year,
                    month=month,
                    platforms=platform_set or {"instagram", "facebook"},
                    months_span=months_span,
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/comparison")
    def read_comparison(
        client_id: int,
        period: str = "",
        start: str = "",
        end: str = "",
    ) -> dict:
        from datetime import date as date_cls

        custom_start = date_cls.fromisoformat(start) if start else None
        custom_end = date_cls.fromisoformat(end) if end else None
        with transaction() as conn:
            _require_client(conn, client_id)
            try:
                return comparison_state(
                    conn,
                    client_id,
                    period_key=period or None,
                    custom_start=custom_start,
                    custom_end=custom_end,
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/crawl-accounts")
    def read_crawl_accounts(client_id: int) -> dict:
        from maaike.account_crawl import list_crawl_accounts

        with transaction() as conn:
            _require_client(conn, client_id)
            return {"accounts": list_crawl_accounts(conn, client_id)}

    @app.post("/api/clients/{client_id}/crawl-accounts")
    def post_crawl_account(client_id: int, body: NameBody) -> dict:
        from maaike.account_crawl import link_crawl_account, list_crawl_accounts

        with transaction() as conn:
            _require_client(conn, client_id)
            try:
                linked = link_crawl_account(conn, client_id, body.name)
                return {"account": linked, "accounts": list_crawl_accounts(conn, client_id)}
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/crawl-accounts/{username}/run")
    def run_crawl_account(client_id: int, username: str, body: dict | None = None) -> dict:
        from maaike.account_crawl import crawl_account

        payload = body or {}
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = crawl_account(
                    conn,
                    client_id,
                    username,
                    max_pages=int(payload.get("max_pages") or 2),
                    page_limit=int(payload.get("page_limit") or 25),
                )
                if isinstance(result, dict):
                    result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/ai-analyses")
    def list_ai_analyses(client_id: int, post_id: int | None = None) -> dict:
        from maaike.claude_analysis import list_analyses

        with transaction() as conn:
            _require_client(conn, client_id)
            return list_analyses(conn, client_id, post_id=post_id)

    @app.get("/api/clients/{client_id}/ai-analyses/{analysis_id}")
    def read_ai_analysis(client_id: int, analysis_id: int) -> dict:
        from maaike.claude_analysis import get_analysis

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return get_analysis(conn, client_id, analysis_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/posts/{post_id}/claude-analyze")
    def claude_analyze_post(client_id: int, post_id: int) -> dict:
        from maaike.claude_analysis import run_claude_post_analysis

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return run_claude_post_analysis(conn, client_id, post_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/comparison/competitors")
    def post_competitor(client_id: int, body: NameBody) -> dict:
        with transaction() as conn:
            _require_client(conn, client_id)
            try:
                result = comparison_add_competitor(conn, client_id, body.name)
                if isinstance(result, dict):
                    result["persist"] = _safe_persist_push(conn)
                return result
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/clients/{client_id}/comparison/competitors/{username}")
    def delete_competitor(client_id: int, username: str) -> dict:
        with transaction() as conn:
            _require_client(conn, client_id)
            try:
                result = comparison_remove_competitor(conn, client_id, username)
                if isinstance(result, dict):
                    result["persist"] = _safe_persist_push(conn)
                return result
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/comparison/schedule")
    def comparison_schedule(client_id: int) -> dict:
        from maaike.competitor_scheduler import ensure_competitors_linked, schedule_status

        with transaction() as conn:
            _require_client(conn, client_id)
            linked = ensure_competitors_linked(conn, client_id)
        return {"client_id": client_id, "linked": linked, "schedule": schedule_status()}

    @app.post("/api/clients/{client_id}/comparison/competitors/refresh")
    def refresh_competitors(client_id: int, body: dict | None = None) -> dict:
        """Manual competitor crawl (Business Discovery). Prefer automatic off-hours ticks."""
        from maaike.competitor_scheduler import refresh_client_competitors

        payload = body or {}
        try:
            max_accounts = int(payload.get("max_accounts") or 10)
        except (TypeError, ValueError):
            max_accounts = 10
        target_username = str(payload.get("username") or "").strip() or None
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = refresh_client_competitors(
                    conn,
                    client_id,
                    max_accounts=max(1, min(max_accounts, 10)),
                    username=target_username,
                )
                if isinstance(result, dict):
                    result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/comparison/period")
    def post_comparison_period(client_id: int, body: dict) -> dict:
        from datetime import date as date_cls

        period_key = str((body or {}).get("period_key") or "3m")
        start_raw = (body or {}).get("custom_start")
        end_raw = (body or {}).get("custom_end")
        custom_start = date_cls.fromisoformat(str(start_raw)) if start_raw else None
        custom_end = date_cls.fromisoformat(str(end_raw)) if end_raw else None
        with transaction() as conn:
            _require_client(conn, client_id)
            try:
                return comparison_save_period(
                    conn,
                    client_id,
                    period_key,
                    custom_start=custom_start,
                    custom_end=custom_end,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/clients/{client_id}/comparison/weekly-plan")
    def put_comparison_weekly_plan(client_id: int, body: dict) -> dict:
        from maaike.comparison_service import comparison_state, save_weekly_plan

        payload = body or {}
        responsible_kw = {}
        if "responsible_name" in payload:
            responsible_kw["responsible_name"] = str(payload.get("responsible_name") or "")
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                save_weekly_plan(
                    conn,
                    client_id,
                    enabled=bool(payload.get("enabled")),
                    weekday=int(payload.get("weekday") or 0),
                    time=str(payload.get("time") or "09:00"),
                    note=str(payload.get("note") or ""),
                    **responsible_kw,
                )
                state = comparison_state(conn, client_id)
                state["persist"] = _safe_persist_push(conn)
                return state
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/logs/weekly-plan")
    def read_logs_weekly_plan(client_id: int) -> dict:
        """Weekly Logs control schedule — separate from Competitors."""
        from maaike.logs_weekly import get_logs_weekly_plan

        with transaction() as conn:
            _require_client(conn, client_id)
            return {"weekly_plan": get_logs_weekly_plan(conn, client_id)}

    @app.put("/api/clients/{client_id}/logs/weekly-plan")
    def put_logs_weekly_plan(client_id: int, body: dict) -> dict:
        from maaike.logs_weekly import save_logs_weekly_plan

        payload = body or {}
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                plan = save_logs_weekly_plan(
                    conn,
                    client_id,
                    enabled=bool(payload.get("enabled")),
                    weekday=int(payload.get("weekday") or 0),
                    time=str(payload.get("time") or "09:00"),
                    note=str(payload.get("note") or ""),
                    responsible_name=(
                        str(payload.get("responsible_name") or "")
                        if "responsible_name" in payload
                        else None
                    ),
                )
                return {"weekly_plan": plan, "persist": _safe_persist_push(conn)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/logs/weekly-plan/complete")
    def post_complete_logs_weekly_plan(client_id: int, body: dict | None = None) -> dict:
        from maaike.logs_weekly import complete_logs_weekly_check

        payload = body or {}
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                plan = complete_logs_weekly_check(
                    conn,
                    client_id,
                    completed_by=str(payload.get("completed_by") or ""),
                    note=str(payload["note"]) if "note" in payload and payload["note"] is not None else None,
                )
                return {"weekly_plan": plan, "persist": _safe_persist_push(conn)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/posts/fetch")
    def fetch_posts(client_id: int) -> dict:
        try:
            fetch_client_posts(client_id)
        except MetaConnectError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        with transaction() as conn:
            persist = _safe_persist_push(conn)
        payload = _posts_payload(client_id)
        payload["persist"] = persist
        return payload

    @app.patch("/api/clients/{client_id}/posts/{post_id}")
    def patch_post(client_id: int, post_id: int, body: EditorialBody) -> dict:
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                save_editorial(
                    conn,
                    client_id,
                    post_id=post_id,
                    format_id=body.format_id,
                    pillar_id=body.pillar_id,
                    hook=body.hook,
                    figma_url=body.figma_url,
                )
        except LegendInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"saved": True}

    @app.post("/api/clients/{client_id}/posts/manual", status_code=201)
    def create_manual_post(client_id: int, body: dict) -> dict:
        from datetime import datetime, timezone

        platform_label = str((body or {}).get("platform_label") or (body or {}).get("platform") or "").strip()
        platform_key = str((body or {}).get("platform_key") or platform_label).strip().lower().replace(" ", "_")
        permalink = str((body or {}).get("permalink") or "").strip() or None
        external_id = str((body or {}).get("external_id") or "").strip()
        if not external_id:
            from maaike.excel_import import extract_external_id

            external_id = extract_external_id(platform_key, permalink) or ""
        if not external_id:
            raise HTTPException(status_code=400, detail="Vul een bericht-URL of extern ID in.")
        published_at = str((body or {}).get("published_at") or datetime.now(tz=timezone.utc).date().isoformat())
        now = datetime.now(tz=timezone.utc).isoformat()
        with transaction() as conn:
            _require_client(conn, client_id)
            existing = conn.execute(
                """
                SELECT id FROM posts
                WHERE client_id = ? AND platform = ? AND external_id = ?
                """,
                (client_id, platform_key, external_id),
            ).fetchone()
            if existing is not None:
                post_id = int(existing["id"])
                conn.execute(
                    """
                    UPDATE posts
                    SET published_at = ?, content_kind = ?, permalink = ?, platform_label = ?,
                        caption = COALESCE(?, caption)
                    WHERE id = ? AND client_id = ?
                    """,
                    (
                        published_at,
                        (body or {}).get("content_kind"),
                        permalink,
                        platform_label or None,
                        (body or {}).get("caption"),
                        post_id,
                        client_id,
                    ),
                )
            else:
                cursor = conn.execute(
                    """
                    INSERT INTO posts (
                        client_id, platform, external_id, published_at, content_kind, permalink,
                        platform_label, caption, source_origin
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'manual')
                    """,
                    (
                        client_id,
                        platform_key,
                        external_id,
                        published_at,
                        (body or {}).get("content_kind"),
                        permalink,
                        platform_label or None,
                        (body or {}).get("caption"),
                    ),
                )
                post_id = int(cursor.lastrowid)
            hook = str((body or {}).get("hook") or "")
            editorial = conn.execute(
                "SELECT post_id FROM post_editorial WHERE post_id = ?",
                (post_id,),
            ).fetchone()
            if editorial is None:
                conn.execute(
                    """
                    INSERT INTO post_editorial (post_id, format_id, pillar_id, hook, updated_at)
                    VALUES (?, NULL, NULL, ?, ?)
                    """,
                    (post_id, hook, now),
                )
            elif hook:
                conn.execute(
                    "UPDATE post_editorial SET hook = ?, updated_at = ? WHERE post_id = ?",
                    (hook, now, post_id),
                )
        return {"id": post_id}

    @app.post("/api/clients/{client_id}/excel/preview")
    async def excel_preview(client_id: int, file: UploadFile | None = File(None)) -> dict:
        from maaike.excel_import import build_preview, parse_workbook

        path = await _resolve_excel_upload(client_id, file)
        try:
            parsed = parse_workbook(path)
            with transaction() as conn:
                _require_client(conn, client_id)
                return build_preview(conn, client_id, parsed)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/excel/import")
    async def excel_import_run(
        client_id: int,
        file: UploadFile | None = File(None),
        update_assessments: bool = False,
    ) -> dict:
        from maaike.excel_import import execute_import, parse_workbook

        path = await _resolve_excel_upload(client_id, file)
        try:
            parsed = parse_workbook(path)
            with transaction() as conn:
                _require_client(conn, client_id)
                result = execute_import(
                    conn,
                    client_id,
                    path=path,
                    parsed=parsed,
                    update_assessments=bool(update_assessments),
                )
            return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/activity")
    def read_activity(
        client_id: int,
        activity_type: str = "",
        status: str = "",
        errors_only: bool = False,
        limit: int = 200,
    ) -> dict:
        from maaike.activity_log import list_activity_events

        with transaction() as conn:
            _require_client(conn, client_id)
            return list_activity_events(
                conn,
                client_id=client_id,
                activity_type=activity_type or None,
                status=status or None,
                errors_only=errors_only,
                limit=min(max(limit, 1), 500),
            )

    @app.get("/api/clients/{client_id}/activity/export.csv")
    def export_activity_csv(
        client_id: int,
        activity_type: str = "",
        status: str = "",
        errors_only: bool = False,
    ) -> Response:
        from maaike.activity_log import activity_events_csv_bytes, list_activity_events

        with transaction() as conn:
            _require_client(conn, client_id)
            payload = list_activity_events(
                conn,
                client_id=client_id,
                activity_type=activity_type or None,
                status=status or None,
                errors_only=errors_only,
                limit=500,
            )
        data = activity_events_csv_bytes(payload["events"])
        return Response(
            content=data,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="activity-export.csv"'},
        )

    @app.get("/api/export/package.json")
    def export_full_package(client_id: int | None = None) -> Response:
        from maaike.data_transfer import export_package_json_bytes

        with transaction() as conn:
            if client_id is not None:
                _require_client(conn, client_id)
            data = export_package_json_bytes(conn, client_id=client_id)
        stamp = __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M")
        name = f"maaike-backup-{stamp}.json"
        return Response(
            content=data,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.get("/api/clients/{client_id}/export/posts.csv")
    def export_client_posts_csv(client_id: int) -> Response:
        from maaike.data_transfer import export_posts_csv
        from maaike.logs_export import export_filename

        with transaction() as conn:
            _require_client(conn, client_id)
            data = export_posts_csv(conn, client_id)
        return Response(
            content=data,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{export_filename("csv")}"'},
        )

    @app.post("/api/import/preview")
    async def import_preview(file: UploadFile = File(...)) -> dict:
        import json as json_mod

        from maaike.data_transfer import preview_import

        raw = await file.read()
        try:
            payload = json_mod.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json_mod.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail="Ongeldig JSON-bestand.") from exc
        try:
            with transaction() as conn:
                return preview_import(conn, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/import/apply")
    async def import_apply(file: UploadFile = File(...), overwrite: bool = False) -> dict:
        import json as json_mod

        from maaike.activity_log import record_activity
        from maaike.data_transfer import apply_import, create_pre_import_backup, preview_import

        raw = await file.read()
        try:
            payload = json_mod.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json_mod.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail="Ongeldig JSON-bestand.") from exc
        try:
            backup_path = create_pre_import_backup()
            with transaction() as conn:
                preview = preview_import(conn, payload)
                result = apply_import(conn, payload, overwrite=overwrite)
                record_activity(
                    conn,
                    client_id=None,
                    activity_type="data_import",
                    status="completed",
                    title="JSON-import uitgevoerd",
                    details=f"backup={backup_path.name}; overwrite={overwrite}; stats={result.get('stats')}",
                    source_ref=backup_path.name,
                    is_error=False,
                )
            return {
                "backup": str(backup_path),
                "preview_summary": preview.get("summary"),
                "result": result,
            }
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/logs/export.csv")
    def export_logs_csv(
        client_id: int,
        platform: str = "",
        content_soort: str = "",
        format: str = "",
        pillar: str = "",
        date_from: str = "",
        date_to: str = "",
        missing: str = "",
    ) -> Response:
        from maaike.logs_export import export_csv_bytes, export_filename, filtered_export_posts

        with transaction() as conn:
            _require_client(conn, client_id)
            posts = filtered_export_posts(
                conn,
                client_id,
                {
                    "platform": platform,
                    "content_soort": content_soort,
                    "format": format,
                    "pillar": pillar,
                    "date_from": date_from,
                    "date_to": date_to,
                    "missing": missing,
                },
            )
        data = export_csv_bytes(posts)
        return Response(
            content=data,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{export_filename("csv")}"'},
        )

    @app.get("/api/clients/{client_id}/logs/export.xlsx")
    def export_logs_xlsx(
        client_id: int,
        platform: str = "",
        content_soort: str = "",
        format: str = "",
        pillar: str = "",
        date_from: str = "",
        date_to: str = "",
        missing: str = "",
    ) -> Response:
        from maaike.logs_export import export_filename, export_xlsx_bytes, filtered_export_posts

        with transaction() as conn:
            _require_client(conn, client_id)
            posts = filtered_export_posts(
                conn,
                client_id,
                {
                    "platform": platform,
                    "content_soort": content_soort,
                    "format": format,
                    "pillar": pillar,
                    "date_from": date_from,
                    "date_to": date_to,
                    "missing": missing,
                },
            )
        data = export_xlsx_bytes(posts)
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{export_filename("xlsx")}"'},
        )

    @app.get("/api/clients/{client_id}/strategy")
    def read_strategy(client_id: int) -> dict:
        from maaike.strategy_import import strategy_overview

        with transaction() as conn:
            _require_client(conn, client_id)
            return strategy_overview(conn, client_id)

    @app.get("/api/canva/status")
    def canva_status() -> dict:
        """Public status of Canva Connect (no tokens)."""
        from maaike.canva_connect import canva_connect_status

        with transaction() as conn:
            return canva_connect_status(conn)

    @app.post("/api/canva/oauth/start")
    def canva_oauth_start() -> dict:
        """Start PKCE OAuth for a private/public Canva Connect app."""
        from maaike.canva_connect import CanvaAccessError, start_oauth

        try:
            with transaction() as conn:
                return start_oauth(conn)
        except CanvaAccessError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/canva/oauth/disconnect")
    def canva_oauth_disconnect() -> dict:
        from maaike.canva_connect import disconnect_oauth

        with transaction() as conn:
            return disconnect_oauth(conn)

    @app.get("/api/canva/callback")
    def canva_oauth_callback(request: Request):
        """OAuth redirect target — exchanges code+PKCE verifier for tokens (server-side)."""
        from maaike.canva_connect import CanvaAccessError, complete_oauth
        from starlette.responses import RedirectResponse

        settings_now: WebSettings = request.app.state.settings
        error = request.query_params.get("error") or ""
        state = request.query_params.get("state") or ""
        code = request.query_params.get("code") or ""
        front = settings_now.frontend_url.rstrip("/")
        if error:
            return RedirectResponse(
                f"{front}/?canva=denied&detail={error}",
                status_code=302,
            )
        try:
            with transaction() as conn:
                complete_oauth(conn, code=code, state=state)
        except CanvaAccessError as exc:
            from urllib.parse import quote

            return RedirectResponse(
                f"{front}/?canva=error&detail={quote(str(exc)[:240])}",
                status_code=302,
            )
        return RedirectResponse(f"{front}/?canva=connected", status_code=302)

    @app.post("/api/clients/{client_id}/strategy/import/canva-preview")
    def strategy_canva_preview(client_id: int, body: dict) -> dict:
        """Propose empty-field strategy fills from a Canva design via Connect export (no paid AI)."""
        from maaike.canva_connect import CanvaAccessError
        from maaike.strategy_import import preview_canva_link

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return preview_canva_link(str((body or {}).get("url") or ""), conn=conn)
        except CanvaAccessError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/strategy/import/figma-preview")
    def strategy_figma_preview(client_id: int) -> dict:
        """Propose empty-field strategy fills from the linked Figma file (no paid AI)."""
        from maaike.strategy_import import preview_figma_strategy

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return preview_figma_strategy(conn, client_id)
        except ValueError as exc:
            detail = str(exc)
            status = 403 if "403" in detail or "refused access" in detail.lower() else 400
            raise HTTPException(status_code=status, detail=detail) from exc

    @app.post("/api/clients/{client_id}/strategy/import/pdf-preview")
    async def strategy_pdf_preview(client_id: int, request: Request) -> dict:
        import time

        from maaike.strategy_files import save_strategy_pdf
        from maaike.strategy_import import (
            apply_strategy_import,
            claim_pdf_import_job,
            complete_pdf_import_job,
            fail_pdf_import_job,
            pdf_digest,
            preview_strategy_pdf,
        )

        form = await request.form()
        upload = form.get("file")
        if upload is None:
            raise HTTPException(status_code=400, detail="Upload een PDF-bestand.")
        raw = await upload.read()
        filename = getattr(upload, "filename", "") or "strategie.pdf"
        if not raw or not raw.startswith(b"%PDF"):
            raise HTTPException(status_code=400, detail="Dit bestand is geen PDF. Kies een .pdf-bestand.")
        if len(raw) > 100_000_000:
            raise HTTPException(status_code=400, detail="Deze PDF is groter dan 100 MB.")
        simulate_requested = str(form.get("simulate") or "").strip().lower() in {"1", "true", "yes"}
        production = os.getenv("APP_ENV", "").strip().lower() == "production"
        simulate = simulate_requested and not production
        if os.getenv("MAAIKE_PDF_SIMULATE", "").strip().lower() in {"1", "true", "yes"} and not production:
            simulate = True
        digest = pdf_digest(raw)
        with transaction() as conn:
            _require_client(conn, client_id)
            claim = claim_pdf_import_job(conn, client_id, digest, filename)
        if claim["action"] == "ready":
            ready = dict(claim["preview"])
            ready["status"] = "ready"
            return ready
        if claim["action"] == "processing":
            return {"status": "processing", "sha256": digest}
        token = str(claim.get("token") or "")
        if simulate:
            delay_ms = int(os.getenv("MAAIKE_PDF_SIMULATE_DELAY_MS") or "0")
            if delay_ms > 0:
                time.sleep(min(delay_ms, 15000) / 1000)
        try:
            preview = preview_strategy_pdf(raw, filename=filename, simulate=simulate)
            with transaction() as conn:
                _require_client(conn, client_id)
                stored = save_strategy_pdf(conn, client_id, raw, filename=filename, status="active")
                preview["file_ref"] = stored["file_ref"]
                preview["filename"] = stored["filename"]
                preview["byte_size"] = stored["byte_size"]
                preview["status"] = "ready"
                owned = complete_pdf_import_job(conn, client_id, digest, token, preview)
                if owned:
                    from maaike.strategy import get_strategy, save_strategy

                    current = get_strategy(conn, client_id)
                    fields = dict(current.get("strategy_fields") or {})
                    fields["strategy_pdf_ref"] = stored["file_ref"]
                    fields["last_pdf_meta"] = {
                        "filename": stored["filename"],
                        "source_kind": "strategy_pdf",
                        "file_ref": stored["file_ref"],
                        "byte_size": stored["byte_size"],
                    }
                    save_strategy(
                        conn,
                        client_id,
                        account_info=current.get("account_info"),
                        start_answers=current.get("start_answers"),
                        strategy_fields=fields,
                        source_notes=current.get("source_notes"),
                        mark_complete=False,
                    )
                    apply_strategy_import(
                        conn,
                        client_id,
                        proposed=preview.get("proposed") or {},
                        preserve_manual=True,
                        stage_only=True,
                        source_kind=preview.get("source_kind") or "strategy_pdf",
                        filename=preview.get("filename") or filename,
                        file_ref=stored["file_ref"],
                    )
                    _safe_persist_push(conn)
            return preview
        except HTTPException:
            raise
        except ValueError as exc:
            with transaction() as conn:
                fail_pdf_import_job(conn, client_id, digest, token, str(exc))
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            with transaction() as conn:
                fail_pdf_import_job(conn, client_id, digest, token, "De PDF kon niet worden verwerkt.")
            raise HTTPException(status_code=500, detail="De PDF kon niet worden verwerkt.") from exc

    @app.post("/api/clients/{client_id}/strategy/pdf")
    async def upload_client_strategy_pdf(client_id: int, request: Request) -> dict:
        """Store or replace the private strategy PDF without altering saved strategy answers."""
        from maaike.strategy import get_strategy, save_strategy
        from maaike.strategy_files import save_strategy_pdf
        from maaike.strategy_import import strategy_overview

        form = await request.form()
        upload = form.get("file")
        if upload is None:
            raise HTTPException(status_code=400, detail="Upload een PDF-bestand.")
        raw = await upload.read()
        filename = getattr(upload, "filename", "") or "strategie.pdf"
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                stored = save_strategy_pdf(conn, client_id, raw, filename=filename, status="active")
                current = get_strategy(conn, client_id)
                fields = dict(current.get("strategy_fields") or {})
                fields["strategy_pdf_ref"] = stored["file_ref"]
                fields["last_pdf_meta"] = {
                    "filename": stored["filename"],
                    "source_kind": "strategy_pdf",
                    "file_ref": stored["file_ref"],
                    "byte_size": stored["byte_size"],
                }
                save_strategy(
                    conn,
                    client_id,
                    account_info=current.get("account_info"),
                    start_answers=current.get("start_answers"),
                    strategy_fields=fields,
                    source_notes=current.get("source_notes"),
                    mark_complete=False,
                )
                overview = strategy_overview(conn, client_id)
                if isinstance(overview, dict):
                    overview["persist"] = _safe_persist_push(conn)
                return overview
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/strategy/pdf")
    def read_client_strategy_pdf(
        client_id: int,
        disposition: str = "inline",
        ref: str = "",
    ) -> Response:
        """Stream private strategy PDF strictly scoped to ``client_id``."""
        from maaike.strategy_files import get_strategy_pdf

        disp = "attachment" if str(disposition or "").strip().lower() == "attachment" else "inline"
        with transaction() as conn:
            _require_client(conn, client_id)
            pdf = get_strategy_pdf(conn, client_id, file_ref=ref)
        if pdf is None:
            raise HTTPException(
                status_code=404,
                detail="Geen opgeslagen PDF voor deze klant. Voeg de PDF opnieuw toe.",
            )
        safe_ascii = re.sub(r'[^A-Za-z0-9._ -]+', "_", pdf["filename"]).strip() or "strategie.pdf"
        headers = {
            "Content-Disposition": (
                f"{disp}; filename=\"{safe_ascii}\"; filename*=UTF-8''{quote(pdf['filename'])}"
            ),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        }
        return Response(
            content=pdf["content"],
            media_type="application/pdf",
            headers=headers,
        )

    @app.post("/api/clients/{client_id}/strategy/import/apply")
    def strategy_import_apply(client_id: int, body: dict) -> dict:
        from maaike.strategy_import import apply_strategy_import, strategy_overview

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                proposed = (body or {}).get("proposed") or {}
                apply_strategy_import(
                    conn,
                    client_id,
                    proposed=proposed,
                    preserve_manual=bool((body or {}).get("preserve_manual", True)),
                    stage_only=bool((body or {}).get("stage_only", True)),
                    source_kind=str((body or {}).get("source_kind") or ""),
                    filename=str((body or {}).get("filename") or ""),
                    file_ref=str((body or {}).get("file_ref") or ""),
                )
                overview = strategy_overview(conn, client_id)
                if isinstance(overview, dict):
                    overview["persist"] = _safe_persist_push(conn)
                return overview
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/strategy/proposal/approve")
    def strategy_proposal_approve(client_id: int, body: dict | None = None) -> dict:
        from maaike.strategy_import import approve_strategy_proposal, strategy_overview

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                approve_strategy_proposal(
                    conn,
                    client_id,
                    edited_proposal=(body or {}).get("proposal"),
                )
                overview = strategy_overview(conn, client_id)
                if isinstance(overview, dict):
                    overview["persist"] = _safe_persist_push(conn)
                return overview
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/strategy/proposal/discard")
    def strategy_proposal_discard(client_id: int) -> dict:
        from maaike.strategy_import import discard_strategy_proposal, strategy_overview

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                discard_strategy_proposal(conn, client_id)
                overview = strategy_overview(conn, client_id)
                if isinstance(overview, dict):
                    overview["persist"] = _safe_persist_push(conn)
                return overview
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/figma-planning")
    def read_figma_planning(client_id: int) -> dict:
        from maaike.figma_planning import planning_overview

        with transaction() as conn:
            _require_client(conn, client_id)
            return planning_overview(conn, client_id)

    @app.put("/api/clients/{client_id}/figma-planning/connection")
    def put_figma_connection(client_id: int, body: dict) -> dict:
        from maaike.figma_planning import save_figma_connection

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                connection = save_figma_connection(
                    conn,
                    client_id,
                    file_key=str((body or {}).get("file_key") or ""),
                    file_name=str((body or {}).get("file_name") or ""),
                    source_url=str((body or {}).get("source_url") or ""),
                )
                return {"connection": connection, "persist": _safe_persist_push(conn)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/figma-planning/sync")
    def sync_figma_planning(client_id: int, body: dict | None = None) -> dict:
        """Sync planning items from Figma API when FIGMA_ACCESS_TOKEN is set."""
        from maaike.figma_planning import repair_classification_flags, sync_from_figma_api

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = sync_from_figma_api(conn, client_id)
                result["classification_repair"] = repair_classification_flags(conn, client_id)
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/figma-planning/repair-classifications")
    def repair_figma_classifications(client_id: int) -> dict:
        """Recompute usable flags from raw Figma fields. Does not change post links."""
        from maaike.figma_planning import repair_classification_flags

        with transaction() as conn:
            _require_client(conn, client_id)
            return repair_classification_flags(conn, client_id)

    @app.post("/api/clients/{client_id}/figma-planning/import-snapshot")
    def import_figma_snapshot(client_id: int, body: dict) -> dict:
        """Import items from metadata snapshots (MCP/XML) without writing to Figma."""
        from maaike.figma_planning import sync_from_metadata_files

        payload = body or {}
        pages = payload.get("pages") or []
        if not isinstance(pages, list) or not pages:
            raise HTTPException(status_code=400, detail="Geef pages=[{page_name,page_node_id,xml}] mee.")
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return sync_from_metadata_files(
                    conn,
                    client_id,
                    pages,
                    file_key=str(payload.get("file_key") or ""),
                    note=str(payload.get("note") or "Snapshot-import"),
                )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/figma-planning/auto-link")
    def figma_auto_link(client_id: int) -> dict:
        from maaike.figma_planning import auto_link_reliable_items

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = auto_link_reliable_items(conn, client_id)
                result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/figma-planning/items/{item_id}/suggestions")
    def figma_item_suggestions(client_id: int, item_id: int) -> dict:
        from maaike.figma_planning import suggest_post_matches

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return {"suggestions": suggest_post_matches(conn, client_id, item_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/figma-planning/items/{item_id}/preview-link")
    def figma_preview_link(client_id: int, item_id: int, body: dict) -> dict:
        from maaike.figma_planning import preview_link_to_post

        post_id = (body or {}).get("post_id")
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return preview_link_to_post(conn, client_id, item_id, int(post_id))
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/figma-planning/items/{item_id}/link")
    def figma_apply_link(client_id: int, item_id: int, body: dict) -> dict:
        from maaike.figma_planning import apply_link_to_post

        payload = body or {}
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = apply_link_to_post(
                    conn,
                    client_id,
                    item_id,
                    int(payload.get("post_id")),
                    confirm=bool(payload.get("confirm")),
                    accept_content_kind_mismatch=bool(
                        payload.get("accept_content_kind_mismatch")
                    ),
                )
                if isinstance(result, dict):
                    result["persist"] = _safe_persist_push(conn)
                return result
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clients/{client_id}/rating-settings")
    def read_rating_settings(client_id: int) -> dict:
        from maaike.rating import get_rating_settings

        with transaction() as conn:
            _require_client(conn, client_id)
            return get_rating_settings(conn, client_id)

    @app.put("/api/clients/{client_id}/rating-settings")
    def put_rating_settings(client_id: int, body: dict) -> dict:
        from maaike.rating import save_rating_settings

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = save_rating_settings(conn, client_id, body or {})
                if isinstance(result, dict):
                    result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/strategy/website-company")
    def read_website_company(client_id: int, body: dict) -> dict:
        """Read the client's website and fill company fields without locking manual edits."""
        from maaike.website_company import apply_website_company, run_website_company

        payload = body or {}
        refresh = bool(payload.get("refresh"))
        website = str(payload.get("website") or "")
        seen_website = payload.get("seen_website") if "seen_website" in payload else None

        def worker(normalized: str, refresh_flag: bool) -> dict:
            with transaction() as conn:
                _require_client(conn, client_id)
                result = apply_website_company(
                    conn,
                    client_id,
                    normalized,
                    refresh=refresh_flag,
                    seen_website=None if seen_website is None else str(seen_website),
                )
                if isinstance(result.get("strategy"), dict):
                    result["strategy"]["persist"] = _safe_persist_push(conn)
                return result

        try:
            return run_website_company(client_id, website, refresh, worker)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/clients/{client_id}/strategy")
    def put_strategy(client_id: int, body: dict) -> dict:
        from maaike.strategy import save_strategy
        from maaike.strategy_import import strategy_overview

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                save_strategy(
                    conn,
                    client_id,
                    account_info=(body or {}).get("account_info"),
                    start_answers=(body or {}).get("start_answers"),
                    strategy_fields=(body or {}).get("strategy_fields"),
                    source_notes=(body or {}).get("source_notes"),
                    mark_complete=bool((body or {}).get("mark_complete")),
                    clear_complete=bool((body or {}).get("clear_complete")),
                    provenance_updates=(body or {}).get("provenance_updates"),
                )
                result = strategy_overview(conn, client_id)
                if isinstance(result, dict):
                    result["persist"] = _safe_persist_push(conn)
                return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/clients/{client_id}/strategy/prefill-redrock")
    def prefill_strategy(client_id: int) -> dict:
        from maaike.strategy import prefill_red_rock_from_sources
        from maaike.strategy_import import strategy_overview

        imports_dir = Path(__file__).resolve().parents[1] / "data" / "imports" / "redrock"
        with transaction() as conn:
            _require_client(conn, client_id)
            prefill_red_rock_from_sources(conn, client_id, imports_dir)
            overview = strategy_overview(conn, client_id)
            if isinstance(overview, dict):
                overview["persist"] = _safe_persist_push(conn)
            return overview

    @app.get("/api/clients/{client_id}/targets")
    def read_targets(client_id: int) -> dict:
        from maaike.strategy import list_targets

        with transaction() as conn:
            _require_client(conn, client_id)
            return {"targets": list_targets(conn, client_id)}

    @app.post("/api/clients/{client_id}/targets")
    def post_target(client_id: int, body: dict) -> dict:
        from maaike.strategy import upsert_target

        with transaction() as conn:
            _require_client(conn, client_id)
            result = upsert_target(conn, client_id, body or {})
            if isinstance(result, dict):
                result["persist"] = _safe_persist_push(conn)
            return result

    @app.post("/api/clients/{client_id}/targets/{target_id}/measurements")
    def post_target_measurement(client_id: int, target_id: int, body: dict) -> dict:
        from maaike.strategy import add_target_measurement

        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                return add_target_measurement(conn, client_id, target_id, body or {})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=400, detail="Meetwaarde ontbreekt.") from exc

    @app.get("/api/clients/{client_id}/meta")
    def read_meta(client_id: int, request: Request) -> dict:
        session_id, cookie = _session(request)
        with transaction() as conn:
            client = _require_client(conn, client_id)
            from maaike.repository import meta_access

            access = meta_access(conn, client)
        pending = pending_for(session_id, client_id)
        payload = _attach_meta_admin(_meta_out(client, settings, access), request)
        payload["pages"] = pages_public(pending) if pending is not None else None
        response = JSONResponse(payload)
        if cookie:
            _set_cookie(response, cookie, settings)
        return response

    @app.post("/api/clients/{client_id}/meta/start")
    def start_meta(client_id: int, request: Request, body: StartMetaBody = StartMetaBody()) -> JSONResponse:
        session_id, cookie = _session(request)
        popup = bool(body.popup)
        with transaction() as conn:
            client = _require_client(conn, client_id)
        info = readiness(settings.oauth_redirect_uri)
        if not info.ready or not info.redirect_uri:
            raise HTTPException(
                status_code=400,
                detail="Meta-login is nog niet ingesteld. Controleer de configuratie.",
            )
        state = arm_login(session_id, client.client_id, info.redirect_uri, popup=popup)
        try:
            login_url = build_login_url(redirect_uri=info.redirect_uri, state=state)
        except MetaConnectError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        response = JSONResponse(
            {
                "login_url": login_url,
                "popup": popup,
                "message": (
                    "Log in bij Meta in het venster dat opent. "
                    "De status wordt Gekoppeld pas nadat je een pagina kiest en de controle slaagt."
                ),
            }
        )
        if cookie:
            _set_cookie(response, cookie, settings)
        return response

    @app.post("/api/clients/{client_id}/meta/confirm")
    def confirm_meta(client_id: int, body: ConfirmBody, request: Request) -> JSONResponse:
        session_id, cookie = _session(request)
        pending = pending_for(session_id, client_id)
        if pending is None:
            raise HTTPException(
                status_code=400,
                detail="Deze Meta-login hoort niet bij deze sessie. Start de koppeling opnieuw.",
            )
        option = selectable_page(pending, body.page_index)
        if option is None:
            raise HTTPException(status_code=400, detail="Kies een Facebookpagina met een professioneel Instagram-account.")
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                page_name = confirm_selected_page(conn, client_id, pending, option)
                from maaike.token_vault import push_token_vault, vault_failure_message, vault_is_durable

                vault = push_token_vault(conn)
                if not vault_is_durable(vault):
                    raise MetaConnectError(vault_failure_message(vault))
        except MetaConnectError as exc:
            clear_pending(session_id)
            _remember_failure(client_id, exc, replace_verified=False)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ClientInputError as exc:
            clear_pending(session_id)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        clear_pending(session_id)
        response = JSONResponse(
            {
                "message": f"Gekoppeld met {page_name}. De toegang is versleuteld opgeslagen.",
                "connected": True,
                "token_vault": "stored" if vault.get("pushed") else "unchanged",
            }
        )
        if cookie:
            _set_cookie(response, cookie, settings)
        return response

    @app.post("/api/clients/{client_id}/meta/cancel")
    def cancel_meta(client_id: int, request: Request) -> dict:
        session_id, _cookie = _session(request)
        if pending_for(session_id, client_id) is not None:
            clear_pending(session_id)
        return {"cancelled": True}

    @app.post("/api/clients/{client_id}/meta/disconnect")
    def disconnect_meta(client_id: int, request: Request) -> dict:
        """Remove Meta access for this client. Does not delete the client or its content."""
        session_id, _cookie = _session(request)
        if pending_for(session_id, client_id) is not None:
            clear_pending(session_id)
        try:
            with transaction() as conn:
                client = _require_client(conn, client_id)
                before = disconnect_meta_link(conn, client_id)
                persist = _safe_persist_push(conn)
        except ClientInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        account = before.get("page_name") or "Facebook/Instagram"
        if before.get("ig_username"):
            account = f"{account} (@{before['ig_username']})"
        return {
            "disconnected": True,
            "message": (
                f"Disconnected Meta for this client only ({account}). "
                "Opgeslagen berichten, strategie, legenda's en rapporten zijn behouden."
            ),
            "client_id": client_id,
            "client_name": client.name,
            "persist": persist,
        }

    @app.post("/api/clients/{client_id}/meta/recheck")
    def recheck_meta(client_id: int) -> dict:
        try:
            with transaction() as conn:
                _require_client(conn, client_id)
                page_name = recheck_stored_link(conn, client_id)
        except MetaConnectError as exc:
            _remember_failure(client_id, exc, replace_verified=True)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"message": f"Koppeling gecontroleerd voor {page_name}."}

    @app.get("/api/meta/callback")
    def meta_callback(request: Request):
        settings_now: WebSettings = request.app.state.settings
        # Do not mint a new session here: a fresh empty id would break state lookup.
        cookie_sid = read_session_id(request.cookies.get(COOKIE_NAME), settings_now.session_secret)
        error = request.query_params.get("error") or ""
        state = request.query_params.get("state") or ""
        if error:
            popup = take_popup_flag(cookie_sid) or popup_for_state(state)
            return _front_redirect(
                settings_now,
                None,
                "Meta-login is geannuleerd of geweigerd.",
                popup=popup,
            )
        code = request.query_params.get("code") or ""
        try:
            client_id, redirect_uri, popup, bind_sid = take_callback(cookie_sid, state)
        except MetaConnectError as exc:
            popup = take_popup_flag(cookie_sid) or popup_for_state(state)
            return _front_redirect(settings_now, None, str(exc), popup=popup)
        try:
            pending = collect_pages(code=code, redirect_uri=redirect_uri)
        except MetaConnectError as exc:
            _remember_failure(client_id, exc, replace_verified=False)
            response = _front_redirect(settings_now, client_id, str(exc), popup=popup)
            _set_cookie(response, cookie_value(bind_sid, settings_now.session_secret), settings_now)
            return response
        store_pending(bind_sid, client_id, pending)
        response = _front_redirect(settings_now, client_id, None, popup=popup)
        # Re-attach the armed session so confirm works even when Meta omitted the cookie.
        _set_cookie(response, cookie_value(bind_sid, settings_now.session_secret), settings_now)
        return response

    # Production: serve the Vite build from the same webservice (same-origin API).
    if _FRONTEND_DIST.is_dir():
        assets_dir = _FRONTEND_DIST / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        def _spa_index_response() -> FileResponse:
            # Never cache the shell HTML: a stale index.html keeps an old asset hash and
            # makes editors see a viewer-like menu without Instellingen / rolbadge.
            return FileResponse(
                _FRONTEND_DIST / "index.html",
                headers={"Cache-Control": "no-store, max-age=0, must-revalidate"},
            )

        @app.get("/")
        def spa_index() -> FileResponse:
            return _spa_index_response()

        @app.get("/{full_path:path}")
        def spa_fallback(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Niet gevonden.")
            candidate = (_FRONTEND_DIST / full_path).resolve()
            try:
                candidate.relative_to(_FRONTEND_DIST.resolve())
            except ValueError as exc:
                raise HTTPException(status_code=404, detail="Niet gevonden.") from exc
            if candidate.is_file():
                return FileResponse(candidate)
            return _spa_index_response()

    return app


async def _resolve_excel_upload(client_id: int, file: UploadFile | None) -> Path:
    imports_dir = Path(__file__).resolve().parents[1] / "data" / "imports" / "redrock"
    imports_dir.mkdir(parents=True, exist_ok=True)
    default = imports_dir / "RRO_Social_strategie_overzicht_2026.xlsx"
    if file is None or not file.filename:
        if not default.exists() or default.stat().st_size < 1000:
            raise HTTPException(
                status_code=400,
                detail="Geen Excel-upload en geen lokaal bestand RRO_Social_strategie_overzicht_2026.xlsx gevonden.",
            )
        return default
    dest = imports_dir / f"upload-client-{client_id}-{file.filename}"
    dest.write_bytes(await file.read())
    return dest


def _posts_payload(client_id: int) -> dict:
    from maaike.feed import feed_card
    from maaike.filter_posts import build_channel_status
    from maaike.rating import get_rating_settings, rate_posts
    from maaike.thumbnails import cover_api_path

    with transaction() as conn:
        client = _require_client(conn, client_id)
        posts = list_posts(conn, client_id)
        moment = latest_sync_at(conn, client_id)
        channel_status = build_channel_status(conn, client, posts=posts)
        legend = _legend_out(conn, client_id)
        rating_settings = get_rating_settings(conn, client_id)
        latest_feedback: dict[int, dict] = {}
        try:
            from maaike.claude_analysis import ensure_analysis_tables

            ensure_analysis_tables(conn)
            for row in conn.execute(
                """
                SELECT id, post_id, provider, model, prompt_version, status,
                       insight_text, action_text, rating_text, finished_at
                FROM post_ai_analyses
                WHERE client_id = ?
                  AND status IN ('completed', 'mock_completed')
                ORDER BY id DESC
                """,
                (client_id,),
            ):
                pid = int(row["post_id"])
                if pid in latest_feedback:
                    continue
                latest_feedback[pid] = {
                    "id": int(row["id"]),
                    "provider": row["provider"],
                    "model": row["model"],
                    "prompt_version": row["prompt_version"],
                    "status": row["status"],
                    "insight_text": row["insight_text"] or "",
                    "action_text": row["action_text"] or "",
                    "rating_text": row["rating_text"] or "",
                    "finished_at": row["finished_at"],
                }
        except Exception:
            latest_feedback = {}
        from maaike.repository import meta_access

        access = meta_access(conn, client)
    connected = bool(access["own_posts"])
    if client.last_fetch_detail:
        fetch_message = client.last_fetch_detail
    elif connected:
        fetch_message = "Koppeling gecontroleerd. Berichten ophalen laadt alleen berichten van deze klant."
    else:
        fetch_message = "Berichten ophalen blijft dicht tot deze klant is gekoppeld en gecontroleerd."

    ratings = rate_posts(posts, rating_settings)
    rated_posts = []
    for post in posts:
        formula = ratings[post.post_id]
        cells = overview_record(post)
        if rating_settings.get("active") and formula.get("label"):
            cells = dict(cells)
            cells["Beoordeling"] = formula["label"]
        card = feed_card(post, formula_rating=formula, client_id=client_id)
        has_media = bool((post.media_urls or "").strip())
        rated_posts.append(
            {
                **card,
                "id": post.post_id,
                "format_id": post.format_id,
                "pillar_id": post.pillar_id,
                "hook": post.hook,
                "missing_classification": {
                    "format": post.format_id is None,
                    "pillar": post.pillar_id is None,
                    "hook": not bool((post.hook or "").strip()),
                    "any": post.format_id is None
                    or post.pillar_id is None
                    or not bool((post.hook or "").strip()),
                },
                "formula_rating": formula,
                "figma_url": getattr(post, "figma_url", None) or "",
                "cover_url": card.get("cover_url")
                or (cover_api_path(client_id, post.post_id) if has_media else None),
                "cells": cells,
                "latest_feedback": latest_feedback.get(post.post_id),
            }
        )
    return {
        "client_id": client_id,
        "client_name": client.name,
        "synced_at": format_sync_moment(moment),
        "channel_status": channel_status,
        "columns": list(OVERVIEW_COLUMNS),
        "column_labels": dict(COLUMN_LABELS),
        "unset_label": UNSET_LABEL,
        "rating_pending": RATING_PENDING,
        "fetch_available": connected,
        "access": {
            "own_posts": access["own_posts"],
            "insights": access["insights"],
            "competitors": access["competitors"],
            "can_refresh_from_stored_login": access["can_refresh_from_stored_login"],
            "expired": access["expired"],
            "reconnect_required": access["reconnect_required"],
            "status_label": access["status_label"],
        },
        "fetch_status": client.last_fetch_status,
        "fetch_message": fetch_message,
        "empty_message": (
            f"Nog geen berichten voor {client.name}. "
            "Er zijn geen voorbeeldbberichten toegevoegd. "
            "Berichten ophalen is pas beschikbaar nadat de Meta-koppeling van deze klant is gecontroleerd."
        ),
        "rating_settings": {
            "active": rating_settings.get("active"),
            "profile_name": rating_settings.get("profile_name"),
            "is_provisional": rating_settings.get("is_provisional"),
            "ready_to_activate": rating_settings.get("ready_to_activate"),
            "activation_blockers": rating_settings.get("activation_blockers"),
            "comparison_disclaimer": rating_settings.get("comparison_disclaimer"),
        },
        "formats": legend["formats"],
        "pillars": legend["pillars"],
        "hooks": legend["hooks"],
        "posts": rated_posts,
    }


def _session(request: Request) -> tuple[str, str | None]:
    settings: WebSettings = request.app.state.settings
    cookie = request.cookies.get(COOKIE_NAME)
    return ensure_session(cookie, settings.session_secret)


def _set_cookie(response: Response, value: str, settings: WebSettings) -> None:
    response.set_cookie(
        COOKIE_NAME,
        value,
        max_age=_COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.backend_url.startswith("https://"),
        path="/",
    )


def _front_redirect(
    settings: WebSettings,
    client_id: int | None,
    error: str | None,
    *,
    popup: bool = False,
) -> RedirectResponse:
    query = "page=client_setup&step=1"
    if client_id is not None:
        query += f"&client={client_id}"
    if error:
        query += f"&meta_error={quote(error)}"
    else:
        query += "&meta=choose"
    if popup:
        query += "&popup=1"
    return RedirectResponse(url=f"{settings.frontend_url}/?{query}", status_code=302)


def _remember_failure(client_id: int, exc: MetaConnectError, *, replace_verified: bool) -> None:
    try:
        with transaction() as conn:
            record_failed_attempt(conn, client_id, exc, replace_verified=replace_verified)
    except ClientInputError:
        return


def _require_client(conn, client_id: int) -> Client:
    client = get_client(conn, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="Deze klant staat niet in de lijst.")
    return client


def _add_legend(client_id: int, kind: str, body: LegendBody) -> dict:
    try:
        with transaction() as conn:
            _require_client(conn, client_id)
            url = body.example_url or ""
            if kind == "format":
                add_format(conn, client_id, body.name, body.explanation, example_url=url)
            elif kind == "pillar":
                add_pillar(conn, client_id, body.name, body.explanation, example_url=url)
            elif kind == "hook":
                add_hook(conn, client_id, body.name, body.explanation, example_url=url)
            else:
                raise HTTPException(status_code=400, detail="Onbekend legendatype.")
            payload = _legend_out(conn, client_id)
    except (LegendInputError, ClientInputError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return payload


def _update_legend(client_id: int, kind: str, item_id: int, body: LegendBody) -> dict:
    try:
        with transaction() as conn:
            _require_client(conn, client_id)
            url = body.example_url or ""
            if kind == "format":
                update_format(conn, client_id, item_id, body.name, body.explanation, example_url=url)
            elif kind == "pillar":
                update_pillar(conn, client_id, item_id, body.name, body.explanation, example_url=url)
            elif kind == "hook":
                update_hook(conn, client_id, item_id, body.name, body.explanation, example_url=url)
            else:
                raise HTTPException(status_code=400, detail="Onbekend legendatype.")
            payload = _legend_out(conn, client_id)
    except (LegendInputError, ClientInputError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return payload


def _legend_out(conn, client_id: int) -> dict:
    return {
        "formats": [_legend_item(item) for item in list_formats(conn, client_id)],
        "pillars": [_legend_item(item) for item in list_pillars(conn, client_id)],
        "hooks": [_legend_item(item) for item in list_hooks(conn, client_id)],
    }


def _legend_item(item) -> dict:
    return {
        "id": item.item_id,
        "name": item.name,
        "explanation": item.explanation,
        "example_url": getattr(item, "example_url", None) or "",
    }


def _is_connected(client: Client) -> bool:
    return is_verified_link(client)


def _client_out(client: Client, conn=None) -> dict:
    access = None
    if conn is not None:
        from maaike.repository import meta_access

        access = meta_access(conn, client)
    connected = bool(access["own_posts"]) if access else _is_connected(client)
    detail = None if connected else client.meta_status_detail
    expires_raw = client.meta_token_expires_at if (access["own_posts"] if access else connected) else client.meta_token_expires_at
    expires = format_sync_moment(expires_raw) if expires_raw else None
    return {
        "id": client.client_id,
        "name": client.name,
        "status_label": access["status_label"] if access else connection_label(client),
        "connected": connected,
        "status_detail": detail,
        "expires_label": expires,
        "meta_status": client.meta_status,
        "page_name": client.meta_page_name,
        "ig_username": client.meta_ig_username,
        "access": {
            "own_posts": access["own_posts"],
            "insights": access["insights"],
            "competitors": access["competitors"],
            "can_refresh_from_stored_login": access["can_refresh_from_stored_login"],
            "expired": access["expired"],
            "reconnect_required": access["reconnect_required"],
        }
        if access
        else None,
    }


def _meta_out(client: Client, settings: WebSettings, access: dict | None = None) -> dict:
    info = readiness(settings.oauth_redirect_uri)
    connected = bool(access["own_posts"]) if access else is_verified_link(client)
    user_notes: list[str] = []
    if not info.ready:
        user_notes.append(
            "Meta-login is nog niet klaar. Controleer de app-instellingen."
        )
    elif connected:
        user_notes.append("Je kunt de koppeling controleren of opnieuw koppelen.")
    else:
        user_notes.append(
            "Log in bij Meta en kies de Facebook-pagina met het professionele Instagram-account van deze klant."
        )
        if client.meta_status in {"revoked", "expired", "error"} and (
            client.meta_page_name or client.meta_ig_username
        ):
            last = client.meta_page_name or ""
            if client.meta_ig_username:
                last = f"{last} (@{client.meta_ig_username})".strip() if last else f"@{client.meta_ig_username}"
            user_notes.insert(
                0,
                f"Laatst gekoppeld account: {last}. De toegang is niet meer geldig — koppel opnieuw.",
            )
    base = _client_out(client)
    if access:
        base["connected"] = bool(access["own_posts"])
        base["status_label"] = access["status_label"]
        base["access"] = {
            "own_posts": access["own_posts"],
            "insights": access["insights"],
            "competitors": access["competitors"],
            "can_refresh_from_stored_login": access["can_refresh_from_stored_login"],
            "expired": access["expired"],
            "reconnect_required": access["reconnect_required"],
        }
    base.update(
        {
            "ready": info.ready,
            "missing": [
                "Meta-login is nog niet ingesteld."
            ]
            if info.missing
            else [],
            "notes": user_notes,
            "reconnect_label": (
                "Toegang herstellen"
                if access and access.get("can_refresh_from_stored_login")
                else "Opnieuw koppelen"
                if (access and access.get("reconnect_required")) or connected
                else "Facebook en Instagram koppelen"
            ),
            "page_name": client.meta_page_name,
            "ig_username": client.meta_ig_username,
        }
    )
    return base


def _attach_meta_admin(payload: dict, request: Request | None = None) -> dict:
    """Add technical Meta notes for everyone who can open the app."""
    if request is None:
        return payload
    settings = load_settings()
    info = readiness(settings.oauth_redirect_uri)
    admin_notes = [
        "Tokens blijven server-side in de lokale database en worden niet getoond.",
        "Die database is niet versleuteld. Host dit dashboard niet op de huidige TAOL-service.",
    ]
    if info.ready and info.uses_configuration:
        admin_notes.insert(0, "Login gebruikt de geconfigureerde Meta-loginconfiguratie.")
    elif info.ready:
        scopes = ", ".join(LOGIN_SCOPES)
        admin_notes.insert(
            0,
            "MAAIKE_META_LOGIN_CONFIG_ID is niet gezet. De knop vraagt deze rechten direct aan: "
            f"{scopes}.",
        )
    payload["admin"] = {
        "redirect_uri": info.redirect_uri,
        "meta_app_id": _public_meta_app_id(),
        "notes": admin_notes,
        "missing_raw": list(info.missing),
    }
    return payload


def _public_meta_app_id() -> str | None:
    """Return the configured Meta App ID when set. Never returns the app secret."""
    from maaike.meta_connect import _credential

    return _credential("MAAIKE_META_APP_ID")


app = create_app()
