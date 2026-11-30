# backend/server.py
from __future__ import annotations

import os

from dotenv import load_dotenv
load_dotenv()

import asyncio
import base64
import difflib
import json
import re
import secrets
import subprocess
import time
import unicodedata
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, cast

import httpx
import sentry_sdk
from bson import ObjectId
from bson.decimal128 import Decimal128
from pymongo.errors import DuplicateKeyError
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, Field, ValidationError
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from backend.alerts import (
    AlertDependencies,
    check_daily_expiry_alert,
    check_inactivity_and_notify,
    check_recalls_and_notify,
    check_weekly_expiry_summary,
    fetch_recent_recalls,
    seed_default_user,
    send_expo_push,
)
from backend.app_core import logger, redirect_html, serialize_mongo, utc_now
from backend.auth_utils import create_token, get_current_user, hash_password, http_bearer, validate_password, verify_password
from backend.models import (
    AccountDeletionBody,
    AccountDeletionResponse,
    BillingEntitlementsResponse,
    BillingFeatureAccess,
    BillingFeatureUsage,
    BillingRestoreResponse,
    BillingUsageResponse,
    BillingVerifyRequest,
    AlertPreferences,
    AlertPreferencesUpdate,
    DebugLogsUploadBody,
    DebugLogsUploadResponse,
    CrashReportBody,
    CrashReportResponse,
    HouseholdCreate,
    HouseholdInviteResponse,
    HouseholdJoinRequest,
    HouseholdResponse,
    GmailAuthUrlResponse,
    GmailConnectRequest,
    GmailConnectionStatusResponse,
    EmailImportAddressResponse,
    ForgotPasswordBody,
    ProductBase,
    ProductLookupResponse,
    PriorityRefreshBody,
    PriorityRefreshResponse,
    RecallsRefreshResponse,
    PushTokenBody,
    RecipeCatalogResponse,
    RecipeSuggestionGroupsResponse,
    RegisterResponse,
    ResendVerificationBody,
    ResetPasswordBody,
    ShelfLife,
    StatsResponse,
    StockItem,
    StockItemCreate,
    StockItemUpdate,
    TokenResponse,
    UserCreate,
    UserLogin,
    UserResponse,
    VerifyEmailBody,
)
from backend.mongo_settings import mongo_client_kwargs
from backend.ingredient_keys import ingredient_key, stock_item_keys
from backend.admin_pages import ADMIN_DASHBOARD_HTML, ADMIN_RECIPES_HTML, ADMIN_TICKETS_HTML
from backend.legal_pages import ACCOUNT_DELETION_HTML, PRIVACY_POLICY_HTML
from backend.entitlements import (
    FEATURE_AI,
    FEATURE_OCR,
    FEATURE_PREDICTIONS,
    FEATURE_STATS_ADVANCED,
    PREMIUM_PLAN,
    PREMIUM_PRODUCT_ID,
    build_entitlements_snapshot,
    check_access_or_raise,
    consume_quota_or_raise,
    feature_policy,
    refund_quota,
    resolve_plan,
)
from backend.google_play_billing import (
    SubscriptionAction,
    VerificationOutcome,
    action_for_notification,
    classify_verification_status,
    is_payment_received,
    may_grant_without_verification,
    rtdn_request_is_authorized,
)
from backend.household_service import (
    MAX_HOUSEHOLD_MEMBERS,
    decode_invite_token,
    generate_invite_token,
    household_response,
    resolve_billing_user_doc,
)
from backend import gmail_oauth_service
from backend import email_import_service
from backend.ocr_service import SHELF_BY_CATEGORY, OcrApiError, ocr_receipt, parse_email_receipt_text
from backend.food_defaults_service import resolve_food_defaults
from backend.priority_refresh import build_priority_refresh_state
from backend.observability import (
    build_activation_funnel,
    build_crash_reports_overview,
    build_email_import_overview,
    build_premium_verification_overview,
    build_operational_overview,
    build_monitoring_kpis,
    extract_user_id_from_auth_header,
    log_api_request,
    resolve_plan_type_at_time,
    summarize_api_metrics,
    summarize_services_usage,
    track_business_event,
    track_service_usage,
)
from backend.admin_service_control import build_cost_recommendations, build_services_status, build_usage_metrics
from backend.service_limits import build_external_services_quota_snapshot
from backend.product_catalog import (
    infer_food_category,
    infer_shelf_life,
    lookup_product_openfoodfacts,
    search_openfoodfacts_by_name,
)
from backend.recipes_service import (
    _FRIGO_CATS,
    _PLACARD_CATS,
    load_local_recipes,
    get_recipes_catalog,
    get_recipe_catalog_debug_info,
    fr_to_en_ingredient,
    recipe_match_to_grouped_suggestion,
    resolve_suggestion_style,
    suggest_recipe_groups_from_catalog,
    suggest_recipes_from_catalog,
)
from backend.test_mode import (
    build_seed_stock,
    clone_fixtures,
    ensure_external_allowed,
    external_services_disabled,
    is_test_env,
    mock_ai_enabled,
    mock_billing_enabled,
    mock_emails_enabled,
    mock_ocr_enabled,
    mock_openfoodfacts_enabled,
    mock_push_enabled,
)

MONGO_URL = os.getenv("MONGO_URL")
if not MONGO_URL:
    raise RuntimeError("MONGO_URL is required. Set it in Render > Environment Variables.")

DB_NAME = os.getenv("DB_NAME", "keepeat_db")
client = AsyncIOMotorClient(MONGO_URL, **mongo_client_kwargs(os.environ))
db = client[DB_NAME]
stock_col = db["stock"]
users_col = db["users"]
user_alerts_col = db["user_alerts"]
app_state_col = db["app_state"]
products_cache_col = db["products_cache"]
community_recipes_col = db["community_recipes"]
recipes_col = db["recipes"]
recipe_gap_requests_col = db["recipe_gap_requests"]
api_request_logs_col = db["api_request_logs"]
business_events_col = db["business_events"]
service_usage_logs_col = db["service_usage_logs"]
daily_metrics_col = db["daily_metrics"]
receipt_tickets_col = db["receipt_tickets"]
ocr_normalizations_col = db["ocr_normalizations"]
crash_reports_col = db["crash_reports"]
households_col = db["households"]
food_defaults_col = db["food_defaults"]

_BACKEND_URL = os.getenv("BACKEND_URL", "https://keepeat-backend.onrender.com")
_GOOGLE_ANDROID_PACKAGE = os.getenv("GOOGLE_ANDROID_PACKAGE", "com.fesperiquette.keepeat")
# Durée de conservation d'un ticket de caisse signalé pour assistance (BUG-069).
_RECEIPT_TICKET_RETENTION_DAYS = int(os.getenv("RECEIPT_TICKET_RETENTION_DAYS", "90") or "90")
APP_STARTED_AT = utc_now()
TEST_FIXTURES = clone_fixtures()


def _parse_admin_emails(raw: str | None) -> set[str]:
    if not raw:
        return set()
    normalized = raw.replace(";", ",")
    emails: set[str] = set()
    for item in normalized.split(","):
        token = item.strip().lower()
        if not token or "@" not in token:
            continue
        emails.add(token)
    return emails


_ADMIN_EMAILS = _parse_admin_emails(os.getenv("ADMIN_EMAILS"))

# Hash factice utilisé dans le login pour garantir un temps de réponse constant
# même quand l'email n'existe pas (prévention d'oracle timing)
_DUMMY_HASH = hash_password("_keepeat_timing_sentinel_xK9mP2qR7vL3nZ5j")


def _resolve_backend_commit() -> str:
    for key in ("RENDER_GIT_COMMIT", "GIT_COMMIT_SHA", "COMMIT_SHA", "SOURCE_VERSION"):
        value = os.getenv(key, "").strip()
        if value:
            return value
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=os.path.dirname(__file__),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.5,
        ).strip()
        if commit:
            return commit
    except Exception:
        pass
    return "unavailable"


def _resolve_backend_version() -> str:
    for key in ("APP_VERSION", "RENDER_SERVICE_VERSION", "RELEASE_VERSION"):
        value = os.getenv(key, "").strip()
        if value:
            return value
    return "1.0.0"


_BACKEND_VERSION = _resolve_backend_version()
_BACKEND_COMMIT = _resolve_backend_commit()

# Crash reporting (Sentry) — désactivé tant que SENTRY_DSN n'est pas configuré
# (aucun compte Sentry n'existe pour ce projet à ce jour). L'import est
# inconditionnel (le paquet est une dépendance normale, cf. requirements.txt) ;
# seul .init() est conditionnel, donc ce bloc est un no-op total sans DSN.
# sentry_sdk détecte et instrumente automatiquement Starlette/FastAPI dès que
# ces paquets sont installés — aucune intégration à déclarer manuellement.
_SENTRY_DSN = os.getenv("SENTRY_DSN", "").strip()
if _SENTRY_DSN:
    sentry_sdk.init(
        dsn=_SENTRY_DSN,
        environment=os.getenv("APP_ENV", os.getenv("ENV", "unknown")),
        release=_BACKEND_COMMIT,
        traces_sample_rate=0.0,  # erreurs uniquement, pas de tracing de perf (quota gratuit)
    )
    logger.info("Sentry activé (environment=%s, release=%s)", os.getenv("APP_ENV", os.getenv("ENV", "unknown")), _BACKEND_COMMIT)
else:
    logger.info("Sentry désactivé (SENTRY_DSN absent)")


def _normalize_build_meta(value: Any, default: str = "unknown") -> str:
    if value is None:
        return default
    token = str(value).strip()
    return token or default


def _extract_render_deploy_meta(payload: Any) -> dict[str, str] | None:
    if not isinstance(payload, dict):
        return None
    deploy_id = _normalize_build_meta(payload.get("id"))
    status = _normalize_build_meta(payload.get("status"), default="").lower()
    commit_raw = payload.get("commit")
    commit = "unknown"
    if isinstance(commit_raw, str):
        commit = _normalize_build_meta(commit_raw)
    elif isinstance(commit_raw, dict):
        commit = _normalize_build_meta(
            commit_raw.get("id")
            or commit_raw.get("sha")
            or commit_raw.get("commit")
            or commit_raw.get("commitId")
        )
    commit = _normalize_build_meta(payload.get("commitId") or payload.get("commitSha") or commit)
    created_at = _normalize_build_meta(payload.get("createdAt") or payload.get("created_at"))
    updated_at = _normalize_build_meta(payload.get("updatedAt") or payload.get("updated_at"))
    finished_at = _normalize_build_meta(payload.get("finishedAt") or payload.get("finished_at"))
    if deploy_id == "unknown" and commit == "unknown":
        return None
    return {
        "deploy_id": deploy_id,
        "commit": commit,
        "status": status or "unknown",
        "build_time": finished_at if finished_at != "unknown" else updated_at,
        "created_at": created_at,
        "updated_at": updated_at,
        "finished_at": finished_at,
    }


def _pick_latest_successful_render_deploy(items: Any) -> dict[str, str] | None:
    if not isinstance(items, list):
        return None
    preferred_statuses = {"live", "succeeded", "success", "update_success", "build_succeeded"}
    excluded_status_tokens = ("fail", "error", "cancel", "aborted")
    first_candidate: dict[str, str] | None = None
    for item in items:
        deploy = _extract_render_deploy_meta(item)
        if not deploy:
            continue
        if first_candidate is None:
            first_candidate = deploy
        status = deploy.get("status", "")
        if status in preferred_statuses:
            return deploy
        if any(token in status for token in excluded_status_tokens):
            continue
        if deploy.get("finished_at") != "unknown":
            return deploy
    return first_candidate


async def _fetch_render_latest_deploy(service_id: str, api_key: str) -> dict[str, str] | None:
    endpoint = f"https://api.render.com/v1/services/{service_id}/deploys"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    try:
        timeout = httpx.Timeout(6.0, connect=2.0)
        async with httpx.AsyncClient(timeout=timeout) as http:
            response = await http.get(endpoint, headers=headers, params={"limit": 20})
            response.raise_for_status()
            deploys = response.json()
    except Exception as exc:
        logger.warning("frontend_deployment render api unavailable service=%s (%s)", service_id, exc.__class__.__name__)
        return None
    return _pick_latest_successful_render_deploy(deploys)


async def _fetch_render_service_public_url(service_id: str, api_key: str) -> str:
    endpoint = f"https://api.render.com/v1/services/{service_id}"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    try:
        timeout = httpx.Timeout(6.0, connect=2.0)
        async with httpx.AsyncClient(timeout=timeout) as http:
            response = await http.get(endpoint, headers=headers)
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:
        logger.warning("frontend_deployment render service url unavailable service=%s (%s)", service_id, exc.__class__.__name__)
        return ""
    if not isinstance(payload, dict):
        return ""
    candidates = [
        payload.get("url"),
        (payload.get("serviceDetails") or {}).get("url") if isinstance(payload.get("serviceDetails"), dict) else None,
    ]
    service_obj = payload.get("service")
    if isinstance(service_obj, dict):
        candidates.extend(
            [
                service_obj.get("url"),
                (service_obj.get("serviceDetails") or {}).get("url")
                if isinstance(service_obj.get("serviceDetails"), dict)
                else None,
            ]
        )
    for candidate in candidates:
        url = _normalize_build_meta(candidate, default="")
        if url:
            return url
    return ""


def _resolve_frontend_build_info_url() -> str:
    explicit_url = _normalize_build_meta(os.getenv("FRONTEND_BUILD_INFO_URL"), default="")
    if explicit_url:
        return explicit_url
    base_url = _normalize_build_meta(
        os.getenv("FRONTEND_PUBLIC_URL") or os.getenv("FRONTEND_URL"),
        default="",
    )
    if not base_url:
        return ""
    return f"{base_url.rstrip('/')}/build-info.json"


def _extract_frontend_build_info(payload: Any) -> dict[str, str] | None:
    if not isinstance(payload, dict):
        return None
    commit = _normalize_build_meta(payload.get("commit"))
    build_time = _normalize_build_meta(payload.get("build_time") or payload.get("built_at"))
    version = _normalize_build_meta(payload.get("version"))
    if commit == "unknown" and build_time == "unknown" and version == "unknown":
        return None
    return {
        "commit": commit,
        "build_time": build_time,
        "version": version,
    }


async def _fetch_frontend_build_info(render_service_id: str = "", render_api_key: str = "") -> dict[str, str] | None:
    build_info_url = _resolve_frontend_build_info_url()
    if not build_info_url and render_service_id and render_api_key:
        service_url = await _fetch_render_service_public_url(render_service_id, render_api_key)
        if service_url:
            build_info_url = f"{service_url.rstrip('/')}/build-info.json"
    if not build_info_url:
        return None
    try:
        timeout = httpx.Timeout(5.0, connect=2.0)
        async with httpx.AsyncClient(timeout=timeout) as http:
            response = await http.get(build_info_url, headers={"Accept": "application/json"})
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:
        logger.warning("frontend_deployment build metadata unavailable (%s)", exc.__class__.__name__)
        return None
    return _extract_frontend_build_info(payload)


async def _build_frontend_deployment_meta() -> dict[str, Any]:
    render_api_key = _normalize_build_meta(os.getenv("RENDER_API_KEY"), default="")
    render_service_id = _normalize_build_meta(
        os.getenv("FRONTEND_RENDER_SERVICE_ID")
        or os.getenv("FRONTEND_DEPLOYED_SERVICE_ID")
        or os.getenv("RENDER_SERVICE_ID"),
        default="",
    )
    frontend_build_info = await _fetch_frontend_build_info(render_service_id=render_service_id, render_api_key=render_api_key)
    current_commit = _normalize_build_meta(
        (frontend_build_info or {}).get("commit")
        or os.getenv("FRONTEND_DEPLOYED_COMMIT")
        or os.getenv("EXPO_PUBLIC_APP_COMMIT")
        or os.getenv("FRONTEND_CURRENT_COMMIT")
    )
    current_version = _normalize_build_meta(
        (frontend_build_info or {}).get("version")
        or os.getenv("FRONTEND_DEPLOYED_VERSION")
        or os.getenv("EXPO_PUBLIC_APP_VERSION")
        or os.getenv("FRONTEND_CURRENT_VERSION")
    )
    current_build_time = _normalize_build_meta(
        (frontend_build_info or {}).get("build_time")
        or os.getenv("FRONTEND_DEPLOYED_BUILD_TIME")
        or os.getenv("EXPO_PUBLIC_BUILD_TIME")
        or os.getenv("FRONTEND_CURRENT_BUILD_TIME")
    )
    current_deploy_id = _normalize_build_meta(
        os.getenv("FRONTEND_DEPLOYED_DEPLOY_ID")
        or os.getenv("FRONTEND_RENDER_DEPLOY_ID")
        or os.getenv("RENDER_DEPLOY_ID")
    )
    current_service_id = _normalize_build_meta(os.getenv("FRONTEND_DEPLOYED_SERVICE_ID") or os.getenv("RENDER_SERVICE_ID"))

    fallback_expected_commit = _normalize_build_meta(
        os.getenv("FRONTEND_EXPECTED_COMMIT")
        or os.getenv("FRONTEND_LATEST_RENDER_COMMIT")
        or os.getenv("FRONTEND_LATEST_COMMIT")
    )
    fallback_expected_version = _normalize_build_meta(os.getenv("FRONTEND_EXPECTED_VERSION") or os.getenv("FRONTEND_LATEST_VERSION"))
    fallback_expected_deploy_id = _normalize_build_meta(
        os.getenv("FRONTEND_EXPECTED_DEPLOY_ID")
        or os.getenv("FRONTEND_LATEST_RENDER_DEPLOY_ID")
        or os.getenv("FRONTEND_LATEST_DEPLOY_ID")
    )
    fallback_expected_build_time = _normalize_build_meta(
        os.getenv("FRONTEND_EXPECTED_BUILD_TIME")
        or os.getenv("FRONTEND_LATEST_RENDER_BUILD_TIME")
        or os.getenv("FRONTEND_LATEST_BUILD_TIME")
    )
    expected_source = "env:FRONTEND_EXPECTED_*|FRONTEND_LATEST_*"
    expected_commit = fallback_expected_commit
    expected_version = fallback_expected_version
    expected_deploy_id = fallback_expected_deploy_id
    expected_build_time = fallback_expected_build_time
    expected_deploy_time = _normalize_build_meta("unknown")
    current_source = "build metadata"
    if frontend_build_info is None:
        current_source = "env:FRONTEND_DEPLOYED_*|EXPO_PUBLIC_*"

    if render_api_key and render_service_id:
        render_deploy = await _fetch_render_latest_deploy(render_service_id, render_api_key)
        if render_deploy and render_deploy.get("commit", "unknown") != "unknown":
            expected_commit = _normalize_build_meta(render_deploy.get("commit"))
            expected_deploy_id = _normalize_build_meta(render_deploy.get("deploy_id"))
            expected_build_time = _normalize_build_meta(render_deploy.get("build_time"))
            expected_deploy_time = _normalize_build_meta(render_deploy.get("finished_at") or render_deploy.get("updated_at"))
            expected_source = "render_api"
            if current_commit == "unknown":
                current_commit = _normalize_build_meta(render_deploy.get("commit"))
                current_source = "render_api"
            if current_deploy_id == "unknown":
                current_deploy_id = _normalize_build_meta(render_deploy.get("deploy_id"))
                current_source = "render_api"
            if current_build_time == "unknown":
                current_build_time = _normalize_build_meta(render_deploy.get("build_time"))
                current_source = "render_api"
            if current_service_id == "unknown":
                current_service_id = _normalize_build_meta(render_service_id)
                current_source = "render_api"
        elif render_deploy and render_deploy.get("deploy_id", "unknown") != "unknown":
            expected_deploy_id = _normalize_build_meta(render_deploy.get("deploy_id"))
            expected_build_time = _normalize_build_meta(render_deploy.get("build_time"))
            expected_deploy_time = _normalize_build_meta(render_deploy.get("finished_at") or render_deploy.get("updated_at"))
            expected_source = "env_fallback_partial_render"

    comparison_source = "unknown"
    if expected_source == "render_api":
        comparison_source = "Render API"
    elif expected_commit != "unknown" or expected_deploy_id != "unknown":
        comparison_source = "env fallback"

    has_current_commit = current_commit != "unknown"
    has_expected_commit = expected_commit != "unknown"
    if has_current_commit and has_expected_commit:
        if current_commit == expected_commit:
            status = "up_to_date"
            badge = "ok"
            message = "Le frontend servi correspond au dernier déploiement connu."
        else:
            status = "mismatch"
            badge = "warning"
            message = "Le frontend actuellement servi ne correspond pas au dernier déploiement attendu — vérifier un échec de build/déploiement."
    elif has_current_commit or has_expected_commit:
        status = "deployment_check"
        badge = "warning"
        message = "Métadonnées frontend partielles : comparaison incomplète, déploiement à vérifier."
    else:
        status = "unknown"
        badge = "unknown"
        message = "Impossible de déterminer l’état de cohérence — métadonnées insuffisantes."
        if comparison_source == "Render API":
            message = "Render API disponible mais aucune métadonnée frontend exploitable n'a été trouvée."

    return {
        "status": status,
        "badge": badge,
        "message": message,
        "source": comparison_source,
        "current": {
            "commit": current_commit,
            "version": current_version,
            "build_time": current_build_time,
            "deploy_id": current_deploy_id,
            "service_id": current_service_id,
            "source": current_source,
        },
        "expected": {
            "commit": expected_commit,
            "version": expected_version,
            "build_time": expected_build_time,
            "deploy_time": expected_deploy_time,
            "deploy_id": expected_deploy_id,
            "source": expected_source,
        },
    }


def _normalize_locale_tag(raw_locale: Any) -> str | None:
    if not isinstance(raw_locale, str):
        return None
    token = raw_locale.strip()
    if not token:
        return None
    token = token.split(",")[0].split(";")[0].strip().replace("_", "-")
    if not token:
        return None
    parts = token.split("-")
    if len(parts) == 1:
        return parts[0].lower()
    return f"{parts[0].lower()}-{parts[1].upper()}"


def _resolve_recipes_locale(locale_query: str | None, accept_language: str | None) -> tuple[str, str]:
    requested_locale = _normalize_locale_tag(locale_query) or _normalize_locale_tag(accept_language) or "fr-FR"
    # Le catalogue local est actuellement fr-FR; locale effective stable et rétrocompatible.
    effective_locale = "fr-FR"
    return requested_locale, effective_locale


def _build_recipes_debug_meta(
    *,
    endpoint: str,
    recipe_filter: str | None = None,
    effective_filter: str | None = None,
    requested_locale: str | None = None,
    effective_locale: str | None = None,
    suggestion_style: str | None = None,
) -> dict[str, Any]:
    catalog_info = get_recipe_catalog_debug_info()
    return {
        "backend_commit": _BACKEND_COMMIT,
        "backend_version": _BACKEND_VERSION,
        "recipes_source": catalog_info["recipes_source"],
        "catalog_hash": catalog_info["catalog_hash"],
        "catalog_name": catalog_info["catalog_name"],
        "catalog_locale": catalog_info["catalog_locale"],
        "requested_locale": requested_locale or "fr-FR",
        "effective_locale": effective_locale or catalog_info["catalog_locale"],
        "endpoint": endpoint,
        "filter": recipe_filter,
        "filter_effective": effective_filter or recipe_filter,
        "suggestion_style": suggestion_style or "classique",
        "served_at": utc_now().isoformat(),
    }


def _apply_recipes_debug_headers(response: Response | None, meta: dict[str, Any]) -> None:
    if response is None:
        return
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["X-Backend-Commit"] = str(meta.get("backend_commit", "unknown"))
    response.headers["X-Backend-Version"] = str(meta.get("backend_version", "unknown"))
    response.headers["X-Recipes-Source"] = str(meta.get("recipes_source", "unknown"))
    response.headers["X-Catalog-Hash"] = str(meta.get("catalog_hash", "unknown"))
    response.headers["X-Catalog-Locale"] = str(meta.get("catalog_locale", "unknown"))
    response.headers["X-Recipes-Filter"] = str(meta.get("filter_effective", meta.get("filter", "unknown")))
    response.headers["X-Recipes-Suggestion-Style"] = str(meta.get("suggestion_style", "classique"))
    response.headers["X-Requested-Locale"] = str(meta.get("requested_locale", "fr-FR"))
    response.headers["X-Effective-Locale"] = str(meta.get("effective_locale", "fr-FR"))


class _GptRecipePayload(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=240)
    duration_min: int = Field(default=20, ge=5, le=90)
    dish_type: str = Field(default="Recette simple", max_length=60)
    available_ingredients: list[str] = Field(default_factory=list)
    missing_ingredients: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list, min_length=1, max_length=8)
    anti_waste_reason: str = Field(default="", max_length=200)


class _GptRecipesEnvelope(BaseModel):
    recipes: list[_GptRecipePayload] = Field(default_factory=list, max_length=3)


_FILTER_ALIAS_TO_WINDOW_DAYS: dict[str, int | None] = {
    "expiryday": 0,
    "cejour": 0,
    "today": 0,
    "expiryweek": 7,
    "urgent": 7,
    "cettesemaine": 7,
    "expirymonth": 31,
    "cemois": 31,
    "stock": None,
    "all": None,
    "toutes": None,
    "personalized": None,
}


def _normalize_recipe_filter_token(raw_filter: str | None) -> str:
    token = (raw_filter or "all").strip().lower()
    token = re.sub(r"[^a-z0-9]+", "", token)
    return token or "all"


def _resolve_temporal_filter_window_days(recipe_filter: str | None) -> int | None:
    token = _normalize_recipe_filter_token(recipe_filter)
    return _FILTER_ALIAS_TO_WINDOW_DAYS.get(token)


def _is_filter_with_temporal_window(recipe_filter: str | None) -> bool:
    return _resolve_temporal_filter_window_days(recipe_filter) is not None


def _normalize_text_for_dedup(value: str) -> str:
    lowered = value.strip().lower()
    simplified = re.sub(r"[^a-z0-9]+", " ", lowered)
    return re.sub(r"\s+", " ", simplified).strip()


def _title_similarity(left: str, right: str) -> float:
    return difflib.SequenceMatcher(a=_normalize_text_for_dedup(left), b=_normalize_text_for_dedup(right)).ratio()


def _ingredients_overlap_ratio(left: list[str], right: list[str]) -> float:
    left_set = {_normalize_text_for_dedup(item) for item in left if item}
    right_set = {_normalize_text_for_dedup(item) for item in right if item}
    if not left_set or not right_set:
        return 0.0
    return len(left_set & right_set) / len(left_set | right_set)


def _compute_anti_waste_priority(expiry_date: str | None, today: datetime) -> int:
    if not expiry_date:
        return 5
    try:
        days_left = (datetime.fromisoformat(expiry_date).date() - today.date()).days
    except Exception:
        return 5
    if days_left <= 0:
        return 100
    if days_left <= 2:
        return 95
    if days_left <= 7:
        return 80
    if days_left <= 31:
        return 65
    return 40


def _build_openai_recipes_prompt(*, stock_snapshot: list[dict[str, Any]], active_filter: str) -> str:
    serialized_items = json.dumps(stock_snapshot[:24], ensure_ascii=False)
    return (
        "Tu es un assistant culinaire anti-gaspi pour un utilisateur français.\n"
        "Règles impératives:\n"
        "- Réponds uniquement en français.\n"
        "- Retourne uniquement du JSON valide, sans markdown ni texte hors JSON.\n"
        "- Format STRICT attendu: {\"recipes\": [...]}.\n"
        "- Maximum 3 recettes.\n"
        "- Recettes simples, réalistes, crédibles, non fantaisistes.\n"
        "- Priorise les produits qui expirent le plus vite.\n"
        "- Exclure totalement les produits expirés.\n"
        "- Au moins 1 ingrédient disponible en stock par recette.\n"
        "- Limiter les ingrédients manquants (idéalement 0 à 3).\n"
        "- Profil anti-gaspi, cuisine du quotidien en France.\n"
        "- Évite recettes sophistiquées/exotiques.\n\n"
        f"Filtre actif côté application: {active_filter}\n"
        "Stock disponible (déjà nettoyé côté backend):\n"
        f"{serialized_items}\n\n"
        "Retourne exactement:\n"
        "{\n"
        "  \"recipes\": [\n"
        "    {\n"
        "      \"title\": \"...\",\n"
        "      \"description\": \"...\",\n"
        "      \"duration_min\": 12,\n"
        "      \"dish_type\": \"Poêlée\",\n"
        "      \"available_ingredients\": [\"...\"],\n"
        "      \"missing_ingredients\": [\"...\"],\n"
        "      \"steps\": [\"...\"],\n"
        "      \"anti_waste_reason\": \"...\"\n"
        "    }\n"
        "  ]\n"
        "}\n"
    )


async def _fetch_gpt_recipes(
    *,
    gemini_key: str,
    stock_snapshot: list[dict[str, Any]],
    active_filter: str,
) -> list[_GptRecipePayload]:
    prompt = _build_openai_recipes_prompt(stock_snapshot=stock_snapshot, active_filter=active_filter)
    system_text = "Tu es un assistant culinaire anti-gaspi strict."
    gemini_model = _resolve_recipes_gemini_model()
    try:
        async with httpx.AsyncClient(timeout=12.0) as http:
            response = await http.post(
                _build_gemini_generate_content_url(model=gemini_model),
                headers={"Content-Type": "application/json", "x-goog-api-key": gemini_key},
                json={
                    "systemInstruction": {"parts": [{"text": system_text}]},
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.2,
                        "maxOutputTokens": 1200,
                        "responseMimeType": "application/json",
                    },
                },
            )
    except Exception as exc:
        logger.warning("RECIPES_GPT request failed: %s", exc)
        return []

    if response.status_code != 200:
        logger.warning(
            "RECIPES_GPT request error status=%s model=%s body=%s",
            response.status_code,
            gemini_model,
            response.text[:200],
        )
        return []

    try:
        raw_content = response.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        parsed = _GptRecipesEnvelope.model_validate_json(raw_content)
        return parsed.recipes[:3]
    except (KeyError, ValidationError, json.JSONDecodeError, ValueError) as exc:
        logger.warning("RECIPES_GPT invalid payload: %s", exc)
        return []


async def _run_backend_warmup() -> None:
    """Backward-compatible alias for run_backend_warmup."""
    await run_backend_warmup()


async def run_backend_warmup() -> dict[str, Any]:
    """Précharge les éléments critiques pour limiter les cold starts.

    Retourne un résumé exploitable pour les logs/tests sans faire échouer le startup
    en cas d'échec partiel.
    """
    global_start = time.perf_counter()
    logger.info("Warm-up startup: begin")

    catalog_loaded = False
    db_ping_ok = False

    catalog_start = time.perf_counter()
    try:
        recipes = load_local_recipes()
        catalog_loaded = True
        logger.info(
            "Warm-up startup: catalog step success (%s recipes) in %.1fms",
            len(recipes),
            (time.perf_counter() - catalog_start) * 1000,
        )
    except Exception as exc:
        logger.warning(
            "Warm-up startup: catalog step failed in %.1fms (%s)",
            (time.perf_counter() - catalog_start) * 1000,
            exc,
        )

    db_start = time.perf_counter()
    try:
        if db is not None:
            await db.command("ping")
            db_ping_ok = True
            logger.info("Warm-up startup: db step success in %.1fms", (time.perf_counter() - db_start) * 1000)
        else:
            logger.warning("Warm-up startup: db step skipped (db is not configured)")
    except Exception as exc:
        logger.warning("Warm-up startup: db step failed in %.1fms (%s)", (time.perf_counter() - db_start) * 1000, exc)

    summary = {
        "catalog_loaded": catalog_loaded,
        "db_ping_ok": db_ping_ok,
        "duration_ms": round((time.perf_counter() - global_start) * 1000, 1),
    }
    logger.info("Warm-up startup: global summary %s", summary)
    return summary


async def _sync_shared_recipes_collection_from_catalog() -> None:
    """Synchronise la collection MongoDB `recipes` avec le catalogue JSON versionné
    en git (backend/data/recipes.catalog.json), recette par recette (upsert sur `id`).

    Contrairement à l'ancien seed « tout ou rien » (qui ne s'exécutait qu'au tout
    premier démarrage, puis se désactivait dès que la collection contenait un seul
    document), cette synchronisation tourne à CHAQUE démarrage : une correction
    apportée au catalogue git atteint donc réellement la production au prochain
    déploiement, au lieu de rester bloquée dans le fichier sans jamais rejoindre
    MongoDB (source de vérité à l'exécution — cf. _save_ai_recipe_to_stores).

    Seuls les ids présents dans le catalogue local sont touchés : les recettes
    ajoutées hors catalogue (génération IA, admin) ne sont pas concernées. Les
    compteurs d'usage (usage_count, view_count) et created_at sont préservés d'un
    déploiement à l'autre via $setOnInsert — seul le contenu éditorial est resynchronisé.
    """
    try:
        now_iso = utc_now().isoformat()
        synced = 0
        for recipe in load_local_recipes():
            content = {
                "id": recipe.id,
                "title": recipe.title,
                "description": recipe.summary,
                "dish_type": recipe.meal_type[0].value if recipe.meal_type else "plat",
                "duration_min": int(recipe.prep_time_min + recipe.cook_time_min),
                "difficulty": recipe.difficulty.value,
                "ingredients": [{"name": ingredient, "quantity": "", "optional": False} for ingredient in recipe.ingredients_required]
                + [{"name": ingredient, "quantity": "", "optional": True} for ingredient in recipe.ingredients_optional],
                "steps": recipe.steps,
                "tags": recipe.tags,
                "is_active": True,
                "updated_at": now_iso,
            }
            await recipes_col.update_one(
                {"_id": recipe.id},
                {
                    "$set": content,
                    "$setOnInsert": {
                        "created_by": "seed_local_catalog",
                        "created_at": now_iso,
                        "usage_count": 0,
                        "view_count": 0,
                    },
                },
                upsert=True,
            )
            synced += 1
        logger.info("Sync recipes collection from catalog completed: %d recipes", synced)
    except Exception as exc:
        logger.warning("Sync recipes collection from catalog skipped/failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Warm-up startup: trigger from FastAPI lifespan")
    try:
        warmup_summary = await run_backend_warmup()
        logger.info("Warm-up startup: lifespan summary %s", warmup_summary)
    except Exception as exc:
        logger.exception("Warm-up startup: unexpected failure ignored (%s)", exc)
    await seed_default_user(users_col)

    await user_alerts_col.create_index("sent_at", expireAfterSeconds=30 * 24 * 3600)
    await products_cache_col.create_index("cached_at", expireAfterSeconds=7 * 24 * 3600)
    await products_cache_col.create_index("barcode", unique=True)
    await community_recipes_col.create_index("created_at")
    await recipes_col.create_index("id", unique=True)
    await recipes_col.create_index([("is_active", 1), ("updated_at", -1)])
    await recipe_gap_requests_col.create_index("signature", unique=True)
    await recipe_gap_requests_col.create_index([("status", 1), ("last_seen_at", -1)])
    await recipe_gap_requests_col.create_index([("user_id", 1), ("last_seen_at", -1)])
    await api_request_logs_col.create_index([("created_at", -1)])
    await api_request_logs_col.create_index([("endpoint_key", 1), ("created_at", -1)])
    await api_request_logs_col.create_index([("status_code", 1), ("created_at", -1)])
    await business_events_col.create_index([("event_name", 1), ("created_at", -1)])
    await business_events_col.create_index([("user_id", 1), ("created_at", -1)])
    await service_usage_logs_col.create_index([("service_name", 1), ("created_at", -1)])
    await service_usage_logs_col.create_index([("plan_type_at_time", 1), ("created_at", -1)])
    await daily_metrics_col.create_index("date", unique=True)
    await stock_col.create_index([("user_id", 1), ("status", 1), ("expiry_date", 1)])
    await stock_col.create_index([("user_id", 1), ("status", 1), ("consumed_date", 1)])
    await stock_col.create_index([("user_id", 1), ("status", 1), ("thrown_date", 1)])
    # BUG-065 : un ajout rejoué (réponse perdue après écriture) ne doit pas
    # créer de doublon. Index partiel : seuls les documents portant un
    # identifiant de mutation client sont contraints, les articles existants
    # (sans ce champ) ne sont pas affectés.
    await stock_col.create_index(
        [("user_id", 1), ("client_mutation_id", 1)],
        unique=True,
        partialFilterExpression={"client_mutation_id": {"$exists": True}},
    )
    await users_col.create_index("email", unique=True)
    await users_col.create_index("verification_token", sparse=True)
    await users_col.create_index("reset_token", sparse=True)
    # BUG-069 : purge automatique des tickets signalés (photo incluse) au terme
    # de leur durée de conservation. `expires_at` est une vraie date BSON —
    # `created_at` étant une chaîne ISO, un index TTL posé dessus n'aurait
    # jamais rien supprimé.
    await receipt_tickets_col.create_index("expires_at", expireAfterSeconds=0)
    await receipt_tickets_col.create_index([("status", 1), ("created_at", -1)])
    await receipt_tickets_col.create_index([("user_id", 1), ("created_at", -1)])
    await food_defaults_col.create_index("key", unique=True)
    await _sync_shared_recipes_collection_from_catalog()

    # Les vérifications d'alertes (rappels, inactivité, péremption J-2/J-0, résumé
    # hebdo) ne tournent plus dans une boucle interne au process — cf.
    # /api/internal/alerts/run, déclenché par .github/workflows/alerts-cron.yml.
    # Sur Render, la disponibilité du process n'est pas garantie sur la durée : une
    # boucle avec sleep interne repart de zéro à chaque redémarrage, ce qui pouvait
    # empêcher indéfiniment les alertes de péremption de partir.
    app.state.alert_deps = AlertDependencies(
        users_col=users_col,
        stock_col=stock_col,
        user_alerts_col=user_alerts_col,
        app_state_col=app_state_col,
        products_cache_col=products_cache_col,
        community_recipes_col=community_recipes_col,
        send_push=send_expo_push,
        fr_to_en_ingredient=fr_to_en_ingredient,
        households_col=households_col,
    )
    yield
    client.close()


app = FastAPI(title="KeepEat Backend", version="1.0.0", lifespan=lifespan)
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
# slowapi type son handler pour RateLimitExceeded, Starlette attend Exception : écart de typage seulement.
app.add_exception_handler(RateLimitExceeded, cast(Any, _rate_limit_exceeded_handler))


@app.exception_handler(RequestValidationError)
async def custom_request_validation_exception_handler(request: Request, exc: RequestValidationError):
    if request.url.path == "/api/ocr/receipt":
        errors = exc.errors()
        missing_image = any(
            tuple(err.get("loc") or ()) == ("body", "image") and err.get("type") == "missing"
            for err in errors
        )
        if missing_image:
            return JSONResponse(status_code=400, content={"detail": "Champ 'image' manquant"})
        return JSONResponse(status_code=400, content={"detail": "Payload JSON invalide"})
    return await request_validation_exception_handler(request, exc)


@app.get("/privacy-policy", response_class=HTMLResponse, include_in_schema=False)
async def privacy_policy():
    """Politique de confidentialité RGPD — URL à fournir dans la fiche Google Play Store."""
    return HTMLResponse(content=PRIVACY_POLICY_HTML)


@app.get("/account-deletion", response_class=HTMLResponse, include_in_schema=False)
async def account_deletion_page():
    """Page publique de suppression de compte — exigée par Google Play même sans
    accès à l'application (Data safety / Account deletion requirement)."""
    return HTMLResponse(content=ACCOUNT_DELETION_HTML)


@app.get("/health")
async def health_root():
    mongo_ok = True
    try:
        await db.command("ping")
    except Exception:
        mongo_ok = False
    return {"status": "ok" if mongo_ok else "degraded", "mongo": mongo_ok, "timestamp": utc_now().isoformat()}


def _ensure_test_mode_route() -> None:
    if not is_test_env():
        raise HTTPException(status_code=404, detail="Not found")


@app.post("/api/test/reset")
async def test_reset_data():
    _ensure_test_mode_route()
    collections = [stock_col, products_cache_col, receipt_tickets_col, business_events_col, service_usage_logs_col]
    for collection in collections:
        await collection.delete_many({})
    # BUG-106 : les comptes de test gardent le même identifiant d'un scénario
    # à l'autre (upsert par e-mail) ; sans cela, leurs quotas mensuels
    # s'épuisaient au fil de la suite et l'écran Premium s'ouvrait au milieu.
    await app_state_col.delete_many({"_id": {"$regex": "^usage:"}})
    await users_col.delete_many({"email": {"$regex": "@keepeat\\.test$"}})
    return {"ok": True, "action": "reset"}


@app.post("/api/test/seed")
async def test_seed_data():
    _ensure_test_mode_route()
    free_fixture = TEST_FIXTURES["users"]["free"]
    premium_fixture = TEST_FIXTURES["users"]["premium"]
    free_password_hash = hash_password(free_fixture["password"])
    premium_password_hash = hash_password(premium_fixture["password"])
    await users_col.update_one(
        {"email": free_fixture["email"]},
        {"$set": {"email": free_fixture["email"], "hashed_password": free_password_hash, "is_premium": False, "subscription_status": "inactive", "email_verified": True}},
        upsert=True,
    )
    await users_col.update_one(
        {"email": premium_fixture["email"]},
        {"$set": {"email": premium_fixture["email"], "hashed_password": premium_password_hash, "is_premium": True, "subscription_status": "active", "email_verified": True}},
        upsert=True,
    )
    free_user = await users_col.find_one({"email": free_fixture["email"]}, {"_id": 1})
    if not free_user:
        raise HTTPException(status_code=500, detail="Unable to seed test user")
    await stock_col.delete_many({"user_id": str(free_user["_id"])})
    await stock_col.insert_many(build_seed_stock(str(free_user["_id"])))
    return {"ok": True, "action": "seed", "fixtures": TEST_FIXTURES}


cors_origins = os.getenv("CORS_ORIGINS", "*").strip()
if cors_origins == "*":
    logger.warning(
        "⚠️  CORS_ORIGINS='*' — Toutes les origines sont autorisées. Acceptable pour une app mobile-only. À restreindre si un frontend web utilise ce backend."
    )
    origins: list[str] = ["*"]
else:
    origins = [o.strip() for o in cors_origins.split(",") if o.strip()]
    logger.info("CORS origines autorisées : %s", origins)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=False,
    allow_origins=origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def _get_current_user(credentials=Depends(http_bearer)):
    return await get_current_user(users_col, credentials)


def _dict_or_empty(value: Any) -> dict[str, Any]:
    """Le dictionnaire tel quel, ou {} si la valeur n'en est pas un."""
    return value if isinstance(value, dict) else {}


def _is_admin_user(user_doc: dict[str, Any] | None) -> bool:
    if not user_doc:
        return False
    if bool(user_doc.get("is_admin")):
        return True
    email = str(user_doc.get("email", "")).strip().lower()
    return bool(email and email in _ADMIN_EMAILS)


async def _require_admin_user(
    request: Request,
    current_user: Dict[str, Any] = Depends(_get_current_user),
) -> Dict[str, Any]:
    user_doc = await users_col.find_one(
        {"_id": ObjectId(current_user["id"])},
        {"email": 1, "is_admin": 1, "is_premium": 1, "subscription_status": 1},
    ) or current_user
    email = str(user_doc.get("email", "")).strip().lower()
    if not _is_admin_user(user_doc):
        logger.warning(
            "ADMIN_ACCESS denied route=%s email=%s result=denied",
            str(request.url.path),
            email or "unknown",
        )
        raise HTTPException(status_code=403, detail="Admin access required")
    logger.info("ADMIN_ACCESS allowed route=%s email=%s result=allowed", str(request.url.path), email or "unknown")
    return user_doc


def _parse_date_param(date_str: str | None, *, default_days_ago: int) -> str:
    if not date_str:
        return (utc_now() - timedelta(days=default_days_ago)).isoformat()
    try:
        parsed = datetime.fromisoformat(date_str)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid ISO date: {date_str}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.isoformat()


@app.middleware("http")
async def api_request_logging_middleware(request: Request, call_next):
    started = time.perf_counter()
    status_code = 500
    response: Response | None = None
    caught_exc: Exception | None = None

    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    except Exception as exc:
        caught_exc = exc
        raise
    finally:
        path = str(request.url.path)
        if path.startswith("/api/"):
            user_id = extract_user_id_from_auth_header(request.headers.get("Authorization"))
            duration_ms = (time.perf_counter() - started) * 1000
            status = status_code if response is not None else 500
            try:
                await log_api_request(
                    api_request_logs_col=api_request_logs_col,
                    method=request.method,
                    path=path,
                    user_id=user_id,
                    status_code=status,
                    duration_ms=duration_ms,
                )
            except Exception as log_exc:
                logger.warning("api_request_logging_middleware failed: %s", log_exc)
            if path.startswith("/api/admin/") and status in (401, 403):
                logger.warning(
                    "ADMIN_ACCESS request_denied route=%s method=%s status=%s user_id=%s auth_header=%s",
                    path,
                    request.method,
                    status,
                    user_id or "unknown",
                    "present" if request.headers.get("Authorization") else "missing",
                )
            if caught_exc is not None:
                logger.exception("API request failed method=%s path=%s", request.method, path)


async def _send_email(to: str, subject: str, html_body: str) -> None:
    if is_test_env() and (mock_emails_enabled() or external_services_disabled()):
        logger.info("TEST_MODE email mocked to=%s subject=%s", to, subject)
        return
    ensure_external_allowed("emails")
    api_key = os.getenv("BREVO_API_KEY")
    if not api_key:
        logger.warning("Email non envoyé vers %s : BREVO_API_KEY non configuré", to)
        return
    sender_email = os.getenv("MAIL_FROM", "").strip()
    if not sender_email:
        logger.error("Email non envoyé vers %s : MAIL_FROM non configuré", to)
        return
    sender_name = os.getenv("MAIL_FROM_NAME", "KeepEat")
    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": to}],
        "subject": subject,
        "htmlContent": html_body,
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client_http:
            response = await client_http.post(
                "https://api.brevo.com/v3/smtp/email",
                headers={"api-key": api_key, "Content-Type": "application/json"},
                json=payload,
            )
        if response.status_code in (200, 201):
            logger.info("Email envoyé à %s : %s", to, subject)
        else:
            logger.error("Échec envoi email à %s : HTTP %s — %s", to, response.status_code, response.text[:200])
    except Exception as exc:
        logger.error("Échec envoi email à %s : %s", to, exc)


def _current_period_key(now: datetime | None = None) -> str:
    dt = now or utc_now()
    return dt.strftime("%Y-%m")


def _next_period_reset_at(now: datetime | None = None) -> str:
    dt = now or utc_now()
    year = dt.year + (1 if dt.month == 12 else 0)
    month = 1 if dt.month == 12 else dt.month + 1
    reset = datetime(year, month, 1, tzinfo=timezone.utc)
    return reset.isoformat()


async def _get_usage_snapshot(*, user_id: str, plan: str, period: str) -> dict[str, dict[str, int | None]]:
    usage: dict[str, dict[str, int | None]] = {}
    for feature in (FEATURE_OCR, FEATURE_AI):
        policy = feature_policy(plan, feature)
        limit = policy.get("monthly_limit")
        if limit is None:
            usage[feature] = {"used": 0, "limit": None, "remaining": 999999}
            continue
        counter_id = f"usage:{user_id}:{feature}:{period}"
        doc = await app_state_col.find_one({"_id": counter_id}, {"used": 1})
        used = int((doc or {}).get("used") or 0)
        usage[feature] = {
            "used": used,
            "limit": int(limit),
            "remaining": max(0, int(limit) - used),
        }
    return usage


async def _enforce_feature_access(
    *,
    current_user: Dict[str, Any],
    feature: str,
    consume_quota: bool = False,
) -> dict[str, Any]:
    billing_doc = await resolve_billing_user_doc(current_user, users_col=users_col, households_col=households_col)
    plan = resolve_plan(billing_doc)
    policy = check_access_or_raise(plan=plan, feature=feature)
    if consume_quota:
        period = _current_period_key()
        reset_at = _next_period_reset_at()
        quota_result = await consume_quota_or_raise(
            app_state_col=app_state_col,
            user_id=current_user["id"],
            feature=feature,
            monthly_limit=policy.get("monthly_limit"),
            period=period,
            reset_at=reset_at,
        )
        return {"plan": plan, "policy": policy, "quota": quota_result}
    return {"plan": plan, "policy": policy}


async def _refund_feature_quota(
    *,
    user_id: str,
    feature: str,
    quota_context: dict[str, Any] | None,
) -> None:
    """Rembourse une réservation de quota lorsque l'appel externe (OCR/IA) échoue.

    No-op si le plan est illimité (limit None) ou si aucune réservation n'a eu lieu.
    Le remboursement est best-effort : son échec ne doit jamais masquer l'erreur
    d'origine de l'endpoint.
    """
    quota = (quota_context or {}).get("quota") or {}
    if quota.get("limit") is None:
        return
    period = quota.get("period")
    if not period:
        return
    try:
        await refund_quota(
            app_state_col=app_state_col,
            user_id=user_id,
            feature=feature,
            period=str(period),
        )
    except Exception:
        logger.warning("Quota refund failed — user=%s feature=%s", user_id, feature)


# -----------------------------------------------------------------------------
# Routes
# -----------------------------------------------------------------------------
api_router = APIRouter(prefix="/api")


@api_router.get("/health")
async def health():
    return {"status": "ok"}


@api_router.get("/build-info")
async def build_info():
    """Retourne des informations de build pour diagnostiquer l'environnement ciblé."""
    return {
        "service": "keepeat-backend",
        "env": os.getenv("APP_ENV", os.getenv("ENV", "unknown")),
        "version": _BACKEND_VERSION,
        "commit": _BACKEND_COMMIT,
        "deployed_at": os.getenv("DEPLOYED_AT", "unknown"),
    }


# -----------------------------------------------------------------------------
# Auth routes
# -----------------------------------------------------------------------------

def _resolve_annotations(fn):
    """Middle decorator: resolves string annotations on a slowapi wrapper before FastAPI processes them.

    `from __future__ import annotations` stores all annotations as strings. When slowapi wraps
    a function, FastAPI's get_typed_signature() uses inspect.signature() which follows __wrapped__
    to the original function — so it reads param annotations from the ORIGINAL function's
    __annotations__, not the wrapper's. The original function's __globals__ IS server.py's globals,
    but inspect.signature returns the string annotations as-is without eval. We must pre-resolve
    those strings so FastAPI sees real types rather than unresolvable ForwardRefs.
    """
    import typing
    source = getattr(fn, "__wrapped__", fn)
    try:
        resolved = typing.get_type_hints(source, globalns=globals(), include_extras=True)
        source.__annotations__ = resolved  # original function — read by inspect.signature(wrapper)
        fn.__annotations__ = resolved      # wrapper itself — belt and suspenders
    except Exception:
        pass
    return fn


@api_router.post("/auth/register", response_model=RegisterResponse, status_code=201)
@_resolve_annotations
@limiter.limit("5/minute")
async def register(request: Request, body: UserCreate):
    validate_password(body.password)

    existing = await users_col.find_one({"email": body.email.lower()})
    if existing:
        raise HTTPException(status_code=409, detail="Email already registered")

    verification_token = secrets.token_urlsafe(32)
    doc = {
        "email": body.email.lower(),
        "hashed_password": hash_password(body.password),
        "is_premium": False,
        "email_verified": False,
        "verification_token": verification_token,
        "verification_token_exp": (utc_now() + timedelta(hours=24)).isoformat(),
        "created_at": utc_now().isoformat(),
        "last_login": None,
    }
    try:
        await users_col.insert_one(doc)
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=409, detail="Email already registered") from exc
    created_user = await users_col.find_one({"email": body.email.lower()}, {"_id": 1})
    await track_business_event(
        business_events_col=business_events_col,
        user_id=str(created_user["_id"]) if created_user else None,
        event_name="user_registered",
        event_category="auth",
        metadata_json={"method": "email_password"},
    )

    redirect_link = f"{_BACKEND_URL}/redirect/verify-email?token={verification_token}"
    html_body = f"""
    <div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;padding:24px">
      <h2 style="color:#4CAF50">Bienvenue sur KeepEat !</h2>
      <p>Merci de vous être inscrit. Cliquez sur le bouton ci-dessous pour confirmer votre adresse email.</p>
      <a href="{redirect_link}" style="display:inline-block;padding:14px 28px;background:#4CAF50;color:#fff;text-decoration:none;border-radius:8px;font-weight:bold;margin:16px 0">
        Confirmer mon email
      </a>
      <p style="color:#888;font-size:12px">Ce lien expire dans 24 heures. Si vous n'avez pas créé de compte, ignorez cet email.</p>
    </div>
    """
    await _send_email(body.email.lower(), "Confirmez votre adresse email — KeepEat", html_body)

    return RegisterResponse(message="verification_sent", email=body.email.lower())


@api_router.post("/auth/login", response_model=TokenResponse)
@_resolve_annotations
@limiter.limit("10/minute")
async def login(request: Request, body: UserLogin):
    doc = await users_col.find_one({"email": body.email.lower()})
    # Toujours appeler verify_password (même avec hash factice) pour éviter
    # l'énumération d'emails par différence de temps de réponse
    # .get(...) plutôt qu'accès direct : un document sans la clé exacte (ancien schéma,
    # import/seed divergent) doit produire un 401, jamais un KeyError → 500 (cf. E1).
    hash_to_check = (doc.get("hashed_password") if doc else None) or _DUMMY_HASH
    password_ok = verify_password(body.password, hash_to_check)
    if not doc or not password_ok:
        raise HTTPException(status_code=401, detail="Invalid email or password")

    if not doc.get("email_verified", True):
        raise HTTPException(status_code=403, detail="EMAIL_NOT_VERIFIED")

    user_id = str(doc["_id"])
    await users_col.update_one({"_id": doc["_id"]}, {"$set": {"last_login": utc_now().isoformat()}})
    token = create_token(user_id, doc.get("session_version", 0))
    return TokenResponse(
        access_token=token,
        user=UserResponse(
            id=user_id,
            email=doc["email"],
            is_premium=doc.get("is_premium", False),
            is_verified=doc.get("email_verified", True),
        ),
    )


@api_router.post("/auth/verify-email", response_model=TokenResponse)
@_resolve_annotations
@limiter.limit("5/minute")
async def verify_email(request: Request, body: VerifyEmailBody):
    # Rate limiting (E7) : verify-email délivre un JWT de session ; sans limite, le
    # token d'activation serait exposé au brute-force.
    doc = await users_col.find_one({"verification_token": body.token})
    if not doc:
        raise HTTPException(status_code=400, detail="TOKEN_INVALID")

    exp_raw = doc.get("verification_token_exp")
    if not exp_raw:
        raise HTTPException(status_code=400, detail="TOKEN_INVALID")
    exp = datetime.fromisoformat(exp_raw)
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if utc_now() > exp:
        raise HTTPException(status_code=400, detail="TOKEN_EXPIRED")

    user_id = str(doc["_id"])
    await users_col.update_one(
        {"_id": doc["_id"]},
        {"$set": {"email_verified": True, "last_login": utc_now().isoformat()},
         "$unset": {"verification_token": "", "verification_token_exp": ""}},
    )
    token = create_token(user_id, doc.get("session_version", 0))
    return TokenResponse(
        access_token=token,
        user=UserResponse(
            id=user_id,
            email=doc["email"],
            is_premium=doc.get("is_premium", False),
            is_verified=True,
        ),
    )


@api_router.post("/auth/resend-verification")
@_resolve_annotations
@limiter.limit("3/minute")
async def resend_verification(request: Request, body: ResendVerificationBody):
    doc = await users_col.find_one({"email": body.email.lower(), "email_verified": False})
    if doc:
        new_token = secrets.token_urlsafe(32)
        await users_col.update_one(
            {"_id": doc["_id"]},
            {"$set": {
                "verification_token": new_token,
                "verification_token_exp": (utc_now() + timedelta(hours=24)).isoformat(),
            }},
        )
        redirect_link = f"{_BACKEND_URL}/redirect/verify-email?token={new_token}"
        html_body = f"""
        <div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;padding:24px">
          <h2 style="color:#4CAF50">Confirmation de votre email KeepEat</h2>
          <p>Voici votre nouveau lien de confirmation :</p>
          <a href="{redirect_link}" style="display:inline-block;padding:14px 28px;background:#4CAF50;color:#fff;text-decoration:none;border-radius:8px;font-weight:bold;margin:16px 0">
            Confirmer mon email
          </a>
          <p style="color:#888;font-size:12px">Ce lien expire dans 24 heures.</p>
        </div>
        """
        await _send_email(body.email.lower(), "Nouveau lien de confirmation — KeepEat", html_body)
    # Réponse identique qu'un email soit trouvé ou non (anti-énumération)
    return {"message": "sent"}


@api_router.post("/auth/forgot-password")
@_resolve_annotations
@limiter.limit("5/minute")
async def forgot_password(request: Request, body: ForgotPasswordBody):
    doc = await users_col.find_one({"email": body.email.lower()})
    if doc:
        reset_token = secrets.token_urlsafe(32)
        await users_col.update_one(
            {"_id": doc["_id"]},
            {"$set": {
                "reset_token": reset_token,
                "reset_token_exp": (utc_now() + timedelta(hours=1)).isoformat(),
            }},
        )
        redirect_link = f"{_BACKEND_URL}/redirect/reset-password?token={reset_token}"
        html_body = f"""
        <div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;padding:24px">
          <h2 style="color:#4CAF50">Réinitialisation de votre mot de passe KeepEat</h2>
          <p>Vous avez demandé à réinitialiser votre mot de passe. Cliquez ci-dessous :</p>
          <a href="{redirect_link}" style="display:inline-block;padding:14px 28px;background:#FF6B35;color:#fff;text-decoration:none;border-radius:8px;font-weight:bold;margin:16px 0">
            Réinitialiser mon mot de passe
          </a>
          <p style="color:#888;font-size:12px">Ce lien expire dans 1 heure. Si vous n'avez pas fait cette demande, ignorez cet email.</p>
        </div>
        """
        await _send_email(body.email.lower(), "Réinitialisation du mot de passe — KeepEat", html_body)
    return {"message": "sent"}


@api_router.post("/auth/reset-password")
@_resolve_annotations
@limiter.limit("5/minute")
async def reset_password(request: Request, body: ResetPasswordBody):
    validate_password(body.new_password)

    doc = await users_col.find_one({"reset_token": body.token})
    if not doc:
        raise HTTPException(status_code=400, detail="TOKEN_INVALID")

    exp_raw = doc.get("reset_token_exp")
    if not exp_raw:
        raise HTTPException(status_code=400, detail="TOKEN_INVALID")
    exp = datetime.fromisoformat(exp_raw)
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if utc_now() > exp:
        raise HTTPException(status_code=400, detail="TOKEN_EXPIRED")

    # BUG-068 : incrémenter la version de session invalide instantanément TOUS
    # les jetons émis avant ce changement de mot de passe. Sans cela, un jeton
    # déjà volé restait utilisable jusqu'à 30 jours malgré la réinitialisation —
    # c'est-à-dire précisément dans le scénario où l'utilisateur réinitialise
    # parce qu'il soupçonne une compromission.
    await users_col.update_one(
        {"_id": doc["_id"]},
        {"$set": {"hashed_password": hash_password(body.new_password)},
         "$inc": {"session_version": 1},
         "$unset": {"reset_token": "", "reset_token_exp": ""}},
    )
    logger.info("AUTH sessions révoquées après réinitialisation du mot de passe")
    return {"message": "password_updated"}


@api_router.get("/auth/me", response_model=UserResponse)
async def me(current_user: Dict[str, Any] = Depends(_get_current_user)):
    return UserResponse(
        id=current_user["id"],
        email=current_user["email"],
        is_premium=current_user.get("is_premium", False),
        is_verified=current_user.get("email_verified", True),
    )


# -----------------------------------------------------------------------------
# Compte utilisateur — export et suppression (droits RGPD)
# -----------------------------------------------------------------------------

@api_router.get("/account/export")
async def export_account_data(current_user: Dict[str, Any] = Depends(_get_current_user)):
    """Exporte l'ensemble des données personnelles de l'utilisateur (droit d'accès)."""
    uid = current_user["id"]
    user_doc = await users_col.find_one({"_id": ObjectId(uid)}) or {}
    account = {
        "id": uid,
        "email": user_doc.get("email"),
        "email_verified": user_doc.get("email_verified"),
        "is_premium": user_doc.get("is_premium", False),
        "subscription_status": user_doc.get("subscription_status"),
        "subscription_expires_at": user_doc.get("subscription_expires_at"),
        "household_size": user_doc.get("household_size"),
        "alert_preferences": user_doc.get("alert_preferences"),
        "push_tokens_count": len(user_doc.get("push_tokens") or []),
        "created_at": user_doc.get("created_at"),
        "last_login": user_doc.get("last_login"),
    }

    stock_items = [serialize_mongo(doc) async for doc in stock_col.find({"user_id": uid})]
    receipt_tickets = [serialize_mongo(doc) async for doc in receipt_tickets_col.find({"user_id": uid})]

    logger.info(
        "ACCOUNT_EXPORT user=%s stock_items=%d receipt_tickets=%d",
        uid, len(stock_items), len(receipt_tickets),
    )
    return {
        "generated_at": utc_now().isoformat(),
        "account": account,
        "stock_items": stock_items,
        "receipt_tickets": receipt_tickets,
    }


async def _detach_user_from_household(user_id: str, household_id: Any) -> None:
    """Sort un utilisateur de son foyer avant suppression de compte (BUG-069).

    Contrairement à `leave_household`, on ne peut pas refuser l'opération quand
    le partant est propriétaire et que d'autres membres restent : le compte
    disparaît de toute façon. La propriété est donc **transférée** au plus ancien
    membre restant, ce qui préserve l'abonnement partagé du foyer ; le foyer
    n'est supprimé que s'il ne reste personne. Best-effort : un foyer
    introuvable ou une base indisponible ne doit jamais empêcher l'effacement du
    compte, qui est un droit de l'utilisateur."""
    if not household_id:
        return
    try:
        doc = await households_col.find_one({"_id": ObjectId(household_id)})
        if not doc:
            return
        remaining = [mid for mid in doc.get("member_ids", []) if mid != user_id]
        if not remaining:
            await households_col.delete_one({"_id": ObjectId(household_id)})
            logger.info("ACCOUNT_DELETE foyer supprimé (dernier membre) household=%s", household_id)
            return
        updates: dict[str, Any] = {"member_ids": remaining}
        if doc.get("owner_id") == user_id:
            updates["owner_id"] = remaining[0]
            logger.info(
                "ACCOUNT_DELETE propriété du foyer transférée household=%s", household_id
            )
        await households_col.update_one({"_id": ObjectId(household_id)}, {"$set": updates})
    except Exception as exc:
        logger.warning("ACCOUNT_DELETE détachement du foyer échoué: %s", exc)


async def _revoke_gmail_connection_best_effort(user_id: str) -> None:
    """Révoque le jeton Gmail auprès de Google avant suppression (BUG-069).

    Sans cette révocation, l'autorisation accordée par l'utilisateur survivait à
    son compte. Best-effort, pour la même raison que ci-dessus."""
    try:
        user_doc = await users_col.find_one({"_id": ObjectId(user_id)}, {"gmail_connection": 1})
        connection = (user_doc or {}).get("gmail_connection") or {}
        encrypted = connection.get("refresh_token_encrypted")
        if not encrypted:
            return
        refresh_token = gmail_oauth_service.decrypt_refresh_token(encrypted)
        if refresh_token:
            await gmail_oauth_service.revoke_token(token=refresh_token)
            logger.info("ACCOUNT_DELETE jeton Gmail révoqué")
    except Exception as exc:
        logger.warning("ACCOUNT_DELETE révocation Gmail échouée: %s", exc)


@api_router.delete("/account", response_model=AccountDeletionResponse)
async def delete_account(
    body: AccountDeletionBody,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Supprime définitivement le compte et les données personnelles (droit à l'effacement).

    Les documents strictement personnels (stock, tickets de caisse, historique
    d'alertes envoyées, compteurs de quota) sont supprimés. Les journaux
    opérationnels partagés/agrégés — business_events, service_usage_logs,
    api_request_logs, et recipe_gap_requests (dédupliqués entre utilisateurs via
    `signature`, cf. _upsert_recipe_gap) — sont anonymisés (user_id retiré à null)
    plutôt que supprimés : la ligne garde sa valeur agrégée pour les métriques
    produit, sans plus être rattachable à la personne.
    """
    uid = current_user["id"]
    user_doc = await users_col.find_one({"_id": ObjectId(uid)}, {"hashed_password": 1})
    if not user_doc or not verify_password(body.confirm_password, user_doc.get("hashed_password") or _DUMMY_HASH):
        raise HTTPException(status_code=403, detail="Mot de passe incorrect")

    # BUG-069 : la suppression de compte n'exécutait ni la logique de départ du
    # foyer, ni la révocation Gmail. Un propriétaire supprimé laissait un foyer
    # orphelin — `owner_id` pointant vers un compte inexistant et l'utilisateur
    # toujours listé dans `member_ids` — ce qui fausse le partage d'abonnement
    # (resolve_billing_user_doc suit `owner_id`) et la visibilité du stock
    # partagé. Le jeton Gmail, lui, restait valide côté Google après la
    # disparition du compte qui l'avait accordé.
    await _detach_user_from_household(uid, current_user.get("household_id"))
    await _revoke_gmail_connection_best_effort(uid)

    stock_result = await stock_col.delete_many({"user_id": uid})
    tickets_result = await receipt_tickets_col.delete_many({"user_id": uid})
    alerts_result = await user_alerts_col.delete_many({"user_id": uid})
    quota_result = await app_state_col.delete_many({"_id": {"$regex": f"^usage:{re.escape(uid)}:"}})

    await recipe_gap_requests_col.update_many({"user_id": uid}, {"$set": {"user_id": None}})
    await business_events_col.update_many({"user_id": uid}, {"$set": {"user_id": None}})
    await service_usage_logs_col.update_many({"user_id": uid}, {"$set": {"user_id": None}})
    await api_request_logs_col.update_many({"user_id": uid}, {"$set": {"user_id": None}})

    await users_col.delete_one({"_id": ObjectId(uid)})

    try:
        await track_business_event(
            business_events_col=business_events_col,
            user_id=None,
            event_name="account_deleted",
            event_category="account",
            metadata_json={},
        )
    except Exception as exc:
        logger.warning("account_deleted event tracking failed: %s", exc)

    logger.info(
        "ACCOUNT_DELETED user=%s stock=%d tickets=%d alerts=%d quota_counters=%d",
        uid, stock_result.deleted_count, tickets_result.deleted_count,
        alerts_result.deleted_count, quota_result.deleted_count,
    )

    return AccountDeletionResponse(deleted=True, message="Compte et données supprimés.")


# -----------------------------------------------------------------------------
# Billing / Entitlements
# -----------------------------------------------------------------------------

@api_router.get("/billing/entitlements", response_model=BillingEntitlementsResponse)
async def get_billing_entitlements(
    source: str | None = Query(None),
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    if is_test_env() and mock_billing_enabled():
        is_premium = current_user.get("email") == TEST_FIXTURES["users"]["premium"]["email"]
        return BillingEntitlementsResponse(
            plan="premium" if is_premium else "free",
            is_premium=is_premium,
            subscription_status="active" if is_premium else "inactive",
            subscription_expires_at=(utc_now() + timedelta(days=30)).isoformat() if is_premium else None,
            features={
                FEATURE_OCR: BillingFeatureAccess(allowed=True, monthly_limit=None),
                FEATURE_AI: BillingFeatureAccess(allowed=True, monthly_limit=None),
                FEATURE_PREDICTIONS: BillingFeatureAccess(allowed=True, monthly_limit=None),
                FEATURE_STATS_ADVANCED: BillingFeatureAccess(allowed=is_premium, monthly_limit=None),
            },
            server_time=utc_now().isoformat(),
        )
    user_doc = await users_col.find_one({"_id": ObjectId(current_user["id"])}) or current_user
    if source == "paywall":
        await track_business_event(
            business_events_col=business_events_col,
            user_id=current_user["id"],
            event_name="premium_paywall_viewed",
            event_category="premium",
            metadata_json={"source": "billing_entitlements"},
        )
    billing_doc = await resolve_billing_user_doc(user_doc, users_col=users_col, households_col=households_col)
    snapshot = build_entitlements_snapshot(billing_doc)
    return BillingEntitlementsResponse(**snapshot)


@api_router.get("/billing/usage", response_model=BillingUsageResponse)
async def get_billing_usage(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    if is_test_env() and mock_billing_enabled():
        return BillingUsageResponse(
            period=_current_period_key(),
            usage={
                FEATURE_OCR: BillingFeatureUsage(used=0, limit=None, remaining=0),
                FEATURE_AI: BillingFeatureUsage(used=0, limit=None, remaining=0),
            },
        )
    user_doc = await users_col.find_one({"_id": ObjectId(current_user["id"])}) or current_user
    billing_doc = await resolve_billing_user_doc(user_doc, users_col=users_col, households_col=households_col)
    plan = resolve_plan(billing_doc)
    period = _current_period_key()
    usage = await _get_usage_snapshot(user_id=current_user["id"], plan=plan, period=period)
    return BillingUsageResponse(
        period=period,
        usage={feature: BillingFeatureUsage.model_validate(values) for feature, values in usage.items()},
    )


async def _get_google_play_access_token(credentials_json: str) -> str | None:
    """Obtient un token OAuth2 pour Google Play Developer API via un compte de service."""
    def _sync_refresh() -> str:
        try:
            from google.oauth2 import service_account
            import google.auth.transport.requests as _greq
            creds = service_account.Credentials.from_service_account_info(
                json.loads(credentials_json),
                scopes=["https://www.googleapis.com/auth/androidpublisher"],
            )
            creds.refresh(_greq.Request())
            return creds.token  # type: ignore[return-value]
        except ImportError as exc:
            raise RuntimeError("google-auth non installé — ajouter google-auth aux requirements") from exc

    try:
        return await asyncio.to_thread(_sync_refresh)
    except Exception as exc:
        logger.error("Échec du refresh du token Google Play service account: %s", exc)
        return None


async def _verify_google_play_subscription(
    purchase_token: str,
    subscription_id: str,
) -> tuple[VerificationOutcome, dict | None]:
    """
    Vérifie un abonnement via Google Play Developer API.

    Retourne `(outcome, données)` — cf. `google_play_billing.VerificationOutcome`.
    L'ancienne signature renvoyait `None` aussi bien pour « non configuré » que
    pour « Google a refusé » et « le réseau est tombé », et l'appelant accordait
    30 jours de Premium dans les trois cas (BUG-062). Distinguer les trois est
    tout l'objet de ce changement : seul VERIFIED peut mener à un droit.
    """
    sa_json = os.getenv("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", "").strip()
    if not sa_json:
        logger.warning(
            "GOOGLE_PLAY_SERVICE_ACCOUNT_JSON non configuré — vérification Google Play impossible"
        )
        return VerificationOutcome.NOT_CONFIGURED, None

    access_token = await _get_google_play_access_token(sa_json)
    if not access_token:
        # Credentials illisibles/expirés : notre configuration est en cause, pas
        # l'achat de l'utilisateur — réessayable.
        return VerificationOutcome.UNAVAILABLE, None

    url = (
        f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications"
        f"/{_GOOGLE_ANDROID_PACKAGE}/purchases/subscriptions/{subscription_id}/tokens/{purchase_token}"
    )
    try:
        async with httpx.AsyncClient(timeout=15) as http_client:
            resp = await http_client.get(url, headers={"Authorization": f"Bearer {access_token}"})
    except Exception as exc:
        logger.error("Google Play Developer API request failed: %s", exc)
        return VerificationOutcome.UNAVAILABLE, None

    outcome = classify_verification_status(resp.status_code)
    if outcome is VerificationOutcome.VERIFIED:
        return outcome, resp.json()
    logger.warning(
        "Google Play Developer API returned HTTP %s → %s", resp.status_code, outcome.value
    )
    return outcome, None


async def _handle_subscription_active(purchase_token: str, subscription_id: str) -> None:
    """Marque l'abonnement comme actif suite à un RTDN d'achat/renouvellement.

    L'échéance vient de Google quand la vérification aboutit. Si elle échoue, on
    ne fabrique plus une échéance de 30 jours (BUG-062) : on conserve celle déjà
    connue et on laisse la réconciliation ultérieure trancher. Sans échéance
    connue du tout, l'accès reste ouvert mais explicitement marqué comme non
    vérifié — un RTDN signé par Google reste une indication forte d'achat réel,
    contrairement à un simple appel client."""
    outcome, play_data = await _verify_google_play_subscription(purchase_token, subscription_id)
    expiry_millis = play_data.get("expiryTimeMillis") if play_data else None
    updates: dict[str, Any] = {
        "is_premium": True,
        "subscription_status": "active",
        "subscription_updated_at": utc_now().isoformat(),
        "subscription_verified": outcome is VerificationOutcome.VERIFIED,
    }
    if expiry_millis:
        updates["subscription_expires_at"] = datetime.fromtimestamp(
            int(expiry_millis) / 1000, tz=timezone.utc
        ).isoformat()
    result = await users_col.update_one(
        {"store_purchase_token": purchase_token},
        {"$set": updates},
    )
    logger.info(
        "RTDN subscription activated token=...%s matched=%d outcome=%s expires_at=%s",
        purchase_token[-6:], result.matched_count, outcome.value,
        updates.get("subscription_expires_at", "unchanged"),
    )


async def _handle_subscription_canceled(purchase_token: str, subscription_id: str) -> None:
    """Résiliation : couper le renouvellement SANS retirer la période déjà payée.

    `resolve_plan` accorde déjà Premium tant que `subscription_expires_at` est
    dans le futur, y compris avec un `subscription_status` autre qu'« active » :
    il suffit donc de conserver `is_premium` et l'échéance pour que les droits
    s'éteignent d'eux-mêmes le jour venu (BUG-063). Sans échéance connue —
    ni côté Google, ni en base — on ne peut pas savoir jusqu'à quand l'accès est
    dû : on désactive, faute de mieux, plutôt que d'accorder un Premium
    perpétuel (`expires_at is None` vaut « illimité » pour resolve_plan)."""
    _, play_data = await _verify_google_play_subscription(purchase_token, subscription_id)
    expiry_millis = play_data.get("expiryTimeMillis") if play_data else None
    expires_at: str | None = None
    if expiry_millis:
        expires_at = datetime.fromtimestamp(int(expiry_millis) / 1000, tz=timezone.utc).isoformat()
    else:
        known = await users_col.find_one(
            {"store_purchase_token": purchase_token}, {"subscription_expires_at": 1}
        )
        expires_at = (known or {}).get("subscription_expires_at")

    if not expires_at:
        logger.warning(
            "RTDN cancel sans échéance connue token=...%s — désactivation immédiate",
            purchase_token[-6:],
        )
        await _handle_subscription_inactive(purchase_token, reason="canceled_without_expiry")
        return

    result = await users_col.update_one(
        {"store_purchase_token": purchase_token},
        {"$set": {
            "is_premium": True,
            "subscription_status": "canceled",
            "subscription_expires_at": expires_at,
            "subscription_updated_at": utc_now().isoformat(),
        }},
    )
    logger.info(
        "RTDN subscription canceled (droits conservés) token=...%s matched=%d until=%s",
        purchase_token[-6:], result.matched_count, expires_at,
    )


async def _handle_subscription_inactive(purchase_token: str, *, reason: str = "inactive") -> None:
    """Retire le premium : expiration, remboursement, mise en attente ou pause."""
    result = await users_col.update_one(
        {"store_purchase_token": purchase_token},
        {"$set": {
            "is_premium": False,
            "subscription_status": "inactive",
            "subscription_inactive_reason": reason,
            "subscription_updated_at": utc_now().isoformat(),
        }},
    )
    logger.info(
        "RTDN subscription deactivated token=...%s matched=%d reason=%s",
        purchase_token[-6:], result.matched_count, reason,
    )


@api_router.post("/billing/google/verify", response_model=BillingRestoreResponse)
async def verify_google_subscription(
    body: BillingVerifyRequest,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    if is_test_env() and mock_billing_enabled():
        expires_at = (utc_now() + timedelta(days=30)).isoformat()
        await users_col.update_one(
            {"_id": ObjectId(current_user["id"])},
            {"$set": {"is_premium": True, "subscription_status": "active", "subscription_expires_at": expires_at}},
        )
        return BillingRestoreResponse(ok=True, plan=PREMIUM_PLAN, subscription_status="active", subscription_expires_at=expires_at)
    ensure_external_allowed("billing")
    await track_business_event(
        business_events_col=business_events_col,
        user_id=current_user["id"],
        event_name="premium_checkout_started",
        event_category="premium",
        metadata_json={"platform": body.platform, "product_id": body.product_id},
    )
    if body.product_id != PREMIUM_PRODUCT_ID:
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_PRODUCT", "product_id": body.product_id},
        )
    purchase_token = body.purchase_token.strip()
    if not purchase_token:
        raise HTTPException(status_code=400, detail={"code": "INVALID_PURCHASE_TOKEN"})
    if purchase_token.startswith("demo_"):
        logger.warning("BILLING purchase_token demo rejeté user=%s", current_user["id"])
        raise HTTPException(status_code=400, detail={"code": "INVALID_PURCHASE_TOKEN", "reason": "Demo tokens not accepted"})

    # Un jeton d'achat appartient à un seul compte (BUG-062) : sans ce contrôle,
    # un jeton partagé entre plusieurs comptes leur offrait à chacun le Premium,
    # et un RTDN ultérieur (qui cible `store_purchase_token`) frappait un compte
    # arbitraire parmi eux.
    existing_owner = await users_col.find_one(
        {"store_purchase_token": purchase_token, "_id": {"$ne": ObjectId(current_user["id"])}},
        {"_id": 1},
    )
    if existing_owner:
        logger.warning(
            "BILLING purchase_token déjà rattaché à un autre compte user=%s", current_user["id"]
        )
        raise HTTPException(
            status_code=409,
            detail={"code": "PURCHASE_TOKEN_ALREADY_LINKED"},
        )

    # Vérification via Google Play Developer API
    outcome, play_data = await _verify_google_play_subscription(
        purchase_token=purchase_token,
        subscription_id=body.product_id,
    )

    if outcome is VerificationOutcome.VERIFIED and play_data is not None:
        if not is_payment_received(play_data.get("paymentState")):
            payment_state = play_data.get("paymentState")
            logger.warning(
                "BILLING paymentState invalide=%s user=%s", payment_state, current_user["id"]
            )
            raise HTTPException(
                status_code=402,
                detail={"code": "PAYMENT_NOT_RECEIVED", "paymentState": payment_state},
            )
        expiry_millis = play_data.get("expiryTimeMillis")
        if expiry_millis:
            expires_at = datetime.fromtimestamp(int(expiry_millis) / 1000, tz=timezone.utc).isoformat()
        else:
            expires_at = (utc_now() + timedelta(days=30)).isoformat()
    elif outcome is VerificationOutcome.INVALID:
        # Google a tranché : ce jeton ne donne droit à rien.
        await track_business_event(
            business_events_col=business_events_col,
            user_id=current_user["id"],
            event_name="premium_verification_rejected",
            event_category="premium",
            metadata_json={"product_id": body.product_id},
        )
        logger.warning("BILLING achat refusé par Google user=%s", current_user["id"])
        raise HTTPException(
            status_code=402,
            detail={"code": "PURCHASE_REJECTED"},
        )
    elif may_grant_without_verification(
        is_test_environment=is_test_env(),
        allow_unverified=os.getenv("ALLOW_UNVERIFIED_PURCHASES", "").strip().lower() == "true",
    ):
        # Dev/test explicite uniquement — jamais atteint en production.
        logger.warning(
            "BILLING attribution sans vérification (ALLOW_UNVERIFIED_PURCHASES) user=%s outcome=%s",
            current_user["id"], outcome.value,
        )
        expires_at = (utc_now() + timedelta(days=30)).isoformat()
    else:
        # Panne réseau, credentials cassés ou service account absent en
        # production : l'achat est peut-être valide, mais on n'en a PAS la
        # preuve. On mémorise la demande pour la revérifier plus tard et on
        # répond 503 — surtout pas un Premium offert (BUG-062).
        await users_col.update_one(
            {"_id": ObjectId(current_user["id"])},
            {"$set": {
                "pending_purchase_token": purchase_token,
                "pending_purchase_product_id": body.product_id,
                "pending_purchase_platform": body.platform,
                "pending_purchase_since": utc_now().isoformat(),
            }},
        )
        await track_business_event(
            business_events_col=business_events_col,
            user_id=current_user["id"],
            event_name="premium_verification_unavailable",
            event_category="premium",
            metadata_json={"outcome": outcome.value, "product_id": body.product_id},
        )
        logger.error(
            "BILLING vérification indisponible user=%s outcome=%s — aucun droit accordé",
            current_user["id"], outcome.value,
        )
        raise HTTPException(
            status_code=503,
            detail={"code": "VERIFICATION_UNAVAILABLE", "retryable": True},
        )

    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$set": {
            "is_premium": True,
            "subscription_status": "active",
            "subscription_expires_at": expires_at,
            "store_platform": body.platform,
            "store_product_id": body.product_id,
            "store_purchase_token": body.purchase_token,
            "subscription_updated_at": utc_now().isoformat(),
        }},
    )
    await track_business_event(
        business_events_col=business_events_col,
        user_id=current_user["id"],
        event_name="premium_checkout_succeeded",
        event_category="premium",
        metadata_json={"platform": body.platform, "product_id": body.product_id},
    )
    return BillingRestoreResponse(
        ok=True,
        plan=PREMIUM_PLAN,
        subscription_status="active",
        subscription_expires_at=expires_at,
    )


@api_router.post("/billing/restore", response_model=BillingRestoreResponse)
async def restore_subscription(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    user_doc = await users_col.find_one({"_id": ObjectId(current_user["id"])}) or current_user
    billing_doc = await resolve_billing_user_doc(user_doc, users_col=users_col, households_col=households_col)
    plan = resolve_plan(billing_doc)
    status = billing_doc.get("subscription_status") or ("active" if plan == PREMIUM_PLAN else "inactive")
    if plan == PREMIUM_PLAN:
        await track_business_event(
            business_events_col=business_events_col,
            user_id=current_user["id"],
            event_name="premium_restored",
            event_category="premium",
            metadata_json={"subscription_status": status},
        )
        return BillingRestoreResponse(
            ok=True,
            plan=PREMIUM_PLAN,
            subscription_status=status,
            subscription_expires_at=billing_doc.get("subscription_expires_at"),
        )

    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$set": {"is_premium": False, "subscription_status": "inactive"}},
    )
    return BillingRestoreResponse(ok=True, plan="free", subscription_status="inactive", subscription_expires_at=None)


# ── Partage foyer (BUG-049, phase 1) ──────────────────────────────────────────
# Un foyer partage un unique abonnement premium (résolu via `owner_id` par
# resolve_billing_user_doc, cf. _enforce_feature_access et endpoints billing/stats
# ci-dessus). Phase 1 : création/invitation/adhésion/départ uniquement — aucune
# donnée de stock n'est encore partagée entre membres (phase 2, hors périmètre).

async def _get_household_members(household_doc: Dict[str, Any]) -> list[Dict[str, Any]]:
    member_ids = [ObjectId(mid) for mid in household_doc.get("member_ids", [])]
    if not member_ids:
        return []
    return await users_col.find({"_id": {"$in": member_ids}}).to_list(length=MAX_HOUSEHOLD_MEMBERS)


async def _resolve_stock_scope_ids(current_user: Dict[str, Any]) -> list[str]:
    """Retourne les user_id dont le stock est visible pour cet utilisateur (BUG-049
    phase 2) : lui seul en solo, ou tous les membres de son foyer s'il en a un —
    le stock n'est jamais déplacé/réassigné à l'adhésion, seule sa visibilité
    s'élargit via ce filtre (chaque item reste attribué à qui l'a ajouté).
    Best-effort : un foyer cassé (introuvable, Mongo indisponible) retombe sur
    l'utilisateur seul plutôt que de faire échouer la requête."""
    household_id = current_user.get("household_id")
    if not household_id:
        return [current_user["id"]]
    try:
        household = await households_col.find_one({"_id": ObjectId(household_id)}, {"member_ids": 1})
    except Exception:
        return [current_user["id"]]
    member_ids = household.get("member_ids") if household else None
    if not member_ids:
        return [current_user["id"]]
    return member_ids


def _stock_scope_match(scope_ids: list[str]) -> dict[str, Any]:
    return {"user_id": scope_ids[0]} if len(scope_ids) == 1 else {"user_id": {"$in": scope_ids}}


@api_router.post("/household", response_model=HouseholdResponse, status_code=201)
async def create_household(
    body: HouseholdCreate,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    if current_user.get("household_id"):
        raise HTTPException(status_code=409, detail={"code": "ALREADY_IN_HOUSEHOLD"})
    now = utc_now().isoformat()
    doc = {
        "name": body.name.strip(),
        "owner_id": current_user["id"],
        "member_ids": [current_user["id"]],
        "created_at": now,
    }
    result = await households_col.insert_one(doc)
    doc["_id"] = result.inserted_id
    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$set": {"household_id": str(result.inserted_id)}},
    )
    members = await _get_household_members(doc)
    return HouseholdResponse(**household_response(doc, members_docs=members))


@api_router.get("/household", response_model=HouseholdResponse)
async def get_household(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    household_id = current_user.get("household_id")
    if not household_id:
        raise HTTPException(status_code=404, detail={"code": "NO_HOUSEHOLD"})
    doc = await households_col.find_one({"_id": ObjectId(household_id)})
    if not doc:
        raise HTTPException(status_code=404, detail={"code": "NO_HOUSEHOLD"})
    members = await _get_household_members(doc)
    return HouseholdResponse(**household_response(doc, members_docs=members))


@api_router.post("/household/invite", response_model=HouseholdInviteResponse)
async def invite_to_household(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    household_id = current_user.get("household_id")
    if not household_id:
        raise HTTPException(status_code=404, detail={"code": "NO_HOUSEHOLD"})
    doc = await households_col.find_one({"_id": ObjectId(household_id)})
    if not doc:
        raise HTTPException(status_code=404, detail={"code": "NO_HOUSEHOLD"})
    if doc.get("owner_id") != current_user["id"]:
        raise HTTPException(status_code=403, detail={"code": "NOT_HOUSEHOLD_OWNER"})
    if len(doc.get("member_ids", [])) >= MAX_HOUSEHOLD_MEMBERS:
        raise HTTPException(status_code=409, detail={"code": "HOUSEHOLD_FULL", "max_members": MAX_HOUSEHOLD_MEMBERS})
    invite = generate_invite_token(household_id)
    return HouseholdInviteResponse(**invite)


@api_router.post("/household/join", response_model=HouseholdResponse)
async def join_household(
    body: HouseholdJoinRequest,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    if current_user.get("household_id"):
        raise HTTPException(status_code=409, detail={"code": "ALREADY_IN_HOUSEHOLD"})
    household_id = decode_invite_token(body.token)
    doc = await households_col.find_one({"_id": ObjectId(household_id)})
    if not doc:
        raise HTTPException(status_code=404, detail={"code": "HOUSEHOLD_NOT_FOUND"})
    if len(doc.get("member_ids", [])) >= MAX_HOUSEHOLD_MEMBERS:
        raise HTTPException(status_code=409, detail={"code": "HOUSEHOLD_FULL", "max_members": MAX_HOUSEHOLD_MEMBERS})
    await households_col.update_one(
        {"_id": ObjectId(household_id)},
        {"$addToSet": {"member_ids": current_user["id"]}},
    )
    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$set": {"household_id": household_id}},
    )
    doc = await households_col.find_one({"_id": ObjectId(household_id)})
    if not doc:
        # Supprimé entre l'ajout du membre et la relecture : réponse explicite
        # plutôt qu'une AttributeError sur None.
        raise HTTPException(status_code=404, detail={"code": "HOUSEHOLD_NOT_FOUND"})
    members = await _get_household_members(doc)
    logger.info("HOUSEHOLD_JOIN user=%s household=%s", current_user["id"], household_id)
    return HouseholdResponse(**household_response(doc, members_docs=members))


@api_router.post("/household/leave", status_code=204)
async def leave_household(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    household_id = current_user.get("household_id")
    if not household_id:
        raise HTTPException(status_code=404, detail={"code": "NO_HOUSEHOLD"})
    doc = await households_col.find_one({"_id": ObjectId(household_id)})
    if not doc:
        await users_col.update_one({"_id": ObjectId(current_user["id"])}, {"$unset": {"household_id": ""}})
        return Response(status_code=204)

    is_owner = doc.get("owner_id") == current_user["id"]
    other_members = [mid for mid in doc.get("member_ids", []) if mid != current_user["id"]]
    if is_owner and other_members:
        raise HTTPException(status_code=409, detail={"code": "OWNER_CANNOT_LEAVE_WITH_MEMBERS"})

    await users_col.update_one({"_id": ObjectId(current_user["id"])}, {"$unset": {"household_id": ""}})
    if is_owner:
        await households_col.delete_one({"_id": ObjectId(household_id)})
    else:
        await households_col.update_one(
            {"_id": ObjectId(household_id)},
            {"$pull": {"member_ids": current_user["id"]}},
        )
    logger.info("HOUSEHOLD_LEAVE user=%s household=%s owner=%s", current_user["id"], household_id, is_owner)
    return Response(status_code=204)


# ── Import automatique des tickets par email (BUG-050, phase 1) ──────────────
# Phase 1 : connexion/déconnexion OAuth Gmail uniquement (consentement,
# stockage chiffré du refresh_token). Aucune recherche ni parsing d'email —
# phase 2, hors périmètre. Nécessite GOOGLE_OAUTH_CLIENT_ID/SECRET et
# GMAIL_TOKEN_ENCRYPTION_KEY en variables d'environnement (non configurés par
# défaut : voir gmail_oauth_service.is_configured()).

@api_router.get("/integrations/gmail/auth-url", response_model=GmailAuthUrlResponse)
async def get_gmail_auth_url(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    if not gmail_oauth_service.is_configured():
        raise HTTPException(status_code=503, detail={"code": "GMAIL_OAUTH_NOT_CONFIGURED"})
    result = gmail_oauth_service.build_authorization_url(user_id=current_user["id"])
    return GmailAuthUrlResponse(**result)


@api_router.post("/integrations/gmail/connect", response_model=GmailConnectionStatusResponse)
async def connect_gmail(
    body: GmailConnectRequest,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    if not gmail_oauth_service.is_configured():
        raise HTTPException(status_code=503, detail={"code": "GMAIL_OAUTH_NOT_CONFIGURED"})
    try:
        state_user_id = gmail_oauth_service.decode_state_token(body.state)
    except ValueError as exc_1:
        raise HTTPException(status_code=400, detail={"code": "INVALID_OAUTH_STATE"}) from exc_1
    if state_user_id != current_user["id"]:
        raise HTTPException(status_code=400, detail={"code": "INVALID_OAUTH_STATE"})

    try:
        tokens = await gmail_oauth_service.exchange_code_for_tokens(code=body.code)
    except httpx.HTTPStatusError as exc:
        logger.warning("GMAIL_OAUTH échange de code échoué user=%s status=%s", current_user["id"], exc.response.status_code)
        raise HTTPException(status_code=400, detail={"code": "OAUTH_EXCHANGE_FAILED"}) from exc
    except gmail_oauth_service.GmailOAuthNotConfigured as exc_1:
        raise HTTPException(status_code=503, detail={"code": "GMAIL_OAUTH_NOT_CONFIGURED"}) from exc_1

    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        # Google n'envoie un refresh_token qu'à la première autorisation
        # (access_type=offline + prompt=consent) — sans lui, aucune synchronisation
        # future n'est possible : traiter comme un échec explicite plutôt qu'une
        # connexion silencieusement inopérante.
        raise HTTPException(status_code=400, detail={"code": "NO_REFRESH_TOKEN", "hint": "reconnect_required"})

    connected_at = utc_now().isoformat()
    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$set": {
            "gmail_connection": {
                "connected": True,
                "refresh_token_encrypted": gmail_oauth_service.encrypt_refresh_token(refresh_token),
                "connected_at": connected_at,
                "status": "connected",
            },
        }},
    )
    await track_business_event(
        business_events_col=business_events_col,
        user_id=current_user["id"],
        event_name="gmail_connected",
        event_category="premium",
        metadata_json={},
    )
    logger.info("GMAIL_OAUTH connecté user=%s", current_user["id"])
    return GmailConnectionStatusResponse(connected=True, connected_at=connected_at, status="connected")


@api_router.get("/integrations/gmail/status", response_model=GmailConnectionStatusResponse)
async def get_gmail_status(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    user_doc = await users_col.find_one({"_id": ObjectId(current_user["id"])}) or current_user
    connection = user_doc.get("gmail_connection") or {}
    return GmailConnectionStatusResponse(
        connected=bool(connection.get("connected")),
        connected_at=connection.get("connected_at"),
        status=connection.get("status", "disconnected"),
    )


@api_router.post("/integrations/gmail/disconnect", response_model=GmailConnectionStatusResponse)
async def disconnect_gmail(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    user_doc = await users_col.find_one({"_id": ObjectId(current_user["id"])}) or current_user
    connection = user_doc.get("gmail_connection") or {}
    encrypted = connection.get("refresh_token_encrypted")
    if encrypted:
        refresh_token = gmail_oauth_service.decrypt_refresh_token(encrypted)
        if refresh_token:
            await gmail_oauth_service.revoke_token(token=refresh_token)
    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$unset": {"gmail_connection": ""}},
    )
    await track_business_event(
        business_events_col=business_events_col,
        user_id=current_user["id"],
        event_name="gmail_disconnected",
        event_category="premium",
        metadata_json={},
    )
    logger.info("GMAIL_OAUTH déconnecté user=%s", current_user["id"])
    return GmailConnectionStatusResponse(connected=False, connected_at=None, status="disconnected")


# ── Import automatique des tickets — boîte mail partagée (BUG-051/054) ───────
# L'utilisateur transfère lui-même ses tickets reçus par email vers UNE adresse
# unique, partagée par tous les utilisateurs premium (pas d'adresse par
# utilisateur, pas de domaine dédié à posséder). L'app relève cette boîte par
# sondage périodique (IMAP, cf. /internal/email-import/poll et
# email_import_service.py) — pas de webhook temps réel, contrairement à BUG-051
# initial (Brevo Inbound Parsing, abandonné : coûteux à mettre en place pour
# l'utilisateur — domaine + MX + fournisseur d'inbound parsing). L'utilisateur
# est retrouvé via l'adresse d'expéditeur du mail transféré (comparée à
# users.email) plutôt que via un suffixe d'adresse — geste actif et volontaire,
# pas de lecture automatisée d'une boîte tierce, pas d'OAuth par utilisateur,
# pas de scope Google sensible à faire vérifier (c'est notre propre boîte, pas
# celle d'un utilisateur). Fonctionnalité premium, comme l'OCR manuel dont elle
# réutilise le même quota (FEATURE_OCR). cf. AUDIT_BUGS.md BUG-054 pour la
# discussion complète des compromis (usurpation d'expéditeur : risque réel mais
# sans bénéfice pour l'attaquant, et généralement filtré en amont par les
# vérifications SPF/DKIM/DMARC des fournisseurs mail).

@api_router.get("/integrations/email-import/address", response_model=EmailImportAddressResponse)
async def get_email_import_address(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    billing_doc = await resolve_billing_user_doc(current_user, users_col=users_col, households_col=households_col)
    plan = resolve_plan(billing_doc)
    if plan != PREMIUM_PLAN:
        raise HTTPException(status_code=403, detail={"code": "PREMIUM_REQUIRED", "feature": "email_import"})
    if not email_import_service.is_configured():
        return EmailImportAddressResponse(configured=False, address=None)
    return EmailImportAddressResponse(configured=True, address=email_import_service.get_import_address())


async def _process_inbound_email_message(sender_email: str, subject: str, email_text: str) -> None:
    """Traite UN email relevé dans la boîte partagée — résout l'utilisateur
    depuis l'adresse d'expéditeur, vérifie le plan et le quota, parse via
    Gemini, ajoute au stock. Best-effort à chaque étape : un email non
    exploitable est ignoré et journalisé, jamais une exception qui empêcherait
    l'appelant de marquer l'email comme traité (cf. /internal/email-import/poll)."""
    if not sender_email:
        logger.info("EMAIL_IMPORT email sans expéditeur exploitable (sujet=%s)", subject)
        await track_business_event(
            business_events_col=business_events_col,
            user_id=None,
            event_name="email_import_sender_missing",
            event_category="premium",
        )
        return

    user_doc = await users_col.find_one({"email": sender_email})
    if not user_doc:
        logger.info("EMAIL_IMPORT expéditeur non reconnu — aucun utilisateur associé")
        await track_business_event(
            business_events_col=business_events_col,
            user_id=None,
            event_name="email_import_sender_unrecognized",
            event_category="premium",
        )
        return
    uid = str(user_doc["_id"])
    current_user = {"id": uid, "is_premium": user_doc.get("is_premium", False)}

    billing_doc = await resolve_billing_user_doc(user_doc, users_col=users_col, households_col=households_col)
    if resolve_plan(billing_doc) != PREMIUM_PLAN:
        logger.info("EMAIL_IMPORT user=%s non premium — email ignoré", uid)
        await track_business_event(
            business_events_col=business_events_col,
            user_id=uid,
            event_name="email_import_non_premium",
            event_category="premium",
        )
        return

    if not email_text:
        logger.info("EMAIL_IMPORT user=%s aucun corps de texte exploitable", uid)
        await track_business_event(
            business_events_col=business_events_col,
            user_id=uid,
            event_name="email_import_empty_body",
            event_category="premium",
        )
        return

    try:
        quota_context = await _enforce_feature_access(current_user=current_user, feature=FEATURE_OCR, consume_quota=True)
    except HTTPException as exc:
        logger.info("EMAIL_IMPORT user=%s quota OCR épuisé — email ignoré (%s)", uid, exc.detail)
        await track_business_event(
            business_events_col=business_events_col,
            user_id=uid,
            event_name="email_import_quota_exhausted",
            event_category="premium",
        )
        return

    try:
        result = await parse_email_receipt_text(
            current_user=current_user,
            email_text=email_text,
            normalizations_col=ocr_normalizations_col,
            products_cache_col=products_cache_col,
            food_defaults_col=food_defaults_col,
        )
    except Exception as exc:
        await _refund_feature_quota(user_id=uid, feature=FEATURE_OCR, quota_context=quota_context)
        logger.warning("EMAIL_IMPORT user=%s échec parsing Gemini: %s", uid, exc)
        await track_business_event(
            business_events_col=business_events_col,
            user_id=uid,
            event_name="email_import_parse_failed",
            event_category="premium",
        )
        return

    items = result.get("items") or []
    if not items:
        await _refund_feature_quota(user_id=uid, feature=FEATURE_OCR, quota_context=quota_context)
        logger.info(
            "EMAIL_IMPORT user=%s aucun article alimentaire détecté (sujet=%s)",
            uid, subject,
        )
        await track_business_event(
            business_events_col=business_events_col,
            user_id=uid,
            event_name="email_import_no_items",
            event_category="premium",
        )
        return

    now_iso = utc_now().isoformat()
    inserted = 0
    for parsed_item in items:
        name = str(parsed_item.get("normalized_title") or parsed_item.get("name") or "").strip()
        if not name:
            continue
        stock_create = StockItemCreate(
            name=name,
            brand=parsed_item.get("brand") or "",
            image_url=parsed_item.get("image_url") or "",
            category=parsed_item.get("category"),
            quantity=str(parsed_item.get("quantity") or 1),
            food_category=parsed_item.get("food_category"),
            expiry_date=parsed_item.get("estimated_expiration_date"),
        )
        resolved_food_category = _resolve_stock_food_category(stock_create)
        resolved_storage_zone = _resolve_stock_storage_zone(stock_create, resolved_food_category)
        doc = stock_create.model_dump()
        doc["user_id"] = uid
        doc["added_date"] = now_iso
        doc["status"] = "active"
        doc["consumed_date"] = None
        doc["thrown_date"] = None
        doc["food_category"] = resolved_food_category
        doc["storageZone"] = resolved_storage_zone
        # BUG-073 : la date provient de `estimated_expiration_date`, une
        # estimation du moteur OCR — jamais une DLC lue ni une saisie.
        doc["expiry_source"] = "estimated" if doc.get("expiry_date") else None
        doc["source"] = "email_import"
        await stock_col.insert_one(doc)
        inserted += 1

    await track_service_usage(
        service_usage_logs_col=service_usage_logs_col,
        user_id=uid,
        service_name="ocr",
        action_name="email_import",
        units_consumed=1,
        estimated_cost=float(os.getenv("OCR_ESTIMATED_COST_EUR", "0.01")),
        plan_type_at_time=resolve_plan_type_at_time(billing_doc),
        metadata_json={"items_count": inserted},
    )
    await track_business_event(
        business_events_col=business_events_col,
        user_id=uid,
        event_name="email_import_succeeded" if inserted else "email_import_empty",
        event_category="premium",
        metadata_json={"items_count": inserted, "merchant": result.get("merchant")},
    )
    logger.info("EMAIL_IMPORT user=%s ticket importé — %d article(s) ajoutés", uid, inserted)

    if inserted:
        push_tokens = user_doc.get("push_tokens") or []
        if push_tokens:
            try:
                await send_expo_push(
                    push_tokens,
                    "Ticket importé automatiquement",
                    f"{inserted} article(s) ajouté(s) à votre stock depuis votre email.",
                )
            except Exception as exc:
                logger.warning("EMAIL_IMPORT push notification échouée user=%s: %s", uid, exc)


@api_router.post("/internal/email-import/poll", include_in_schema=False)
async def run_email_import_poll(request: Request):
    """Relève la boîte mail partagée (IMAP) et traite les emails non lus.

    Appelé par un cron externe (.github/workflows/email-import-cron.yml), même
    convention que /internal/alerts/run — Render ne garantit pas la
    disponibilité continue du process pour une boucle interne avec sleep.
    Protégé par un jeton statique (EMAIL_IMPORT_CRON_TOKEN), même convention
    que ALERTS_CRON_TOKEN.

    Chaque email est déplacé vers le dossier `KeepEat/Traites` juste après sa
    tentative de traitement (réussie ou non) pour ne jamais le retraiter en
    boucle — un email non exploitable est journalisé, jamais une exception
    qui ferait échouer tout le passage. Ce dossier sert aussi d'historique
    consultable directement dans la boîte mail."""
    cron_token = os.getenv("EMAIL_IMPORT_CRON_TOKEN", "").strip()
    if not cron_token:
        raise HTTPException(status_code=503, detail="EMAIL_IMPORT_CRON_TOKEN not configured")
    if request.headers.get("Authorization") != f"Bearer {cron_token}":
        raise HTTPException(status_code=401, detail="Unauthorized")

    if not email_import_service.is_configured():
        return {"ok": True, "processed": 0}

    messages = await asyncio.to_thread(email_import_service.fetch_unseen_emails)
    processed = 0
    for message in messages:
        try:
            await _process_inbound_email_message(message["sender"], message["subject"], message["text"])
        except Exception:
            logger.exception("EMAIL_IMPORT échec traitement d'un email (uid=%s)", message.get("uid"))
        finally:
            try:
                await asyncio.to_thread(email_import_service.move_to_processed, message["uid"])
            except Exception:
                logger.exception("EMAIL_IMPORT échec déplacement vers %s (uid=%s)", email_import_service._PROCESSED_MAILBOX, message.get("uid"))
            processed += 1

    logger.info("EMAIL_IMPORT_CRON completed processed=%d", processed)
    return {"ok": True, "processed": processed}


@api_router.post("/billing/google/rtdn")
async def google_play_rtdn(request: Request):
    """
    Webhook Pub/Sub pour les Real-Time Developer Notifications (RTDN) Google Play.
    Google Cloud Pub/Sub envoie : {"message": {"data": "<base64_json>"}, "subscription": "..."}
    Toujours retourner HTTP 200 pour éviter les re-livraisons exponentielles Pub/Sub.

    Configuration requise dans Google Play Console > Monétisation > Configuration > Notifications :
      - Définir GOOGLE_RTDN_TOKEN, puis créer la souscription push Pub/Sub vers
        https://keepeat-backend.onrender.com/api/billing/google/rtdn?token=<valeur>
        Pub/Sub ne peut pas envoyer d'en-tête personnalisé : le secret DOIT passer
        par la query string. L'en-tête `Authorization: Bearer <valeur>` reste
        accepté pour les tests manuels (curl).

    L'authentification est OBLIGATOIRE (BUG-063) : sans `GOOGLE_RTDN_TOKEN`, la
    route répond 503 au lieu d'accepter n'importe quelle requête. Auparavant un
    secret absent désactivait silencieusement le contrôle, laissant quiconque
    connaissant l'URL activer ou couper le Premium d'un porteur de jeton. Même
    convention que `run_alerts_cron` / `run_email_import_poll`.
    """
    rtdn_token = os.getenv("GOOGLE_RTDN_TOKEN", "").strip()
    if not rtdn_token:
        logger.error("RTDN reçu mais GOOGLE_RTDN_TOKEN non configuré — requête rejetée")
        raise HTTPException(status_code=503, detail="GOOGLE_RTDN_TOKEN not configured")
    if not rtdn_request_is_authorized(
        expected_token=rtdn_token,
        auth_header=request.headers.get("Authorization", ""),
        query_token=request.query_params.get("token", ""),
    ):
        raise HTTPException(status_code=401, detail="Unauthorized")

    try:
        body = await request.json()
    except Exception:
        return {"ok": True}

    message = body.get("message", {})
    data_b64 = message.get("data", "")
    if not data_b64:
        return {"ok": True}

    try:
        notification = json.loads(base64.b64decode(data_b64).decode("utf-8"))
    except Exception as exc:
        logger.warning("RTDN base64 decode failed: %s", exc)
        return {"ok": True}

    sub_notif = notification.get("subscriptionNotification", {})
    notif_type = sub_notif.get("notificationType")
    purchase_token = sub_notif.get("purchaseToken", "").strip()
    subscription_id = sub_notif.get("subscriptionId", "")

    logger.info("RTDN notificationType=%s subscriptionId=%s", notif_type, subscription_id)

    if not purchase_token:
        return {"ok": True}

    # Correspondance numéro → effet : cf. backend/google_play_billing.py, qui
    # porte les numéros officiels (les commentaires précédents ici étaient faux)
    # et le traitement des états jusque-là ignorés (5=ON_HOLD, 10=PAUSED) ou mal
    # traités (3=CANCELED coupait les droits déjà payés, 6=IN_GRACE_PERIOD
    # coupait l'accès d'un abonné dont le paiement était simplement en cours de
    # nouvelle tentative).
    action = action_for_notification(notif_type)
    try:
        if action is SubscriptionAction.ACTIVATE:
            await _handle_subscription_active(purchase_token, subscription_id)
        elif action is SubscriptionAction.KEEP_UNTIL_EXPIRY:
            await _handle_subscription_canceled(purchase_token, subscription_id)
        elif action is SubscriptionAction.DEACTIVATE:
            await _handle_subscription_inactive(
                purchase_token, reason=f"rtdn_{notif_type}"
            )
        else:
            logger.info("RTDN sans effet sur les droits notificationType=%s", notif_type)
    except Exception as exc:
        # Ne PAS avaler l'erreur (BUG-063) : un 5xx fait redélivrer le message
        # par Pub/Sub, ce qui est exactement le mécanisme de reprise attendu.
        # Les messages illisibles renvoient 200 plus haut, eux, car les rejouer
        # ne changerait rien.
        logger.exception("RTDN processing error notificationType=%s: %s", notif_type, exc)
        raise HTTPException(status_code=500, detail="RTDN processing failed") from exc

    return {"ok": True}


@api_router.post("/internal/alerts/run", include_in_schema=False)
async def run_alerts_cron(request: Request):
    """Déclenche un passage des vérifications d'alertes (rappels produits,
    inactivité, péremption J-2/J-0, résumé hebdomadaire).

    Appelé par un cron externe (.github/workflows/alerts-cron.yml) plutôt que par
    une boucle interne au process — voir le commentaire dans `lifespan()`. Chaque
    vérification a son propre garde-fou anti-doublon (clé stockée dans
    `user_alerts_col`), donc des appels rapprochés ou redondants sont sans danger :
    ils se contentent de ne rien renvoyer si une alerte a déjà été envoyée.

    Protégé par un jeton statique (ALERTS_CRON_TOKEN), même convention que le
    webhook Google Play RTDN (`GOOGLE_RTDN_TOKEN`).
    """
    cron_token = os.getenv("ALERTS_CRON_TOKEN", "").strip()
    if not cron_token:
        raise HTTPException(status_code=503, detail="ALERTS_CRON_TOKEN not configured")
    if request.headers.get("Authorization") != f"Bearer {cron_token}":
        raise HTTPException(status_code=401, detail="Unauthorized")

    deps = app.state.alert_deps
    checks = [
        ("recalls", check_recalls_and_notify),
        ("inactivity", check_inactivity_and_notify),
        ("daily_expiry", check_daily_expiry_alert),
        ("weekly_expiry", check_weekly_expiry_summary),
    ]
    results: dict[str, str] = {}
    for name, check in checks:
        try:
            await check(deps)
            results[name] = "ok"
        except Exception as exc:
            logger.error("ALERTS_CRON check=%s failed: %s", name, exc)
            results[name] = f"error: {exc}"

    logger.info("ALERTS_CRON completed results=%s", results)
    return {"ran_at": utc_now().isoformat(), "results": results}


# -----------------------------------------------------------------------------
# Admin routes
# -----------------------------------------------------------------------------

@api_router.put("/admin/users/{email}/set-premium")
async def set_premium(
    email: str,
    premium: bool = Query(True),
    admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Met à jour le statut premium d'un utilisateur (admin authentifié)."""
    admin_email = str(admin_user.get("email", "")).strip().lower()
    logger.info(
        "ADMIN_ACTION action=set_premium target_email=%s premium=%s actor=%s",
        email.lower(),
        premium,
        admin_email or "unknown",
    )
    res = await users_col.update_one(
        {"email": email.lower()},
        {"$set": {"is_premium": premium}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="User not found")
    return {"ok": True, "email": email.lower(), "is_premium": premium}


# -----------------------------------------------------------------------------
# Stock routes (auth required — isolated by user_id)
# -----------------------------------------------------------------------------

_ALLOWED_STOCK_STATUSES = {"active", "consumed", "thrown", "expired"}
_ALLOWED_STOCK_FOOD_CATEGORIES = {"frais", "proteines", "legumes", "feculents", "desserts", "boissons", "epicerie", "autres"}
_ALLOWED_STORAGE_ZONES = {"frigo", "placard", "congelateur"}


def _resolve_stock_food_category(item: StockItemCreate) -> str:
    candidate = str(item.food_category or "").strip().lower()
    if candidate in _ALLOWED_STOCK_FOOD_CATEGORIES:
        return candidate
    return infer_food_category(ProductBase(**item.model_dump()))


def _resolve_stock_storage_zone(item: StockItemCreate, food_category: str) -> str | None:
    zone = str(item.storageZone or "").strip().lower()
    if zone in _ALLOWED_STORAGE_ZONES:
        return zone
    if food_category in _FRIGO_CATS:
        return "frigo"
    if food_category in _PLACARD_CATS:
        return "placard"
    return None


_ZONE_TO_SHELF_LIFE_KEY = {"frigo": "fridge", "placard": "pantry", "congelateur": "freezer"}


async def _apply_food_defaults_fallback(
    *, name: str, food_category: str, storage_zone: str | None, expiry_date: str | None,
) -> tuple[str | None, str | None]:
    """Complète storageZone/expiry_date manquants via le cache food_defaults,
    IA (Gemini) en tout dernier recours sur cache-miss uniquement (cf.
    resolve_food_defaults — plafond mensuel global + repli silencieux déjà
    géré à l'intérieur). Ne modifie jamais une valeur déjà connue."""
    if storage_zone is not None and expiry_date:
        return storage_zone, expiry_date
    gemini_key = os.environ.get("GEMINI_FOOD_DEFAULTS_API_KEY") or os.environ.get("GEMINI_OCR_API_KEY") or None
    food_defaults = await resolve_food_defaults(
        name=name,
        food_category=food_category,
        food_defaults_col=food_defaults_col,
        service_usage_logs_col=service_usage_logs_col,
        gemini_api_key=gemini_key,
        gemini_model=os.environ.get("GEMINI_FOOD_DEFAULTS_MODEL") or os.environ.get("GEMINI_OCR_MODEL"),
    )
    if not food_defaults:
        return storage_zone, expiry_date

    resolved_zone = storage_zone or food_defaults.get("storage_zone")
    resolved_expiry = expiry_date
    if not resolved_expiry:
        shelf_days_map = food_defaults.get("shelf_life_days") or {}
        shelf_key = _ZONE_TO_SHELF_LIFE_KEY.get(resolved_zone or "placard", "pantry")
        days = shelf_days_map.get(shelf_key)
        if isinstance(days, int) and days > 0:
            resolved_expiry = (utc_now().date() + timedelta(days=days)).isoformat()
    return resolved_zone, resolved_expiry

@api_router.get("/stock", response_model=List[StockItem])
async def get_stock(
    status: str = "active",
    limit: int = Query(default=1000, ge=1, le=2000),
    skip: int = Query(default=0, ge=0),
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    if status not in _ALLOWED_STOCK_STATUSES:
        raise HTTPException(status_code=422, detail=f"Statut invalide. Valeurs acceptées : {sorted(_ALLOWED_STOCK_STATUSES)}")
    scope_ids = await _resolve_stock_scope_ids(current_user)
    cursor = (
        stock_col.find({**_stock_scope_match(scope_ids), "status": status})
        .sort("added_date", -1)
        .skip(skip)
        .limit(limit)
    )
    docs = await cursor.to_list(length=limit)
    return [serialize_mongo(d) for d in docs]


@api_router.post("/stock", response_model=StockItem)
async def add_stock(
    item: StockItemCreate,
    request: Request,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    # BUG-065 : déduplication d'un ajout rejoué. Le client envoie un identifiant
    # stable par action (`X-Mutation-Id`) : si la réponse d'un premier POST se
    # perd (réseau coupé juste après l'écriture), le rejeu doit retrouver
    # l'article créé au lieu d'en créer un doublon. Sans en-tête, comportement
    # inchangé.
    client_mutation_id = (request.headers.get("X-Mutation-Id") or "").strip()[:64]
    if client_mutation_id:
        already = await stock_col.find_one({
            "user_id": current_user["id"],
            "client_mutation_id": client_mutation_id,
        })
        if already:
            logger.info(
                "STOCK add rejoué (mutation déjà appliquée) user=%s", current_user["id"]
            )
            return serialize_mongo(already)

    resolved_food_category = _resolve_stock_food_category(item)
    resolved_storage_zone = _resolve_stock_storage_zone(item, resolved_food_category)
    resolved_storage_zone, resolved_expiry_date = await _apply_food_defaults_fallback(
        name=item.name,
        food_category=resolved_food_category,
        storage_zone=resolved_storage_zone,
        expiry_date=item.expiry_date,
    )
    doc = item.model_dump()
    doc["user_id"] = current_user["id"]
    doc["added_date"] = utc_now().isoformat()
    doc["status"] = "active"
    doc["consumed_date"] = None
    doc["thrown_date"] = None
    doc["food_category"] = resolved_food_category
    doc["storageZone"] = resolved_storage_zone
    doc["expiry_date"] = resolved_expiry_date
    # BUG-073 : tracer d'où vient la date. Une date fournie par le client garde
    # la provenance qu'il déclare (DLC lue au scan, ou saisie manuelle) ; une
    # date que le serveur a dû déduire d'une durée de conservation est marquée
    # comme estimation, pour que l'app puisse le dire à l'utilisateur au lieu de
    # présenter une supposition comme une certitude.
    if item.expiry_date:
        doc["expiry_source"] = item.expiry_source or "manual"
    elif resolved_expiry_date:
        doc["expiry_source"] = "estimated"
    else:
        doc["expiry_source"] = None
    if client_mutation_id:
        doc["client_mutation_id"] = client_mutation_id

    try:
        res = await stock_col.insert_one(doc)
    except DuplicateKeyError:
        # Deux rejeux concurrents du même ajout : l'index unique a tranché,
        # on renvoie l'article gagnant plutôt qu'une erreur (BUG-065).
        existing = await stock_col.find_one({
            "user_id": current_user["id"],
            "client_mutation_id": client_mutation_id,
        })
        if existing:
            return serialize_mongo(existing)
        raise
    created = await stock_col.find_one({"_id": res.inserted_id})
    await track_business_event(
        business_events_col=business_events_col,
        user_id=current_user["id"],
        event_name="product_added",
        event_category="stock",
        metadata_json={"food_category": doc.get("food_category"), "has_expiry_date": bool(doc.get("expiry_date"))},
    )
    onboarding_update = await users_col.update_one(
        {"_id": ObjectId(current_user["id"]), "onboarding_completed_at": {"$exists": False}},
        {"$set": {"onboarding_completed_at": utc_now().isoformat()}},
    )
    if getattr(onboarding_update, "modified_count", 0) > 0:
        await track_business_event(
            business_events_col=business_events_col,
            user_id=current_user["id"],
            event_name="onboarding_completed",
            event_category="lifecycle",
            metadata_json={"trigger": "first_product_added"},
        )
    return serialize_mongo(created)


@api_router.put("/stock/{item_id}", response_model=StockItem)
async def update_stock(
    item_id: str,
    item: StockItemUpdate,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    try:
        oid = ObjectId(item_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid item id") from exc

    scope_ids = await _resolve_stock_scope_ids(current_user)
    update_data = item.model_dump(exclude_unset=True)
    if not update_data:
        existing = await stock_col.find_one({"_id": oid, **_stock_scope_match(scope_ids)})
        if not existing:
            raise HTTPException(status_code=404, detail="Item not found")
        return serialize_mongo(existing)

    res = await stock_col.update_one(
        {"_id": oid, "status": "active", **_stock_scope_match(scope_ids)},
        {"$set": update_data},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Active item not found")

    updated = await stock_col.find_one({"_id": oid, **_stock_scope_match(scope_ids)})
    await track_business_event(
        business_events_col=business_events_col,
        user_id=current_user["id"],
        event_name="product_updated",
        event_category="stock",
        metadata_json={"updated_fields": list(update_data.keys())[:20]},
    )
    return serialize_mongo(updated)


@api_router.post("/stock/{item_id}/consume")
async def consume_item(
    item_id: str,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    try:
        oid = ObjectId(item_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid item id") from exc

    scope_ids = await _resolve_stock_scope_ids(current_user)
    res = await stock_col.update_one(
        {"_id": oid, **_stock_scope_match(scope_ids)},
        {"$set": {"status": "consumed", "consumed_date": utc_now().isoformat()}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Item not found")
    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$set": {"last_stock_action": utc_now().isoformat()}},
    )
    await track_business_event(
        business_events_col=business_events_col,
        user_id=current_user["id"],
        event_name="stock_consumed",
        event_category="stock",
        metadata_json={"item_id": item_id},
    )
    return {"ok": True}


@api_router.post("/stock/{item_id}/throw")
async def throw_item(
    item_id: str,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    try:
        oid = ObjectId(item_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid item id") from exc

    scope_ids = await _resolve_stock_scope_ids(current_user)
    res = await stock_col.update_one(
        {"_id": oid, **_stock_scope_match(scope_ids)},
        {"$set": {"status": "thrown", "thrown_date": utc_now().isoformat()}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Item not found")
    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$set": {"last_stock_action": utc_now().isoformat()}},
    )
    return {"ok": True}


@api_router.post("/stock/{item_id}/restore")
async def restore_item(
    item_id: str,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    try:
        oid = ObjectId(item_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid item id") from exc

    scope_ids = await _resolve_stock_scope_ids(current_user)
    res = await stock_col.update_one(
        {"_id": oid, **_stock_scope_match(scope_ids)},
        {"$set": {"status": "active", "consumed_date": None, "thrown_date": None}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Item not found")

    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$set": {"last_stock_action": utc_now().isoformat()}},
    )
    return {"ok": True}


@api_router.get("/stock/priority", response_model=List[StockItem])
async def get_priority_items(current_user: Dict[str, Any] = Depends(_get_current_user)):
    scope_ids = await _resolve_stock_scope_ids(current_user)
    docs = await _compute_priority_items(
        scope_ids=scope_ids,
        lead_days=3,
        reminders_enabled=True,
    )
    return [serialize_mongo(d) for d in docs]


def _priority_refresh_state_id(user_id: str) -> str:
    return f"priority_refresh_state:{user_id}"


async def _compute_priority_items(*, scope_ids: list[str], lead_days: int, reminders_enabled: bool) -> list[dict[str, Any]]:
    if not reminders_enabled:
        return []

    threshold = (utc_now().date() + timedelta(days=lead_days)).strftime("%Y-%m-%d")
    cursor = stock_col.find({
        **_stock_scope_match(scope_ids),
        "status": "active",
        "expiry_date": {"$nin": [None, ""], "$lte": threshold},
    }).sort("expiry_date", 1)
    return await cursor.to_list(length=500)


@api_router.post("/stock/priority/refresh", response_model=PriorityRefreshResponse)
async def refresh_priority_items(
    body: PriorityRefreshBody,
    request: Request,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    state_id = _priority_refresh_state_id(current_user["id"])
    previous_state = await app_state_col.find_one({"_id": state_id})
    logger.info(
        "Priority refresh request user=%s method=%s path=%s payload=%s",
        current_user["id"],
        request.method,
        str(request.url.path),
        body.model_dump(),
    )
    try:
        scope_ids = await _resolve_stock_scope_ids(current_user)
        docs = await _compute_priority_items(
            scope_ids=scope_ids,
            lead_days=body.lead_days,
            reminders_enabled=body.reminders_enabled,
        )
        items = [serialize_mongo(d) for d in docs]
        refreshed_at = utc_now().isoformat()
        item_ids = [item["id"] for item in items]

        state_doc = build_priority_refresh_state(
            previous_state,
            succeeded=True,
            last_refresh_at=refreshed_at,
            item_ids=item_ids,
            count=len(item_ids),
            lead_days=body.lead_days,
            reminders_enabled=body.reminders_enabled,
        )
        await app_state_col.update_one(
            {"_id": state_id},
            {"$set": state_doc},
            upsert=True,
        )

        payload = PriorityRefreshResponse(
            items=items,
            last_refresh_at=refreshed_at,
            count=len(item_ids),
            lead_days_used=body.lead_days,
            reminders_enabled=body.reminders_enabled,
        )
        logger.info(
            "Priority refresh success user=%s method=%s path=%s count=%d last_refresh_at=%s",
            current_user["id"],
            request.method,
            str(request.url.path),
            payload.count,
            payload.last_refresh_at,
        )
        return payload
    except HTTPException:
        raise
    except Exception as exc:
        preserved_state = build_priority_refresh_state(
            previous_state,
            succeeded=False,
            last_refresh_at=utc_now().isoformat(),
            item_ids=[],
            count=0,
            lead_days=body.lead_days,
            reminders_enabled=body.reminders_enabled,
        )
        if preserved_state:
            await app_state_col.update_one(
                {"_id": state_id},
                {"$set": preserved_state},
                upsert=True,
            )
        logger.exception(
            "Priority refresh failed user=%s method=%s path=%s payload=%s",
            current_user["id"],
            request.method,
            str(request.url.path),
            body.model_dump(),
        )
        raise HTTPException(status_code=500, detail={"message": "Impossible de mettre à jour les produits prioritaires.", "reason": str(exc)}) from exc


@api_router.get("/stock/history")
async def get_stock_history(
    limit: int = Query(default=15, le=50),
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Produits récemment consommés/jetés (60j), dédupliqués par nom — pour le réajout rapide."""
    scope_ids = await _resolve_stock_scope_ids(current_user)
    since = (utc_now() - timedelta(days=60)).isoformat()
    cursor = stock_col.find({
        **_stock_scope_match(scope_ids),
        "status": {"$in": ["consumed", "thrown"]},
        "added_date": {"$gte": since},
    }).sort("added_date", -1).limit(200)
    items = await cursor.to_list(length=200)

    seen: set[str] = set()
    result = []
    for item in items:
        key = item.get("name", "").lower().strip()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append({
            "name": item["name"],
            "brand": item.get("brand") or "",
            "image_url": item.get("image_url") or "",
            "category": item.get("category") or "",
            "food_category": item.get("food_category") or "",
            "barcode": item.get("barcode") or "",
            "shelf_life_fridge": item.get("shelf_life_fridge"),
            "shelf_life_pantry": item.get("shelf_life_pantry"),
            "shelf_life_freezer": item.get("shelf_life_freezer"),
            "shelf_life_category": item.get("shelf_life_category") or "",
            "shelf_life_tips": item.get("shelf_life_tips") or "",
        })
        if len(result) >= limit:
            break
    return result


@api_router.get("/stats", response_model=StatsResponse)
async def get_stats(current_user: Dict[str, Any] = Depends(_get_current_user)):
    scope_ids = await _resolve_stock_scope_ids(current_user)
    today_str = utc_now().strftime("%Y-%m-%d")
    in_3_days_str = (utc_now() + timedelta(days=3)).strftime("%Y-%m-%d")
    week_ago = (utc_now() - timedelta(days=7)).isoformat()

    # Agrégation unique côté MongoDB — aucun document rapatrié en RAM
    pipeline: list[dict[str, Any]] = [
        {"$match": {**_stock_scope_match(scope_ids), "status": "active"}},
        {
            "$group": {
                "_id": None,
                "total": {"$sum": 1},
                "expired": {
                    "$sum": {
                        "$cond": [
                            {"$and": [
                                {"$ne": ["$expiry_date", None]},
                                {"$lt": ["$expiry_date", today_str]},
                            ]},
                            1, 0,
                        ]
                    }
                },
                "expiring_soon": {
                    "$sum": {
                        "$cond": [
                            {"$and": [
                                {"$ne": ["$expiry_date", None]},
                                {"$gte": ["$expiry_date", today_str]},
                                {"$lte": ["$expiry_date", in_3_days_str]},
                            ]},
                            1, 0,
                        ]
                    }
                },
            }
        },
    ]
    agg = await stock_col.aggregate(pipeline).to_list(length=1)
    counts = agg[0] if agg else {"total": 0, "expired": 0, "expiring_soon": 0}

    consumed_this_week = await stock_col.count_documents(
        {**_stock_scope_match(scope_ids), "status": "consumed", "consumed_date": {"$gte": week_ago}}
    )
    thrown_this_week = await stock_col.count_documents(
        {**_stock_scope_match(scope_ids), "status": "thrown", "thrown_date": {"$gte": week_ago}}
    )

    return StatsResponse(
        total_items=counts["total"],
        expiring_soon=counts["expiring_soon"],
        expired=counts["expired"],
        consumed_this_week=consumed_this_week,
        thrown_this_week=thrown_this_week,
    )


@api_router.get("/product/{barcode}", response_model=ProductLookupResponse)
async def get_product(
    barcode: str,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    # Valider le format barcode : chiffres uniquement, 4 à 14 caractères (EAN-8, EAN-13, UPC-A…)
    if not barcode.isdigit() or not (4 <= len(barcode) <= 14):
        raise HTTPException(status_code=422, detail="Format de barcode invalide (4-14 chiffres)")
    if is_test_env() and mock_openfoodfacts_enabled():
        if barcode == "4010000000000":
            raise HTTPException(status_code=401, detail="Mocked lookup unauthorized")
        if barcode == "5000000000000":
            raise HTTPException(status_code=500, detail="Mocked lookup internal error")
        known = TEST_FIXTURES["products"]["known"]
        product = ProductBase(**known) if barcode == known["barcode"] else None
        shelf_life = infer_shelf_life(product if product else ProductBase(barcode=barcode))
        return ProductLookupResponse(found=product is not None, product=product, shelf_life=shelf_life)
    ensure_external_allowed("openfoodfacts")
    product = await lookup_product_openfoodfacts(barcode, products_cache_col)
    await track_service_usage(
        service_usage_logs_col=service_usage_logs_col,
        user_id=current_user["id"],
        service_name="openfoodfacts",
        action_name="product_lookup",
        units_consumed=1,
        estimated_cost=float(os.getenv("OPENFOODFACTS_ESTIMATED_COST_EUR", "0")),
        plan_type_at_time="unknown",
        metadata_json={"barcode": barcode, "found": bool(product)},
    )
    shelf_life = infer_shelf_life(product if product else ProductBase(barcode=barcode))
    if shelf_life.category_fr == "Général" and product and product.name.strip():
        gemini_key = os.environ.get("GEMINI_FOOD_DEFAULTS_API_KEY") or os.environ.get("GEMINI_OCR_API_KEY") or None
        food_defaults = await resolve_food_defaults(
            name=product.name,
            food_category=infer_food_category(product),
            food_defaults_col=food_defaults_col,
            service_usage_logs_col=service_usage_logs_col,
            gemini_api_key=gemini_key,
            gemini_model=os.environ.get("GEMINI_FOOD_DEFAULTS_MODEL") or os.environ.get("GEMINI_OCR_MODEL"),
        )
        if food_defaults:
            shelf_days = food_defaults.get("shelf_life_days") or {}
            shelf_life = ShelfLife(
                category_fr=shelf_life.category_fr,
                refrigerator_days=shelf_days.get("fridge"),
                freezer_days=shelf_days.get("freezer"),
                pantry_days=shelf_days.get("pantry"),
                tips_fr=shelf_life.tips_fr,
            )
    return ProductLookupResponse(
        found=product is not None,
        product=product,
        shelf_life=shelf_life,
    )


# -----------------------------------------------------------------------------
# -----------------------------------------------------------------------------
# Push tokens
# -----------------------------------------------------------------------------

@api_router.post("/push-token", status_code=204)
async def register_push_token(
    body: PushTokenBody,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Enregistre le push token Expo de l'appareil pour l'utilisateur courant."""
    if is_test_env() and (mock_push_enabled() or external_services_disabled()):
        logger.info("TEST_MODE push token registration mocked user=%s", current_user["id"])
        return
    if not body.token.startswith(("ExponentPushToken[", "ExpoPushToken[")):
        raise HTTPException(status_code=400, detail="Invalid Expo push token format")
    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$addToSet": {"push_tokens": body.token}},
    )


@api_router.delete("/push-token", status_code=204)
async def unregister_push_token(
    body: PushTokenBody,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Supprime le push token de l'appareil (à appeler lors de la déconnexion)."""
    if is_test_env() and (mock_push_enabled() or external_services_disabled()):
        logger.info("TEST_MODE push token unregistration mocked user=%s", current_user["id"])
        return
    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$pull": {"push_tokens": body.token}},
    )


@api_router.get("/recalls/status")
async def get_recalls_status(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Retourne la date du dernier check rappel.conso (visible dans les paramètres)."""
    doc = await app_state_col.find_one({"key": "last_recall_check"})
    last_check: str | None = None
    if doc and doc.get("checked_at"):
        last_check = doc["checked_at"].replace(tzinfo=timezone.utc).isoformat()
    return {"last_check": last_check}


@api_router.post("/recalls/refresh", response_model=RecallsRefreshResponse)
async def refresh_recalls(
    request: Request,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    attempted_at = utc_now().isoformat()
    state_key = "recalls_refresh_state"
    previous_state = await app_state_col.find_one({"key": state_key})
    previous_success = previous_state.get("last_successful_refresh_at") if previous_state else None

    await track_business_event(
        business_events_col=business_events_col,
        user_id=current_user["id"],
        event_name="recall_refresh_triggered",
        event_category="recall",
        metadata_json={"source": "manual"},
    )
    try:
        recalls = await fetch_recent_recalls(fail_on_error=True)
        refreshed_count = len(recalls)
        new_state = {
            "key": state_key,
            "last_successful_refresh_at": attempted_at,
            "last_attempt_at": attempted_at,
            "last_attempt_status": "success",
            "last_attempt_error": None,
            "refreshed_count": refreshed_count,
            "updated_by_user_id": current_user["id"],
        }
        await app_state_col.update_one({"key": state_key}, {"$set": new_state}, upsert=True)
        user_doc = await users_col.find_one({"_id": ObjectId(current_user["id"])}, {"is_premium": 1, "admin_granted": 1, "trial_ends_at": 1})
        await track_service_usage(
            service_usage_logs_col=service_usage_logs_col,
            user_id=current_user["id"],
            service_name="recall_service",
            action_name="manual_refresh",
            units_consumed=1,
            estimated_cost=float(os.getenv("RECALL_REFRESH_ESTIMATED_COST_EUR", "0")),
            plan_type_at_time=resolve_plan_type_at_time(user_doc or current_user),
            metadata_json={"refreshed_count": refreshed_count},
        )
        logger.info(
            "Manual recalls refresh succeeded user=%s method=%s path=%s count=%d",
            current_user["id"],
            request.method,
            str(request.url.path),
            refreshed_count,
        )
        return RecallsRefreshResponse(
            success=True,
            message="Liste des produits rappelés mise à jour.",
            refreshedCount=refreshed_count,
            lastSuccessfulRefreshAt=attempted_at,
            attemptedAt=attempted_at,
        )
    except Exception as exc:
        logger.exception(
            "Manual recalls refresh failed user=%s method=%s path=%s attempted_at=%s",
            current_user["id"],
            request.method,
            str(request.url.path),
            attempted_at,
        )
        await app_state_col.update_one(
            {"key": state_key},
            {
                "$set": {
                    "key": state_key,
                    "last_attempt_at": attempted_at,
                    "last_attempt_status": "error",
                    "last_attempt_error": str(exc),
                    "updated_by_user_id": current_user["id"],
                }
            },
            upsert=True,
        )
        raise HTTPException(
            status_code=502,
            detail={
                "message": "Impossible de mettre à jour les produits rappelés.",
                "attemptedAt": attempted_at,
                "lastSuccessfulRefreshAt": previous_success,
                "reason": str(exc),
            },
        ) from exc


@api_router.get("/alerts/preferences", response_model=AlertPreferences)
async def get_alert_preferences(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    doc = await users_col.find_one({"_id": ObjectId(current_user["id"])}, {"alert_prefs": 1})
    prefs = (doc or {}).get("alert_prefs") or {}
    return AlertPreferences(
        alertJ2=bool(prefs.get("alertJ2", True)),
        alertJ0=bool(prefs.get("alertJ0", True)),
        alertWeekly=bool(prefs.get("alertWeekly", False)),
        alertRecall=bool(prefs.get("alertRecall", True)),
    )


@api_router.put("/alerts/preferences", response_model=AlertPreferences)
async def update_alert_preferences(
    body: AlertPreferencesUpdate,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    existing = await users_col.find_one({"_id": ObjectId(current_user["id"])}, {"alert_prefs": 1})
    current = (existing or {}).get("alert_prefs") or {}
    patch = body.model_dump(exclude_none=True)
    merged = {
        "alertJ2": bool(patch.get("alertJ2", current.get("alertJ2", True))),
        "alertJ0": bool(patch.get("alertJ0", current.get("alertJ0", True))),
        "alertWeekly": bool(patch.get("alertWeekly", current.get("alertWeekly", False))),
        "alertRecall": bool(patch.get("alertRecall", current.get("alertRecall", True))),
    }
    await users_col.update_one(
        {"_id": ObjectId(current_user["id"])},
        {"$set": {"alert_prefs": merged}},
    )
    return AlertPreferences(**merged)


_RECIPES_FILTER_MAP: dict[str, str] = {
    "expiryDay": "day",
    "expiryWeek": "week",
    "expiryMonth": "month",
    "stock": "all",
    "all": "all",
    "urgent": "week",
    "personalized": "all",
}


def _normalize_ingredient_name(raw_name: Any) -> str:
    token = str(raw_name or "").strip().lower()
    if not token:
        return ""
    normalized = unicodedata.normalize("NFD", token)
    normalized = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    normalized = re.sub(r"[^a-z0-9\s]", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    aliases = {
        "oeufs": "oeuf",
        "tomates": "tomate",
        "pommes de terre": "pomme de terre",
        "patates": "pomme de terre",
        "courgettes": "courgette",
        "oignons": "oignon",
    }
    if normalized in aliases:
        normalized = aliases[normalized]
    elif len(normalized) > 3 and normalized.endswith("s"):
        normalized = normalized[:-1]
    return normalized


def _stock_name_provides_ingredient(stock_name: Any, ingredient_name: Any) -> bool:
    """BUG-103 : un article fournit un ingrédient si leurs noms normalisés sont
    identiques ou si le nom de l'article commence par celui de l'ingrédient
    (backend/ingredient_keys.py). Même règle que _score_recipe_match."""
    exact_stock_name = _normalize_ingredient_name(stock_name)
    if exact_stock_name and exact_stock_name == _normalize_ingredient_name(ingredient_name):
        return True
    return ingredient_key(str(ingredient_name or "")) in stock_item_keys(str(stock_name or ""))


def _to_iso_date(raw_date: Any) -> datetime | None:
    if not raw_date:
        return None
    if isinstance(raw_date, datetime):
        return raw_date
    value = str(raw_date).strip()
    if not value:
        return None
    try:
        if len(value) <= 10:
            return datetime.fromisoformat(value[:10]).replace(tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _build_gap_signature(*, normalized_ingredients: list[str], recipe_filter: str, criteria: dict[str, Any]) -> str:
    payload = {
        "filter": recipe_filter,
        "ingredients": sorted(set(normalized_ingredients)),
        "criteria": criteria,
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


async def _send_recipe_gap_email(gap_doc: dict[str, Any], *, is_new: bool) -> None:
    threshold = int(os.getenv("RECIPE_GAP_EMAIL_THRESHOLD", "3"))
    count = int(gap_doc.get("occurrence_count") or 0)
    if not is_new and (threshold <= 1 or count % threshold != 0):
        return
    destination = os.getenv("RECIPE_GAP_EMAIL_TO", "keepeatfe@gmail.com").strip() or "keepeatfe@gmail.com"
    subject = "KeepEat - Besoin recette non couvert"
    uncovered = gap_doc.get("uncovered_ingredients") or gap_doc.get("normalized_ingredients") or []
    used = gap_doc.get("used_ingredients_in_reference_recipe") or []
    reference_title = gap_doc.get("reference_recipe_title") or ""
    html_body = f"""
    <h3>Besoin recette non couvert</h3>
    <p><b>Signature:</b> {gap_doc.get('signature')}</p>
    <p><b>Filtre:</b> {gap_doc.get('filter')}</p>
    <p><b>Statut:</b> {gap_doc.get('status')}</p>
    <p><b>Occurrences:</b> {gap_doc.get('occurrence_count')}</p>
    <p><b>Recette de référence:</b> {reference_title or 'aucune'}</p>
    <p><b>Ingrédients utilisés (recette de référence):</b> {', '.join(used) if used else 'aucun'}</p>
    <p><b>Ingrédients non couverts:</b> {', '.join(uncovered) if uncovered else 'aucun'}</p>
    <p><b>Dernière détection:</b> {gap_doc.get('last_seen_at')}</p>
    """
    await _send_email(destination, subject, html_body)


async def _mark_coverable_gaps_after_recipe_insert(recipe_doc: dict[str, Any]) -> None:
    ingredient_names = [_normalize_ingredient_name(i.get("name")) for i in recipe_doc.get("ingredients", [])]
    normalized_recipe_ingredients = sorted({name for name in ingredient_names if name})
    if not normalized_recipe_ingredients:
        return
    pending_gaps = await recipe_gap_requests_col.find({"status": {"$in": ["pending", "partially_resolved"]}}).to_list(length=500)
    for gap in pending_gaps:
        target_uncovered = gap.get("uncovered_ingredients")
        if target_uncovered is None:
            target_uncovered = gap.get("normalized_ingredients", [])
        gap_ingredients = set(target_uncovered)
        if not gap_ingredients:
            continue
        covered = gap_ingredients.intersection(normalized_recipe_ingredients)
        if not covered:
            continue
        remaining = sorted(gap_ingredients - covered)
        next_status = "resolved" if not remaining else "partially_resolved"
        await recipe_gap_requests_col.update_one(
            {"_id": gap["_id"]},
            {
                "$set": {
                    "status": next_status,
                    "resolved_at": utc_now().isoformat(),
                    "uncovered_ingredients": remaining,
                },
                "$addToSet": {"resolved_by_recipe_ids": recipe_doc.get("id")},
            },
        )


async def _fetch_stock_candidates(*, scope_ids: list[str], filter_value: str) -> list[dict[str, Any]]:
    now = utc_now()
    today = now.date()
    max_day = today
    if filter_value == "week":
        max_day = today + timedelta(days=7)
    elif filter_value == "month":
        max_day = today + timedelta(days=31)

    query: dict[str, Any] = {**_stock_scope_match(scope_ids), "status": "active"}
    items = await stock_col.find(query).to_list(length=1500)
    filtered: list[dict[str, Any]] = []
    for item in items:
        expiry_date = _to_iso_date(item.get("expiry_date"))
        if expiry_date and expiry_date.date() < today:
            continue
        if filter_value in {"day", "week", "month"}:
            if expiry_date is None or expiry_date.date() > max_day:
                continue
        enriched = dict(item)
        enriched["_expiry_dt"] = expiry_date
        filtered.append(enriched)
    filtered.sort(key=lambda product: (product.get("_expiry_dt") is None, product.get("_expiry_dt") or datetime.max.replace(tzinfo=timezone.utc)))
    return filtered


# ── Image fetch helpers ───────────────────────────────────────────────────────

_PEXELS_SEARCH_URL = "https://api.pexels.com/v1/search"
_RECIPE_STOPWORDS = {
    "a", "à", "au", "aux", "de", "du", "des", "la", "le", "les",
    "avec", "en", "et", "sur", "pour", "par", "un", "une", "sans",
}


def _recipe_search_keywords(title: str) -> str:
    """Extrait les mots-clés significatifs d'un titre de recette pour la recherche d'images."""
    words = re.sub(r"[^a-zA-ZÀ-ÿ\s]", "", title.lower()).split()
    meaningful = [w for w in words if w not in _RECIPE_STOPWORDS]
    return " ".join(meaningful[:3]) + " recette cuisine"


async def _fetch_recipe_image_url(client: httpx.AsyncClient, title: str) -> str:
    """Interroge Pexels pour obtenir une URL d'image pour le titre de recette donné.
    Nécessite la variable d'environnement PEXELS_API_KEY.
    Retourne une chaîne vide si l'API échoue ou si la clé est absente.
    """
    pexels_key = os.environ.get("PEXELS_API_KEY", "")
    if not pexels_key:
        return ""
    keywords = _recipe_search_keywords(title)
    try:
        resp = await client.get(
            _PEXELS_SEARCH_URL,
            params={"query": keywords, "per_page": 1, "orientation": "landscape"},
            headers={"Authorization": pexels_key},
            timeout=8.0,
        )
        if resp.status_code == 200:
            photos = resp.json().get("photos", [])
            if photos:
                url = photos[0].get("src", {}).get("medium", "")
                if url:
                    return url
    except Exception as exc:
        logger.warning("Pexels image fetch failed for '%s': %s", title, exc)
    return ""


def _score_recipe_match(recipe_doc: dict[str, Any], stock_items: list[dict[str, Any]]) -> dict[str, Any]:
    normalized_units = {
        "piece", "g", "kg", "ml", "cl", "l", "tsp", "tbsp", "pinch", "pot", "jar", "can", "slice",
    }
    display_unit_labels = {
        "piece": "pièce",
        "g": "g",
        "kg": "kg",
        "ml": "ml",
        "cl": "cl",
        "l": "l",
        "tsp": "c. à café",
        "tbsp": "c. à soupe",
        "pinch": "pincée",
        "pot": "pot",
        "jar": "bocal",
        "can": "boîte",
        "slice": "tranche",
    }

    unit_aliases = {
        "g": "g",
        "gr": "g",
        "gramme": "g",
        "grammes": "g",
        "kg": "kg",
        "kilogramme": "kg",
        "kilogrammes": "kg",
        "ml": "ml",
        "cl": "cl",
        "l": "l",
        "litre": "l",
        "litres": "l",
        "cac": "tsp",
        "cuillere a cafe": "tsp",
        "cuillère a cafe": "tsp",
        "cuillere a soupe": "tbsp",
        "cuillère a soupe": "tbsp",
        "cas": "tbsp",
        "pincee": "pinch",
        "pot": "pot",
        "bocal": "jar",
        "boite": "can",
        "tranche": "slice",
        "tranches": "slice",
        "piece": "piece",
        "pieces": "piece",
        "pièce": "piece",
        "pièces": "piece",
    }

    per_serving_inference: list[tuple[list[str], float, str, str]] = [
        (["oeuf", "œuf"], 0.5, "piece", "œuf"),
        (["riz", "pate", "pâtes", "semoule", "quinoa"], 75, "g", "g"),
        (["creme", "crème", "lait", "bouillon"], 50, "ml", "ml"),
        (["huile"], 0.5, "tbsp", "c. à soupe"),
        (["olive"], 3, "piece", "olive"),
    ]

    def _format_quantity_label(quantity: float | None, unit: str | None, display_unit: str | None) -> str | None:
        if quantity is None or not unit:
            return "Quantité à ajuster"
        quantity_label = str(int(quantity)) if float(quantity).is_integer() else f"{quantity:.1f}".rstrip("0").rstrip(".")
        label_unit = display_unit or display_unit_labels.get(unit, unit)
        return f"{quantity_label} {label_unit}".strip()

    def _parse_quantity_and_unit(quantity_raw: Any) -> tuple[float | None, str | None]:
        if isinstance(quantity_raw, (int, float)):
            return float(quantity_raw), "piece"
        if not isinstance(quantity_raw, str):
            return None, None
        raw = quantity_raw.strip().lower()
        if not raw:
            return None, None
        normalized = unicodedata.normalize("NFD", raw)
        normalized = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
        normalized = re.sub(r"[^a-z0-9\s\.,]", " ", normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip()
        match = re.match(r"^([0-9]+(?:[\.,][0-9]+)?)\s*([a-zàâäéèêëîïôöùûüç\s]+)?$", normalized)
        if not match:
            return None, None
        quantity = float(match.group(1).replace(",", "."))
        raw_unit = (match.group(2) or "").strip()
        if not raw_unit:
            return quantity, "piece"
        mapped = unit_aliases.get(raw_unit, raw_unit)
        if mapped in normalized_units:
            return quantity, mapped
        return quantity, None

    def _infer_quantity_and_unit(name: str, servings: int) -> tuple[float | None, str | None, str | None, bool]:
        normalized_name = _normalize_ingredient_name(name)
        for keywords, quantity_per_serving, unit, display_unit in per_serving_inference:
            if any(keyword in normalized_name for keyword in keywords):
                estimated_quantity = quantity_per_serving * max(1, servings)
                if estimated_quantity >= 10:
                    estimated_quantity = round(estimated_quantity)
                else:
                    estimated_quantity = round(estimated_quantity * 2) / 2
                return float(estimated_quantity), unit, display_unit, True
        return None, None, None, True

    # BUG-103 : un article correspond à un ingrédient si son nom normalisé est
    # identique (règle d'origine) ou s'il commence par le nom de l'ingrédient
    # (« Carottes râpées bio 500g » → carotte, voir backend/ingredient_keys.py).
    # Index : nom normalisé ou clé d'ingrédient → positions dans stock_items.
    exact_index: dict[str, list[int]] = {}
    key_index: dict[str, list[int]] = {}
    for position, item in enumerate(stock_items):
        raw_stock_name = item.get("name")
        if not raw_stock_name:
            continue
        exact_name = _normalize_ingredient_name(raw_stock_name)
        if exact_name:
            exact_index.setdefault(exact_name, []).append(position)
        for key in stock_item_keys(str(raw_stock_name)):
            key_index.setdefault(key, []).append(position)
    today = utc_now().date()

    def _matching_positions(raw_ingredient_name: Any, normalized_ingredient: str) -> list[int]:
        positions = set(exact_index.get(normalized_ingredient, []))
        positions.update(key_index.get(ingredient_key(str(raw_ingredient_name or "")), []))
        return sorted(positions)

    def _is_urgent(item: dict[str, Any]) -> bool:
        expiry = item.get("_expiry_dt")
        return bool(expiry and 0 <= (expiry.date() - today).days <= 2)

    ingredients = recipe_doc.get("ingredients", []) or []
    servings = int(recipe_doc.get("servings") or 2)
    structured_ingredients: list[dict[str, Any]] = []
    available: list[str] = []
    missing: list[str] = []
    urgent_hits = 0
    for ingredient in ingredients:
        normalized_name = _normalize_ingredient_name(ingredient.get("name"))
        if not normalized_name:
            continue
        is_optional = bool(ingredient.get("optional"))
        matched_positions = _matching_positions(ingredient.get("name"), normalized_name)
        is_available = bool(matched_positions)
        if not is_optional and is_available:
            available.append(normalized_name)
            if any(_is_urgent(stock_items[position]) for position in matched_positions):
                urgent_hits += 1
        elif not is_optional:
            missing.append(normalized_name)

        quantity, unit = _parse_quantity_and_unit(ingredient.get("quantity"))
        display_unit = display_unit_labels.get(unit) if unit else None
        is_estimated = False
        if unit and unit not in normalized_units:
            unit = None
        if quantity is None or unit is None:
            inferred_quantity, inferred_unit, inferred_display, estimated = _infer_quantity_and_unit(
                ingredient.get("name", ""),
                servings,
            )
            quantity = inferred_quantity if quantity is None else quantity
            unit = inferred_unit if unit is None else unit
            display_unit = inferred_display if display_unit is None else display_unit
            is_estimated = estimated
        matched_ids = [
            stock_id
            for stock_id in (str(stock_items[position].get("_id") or stock_items[position].get("id") or "").strip() for position in matched_positions)
            if stock_id
        ]
        structured_ingredients.append(
            {
                "name": ingredient.get("name", ""),
                "quantity": quantity,
                "unit": unit,
                "display_unit": display_unit,
                "display_label": _format_quantity_label(quantity, unit, display_unit),
                "optional": is_optional,
                "available": is_available,
                "matched_stock_item_ids": matched_ids,
                "missing_quantity": None if is_available else quantity,
                "is_estimated": is_estimated,
            }
        )

    available_count = len(available)
    missing_count = len(missing)
    if available_count == 0:
        return {}

    duration = int(recipe_doc.get("duration_min") or 0)
    simple_bonus = 4 if duration and duration <= 20 else (2 if duration <= 35 else 0)
    score = (
        available_count * 3
        + urgent_hits * 5
        + simple_bonus
        - missing_count * 2
    )
    if missing_count >= 4:
        score -= 6
    return {
        "id": recipe_doc.get("id"),
        "title": recipe_doc.get("title"),
        "summary": recipe_doc.get("description", ""),
        "instructions_summary": recipe_doc.get("description", ""),
        "image": recipe_doc.get("image", ""),
        "servings": servings,
        "ingredients": structured_ingredients,
        "duration_min": duration,
        "dish_type": recipe_doc.get("dish_type", "Plat"),
        "available_count": available_count,
        "missing_count": missing_count,
        "available_ingredients": sorted(set(available)),
        "missing_ingredients": sorted(set(missing)),
        "steps": recipe_doc.get("steps", []),
        "score": score,
    }


async def _upsert_recipe_gap(
    *,
    uid: str,
    recipe_filter: str,
    stock_items: list[dict[str, Any]],
    criteria: dict[str, Any],
    uncovered_ingredients: list[str],
    reference_recipe: dict[str, Any] | None = None,
) -> bool:
    normalized_stock = sorted(
        {
            _normalize_ingredient_name(item.get("name"))
            for item in stock_items
            if item.get("name")
        }
    )
    normalized_stock = [name for name in normalized_stock if name]
    normalized_uncovered = sorted({_normalize_ingredient_name(name) for name in uncovered_ingredients if name})
    normalized_uncovered = [name for name in normalized_uncovered if name]
    if not normalized_uncovered:
        # Aucun ingrédient non couvert : pas de gap à signaler.
        return False
    signature = _build_gap_signature(
        normalized_ingredients=normalized_uncovered,
        recipe_filter=recipe_filter,
        criteria=criteria,
    )
    used_by_reference = sorted(set(normalized_stock) - set(normalized_uncovered))
    now_iso = utc_now().isoformat()
    ref_id = reference_recipe.get("id") if reference_recipe else None
    ref_title = reference_recipe.get("title") if reference_recipe else None

    # update_one upsert=True : opération atomique — élimine la race condition
    # entre find_one et insert_one (BUG-2026-04-10-04 : DuplicateKeyError en charge).
    result = await recipe_gap_requests_col.update_one(
        {"signature": signature},
        {
            "$set": {
                "last_seen_at": now_iso,
                "status": "pending",
                "uncovered_ingredients": normalized_uncovered,
                "used_ingredients_in_reference_recipe": used_by_reference,
                "reference_recipe_id": ref_id,
                "reference_recipe_title": ref_title,
            },
            "$inc": {"occurrence_count": 1},
            "$setOnInsert": {
                "user_id": uid,
                "filter": recipe_filter,
                "available_ingredients": [item.get("name") for item in stock_items if item.get("name")],
                "normalized_ingredients": normalized_stock,
                "criteria": criteria,
                "signature": signature,
                "created_at": now_iso,
                "resolved_at": None,
                "resolved_by_recipe_ids": [],
            },
        },
        upsert=True,
    )
    is_new = result.upserted_id is not None
    refreshed = await recipe_gap_requests_col.find_one({"signature": signature})
    if refreshed:
        await _send_recipe_gap_email(refreshed, is_new=is_new)
    return True


@api_router.get("/recipes/suggestions")
async def get_recipe_suggestions(
    response: Response = cast(Response, None),
    recipe_filter: str = Query("urgent", alias="filter"),
    include_meta: bool = Query(False, alias="include_meta"),
    suggestion_style: str = Query("classique", alias="suggestion_style"),
    locale: str | None = Query(None),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    count_usage: bool = Query(True, alias="count_usage"),
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Suggère des recettes depuis la collection backend partagée `recipes`."""
    uid = current_user["id"]
    include_meta_enabled = include_meta is True or str(include_meta).lower() in {"1", "true", "yes"}
    requested_locale, effective_locale = _resolve_recipes_locale(locale, accept_language)
    resolved_suggestion_style = resolve_suggestion_style(suggestion_style)
    effective_filter = _RECIPES_FILTER_MAP.get(recipe_filter, "all")
    logger.debug(
        "RECIPES_DEBUG suggestions called — user=%s filter=%s suggestion_style=%s",
        uid,
        recipe_filter,
        resolved_suggestion_style,
    )

    scope_ids = await _resolve_stock_scope_ids(current_user)
    items = await _fetch_stock_candidates(scope_ids=scope_ids, filter_value=effective_filter)
    logger.debug(
        "RECIPES_DEBUG suggestions stock_items_raw — user=%s filter=%s count=%d sample=%s",
        uid,
        recipe_filter,
        len(items),
        [
            {
                "id": str(i.get("_id", "")),
                "name": i.get("name"),
                "expiry_date": i.get("expiry_date"),
                "food_category": i.get("food_category"),
            }
            for i in items[:10]
        ],
    )
    stock_names = [i.get("name", "") for i in items if i.get("name")]
    recipe_docs = await recipes_col.find({"is_active": True}).to_list(length=500)
    scored = [_score_recipe_match(recipe_doc, items) for recipe_doc in recipe_docs]
    scored = [candidate for candidate in scored if candidate]
    scored.sort(
        key=lambda candidate: (
            candidate.get("score", 0),
            candidate.get("available_count", 0),
            -candidate.get("missing_count", 0),
            -candidate.get("duration_min", 0),
        ),
        reverse=True,
    )
    relevant = [candidate for candidate in scored if candidate.get("available_count", 0) >= 1 and candidate.get("missing_count", 0) <= 3][:5]

    # Quota "recettes suggérées" (FEATURE_AI, partagé avec le repli IA plus bas) :
    # pour l'utilisateur, une recette du catalogue et une recette générée sont
    # indiscernables, donc les deux tirent sur le même quota mensuel. Seul l'appel
    # direct depuis l'écran Recettes (count_usage=True, défaut) consomme — le
    # rafraîchissement en arrière-plan des associations recette/stock par mutation
    # (jusqu'à 4 appels parallèles, un par filtre) passe count_usage=False pour ne
    # pas vider le quota d'un utilisateur qui n'a rien demandé activement.
    if relevant and count_usage:
        await _enforce_feature_access(current_user=current_user, feature=FEATURE_AI, consume_quota=True)

    gap_logged = False
    suggest_later = False
    if not relevant:
        gemini_key = _get_recipes_ai_api_key()
        # BUG-108 : un appel passif (count_usage=false : accueil, rafraîchissement
        # en arrière-plan des associations, jusqu'à 4 par mutation de stock) n'a
        # aucun effet de bord. Pas de repli IA : il coûte un appel à Gemini et
        # réserve le quota « recettes suggérées », que seul l'onglet Recettes
        # consomme (BUG-048, BUG-106). Pas de signalement non plus (plus bas) :
        # il remplacerait la recette IA et multiplierait les e-mails.
        if count_usage and is_test_env() and mock_ai_enabled() and stock_names:
            mock_ai_raw: dict[str, Any] = {
                **TEST_FIXTURES["ai_recipe"],
                "id": "mock-ai-recipe",
            }
            ai_scored = await _save_ai_recipe_to_stores(mock_ai_raw, stock_names=stock_names)
            relevant = [ai_scored]
            logger.info("TEST_MODE AI recipe fixture used user=%s", uid)
        elif count_usage and gemini_key and stock_names:
            # C3 — même garde-fou de quota que /api/recipes/ai : réservation atomique
            # AVANT l'appel Gemini, remboursée si aucune recette utilisable n'en ressort.
            # Sans ce contrôle, ce repli (déclenché ici automatiquement, jusqu'à 4 fois en
            # parallèle par mutation de stock — un par filtre) pouvait appeler l'IA sans
            # aucune limite. Un plan/quota insuffisant ne doit pas faire échouer les
            # suggestions : on désactive alors simplement le repli IA pour cet appel.
            quota_context: dict[str, Any] | None = None
            try:
                quota_context = await _enforce_feature_access(
                    current_user=current_user,
                    feature=FEATURE_AI,
                    consume_quota=True,
                )
            except HTTPException as exc:
                logger.info(
                    "AI gap fill: repli IA non déclenché (plan/quota) — user=%s detail=%s",
                    uid,
                    exc.detail,
                )
                if isinstance(exc.detail, dict) and exc.detail.get("code") == "QUOTA_EXCEEDED":
                    # consume_quota_or_raise incrémente AVANT de vérifier la limite (réservation
                    # atomique) : la requête rejetée a donc bien consommé une unité. Sans ce
                    # remboursement, /suggestions (interrogé automatiquement, jusqu'à 4 fois par
                    # mutation de stock, sans jamais relancer Gemini une fois la limite atteinte)
                    # ferait grimper le compteur indéfiniment au-delà de la limite réelle —
                    # faussant /billing/usage et les compteurs admin.
                    await _refund_feature_quota(
                        user_id=uid,
                        feature=FEATURE_AI,
                        quota_context={"quota": {"period": _current_period_key(), "limit": 1}},
                    )
            except Exception as exc:
                # Best-effort : une panne de la vérification de quota (ex. Mongo indisponible)
                # ne doit pas faire échouer /suggestions — elle désactive juste le repli IA.
                logger.warning("AI gap fill: vérification de quota indisponible pour user=%s: %s", uid, exc)
            if quota_context is not None:
                # Gemini ET la persistance restent dans le même bloc protégé : une recette
                # IA mal formée (ex. prep_time_min non numérique) qui ferait échouer
                # _save_ai_recipe_to_stores ne doit pas non plus faire échouer /suggestions
                # ni laisser le quota réservé sans remboursement.
                ai_scored = None
                try:
                    ai_raw = await asyncio.wait_for(
                        _ai_gap_fill(stock_names, gemini_key),
                        timeout=10.0,
                    )
                    if ai_raw:
                        ai_scored = await _save_ai_recipe_to_stores(ai_raw, stock_names=stock_names)
                        relevant = [ai_scored]
                        logger.info("AI gap fill: recette proposée pour user=%s", uid)
                except asyncio.TimeoutError:
                    logger.warning("AI gap fill: timeout 10s dépassé pour user=%s", uid)
                except Exception as exc:
                    logger.warning("AI gap fill: erreur pour user=%s: %s", uid, exc)
                if ai_scored is None:
                    await _refund_feature_quota(user_id=uid, feature=FEATURE_AI, quota_context=quota_context)

        if not relevant:
            # Ne signaler un gap que si l'utilisateur a bien des ingrédients en stock
            # correspondant au filtre actif. Un stock vide ou un filtre temporel sans
            # produits expirants ne doit pas déclencher d'e-mail. Un appel passif
            # non plus (BUG-108) : seule une consultation compte.
            if stock_names and count_usage:
                reference_recipe = scored[0] if scored else None
                # BUG-103 : un article est couvert s'il fournit un ingrédient
                # requis de la recette de référence, selon la même règle que le
                # score. Comparer son nom aux ingrédients disponibles ne tenait
                # plus : « carottes rapees bio 500g » fournit « carotte ».
                required_ingredient_names = [
                    ingredient.get("name")
                    for ingredient in (reference_recipe or {}).get("ingredients", [])
                    if not ingredient.get("optional")
                ]
                uncovered_ingredients = sorted(
                    {
                        _normalize_ingredient_name(item.get("name"))
                        for item in items
                        if item.get("name")
                        and not any(
                            _stock_name_provides_ingredient(item.get("name"), ingredient_name)
                            for ingredient_name in required_ingredient_names
                        )
                    }
                    - {""}
                )
                try:
                    gap_logged = await _upsert_recipe_gap(
                        uid=uid,
                        recipe_filter=effective_filter,
                        stock_items=items,
                        criteria={"min_score": 1, "max_missing": 3},
                        uncovered_ingredients=uncovered_ingredients,
                        reference_recipe=reference_recipe,
                    )
                except Exception as exc:
                    logger.warning("Recipe gap upsert failed for user=%s: %s", uid, exc)
            suggest_later = True

    logger.info("Recipes suggestions: filter=%s stock=%s top5=%s", recipe_filter, stock_names[:5], [match.get("title") for match in relevant])
    recipes_payload = relevant
    logger.debug(
        "RECIPES_DEBUG suggestions response — user=%s filter=%s count=%d ids=%s titles=%s",
        uid,
        recipe_filter,
        len(recipes_payload),
        [r.get("id") for r in recipes_payload],
        [r.get("title") for r in recipes_payload],
    )
    meta = _build_recipes_debug_meta(
        endpoint="/api/recipes/suggestions",
        recipe_filter=recipe_filter,
        effective_filter=effective_filter,
        requested_locale=requested_locale,
        effective_locale=effective_locale,
        suggestion_style=resolved_suggestion_style,
    )
    meta["total_candidates"] = len(scored)
    meta["returned"] = len(recipes_payload)
    meta["gap_logged"] = gap_logged
    meta["suggest_later"] = suggest_later
    _apply_recipes_debug_headers(response=response, meta=meta)
    if include_meta_enabled:
        return {"recipes": recipes_payload, "meta": meta}
    return recipes_payload


@api_router.get("/recipes/suggestions-grouped", response_model=RecipeSuggestionGroupsResponse)
async def get_recipe_suggestions_grouped(
    response: Response = cast(Response, None),
    recipe_filter: str = Query("urgent", alias="filter"),
    suggestion_style: str = Query("classique", alias="suggestion_style"),
    per_group_limit: int = Query(5, ge=1, le=20),
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Suggère des recettes groupées par faisabilité depuis le catalogue local.
    filter: urgent (≤7j) | all | frigo | placard
    """
    uid = current_user["id"]
    resolved_suggestion_style = resolve_suggestion_style(suggestion_style)
    logger.debug(
        "RECIPES_DEBUG suggestions-grouped called — user=%s filter=%s per_group_limit=%s suggestion_style=%s",
        uid,
        recipe_filter,
        per_group_limit,
        resolved_suggestion_style,
    )
    today_str = utc_now().strftime("%Y-%m-%d")

    scope_ids = await _resolve_stock_scope_ids(current_user)
    match: dict = {**_stock_scope_match(scope_ids), "status": "active"}
    if recipe_filter == "urgent":
        in_7_days = (utc_now().date() + timedelta(days=7)).strftime("%Y-%m-%d")
        match["expiry_date"] = {"$nin": [None, ""], "$gte": today_str, "$lte": in_7_days}
    elif recipe_filter == "frigo":
        match["food_category"] = {"$in": _FRIGO_CATS}
    elif recipe_filter == "placard":
        match["food_category"] = {"$in": _PLACARD_CATS}

    pipeline: list[dict[str, Any]] = [
        {"$match": match},
        {"$addFields": {"_no_expiry": {"$cond": [{"$or": [{"$eq": ["$expiry_date", None]}, {"$eq": ["$expiry_date", ""]}]}, 1, 0]}}},
        {"$sort": {"_no_expiry": 1, "expiry_date": 1}},
        {"$limit": 20},
    ]
    items = await stock_col.aggregate(pipeline).to_list(length=20)
    logger.debug(
        "RECIPES_DEBUG suggestions-grouped stock_items_raw — user=%s filter=%s count=%d sample=%s",
        uid,
        recipe_filter,
        len(items),
        [
            {
                "id": str(i.get("_id", "")),
                "name": i.get("name"),
                "expiry_date": i.get("expiry_date"),
                "food_category": i.get("food_category"),
            }
            for i in items[:10]
        ],
    )
    stock_names = [i.get("name", "") for i in items if i.get("name")]
    storage_focus = recipe_filter if recipe_filter in {"frigo", "placard"} else None

    grouped_matches = suggest_recipe_groups_from_catalog(
        stock_names,
        limit_per_group=per_group_limit,
        storage_focus=storage_focus,
        suggestion_style=resolved_suggestion_style,
    )

    grouped_response = RecipeSuggestionGroupsResponse(
        ready=[recipe_match_to_grouped_suggestion(m) for m in grouped_matches["ready"]],
        almost=[recipe_match_to_grouped_suggestion(m) for m in grouped_matches["almost"]],
        inspiration=[recipe_match_to_grouped_suggestion(m) for m in grouped_matches["inspiration"]],
    )
    logger.info(
        "Recipes grouped suggestions: filter=%s stock=%s counts=%s",
        recipe_filter,
        stock_names[:5],
        {k: len(v) for k, v in grouped_matches.items()},
    )
    logger.debug(
        "RECIPES_DEBUG suggestions-grouped response — user=%s filter=%s ready=%s almost=%s inspiration=%s",
        uid,
        recipe_filter,
        [r.id for r in grouped_response.ready],
        [r.id for r in grouped_response.almost],
        [r.id for r in grouped_response.inspiration],
    )
    meta = _build_recipes_debug_meta(
        endpoint="/api/recipes/suggestions-grouped",
        recipe_filter=recipe_filter,
        suggestion_style=resolved_suggestion_style,
    )
    _apply_recipes_debug_headers(response=response, meta=meta)
    return grouped_response


@api_router.get("/recipes/catalog", response_model=RecipeCatalogResponse)
async def get_recipe_catalog(
    limit: int = Query(20, ge=1, le=200),
    meal_type: Optional[str] = Query(None),
    difficulty: Optional[str] = Query(None),
    tag: Optional[str] = Query(None),
    cuisine: Optional[str] = Query(None),
):
    logger.debug(
        "RECIPES_DEBUG catalog called — limit=%s meal_type=%s difficulty=%s tag=%s cuisine=%s",
        limit,
        meal_type,
        difficulty,
        tag,
        cuisine,
    )
    recipes = get_recipes_catalog(
        limit=limit,
        meal_type=meal_type,
        difficulty=difficulty,
        tag=tag,
        cuisine=cuisine,
    )
    logger.debug(
        "RECIPES_DEBUG catalog response — count=%d ids=%s",
        len(recipes),
        [r.id for r in recipes[:20]],
    )
    return RecipeCatalogResponse(recipes=recipes, total=len(recipes))


@api_router.get("/recipes/{recipe_id}")
async def get_recipe_by_id(
    recipe_id: str,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    _ = current_user
    recipe_doc = await recipes_col.find_one({"id": recipe_id, "is_active": True}, {"_id": 0})
    if not recipe_doc:
        raise HTTPException(status_code=404, detail="Recipe not found")
    return recipe_doc


@api_router.post("/admin/recipe-gaps/{gap_id}/resolve")
async def admin_resolve_recipe_gap(
    gap_id: str,
    body: Dict[str, Any],
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    status_value = str(body.get("status") or "resolved")
    if status_value not in {"pending", "partially_resolved", "resolved", "ignored"}:
        raise HTTPException(status_code=400, detail="Invalid status")
    recipe_ids = body.get("resolved_by_recipe_ids") or []
    update_doc: dict[str, Any] = {
        "status": status_value,
        "resolved_at": utc_now().isoformat() if status_value in {"partially_resolved", "resolved"} else None,
    }
    if recipe_ids:
        update_doc["resolved_by_recipe_ids"] = recipe_ids
    result = await recipe_gap_requests_col.update_one({"_id": ObjectId(gap_id)}, {"$set": update_doc})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Gap not found")
    return {"ok": True, "gap_id": gap_id, "status": status_value}


# -----------------------------------------------------------------------------
# OCR ticket de caisse (Gemini vision)
# -----------------------------------------------------------------------------

# Durées de conservation estimées par catégorie alimentaire.
# Source unique : backend.ocr_service.SHELF_BY_CATEGORY (importé ci-dessus).


class OcrReceiptRequest(BaseModel):
    image: str = Field(
        ...,
        description=(
            "Image du ticket encodée en base64 (brut ou data URI "
            "data:image/<type>;base64,...)."
        ),
        examples=[
            "/9j/4AAQSkZJRgABAQAAAQABAAD...",
            "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD...",
        ],
    )


@api_router.post("/ocr/receipt")
async def ocr_receipt_route(
    payload: OcrReceiptRequest,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Analyse un ticket de caisse via OCR provider et retourne un JSON structuré."""
    await track_business_event(
        business_events_col=business_events_col,
        user_id=current_user["id"],
        event_name="ocr_scan_started",
        event_category="ocr",
        metadata_json={},
    )
    # Réservation atomique du quota AVANT l'appel externe (C3 — plafond de coût réel) :
    # une requête au-delà de la limite est rejetée en 429 sans déclencher l'appel OCR payant.
    # En cas d'échec de l'appel OCR, la réservation est remboursée dans les blocs except.
    quota_context = await _enforce_feature_access(
        current_user=current_user,
        feature=FEATURE_OCR,
        consume_quota=True,
    )
    if is_test_env() and mock_ocr_enabled():
        mock_payload = TEST_FIXTURES["ocr"]
        result = {"date": mock_payload["receipt_date"], "items": mock_payload["items"], "source": "mock_ocr"}
    else:
        ensure_external_allowed("ocr")
        try:
            result = await ocr_receipt(
                request=None,
                request_payload=payload.model_dump(),
                current_user=current_user,
                normalizations_col=ocr_normalizations_col,
                products_cache_col=products_cache_col,
                food_defaults_col=food_defaults_col,
            )
        except HTTPException as exc:
            await _refund_feature_quota(user_id=current_user["id"], feature=FEATURE_OCR, quota_context=quota_context)
            logger.warning("OCR receipt validation failed for user=%s http=%s detail=%s", current_user["id"], exc.status_code, exc.detail)
            await track_business_event(
                business_events_col=business_events_col,
                user_id=current_user["id"],
                event_name="ocr_scan_failed",
                event_category="ocr",
                metadata_json={"reason": str(exc.detail), "http_status": exc.status_code},
            )
            raise
        except OcrApiError as exc:
            await _refund_feature_quota(user_id=current_user["id"], feature=FEATURE_OCR, quota_context=quota_context)
            logger.warning(
                "OCR receipt failed — user=%s http=%s stage=%s upstream_http=%s mime=%s b64_len=%s cause=%s detail=%s",
                current_user["id"],
                exc.http_status,
                getattr(exc, "stage", None),
                getattr(exc, "upstream_status", None),
                getattr(exc, "mime_type", None),
                getattr(exc, "image_b64_len", None),
                getattr(exc, "cause", None),
                exc,
            )
            await track_business_event(
                business_events_col=business_events_col,
                user_id=current_user["id"],
                event_name="ocr_scan_failed",
                event_category="ocr",
                metadata_json={
                    "reason": str(exc),
                    "http_status": exc.http_status,
                    "failure_stage": getattr(exc, "stage", None),
                    "upstream_http_status": getattr(exc, "upstream_status", None),
                    "mime_type": getattr(exc, "mime_type", None),
                    "image_b64_len": getattr(exc, "image_b64_len", None),
                    "failure_cause": getattr(exc, "cause", None),
                },
            )
            raise HTTPException(status_code=exc.http_status, detail=str(exc)) from exc
        except Exception as exc:
            await _refund_feature_quota(user_id=current_user["id"], feature=FEATURE_OCR, quota_context=quota_context)
            logger.exception("OCR receipt unexpected failure user=%s", current_user["id"])
            await track_business_event(
                business_events_col=business_events_col,
                user_id=current_user["id"],
                event_name="ocr_scan_failed",
                event_category="ocr",
                metadata_json={"reason": "internal_unexpected_error", "http_status": 500},
            )
            raise HTTPException(status_code=500, detail="Erreur interne OCR") from exc

    items = result.get("items", []) if isinstance(result, dict) else []
    # Quota déjà réservé en amont (C3) ; pas de consommation supplémentaire ici.
    plan_type = resolve_plan_type_at_time(current_user)
    await track_service_usage(
        service_usage_logs_col=service_usage_logs_col,
        user_id=current_user["id"],
        service_name="ocr",
        action_name="receipt_scan",
        units_consumed=1,
        estimated_cost=float(os.getenv("OCR_ESTIMATED_COST_EUR", "0.01")),
        plan_type_at_time=plan_type,
        metadata_json={"items_count": len(items)},
    )
    if items:
        images_found_count = sum(1 for item in items if item.get("image_url"))
        await track_business_event(
            business_events_col=business_events_col,
            user_id=current_user["id"],
            event_name="ocr_scan_succeeded",
            event_category="ocr",
            metadata_json={"items_count": len(items), "images_found_count": images_found_count},
        )
    else:
        await track_business_event(
            business_events_col=business_events_col,
            user_id=current_user["id"],
            event_name="ocr_scan_failed",
            event_category="ocr",
            metadata_json={"reason": "empty_or_parse_failed"},
        )
    return result


@api_router.post("/ocr/receipt/report")
async def report_receipt_ticket(
    request: Request,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Sauvegarde un ticket de caisse non reconnu et notifie l'équipe par email (premium uniquement)."""
    await _enforce_feature_access(current_user=current_user, feature=FEATURE_OCR, consume_quota=False)

    body = await request.json()
    image_b64: str = body.get("image", "")
    if not image_b64:
        raise HTTPException(status_code=400, detail="Champ 'image' manquant")
    _MAX_IMAGE_B64_LEN = 5_500_000
    if len(image_b64) > _MAX_IMAGE_B64_LEN:
        raise HTTPException(status_code=413, detail="Image trop grande (max 4 MB)")

    # BUG-069 : la photo d'un ticket signalé est bien conservée (c'est le but :
    # permettre le diagnostic d'un OCR raté), contrairement à ce qu'affirmait la
    # politique de confidentialité. On borne donc explicitement cette
    # conservation par une date d'expiration réelle (champ BSON date, exploité
    # par l'index TTL de `lifespan`) plutôt que de la laisser indéfinie.
    ticket_doc = {
        "user_id": current_user["id"],
        "user_email": current_user.get("email", ""),
        "image_b64": image_b64,
        "created_at": utc_now().isoformat(),
        "expires_at": utc_now() + timedelta(days=_RECEIPT_TICKET_RETENTION_DAYS),
        "status": "pending",
        "note": "",
        "items_added": [],
    }
    res = await receipt_tickets_col.insert_one(ticket_doc)
    ticket_id = str(res.inserted_id)

    html_body = f"""
    <h2>Nouveau ticket de caisse à traiter — KeepEat</h2>
    <p><strong>Utilisateur :</strong> {current_user.get('email', current_user['id'])}</p>
    <p><strong>ID ticket :</strong> {ticket_id}</p>
    <p><strong>Date :</strong> {utc_now().strftime('%d/%m/%Y %H:%M')} UTC</p>
    <p>L'OCR n'a pas pu identifier les produits. Rendez-vous sur l'interface admin pour traiter ce ticket.</p>
    """
    await _send_email("keepeatfe@gmail.com", f"Ticket caisse à traiter — {current_user.get('email', ticket_id)}", html_body)

    logger.info("Receipt ticket reported user=%s ticket_id=%s", current_user["id"], ticket_id)
    return {"ok": True, "ticket_id": ticket_id}


@api_router.get("/admin/receipt-tickets")
async def list_receipt_tickets(
    status: str = Query(default="pending"),
    limit: int = Query(default=20, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Liste les tickets de caisse (admin uniquement)."""
    query: Dict[str, Any] = {}
    if status != "all":
        query["status"] = status
    cursor = receipt_tickets_col.find(query, {"image_b64": 0}).sort("created_at", -1).skip(skip).limit(limit)
    docs = await cursor.to_list(length=limit)
    total = await receipt_tickets_col.count_documents(query)
    return {
        "tickets": [serialize_mongo(d) for d in docs],
        "total": total,
        "skip": skip,
        "limit": limit,
    }


@api_router.get("/admin/receipt-tickets/{ticket_id}")
async def get_receipt_ticket(
    ticket_id: str,
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Récupère un ticket de caisse avec son image (admin uniquement)."""
    try:
        oid = ObjectId(ticket_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="ID invalide") from exc
    doc = await receipt_tickets_col.find_one({"_id": oid})
    if not doc:
        raise HTTPException(status_code=404, detail="Ticket non trouvé")
    return serialize_mongo(doc)


class ReceiptTicketItem(BaseModel):
    name: str
    category: str = "autres"
    expiry_date: Optional[str] = None
    storageZone: Optional[str] = None


class ProcessReceiptTicketBody(BaseModel):
    items: List[ReceiptTicketItem]
    note: str = ""


@api_router.post("/admin/receipt-tickets/{ticket_id}/process")
async def process_receipt_ticket(
    ticket_id: str,
    body: ProcessReceiptTicketBody,
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Ajoute manuellement des produits au stock de l'utilisateur et clôture le ticket (admin uniquement)."""
    try:
        oid = ObjectId(ticket_id)
    except Exception as exc_1:
        raise HTTPException(status_code=400, detail="ID invalide") from exc_1
    doc = await receipt_tickets_col.find_one({"_id": oid})
    if not doc:
        raise HTTPException(status_code=404, detail="Ticket non trouvé")

    user_id = doc["user_id"]
    now_iso = utc_now().isoformat()

    # Idempotence + anti-duplication (E5) : revendiquer le ticket atomiquement AVANT
    # d'insérer. Si un autre appel concurrent (ou un double-clic) l'a déjà traité,
    # find_one_and_update renvoie None et on s'arrête sans dupliquer le stock.
    claim = await receipt_tickets_col.find_one_and_update(
        {"_id": oid, "status": {"$ne": "processed"}},
        {"$set": {"status": "processing", "processing_started_at": now_iso}},
    )
    if claim is None:
        raise HTTPException(status_code=409, detail="Ticket déjà traité")

    # Nettoyer d'éventuelles insertions partielles d'une tentative précédente ayant
    # échoué en cours de route (ticket resté "processing"/"pending") : sûr car la
    # revendication ci-dessus garantit que le ticket n'était pas déjà "processed".
    await stock_col.delete_many(
        {"user_id": user_id, "source_ticket_id": ticket_id, "status": "active"}
    )

    stock_docs = []
    for item in body.items:
        food_cat = item.category if item.category in SHELF_BY_CATEGORY else "autres"
        # Pas de code-barres pour un article saisi manuellement depuis un ticket de
        # caisse : recherche d'image best-effort par nom (silencieuse si échec).
        try:
            image_url = await search_openfoodfacts_by_name(item.name, None, products_cache_col)
        except Exception as exc:
            logger.warning("process_receipt_ticket image enrich failed for item=%s: %s", item.name, exc)
            image_url = None
        stock_docs.append({
            "user_id": user_id,
            "source_ticket_id": ticket_id,
            "name": item.name,
            "category": item.category,
            "food_category": food_cat,
            "expiry_date": item.expiry_date,
            # BUG-073 : saisie à la main par l'admin depuis le ticket signalé ;
            # sans date, on ne déclare pas de provenance.
            "expiry_source": "manual" if item.expiry_date else None,
            "quantity": None,
            "barcode": None,
            "brand": None,
            "image_url": image_url,
            "notes": None,
            "storageZone": item.storageZone,
            "added_date": now_iso,
            "status": "active",
            "consumed_date": None,
            "thrown_date": None,
        })

    added_items = []
    if stock_docs:
        # insert_many : une seule opération (réduit la fenêtre d'insertion partielle).
        res = await stock_col.insert_many(stock_docs)
        added_items = [
            {"id": str(inserted_id), "name": item.name}
            for inserted_id, item in zip(res.inserted_ids, body.items, strict=True)
        ]

    await receipt_tickets_col.update_one(
        {"_id": oid},
        {"$set": {
            "status": "processed",
            "processed_at": now_iso,
            "processed_by": _admin_user.get("email", "admin"),
            "note": body.note,
            "items_added": [{"name": i.name, "category": i.category} for i in body.items],
        }},
    )

    logger.info(
        "Receipt ticket processed ticket_id=%s user_id=%s items=%d by=%s",
        ticket_id, user_id, len(added_items), _admin_user.get("email", "admin"),
    )
    return {"ok": True, "ticket_id": ticket_id, "items_added": len(added_items)}


@api_router.post("/admin/receipt-tickets/{ticket_id}/dismiss")
async def dismiss_receipt_ticket(
    ticket_id: str,
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Marque un ticket comme ignoré (admin uniquement)."""
    try:
        oid = ObjectId(ticket_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="ID invalide") from exc
    res = await receipt_tickets_col.update_one(
        {"_id": oid},
        {"$set": {"status": "dismissed", "dismissed_at": utc_now().isoformat(), "dismissed_by": _admin_user.get("email", "admin")}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Ticket non trouvé")
    return {"ok": True}


@api_router.post("/admin/receipt-tickets/{ticket_id}/reopen")
async def reopen_receipt_ticket(
    ticket_id: str,
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Remet un ticket en attente (annule traitement ou ignoré)."""
    try:
        oid = ObjectId(ticket_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="ID invalide") from exc
    res = await receipt_tickets_col.update_one(
        {"_id": oid},
        {"$set": {"status": "pending"}, "$unset": {"processed_at": "", "dismissed_at": "", "items_added": ""}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Ticket non trouvé")
    logger.info("Receipt ticket reopened ticket_id=%s by=%s", ticket_id, _admin_user.get("email", "admin"))
    return {"ok": True}


# -----------------------------------------------------------------------------
# Stats mensuelles (score anti-gaspillage)
# -----------------------------------------------------------------------------

_SAVINGS_BY_CATEGORY: dict[str, float] = {
    "frais":     3.0,
    "proteines": 5.0,
    "legumes":   2.0,
    "feculents": 1.5,
    "desserts":  2.5,
    "boissons":  2.0,
    "epicerie":  2.0,
    "autres":    2.0,
}
_DEFAULT_SAVINGS = 2.5  # € par produit si catégorie inconnue

@api_router.get("/stats/monthly")
async def get_monthly_stats(
    months: int = Query(default=6, ge=1, le=24),
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Retourne les stats mensuelles (consommé/jeté/score/saved_euros) sur les N derniers mois."""
    billing_doc = await resolve_billing_user_doc(current_user, users_col=users_col, households_col=households_col)
    plan = resolve_plan(billing_doc)
    effective_months = min(months, 24 if plan == PREMIUM_PLAN else 6)
    scope_ids = await _resolve_stock_scope_ids(current_user)

    # Générer la liste des N derniers mois (YYYY-MM)
    # Arithmétique exacte sur les mois (évite les dérives de timedelta(days=30*i))
    today = utc_now().date()
    month_list = []
    for i in range(effective_months - 1, -1, -1):
        total = today.year * 12 + (today.month - 1) - i
        month_list.append(f"{total // 12:04d}-{total % 12 + 1:02d}")

    # Agrégation consommés par mois (+ catégorie pour estimer les économies)
    consumed_pipeline: list[dict[str, Any]] = [
        {"$match": {**_stock_scope_match(scope_ids), "status": "consumed", "consumed_date": {"$nin": [None, ""]}}},
        {"$group": {
            "_id": {"month": {"$substr": ["$consumed_date", 0, 7]}, "cat": "$food_category"},
            "count": {"$sum": 1},
        }},
    ]
    thrown_pipeline: list[dict[str, Any]] = [
        {"$match": {**_stock_scope_match(scope_ids), "status": "thrown", "thrown_date": {"$nin": [None, ""]}}},
        {"$group": {"_id": {"$substr": ["$thrown_date", 0, 7]}, "count": {"$sum": 1}}},
    ]

    consumed_agg = await stock_col.aggregate(consumed_pipeline).to_list(length=500)
    thrown_agg = await stock_col.aggregate(thrown_pipeline).to_list(length=100)

    # consumed_by_month : { "YYYY-MM": { total_count, saved_euros } }
    consumed_by_month: dict[str, dict] = {}
    for doc in consumed_agg:
        month = doc["_id"]["month"]
        cat = (doc["_id"].get("cat") or "").lower()
        coeff = _SAVINGS_BY_CATEGORY.get(cat, _DEFAULT_SAVINGS)
        entry = consumed_by_month.setdefault(month, {"count": 0, "euros": 0.0})
        entry["count"] += doc["count"]
        entry["euros"] += doc["count"] * coeff

    thrown_by_month = {doc["_id"]: doc["count"] for doc in thrown_agg}

    result = []
    for month in month_list:
        c_entry = consumed_by_month.get(month, {"count": 0, "euros": 0.0})
        consumed = c_entry["count"]
        thrown = thrown_by_month.get(month, 0)
        total = consumed + thrown
        score = round(consumed / total * 100) if total > 0 else 0
        result.append({
            "month": month,
            "consumed": consumed,
            "thrown": thrown,
            "score": score,
            "saved_euros": round(c_entry["euros"], 1),
        })

    return result


# ── Gamification ──────────────────────────────────────────────────────────────

_LEVELS = [
    (0,   "Débutant",          "🌱", 10),
    (10,  "Éco-citoyen",       "♻️",  30),
    (30,  "Chasseur de gaspi", "🎯", 60),
    (60,  "Expert anti-gaspi", "⭐", 100),
    (100, "Champion 🌍",       "🏆", None),
]


async def _compute_streak(scope_ids: list[str], first_activity_iso: str | None = None) -> int:
    """Jours consécutifs sans aucun item jeté, plafonnés à l'ancienneté du compte.

    BUG-071 : la mesure comptait les jours sans jet enregistré **sans tenir
    compte de l'existence du compte**. Un compte créé le jour même, sans le
    moindre produit, affichait donc « 60 jours sans gaspillage » — une absence
    de saisie était comptée comme une absence de gaspillage. Le compteur démarre
    désormais à la première activité connue.
    """
    today = utc_now().date()
    since = (today - timedelta(days=59)).strftime("%Y-%m-%d")
    # Une seule agrégation pour récupérer toutes les dates de jets des 60 derniers jours
    pipeline: list[dict[str, Any]] = [
        {"$match": {**_stock_scope_match(scope_ids), "status": "thrown", "thrown_date": {"$gte": since}}},
        {"$project": {"day": {"$substr": ["$thrown_date", 0, 10]}}},
        {"$group": {"_id": "$day"}},
    ]
    thrown_days: set[str] = set()
    async for doc in stock_col.aggregate(pipeline):
        thrown_days.add(doc["_id"])
    # Nombre de jours observables : on ne peut pas affirmer « sans gaspillage »
    # pour des journées antérieures à l'arrivée de l'utilisateur.
    observable_days = 60
    if first_activity_iso:
        try:
            first_day = datetime.fromisoformat(first_activity_iso).date()
            observable_days = min(60, max(0, (today - first_day).days + 1))
        except Exception:
            observable_days = 60

    streak = 0
    for i in range(observable_days):
        day_str = (today - timedelta(days=i)).strftime("%Y-%m-%d")
        if day_str in thrown_days:
            break
        streak += 1
    return streak


@api_router.get("/gamification")
async def get_gamification(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Retourne les données de gamification : niveau, streak, économies totales."""
    scope_ids = await _resolve_stock_scope_ids(current_user)

    total_consumed, total_thrown = await asyncio.gather(
        stock_col.count_documents({**_stock_scope_match(scope_ids), "status": "consumed"}),
        stock_col.count_documents({**_stock_scope_match(scope_ids), "status": "thrown"}),
    )
    # Ancienneté du compte : borne la série « sans gaspillage » (BUG-071).
    account_doc = await users_col.find_one(
        {"_id": ObjectId(current_user["id"])}, {"created_at": 1}
    )
    streak = await _compute_streak(scope_ids, (account_doc or {}).get("created_at"))

    # Agrégation pour le calcul des économies : évite de charger N×10000 docs en mémoire
    total_saved = 0.0
    async for cat_doc in stock_col.aggregate([
        {"$match": {**_stock_scope_match(scope_ids), "status": "consumed"}},
        {"$group": {"_id": "$food_category", "count": {"$sum": 1}}},
    ]):
        cat = (cat_doc["_id"] or "").lower()
        total_saved += cat_doc["count"] * _SAVINGS_BY_CATEGORY.get(cat, _DEFAULT_SAVINGS)

    # Niveau basé sur total_consumed
    level_index = 0
    for i, (threshold, _n, _e, _nt) in enumerate(_LEVELS):
        if total_consumed >= threshold:
            level_index = i
    current_threshold, level_name, level_emoji, next_threshold = _LEVELS[level_index]

    if next_threshold is not None:
        progress = (total_consumed - current_threshold) / max(next_threshold - current_threshold, 1)
        next_level = _LEVELS[level_index + 1][1] if level_index + 1 < len(_LEVELS) else None
    else:
        progress = 1.0
        next_level = None

    return {
        "total_consumed":    total_consumed,
        "total_thrown":      total_thrown,
        "total_saved_euros": round(total_saved, 1),
        "current_streak":    streak,
        "level_index":       level_index,
        "level_name":        level_name,
        "level_emoji":       level_emoji,
        "progress_to_next":  round(min(progress, 1.0), 3),
        "next_level":        next_level,
    }


# ── Gap-fill IA : génération automatique quand le catalogue est vide ──────────

async def _ai_gap_fill(stock_names: list[str], gemini_key: str) -> dict | None:
    """Appelle Gemini pour générer une recette française à partir des articles en stock.
    Retourne le premier dict recette valide, ou None en cas d'échec.
    Timeout géré par l'appelant via asyncio.wait_for.
    """
    ingredients_list = "\n".join(f"- {name}" for name in stock_names[:10])
    prompt = _AI_RECIPE_PROMPT.format(ingredients=ingredients_list)
    configured_model = _resolve_recipes_gemini_model()
    models_to_try = [configured_model]
    if configured_model != _DEFAULT_GEMINI_RECIPES_MODEL:
        models_to_try.append(_DEFAULT_GEMINI_RECIPES_MODEL)

    text: str | None = None
    try:
        async with httpx.AsyncClient(timeout=12) as http:
            for model in models_to_try:
                r = await http.post(
                    _build_gemini_generate_content_url(model=model),
                    headers={"Content-Type": "application/json", "x-goog-api-key": gemini_key},
                    json={
                        "systemInstruction": {"parts": [{"text": _AI_RECIPE_SYSTEM}]},
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"maxOutputTokens": 600},
                    },
                )
                if r.status_code == 200:
                    text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                    break
                if r.status_code == 404 and model != _DEFAULT_GEMINI_RECIPES_MODEL:
                    logger.warning(
                        "AI gap fill Gemini HTTP 404 model=%s: fallback model=%s",
                        model,
                        _DEFAULT_GEMINI_RECIPES_MODEL,
                    )
                    continue
                logger.warning("AI gap fill Gemini HTTP %s model=%s: %s", r.status_code, model, r.text[:200])
                return None
    except Exception as exc:
        logger.warning("AI gap fill request failed: %s", exc)
        return None
    if not text:
        return None

    if "```" in text:
        parts = text.split("```")
        text = parts[1] if len(parts) > 1 else parts[0]
        if text.startswith("json"):
            text = text[4:]
        text = text.strip().rstrip("`").strip()

    try:
        recipes = json.loads(text)
        if not isinstance(recipes, list):
            recipes = [recipes]
    except Exception:
        logger.warning("AI gap fill JSON parse failed: %s", text[:200])
        return None

    for recipe in recipes:
        if _is_french_ai_recipe(recipe) and isinstance(recipe.get("title"), str):
            return recipe
    return None


async def _save_ai_recipe_to_stores(ai_recipe: dict, *, stock_names: list[str]) -> dict:
    """Sauvegarde une recette générée par l'IA dans MongoDB (recipes_col).
    Retourne un dict scoré compatible avec le format de réponse /api/recipes/suggestions.

    MongoDB est l'unique source de vérité à l'exécution — le catalogue JSON
    (backend/data/recipes.catalog.json) n'est plus écrit ici : c'est un fichier
    versionné en git sur un disque Render éphémère, écrasé par le contenu du dépôt
    à chaque déploiement, donc toute écriture à l'exécution y était silencieusement
    perdue au prochain déploiement.
    """
    title = str(ai_recipe.get("title", "Recette IA")).strip()
    slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFD", title.lower()))[:40].strip("-")
    recipe_id = f"ai-{slug}-{secrets.token_hex(4)}"

    prep_time = int(ai_recipe.get("prep_time_min") or 30)
    ingredients_used = [str(i) for i in ai_recipe.get("ingredients_used", []) if i]
    summary = str(ai_recipe.get("instructions_summary", "")).strip()
    steps = [summary] if summary else ["Préparer selon les instructions."]
    now_iso = utc_now().isoformat()

    # Sauvegarde MongoDB
    mongo_doc: dict[str, Any] = {
        "_id": recipe_id,
        "id": recipe_id,
        "title": title,
        "description": summary,
        "dish_type": "plat",
        "duration_min": prep_time,
        "difficulty": "easy",
        "ingredients": [{"name": i, "quantity": "", "optional": False} for i in ingredients_used],
        "steps": steps,
        "tags": ["anti-gaspi", "ia"],
        "is_active": True,
        "created_by": "ai_gap_fill",
        "created_at": now_iso,
        "updated_at": now_iso,
        "usage_count": 0,
        "view_count": 0,
    }
    try:
        await recipes_col.insert_one(mongo_doc)
        logger.info("AI gap fill: recette sauvée en MongoDB id=%s title=%s", recipe_id, title)
    except Exception as exc:
        logger.warning("AI gap fill: MongoDB insert échoué: %s", exc)

    # Mise à jour des gaps couverts
    try:
        await _mark_coverable_gaps_after_recipe_insert(mongo_doc)
    except Exception as exc:
        logger.warning("AI gap fill: marquage gaps échoué: %s", exc)

    structured_ingredients: list[dict[str, Any]] = [
        {
            "name": ingredient,
            "quantity": None,
            "unit": None,
            "display_unit": None,
            "display_label": "Quantité à ajuster",
            "optional": False,
            "available": True,
            "matched_stock_item_ids": [],
            "missing_quantity": None,
            "is_estimated": True,
        }
        for ingredient in ingredients_used
    ]

    return {
        "id": recipe_id,
        "title": title,
        "summary": summary,
        "description": summary,
        "servings": 2,
        "ingredients": structured_ingredients,
        "duration_min": prep_time,
        "dish_type": "plat",
        "available_count": len(ingredients_used),
        "missing_count": 0,
        "available_ingredients": ingredients_used,
        "missing_ingredients": [],
        "steps": steps,
        "score": 10,
        "is_ai": True,
    }


# ── Recettes IA (Gemini) ──────────────────────────────────────────────────────

_AI_RECIPE_SYSTEM = """\
Tu es un chef cuisinier expert UNIQUEMENT en cuisine FRANÇAISE (brasserie, bistrot, cuisine familiale, \
pâtisserie française, cuisine régionale française). Tu ne génères AUCUNE recette étrangère, sans exception.

CUISINES STRICTEMENT INTERDITES : asiatique, japonaise, thaïlandaise, chinoise, coréenne, vietnamienne, \
indienne, scandinave, danoise, américaine, mexicaine, arabe, maghrébine, africaine, caribéenne.

RECETTES INTERDITES PAR EXEMPLE : Pad Thai, Pad See Ew, Lo Mein, Chow Mein, Aebleskiver, Sushi, \
Curry, Ramen, Tacos, Burrito, Stir Fry, Wok, Naan, Falafel, Hummus, Pho, Bibimbap, Tagine, Shakshuka, \
Satay, Tom Yum, Laksa, Gyoza, Tempura, Bulgogi, Kimchi.

RÈGLE ABSOLUE : si les ingrédients fournis ne correspondent pas à la cuisine française, propose quand même \
3 recettes FRANÇAISES classiques en utilisant ces ingrédients comme base OU en les substituant par leurs \
équivalents français. Un "lait de coco" peut devenir un dessert au lait français, une "purée d'amande" \
peut servir dans des financiers ou un gâteau aux amandes.\
"""

_AI_RECIPE_PROMPT = """\
L'utilisateur a ces produits dans son frigo/placard :

{ingredients}

Génère exactement 3 recettes de cuisine FRANÇAISE simple et saine (brasserie, bistrot, plats familiaux). \
Utilise certains de ces ingrédients — pas nécessairement tous.

Réponds UNIQUEMENT en JSON valide (pas de markdown), dans ce format :
[
  {{
    "title": "Nom de la recette en français",
    "ingredients_used": ["ingrédient 1", "ingrédient 2"],
    "instructions_summary": "Instructions simples en 2-3 phrases, max 80 mots.",
    "prep_time_min": 20
  }}
]
Langue : français. Recettes simples (< 45 min), saines, sans friture."""

# Mots-clés dans les titres indiquant une recette étrangère — blacklist de sécurité
_FOREIGN_RECIPE_KEYWORDS: frozenset[str] = frozenset({
    "pad see ew", "pad thai", "lo mein", "chow mein", "aebleskiver",
    "stir fry", "stir-fry", "yakitori", "teriyaki", "sushi", "ramen",
    "curry ", "tikka", "masala", " naan", "falafel", "hummus", " pho ",
    "banh mi", "dim sum", "gyoza", "tempura", "bibimbap", "bulgogi",
    "kimchi", "tagine", "shakshuka", "tajine",
    "burrito", " taco ", "enchilada", "quesadilla", "nachos",
    "tom yum", "laksa", "rendang", "satay",
})


def _is_french_ai_recipe(recipe: dict) -> bool:
    """Retourne False si le titre contient des marqueurs de cuisine étrangère."""
    title_lower = recipe.get("title", "").lower()
    return not any(kw in title_lower for kw in _FOREIGN_RECIPE_KEYWORDS)

# Cache en mémoire (uid -> {recipes, created_at}) — borné à 500 entrées pour éviter la fuite mémoire.
# ATTENTION : ce cache est local au process Python et n'est PAS partagé entre les workers
# Uvicorn/Gunicorn en multi-worker. Ce n'est pas un bug de correction (chaque worker sert
# une réponse correcte, seul le taux de hit du cache baisse) : ne pas le confondre avec un
# cache de vérité partagée. Si un cache partagé est nécessaire un jour, migrer vers Redis.
_ai_recipe_cache: dict[str, dict] = {}
_AI_CACHE_MAX_SIZE = 500


def _evict_ai_cache_entry_if_full(cache: dict[str, dict], max_size: int) -> None:
    """Éviction LRU simplifiée : supprime l'entrée la plus ancienne si le cache est plein."""
    if len(cache) >= max_size:
        oldest_uid = min(cache, key=lambda k: cache[k]["created_at"])
        del cache[oldest_uid]

_DEFAULT_GEMINI_RECIPES_MODEL = "gemini-2.0-flash-lite"
_DEPRECATED_GEMINI_RECIPES_MODELS: frozenset[str] = frozenset({
    "gemini-1.5-flash",
})


def _get_recipes_ai_api_key() -> str:
    """Retourne la clé provider IA recettes (Gemini)."""
    return os.environ.get("GEMINI_RECIPES_API_KEY", "").strip()


def _resolve_recipes_gemini_model(configured_model: str | None = None) -> str:
    """Retourne le modèle Gemini recettes valide à utiliser (configurable via env)."""
    raw_model = configured_model
    if raw_model is None:
        raw_model = os.environ.get("GEMINI_RECIPES_MODEL", "")

    normalized = str(raw_model or "").strip()
    if normalized.startswith("models/"):
        normalized = normalized.split("models/", 1)[1].strip()

    if not normalized:
        return _DEFAULT_GEMINI_RECIPES_MODEL

    if normalized in _DEPRECATED_GEMINI_RECIPES_MODELS:
        logger.warning(
            "Gemini recipes model '%s' déprécié/invalide pour v1beta: fallback '%s'",
            normalized,
            _DEFAULT_GEMINI_RECIPES_MODEL,
        )
        return _DEFAULT_GEMINI_RECIPES_MODEL

    return normalized


def _build_gemini_generate_content_url(*, model: str) -> str:
    """Construit l'URL generateContent Gemini en normalisant le nom de modèle.

    La clé API n'est jamais incluse dans l'URL : elle est passée via le header
    x-goog-api-key au moment de l'appel (cf. E2 — éviter la fuite en query-string).
    """
    normalized_model = str(model).strip()
    if normalized_model.startswith("models/"):
        normalized_model = normalized_model.split("models/", 1)[1].strip()
    return (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{normalized_model}:generateContent"
    )


def _extract_ai_recipe_payload_text(payload: dict[str, Any]) -> str:
    """Extrait le texte JSON de réponse IA pour les formats Gemini et legacy OpenAI."""
    candidates = payload.get("candidates")
    if isinstance(candidates, list) and candidates:
        parts = candidates[0].get("content", {}).get("parts", [])
        if isinstance(parts, list) and parts:
            text = parts[0].get("text", "")
            if isinstance(text, str) and text.strip():
                return text.strip()

    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        message = choices[0].get("message", {})
        content = message.get("content", "")
        if isinstance(content, str) and content.strip():
            return content.strip()

    raise KeyError("missing_ai_response_text")


@api_router.get("/recipes/ai")
async def get_ai_recipes(
    response: Response = cast(Response, None),
    include_meta: bool = Query(False, alias="include_meta"),
    suggestion_style: str = Query("classique", alias="suggestion_style"),
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Génère 3 recettes personnalisées via Gemini basées sur le stock de l'utilisateur."""
    # Vérification d'accès SANS consommer le quota (consommation après appel OpenAI réussi)
    await _enforce_feature_access(
        current_user=current_user,
        feature=FEATURE_AI,
        consume_quota=False,
    )
    uid = current_user["id"]
    resolved_suggestion_style = resolve_suggestion_style(suggestion_style)
    include_meta_enabled = include_meta is True or str(include_meta).lower() in {"1", "true", "yes"}
    logger.debug("RECIPES_DEBUG ai called — user=%s", uid)
    gemini_key = _get_recipes_ai_api_key()
    if not gemini_key:
        raise HTTPException(status_code=503, detail="IA non configurée")

    # Cache 1h par utilisateur
    cached = _ai_recipe_cache.get(uid)
    if cached and (utc_now() - cached["created_at"]).total_seconds() < 3600:
        logger.debug(
            "RECIPES_DEBUG ai cache_hit — user=%s age_s=%.2f count=%d",
            uid,
            (utc_now() - cached["created_at"]).total_seconds(),
            len(cached["recipes"]),
        )
        meta = _build_recipes_debug_meta(endpoint="/api/recipes/ai", suggestion_style=resolved_suggestion_style)
        _apply_recipes_debug_headers(response=response, meta=meta)
        if include_meta_enabled:
            return {"recipes": cached["recipes"], "meta": meta}
        return cached["recipes"]

    scope_ids = await _resolve_stock_scope_ids(current_user)
    items = await stock_col.find(
        {**_stock_scope_match(scope_ids), "status": "active"},
    ).sort("expiry_date", 1).limit(8).to_list(length=8)

    if not items:
        logger.debug("RECIPES_DEBUG ai empty_stock — user=%s", uid)
        meta = _build_recipes_debug_meta(endpoint="/api/recipes/ai", suggestion_style=resolved_suggestion_style)
        _apply_recipes_debug_headers(response=response, meta=meta)
        if include_meta_enabled:
            return {"recipes": [], "meta": meta}
        return []

    stock_names = [i.get("name", "") for i in items if i.get("name")]
    logger.debug(
        "RECIPES_DEBUG ai stock_items_raw — user=%s count=%d sample=%s",
        uid,
        len(items),
        [
            {
                "id": str(i.get("_id", "")),
                "name": i.get("name"),
                "expiry_date": i.get("expiry_date"),
                "food_category": i.get("food_category"),
            }
            for i in items[:10]
        ],
    )

    ingredients_list = "\n".join(
        f"- {i['name']}" + (f" ({i.get('food_category', '')})" if i.get('food_category') else "")
        for i in items
    )
    prompt = _AI_RECIPE_PROMPT.format(ingredients=ingredients_list)
    configured_model = _resolve_recipes_gemini_model()
    models_to_try = [configured_model]
    if configured_model != _DEFAULT_GEMINI_RECIPES_MODEL:
        models_to_try.append(_DEFAULT_GEMINI_RECIPES_MODEL)

    # Réservation atomique du quota juste avant l'appel IA réel (C3 — plafond de coût) :
    # ni le cache-hit ni le stock vide (sorties anticipées plus haut) ne consomment de quota.
    # Toute défaillance après ce point rembourse la réservation.
    quota_context = await _enforce_feature_access(
        current_user=current_user,
        feature=FEATURE_AI,
        consume_quota=True,
    )

    try:
        async with httpx.AsyncClient(timeout=30) as http:
            text: str | None = None
            for model in models_to_try:
                r = await http.post(
                    _build_gemini_generate_content_url(model=model),
                    headers={"Content-Type": "application/json", "x-goog-api-key": gemini_key},
                    json={
                        "systemInstruction": {"parts": [{"text": _AI_RECIPE_SYSTEM}]},
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"maxOutputTokens": 800},
                    },
                )
                if r.status_code == 200:
                    text = _extract_ai_recipe_payload_text(r.json())
                    break
                if r.status_code == 404 and model != _DEFAULT_GEMINI_RECIPES_MODEL:
                    logger.warning(
                        "Gemini recipes/ai HTTP 404 model=%s: fallback model=%s",
                        model,
                        _DEFAULT_GEMINI_RECIPES_MODEL,
                    )
                    continue
                logger.warning("Gemini recipes/ai error %s model=%s: %s", r.status_code, model, r.text[:200])
                raise HTTPException(status_code=502, detail="Erreur IA externe")
            if not text:
                raise HTTPException(status_code=502, detail="Erreur IA externe")
    except HTTPException:
        await _refund_feature_quota(user_id=uid, feature=FEATURE_AI, quota_context=quota_context)
        raise
    except Exception as exc:
        await _refund_feature_quota(user_id=uid, feature=FEATURE_AI, quota_context=quota_context)
        logger.warning("Gemini recipes/ai request failed: %s", exc)
        raise HTTPException(status_code=502, detail="Erreur réseau IA") from exc

    # Nettoyage du bloc markdown éventuel
    if "```" in text:
        parts = text.split("```")
        text = parts[1] if len(parts) > 1 else parts[0]
        if text.startswith("json"):
            text = text[4:]
        text = text.strip().rstrip("`").strip()

    try:
        recipes = json.loads(text)
    except Exception as exc_1:
        await _refund_feature_quota(user_id=uid, feature=FEATURE_AI, quota_context=quota_context)
        logger.warning("Gemini recipes/ai invalid JSON: %s", text[:200])
        raise HTTPException(status_code=502, detail="Réponse IA invalide") from exc_1

    for recipe in recipes:
        recipe["is_ai"] = True

    # ── Validation : rejeter les recettes étrangères et les remplacer par le catalogue ──
    valid: list[dict] = []
    rejected_titles: list[str] = []
    for r in recipes:
        if _is_french_ai_recipe(r):
            valid.append(r)
        else:
            rejected_titles.append(r.get("title", "?"))
            logger.warning(
                "RECIPES_DEBUG ai rejected_foreign — user=%s title=%s",
                uid, r.get("title", "?"),
            )

    if rejected_titles:
        needed = len(rejected_titles)
        catalog_fallbacks = suggest_recipes_from_catalog(
            stock_names,
            limit=needed + 2,
            suggestion_style=resolved_suggestion_style,
        )
        existing_lower = {r["title"].lower() for r in valid}
        for match in catalog_fallbacks:
            if len(valid) >= 3:
                break
            if match.recipe.title.lower() not in existing_lower:
                valid.append({
                    "title": match.recipe.title,
                    "ingredients_used": match.used_required,
                    "instructions_summary": match.recipe.summary,
                    "prep_time_min": match.recipe.prep_time_min + match.recipe.cook_time_min,
                    "is_ai": True,
                })
                existing_lower.add(match.recipe.title.lower())
        logger.debug(
            "RECIPES_DEBUG ai validation — user=%s rejected=%s final_count=%d",
            uid, rejected_titles, len(valid),
        )
        recipes = valid

    # Quota déjà réservé en amont (C3) ; pas de consommation supplémentaire ici.
    _evict_ai_cache_entry_if_full(_ai_recipe_cache, _AI_CACHE_MAX_SIZE)
    _ai_recipe_cache[uid] = {"recipes": recipes, "created_at": utc_now()}
    plan_type = resolve_plan_type_at_time(current_user)
    await track_service_usage(
        service_usage_logs_col=service_usage_logs_col,
        user_id=uid,
        service_name="ai_recipes",
        action_name="generate_recipes",
        units_consumed=1,
        estimated_cost=float(os.getenv("AI_RECIPE_ESTIMATED_COST_EUR", "0.03")),
        plan_type_at_time=plan_type,
        metadata_json={"recipes_count": len(recipes)},
    )
    await track_business_event(
        business_events_col=business_events_col,
        user_id=uid,
        event_name="recipe_generated",
        event_category="recipes",
        metadata_json={"count": len(recipes), "source": "gemini"},
    )
    logger.info("AI recipes generated — user=%s count=%d", uid, len(recipes))
    logger.debug(
        "RECIPES_DEBUG ai response — user=%s titles=%s",
        uid,
        [r.get("title") for r in recipes],
    )
    meta = _build_recipes_debug_meta(endpoint="/api/recipes/ai", suggestion_style=resolved_suggestion_style)
    _apply_recipes_debug_headers(response=response, meta=meta)
    if include_meta_enabled:
        return {"recipes": recipes, "meta": meta}
    return recipes


# ── Prévisions de consommation ────────────────────────────────────────────────

@api_router.get("/predictions")
async def get_predictions(
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Retourne les items actifs dont la catégorie a un taux de gaspillage > 40% dans l'historique."""
    await _enforce_feature_access(
        current_user=current_user,
        feature=FEATURE_PREDICTIONS,
        consume_quota=False,
    )
    uid = current_user["id"]
    scope_ids = await _resolve_stock_scope_ids(current_user)

    pipeline: list[dict[str, Any]] = [
        {"$match": {**_stock_scope_match(scope_ids), "status": {"$in": ["consumed", "thrown"]}}},
        {"$group": {
            "_id": "$food_category",
            "consumed": {"$sum": {"$cond": [{"$eq": ["$status", "consumed"]}, 1, 0]}},
            "thrown":   {"$sum": {"$cond": [{"$eq": ["$status", "thrown"]},   1, 0]}},
        }},
    ]
    stats_agg = await stock_col.aggregate(pipeline).to_list(length=20)
    logger.info("RISK_DEBUG predictions aggregates — user=%s stats=%s", uid, stats_agg)
    risky_cats: set[str] = set()
    for s in stats_agg:
        total = s["consumed"] + s["thrown"]
        ratio = (s["thrown"] / total) if total else 0.0
        logger.info(
            "RISK_DEBUG predictions category_eval — user=%s category=%s consumed=%s thrown=%s total=%s ratio=%.3f threshold_total=%s threshold_ratio=%s",
            uid,
            s.get("_id"),
            s.get("consumed"),
            s.get("thrown"),
            total,
            ratio,
            3,
            0.4,
        )
        if total >= 3 and ratio > 0.4:  # seuil minimum de 3 données
            risky_cats.add(s["_id"])

    if not risky_cats:
        logger.info("RISK_DEBUG predictions no_risky_categories — user=%s", uid)
        return []

    today_str = utc_now().strftime("%Y-%m-%d")
    in_7_days = (utc_now().date() + timedelta(days=7)).strftime("%Y-%m-%d")

    items = await stock_col.find(
        {
            **_stock_scope_match(scope_ids),
            "status": "active",
            "food_category": {"$in": list(risky_cats)},
            "expiry_date": {"$nin": [None, ""], "$gte": today_str, "$lte": in_7_days},
        },
        {"_id": 1, "name": 1, "food_category": 1},
    ).to_list(length=30)
    logger.info(
        "RISK_DEBUG predictions active_items_flagged — user=%s risky_cats=%s expiry_window=%s..%s items=%s",
        uid,
        list(risky_cats),
        today_str,
        in_7_days,
        [{"id": str(i.get("_id", "")), "name": i.get("name"), "food_category": i.get("food_category")} for i in items],
    )

    return [
        {"id": str(i["_id"]), "name": i["name"], "category": i.get("food_category", "")}
        for i in items
    ]


# -----------------------------------------------------------------------------
# Admin Monitoring / Observability
# -----------------------------------------------------------------------------

@api_router.get("/admin/monitoring/health")
async def admin_monitoring_health(
    days: int = Query(7, ge=1, le=90),
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    db_ok = True
    try:
        await db.command("ping")
    except Exception:
        db_ok = False

    external_status = {
        "gemini_ocr_configured": bool(os.getenv("GEMINI_OCR_API_KEY")),
        "gemini_recipes_configured": bool(_get_recipes_ai_api_key()),
        "brevo_configured": bool(os.getenv("BREVO_API_KEY")),
        "openfoodfacts_configured": bool(os.getenv("OPENFOODFACTS_USER_AGENT", "KeepEat/1.0")),
    }
    start_iso = (utc_now() - timedelta(days=days)).isoformat()
    end_iso = utc_now().isoformat()
    overview = await build_operational_overview(
        api_request_logs_col=api_request_logs_col,
        service_usage_logs_col=service_usage_logs_col,
        start_iso=start_iso,
        end_iso=end_iso,
    )
    uptime_seconds = max(0, int((utc_now() - APP_STARTED_AT).total_seconds()))
    global_status = overview["global_status"]
    if not db_ok:
        global_status = "critical"
    return {
        "status": global_status,
        "db": {"ok": db_ok},
        "external_services": external_status,
        "uptime_seconds": uptime_seconds,
        "last_critical_error": serialize_mongo(overview["last_critical_error"]),
        "status_reasons": overview["global_status_reasons"],
        "thresholds": overview["thresholds"],
        "days": days,
        "generated_at": utc_now().isoformat(),
    }


@api_router.get("/admin/monitoring/dashboard")
async def admin_monitoring_dashboard(
    days: int = Query(7, ge=1, le=90),
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    def _json_safe(value: Any) -> Any:
        if isinstance(value, dict):
            return {str(k): _json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_json_safe(v) for v in value]
        if isinstance(value, ObjectId):
            return str(value)
        if isinstance(value, Decimal128):
            try:
                return float(value.to_decimal())
            except Exception:
                return 0.0
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, datetime):
            return value.isoformat()
        return value

    def _block_fallback(block_name: str):
        if block_name == "users":
            return {}
        if block_name == "subscriptions":
            return {}
        if block_name == "top_api_issues":
            return []
        if block_name == "cost_metrics":
            return {
                "ocr_cost_eur": 0.0,
                "ocr_cost_per_scan_eur": None,
                "cost_per_active_user_eur": 0.0,
                "estimated_net_revenue_eur": 0.0,
            }
        if block_name == "critical_flows":
            return {}
        if block_name == "product_funnel":
            return {"premium_conversion_rate": 0.0}
        if block_name == "activation_funnel":
            return {
                "registered": 0, "added_product": 0, "scanned_receipt": 0,
                "viewed_paywall": 0, "purchased": 0,
                "rates": {"added_product": 0.0, "scanned_receipt": 0.0, "viewed_paywall": 0.0, "purchased": 0.0},
            }
        if block_name == "crash_reports":
            return {"total": 0, "recent": []}
        if block_name == "email_import_overview":
            return {"total": 0, "succeeded": 0, "by_outcome": {}}
        if block_name == "premium_verification_overview":
            return {
                "started": 0, "succeeded": 0, "rejected": 0,
                "unavailable": 0, "blocked_by_us": 0, "by_outcome": {},
            }
        if block_name == "external_service_quotas":
            return {"generated_at": utc_now().isoformat(), "services": [], "comparison_chart": [], "notes": {}}
        return None

    def _safe_block(block_name: str, producer):
        try:
            return producer()
        except Exception as exc:
            logger.warning("admin_monitoring_dashboard block failed: %s (%s)", block_name, exc)
            return _block_fallback(block_name)

    start_iso = (utc_now() - timedelta(days=days)).isoformat()
    end_iso = utc_now().isoformat()

    try:
        kpis = await build_monitoring_kpis(
            users_col=users_col,
            api_request_logs_col=api_request_logs_col,
            service_usage_logs_col=service_usage_logs_col,
        )
    except Exception as exc:
        logger.warning("admin_monitoring_dashboard source failed: kpis (%s)", exc)
        kpis = {}

    try:
        apis = await summarize_api_metrics(
            api_request_logs_col=api_request_logs_col,
            start_iso=start_iso,
            end_iso=end_iso,
            limit=10,
        )
    except Exception as exc:
        logger.warning("admin_monitoring_dashboard source failed: apis (%s)", exc)
        apis = {}

    try:
        overview = await build_operational_overview(
            api_request_logs_col=api_request_logs_col,
            service_usage_logs_col=service_usage_logs_col,
            start_iso=start_iso,
            end_iso=end_iso,
        )
    except Exception as exc:
        logger.warning("admin_monitoring_dashboard source failed: overview (%s)", exc)
        overview = {}

    try:
        activation_funnel = await build_activation_funnel(
            users_col=users_col,
            business_events_col=business_events_col,
            start_iso=start_iso,
            end_iso=end_iso,
        )
    except Exception as exc:
        logger.warning("admin_monitoring_dashboard source failed: activation_funnel (%s)", exc)
        activation_funnel = {}

    try:
        crash_reports = await build_crash_reports_overview(
            crash_reports_col=crash_reports_col,
            start_iso=start_iso,
            end_iso=end_iso,
        )
    except Exception as exc:
        logger.warning("admin_monitoring_dashboard source failed: crash_reports (%s)", exc)
        crash_reports = {}

    try:
        email_import_overview = await build_email_import_overview(
            business_events_col=business_events_col,
            start_iso=start_iso,
            end_iso=end_iso,
        )
    except Exception as exc:
        logger.warning("admin_monitoring_dashboard source failed: email_import_overview (%s)", exc)
        email_import_overview = {}

    try:
        premium_verification_overview = await build_premium_verification_overview(
            business_events_col=business_events_col,
            start_iso=start_iso,
            end_iso=end_iso,
        )
    except Exception as exc:
        logger.warning(
            "admin_monitoring_dashboard source failed: premium_verification_overview (%s)", exc
        )
        premium_verification_overview = {}

    try:
        external_service_quotas = await build_external_services_quota_snapshot(
            service_usage_logs_col=service_usage_logs_col,
            api_request_logs_col=api_request_logs_col,
        )
    except Exception as exc:
        logger.warning("admin_monitoring_dashboard source failed: external_service_quotas (%s)", exc)
        external_service_quotas = {}

    try:
        ocr_image_rows = await business_events_col.find(
            {"event_name": "ocr_scan_succeeded", "created_at": {"$gte": start_iso, "$lte": end_iso}},
            {"metadata_json": 1},
        ).to_list(length=None)
        _items_total = sum(int((r.get("metadata_json") or {}).get("items_count") or 0) for r in ocr_image_rows)
        _images_found = sum(int((r.get("metadata_json") or {}).get("images_found_count") or 0) for r in ocr_image_rows)
        ocr_image_enrichment = {
            "scans_count": len(ocr_image_rows),
            "items_total": _items_total,
            "images_found_count": _images_found,
            "images_found_rate": round((_images_found / _items_total), 4) if _items_total else None,
        }
    except Exception as exc:
        logger.warning("admin_monitoring_dashboard source failed: ocr_image_enrichment (%s)", exc)
        ocr_image_enrichment = {"scans_count": 0, "items_total": 0, "images_found_count": 0, "images_found_rate": None}

    kpis = kpis if isinstance(kpis, dict) else {}
    apis = apis if isinstance(apis, dict) else {}
    overview = overview if isinstance(overview, dict) else {}

    users = _safe_block("users", lambda: _json_safe(kpis.get("users")) if isinstance(kpis.get("users"), dict) else {})
    subscriptions = _safe_block("subscriptions", lambda: _json_safe(kpis.get("subscriptions")) if isinstance(kpis.get("subscriptions"), dict) else {})
    services = _dict_or_empty(kpis.get("services"))
    cost_breakdown = _dict_or_empty(overview.get("cost_breakdown"))
    product_funnel = _safe_block("product_funnel", lambda: _json_safe(overview.get("product_funnel")) if isinstance(overview.get("product_funnel"), dict) else {})
    activation_funnel_safe = _safe_block("activation_funnel", lambda: _json_safe(activation_funnel) if isinstance(activation_funnel, dict) and activation_funnel else _block_fallback("activation_funnel"))
    crash_reports_safe = _safe_block("crash_reports", lambda: _json_safe(crash_reports) if isinstance(crash_reports, dict) and crash_reports else _block_fallback("crash_reports"))
    email_import_overview_safe = _safe_block("email_import_overview", lambda: _json_safe(email_import_overview) if isinstance(email_import_overview, dict) and email_import_overview else _block_fallback("email_import_overview"))
    premium_verification_overview_safe = _safe_block("premium_verification_overview", lambda: _json_safe(premium_verification_overview) if isinstance(premium_verification_overview, dict) and premium_verification_overview else _block_fallback("premium_verification_overview"))
    critical_flows = _safe_block("critical_flows", lambda: _json_safe(overview.get("critical_flows")) if isinstance(overview.get("critical_flows"), dict) else {})
    top_incidents = _safe_block("top_api_issues", lambda: _json_safe(overview.get("top_incidents")) if isinstance(overview.get("top_incidents"), list) else [])

    top_service_usage_raw = services.get("top_usage_30d")
    top_service_usage = [row for row in _json_safe(top_service_usage_raw) if isinstance(row, dict)] if isinstance(top_service_usage_raw, list) else []
    external_service_quotas_safe = _safe_block(
        "external_service_quotas",
        lambda: _json_safe(external_service_quotas) if isinstance(external_service_quotas, dict) else _block_fallback("external_service_quotas"),
    )

    def _safe_int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def _safe_float(value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    users_total = max(_safe_int(users.get("total")), 1)
    active_users = max(_safe_int(users.get("wau")), 1)
    estimated_mrr = _safe_float(subscriptions.get("estimated_mrr_eur"))
    ocr_cost = _safe_float(cost_breakdown.get("ocr_cost_eur"))
    cost_metrics = _safe_block(
        "cost_metrics",
        lambda: {
            "ocr_cost_eur": round(ocr_cost, 6),
            "ocr_cost_per_scan_eur": _json_safe(cost_breakdown.get("ocr_cost_per_scan_eur")),
            "cost_per_active_user_eur": round((ocr_cost / active_users), 6) if active_users else None,
            "estimated_net_revenue_eur": round(estimated_mrr - ocr_cost, 2),
        },
    )
    return {
        "generated_at": utc_now().isoformat(),
        "days": days,
        "users": users,
        "subscriptions": subscriptions,
        "frontend_deployment": await _build_frontend_deployment_meta(),
        "top_api_issues": top_incidents[:7],
        "top_service_usage": top_service_usage,
        "estimated_cost_summary": {
            "services_30d_estimated_cost_eur": round(sum(_safe_float(x.get("estimated_cost", 0.0)) for x in top_service_usage), 6)
        },
        "operational_status": overview.get("global_status", "ok"),
        "operational_status_reasons": overview.get("global_status_reasons", []),
        "status_thresholds": overview.get("thresholds", {}),
        "critical_flows": critical_flows,
        "last_critical_error": _json_safe(serialize_mongo(overview.get("last_critical_error"))),
        "product_funnel": {
            **product_funnel,
            "premium_conversion_rate": round((_safe_int(users.get("premium")) / users_total), 4),
        },
        "activation_funnel": activation_funnel_safe,
        "crash_reports": crash_reports_safe,
        "email_import_overview": email_import_overview_safe,
        "premium_verification_overview": premium_verification_overview_safe,
        "cost_metrics": cost_metrics,
        "ocr_image_enrichment": ocr_image_enrichment,
        "external_service_quotas": external_service_quotas_safe,
        "legacy_top_api_issues": apis.get("highest_error_rate", [])[:5] if isinstance(apis.get("highest_error_rate"), list) else [],
    }


@api_router.get("/admin/monitoring/apis")
async def admin_monitoring_apis(
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    start_iso = _parse_date_param(start_date, default_days_ago=7)
    end_iso = _parse_date_param(end_date, default_days_ago=0)
    return await summarize_api_metrics(
        api_request_logs_col=api_request_logs_col,
        start_iso=start_iso,
        end_iso=end_iso,
        limit=limit,
    )


@api_router.get("/admin/monitoring/users")
async def admin_monitoring_users(
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    kpis = await build_monitoring_kpis(
        users_col=users_col,
        api_request_logs_col=api_request_logs_col,
        service_usage_logs_col=service_usage_logs_col,
    )
    return {"generated_at": utc_now().isoformat(), **kpis["users"]}


@api_router.get("/admin/monitoring/subscriptions")
async def admin_monitoring_subscriptions(
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    kpis = await build_monitoring_kpis(
        users_col=users_col,
        api_request_logs_col=api_request_logs_col,
        service_usage_logs_col=service_usage_logs_col,
    )
    active = kpis["subscriptions"]["active"]
    inactive = await users_col.count_documents({"$or": [{"is_premium": False}, {"subscription_status": {"$in": ["inactive", "cancelled", "expired"]}}]})
    return {
        "generated_at": utc_now().isoformat(),
        "active_subscriptions": active,
        "subscriptions_by_plan": kpis["subscriptions"]["by_plan"],
        "inactive_or_expired": inactive,
        "estimated_mrr_eur": kpis["subscriptions"]["estimated_mrr_eur"],
        "estimated_arr_eur": kpis["subscriptions"]["estimated_arr_eur"],
    }


@api_router.get("/admin/monitoring/services-usage")
async def admin_monitoring_services_usage(
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    start_iso = _parse_date_param(start_date, default_days_ago=30)
    end_iso = _parse_date_param(end_date, default_days_ago=0)
    return await summarize_services_usage(
        service_usage_logs_col=service_usage_logs_col,
        start_iso=start_iso,
        end_iso=end_iso,
    )


@api_router.get("/admin/monitoring/services")
async def admin_monitoring_services(
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    payload = await build_services_status(
        db=db,
        api_request_logs_col=api_request_logs_col,
    )
    payload["uptime_seconds"] = max(0, int((utc_now() - APP_STARTED_AT).total_seconds()))
    return payload


@api_router.get("/admin/monitoring/usage")
async def admin_monitoring_usage(
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    return await build_usage_metrics(
        users_col=users_col,
        stock_col=stock_col,
        service_usage_logs_col=service_usage_logs_col,
    )


@api_router.get("/admin/monitoring/costs")
async def admin_monitoring_costs(
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    usage_payload = await build_usage_metrics(
        users_col=users_col,
        stock_col=stock_col,
        service_usage_logs_col=service_usage_logs_col,
    )
    return await build_cost_recommendations(usage_payload=usage_payload)


class _ResetLogsBody(BaseModel):
    confirm_password: str


@api_router.delete("/admin/monitoring/logs/api-requests", status_code=200)
async def admin_reset_api_logs(
    body: _ResetLogsBody,
    admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Vide la collection api_request_logs après vérification du mot de passe admin."""
    user_doc = await users_col.find_one(
        {"_id": ObjectId(admin_user["id"])}, {"hashed_password": 1}
    )
    if not user_doc or not verify_password(body.confirm_password, user_doc.get("hashed_password") or _DUMMY_HASH):
        raise HTTPException(status_code=403, detail="Mot de passe incorrect")
    result = await api_request_logs_col.delete_many({})
    logger.info("ADMIN_RESET_API_LOGS deleted=%d user=%s", result.deleted_count, admin_user.get("id"))
    return {"deleted_count": result.deleted_count, "message": "Logs API réinitialisés."}


@api_router.get("/admin/monitoring/events")
async def admin_monitoring_events(
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    event_name: str | None = Query(None),
    event_category: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    start_iso = _parse_date_param(start_date, default_days_ago=7)
    end_iso = _parse_date_param(end_date, default_days_ago=0)
    query: dict[str, Any] = {"created_at": {"$gte": start_iso, "$lte": end_iso}}
    if event_name:
        query["event_name"] = event_name
    if event_category:
        query["event_category"] = event_category
    total = await business_events_col.count_documents(query)
    cursor = business_events_col.find(query).sort("created_at", -1).skip((page - 1) * page_size).limit(page_size)
    rows = await cursor.to_list(length=page_size)
    return {
        "page": page,
        "page_size": page_size,
        "total": total,
        "events": [serialize_mongo(r) for r in rows],
    }


@api_router.get("/admin/monitoring/trends")
async def admin_monitoring_trends(
    days: int = Query(30, ge=1, le=90),
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Séries temporelles pour les graphiques du dashboard admin."""
    now = utc_now()
    iso_start = (now - timedelta(days=days)).isoformat()
    max_points = days + 1

    # DAU quotidiens (utilisateurs distincts par jour)
    dau_pipeline: list[dict[str, Any]] = [
        {"$match": {"created_at": {"$gte": iso_start}, "user_id": {"$nin": [None, ""]}}},
        {"$group": {"_id": {"$substr": ["$created_at", 0, 10]}, "users": {"$addToSet": "$user_id"}}},
        {"$project": {"date": "$_id", "count": {"$size": "$users"}}},
        {"$sort": {"date": 1}},
    ]
    dau_rows = await api_request_logs_col.aggregate(dau_pipeline).to_list(length=max_points)

    # Nouveaux utilisateurs par jour
    new_users_pipeline: list[dict[str, Any]] = [
        {"$match": {"created_at": {"$gte": iso_start}}},
        {"$group": {"_id": {"$substr": ["$created_at", 0, 10]}, "count": {"$sum": 1}}},
        {"$sort": {"_id": 1}},
    ]
    new_users_rows = await users_col.aggregate(new_users_pipeline).to_list(length=max_points)

    # Erreurs API par jour
    errors_pipeline: list[dict[str, Any]] = [
        {"$match": {"created_at": {"$gte": iso_start}, "status_code": {"$gte": 400}}},
        {"$group": {"_id": {"$substr": ["$created_at", 0, 10]}, "count": {"$sum": 1}}},
        {"$sort": {"_id": 1}},
    ]
    errors_rows = await api_request_logs_col.aggregate(errors_pipeline).to_list(length=max_points)

    # Coûts services par jour
    costs_pipeline: list[dict[str, Any]] = [
        {"$match": {"created_at": {"$gte": iso_start}}},
        {"$group": {"_id": {"$substr": ["$created_at", 0, 10]}, "cost": {"$sum": "$estimated_cost"}}},
        {"$sort": {"_id": 1}},
    ]
    costs_rows = await service_usage_logs_col.aggregate(costs_pipeline).to_list(length=max_points)

    return {
        "generated_at": now.isoformat(),
        "days": days,
        "dau": [{"date": r["date"], "count": r["count"]} for r in dau_rows],
        "new_users": [{"date": r["_id"], "count": r["count"]} for r in new_users_rows],
        "errors": [{"date": r["_id"], "count": r["count"]} for r in errors_rows],
        "costs": [{"date": r["_id"], "cost": round(float(r["cost"]), 6)} for r in costs_rows],
    }


@api_router.get("/admin/monitoring/api-drill")
async def admin_monitoring_api_drill(
    endpoint_key: str = Query(...),
    days: int = Query(7, ge=1, le=90),
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Détail d'un endpoint : breakdown par status code + dernières erreurs."""
    start_iso = (utc_now() - timedelta(days=days)).isoformat()
    match = {"endpoint_key": endpoint_key, "created_at": {"$gte": start_iso}}

    status_pipeline: list[dict[str, Any]] = [
        {"$match": match},
        {"$group": {
            "_id": "$status_code",
            "count": {"$sum": 1},
            "avg_ms": {"$avg": "$duration_ms"},
        }},
        {"$sort": {"count": -1}},
        {"$limit": 10},
    ]
    status_rows = await api_request_logs_col.aggregate(status_pipeline).to_list(length=10)

    last_errors = await api_request_logs_col.find(
        {**match, "status_code": {"$gte": 400}},
        projection={"method": 1, "path": 1, "status_code": 1, "duration_ms": 1, "error_type": 1, "created_at": 1},
    ).sort("created_at", -1).limit(5).to_list(length=5)

    total = await api_request_logs_col.count_documents(match)
    return {
        "endpoint_key": endpoint_key,
        "days": days,
        "total_calls": total,
        "by_status": [
            {"status_code": r["_id"], "count": r["count"], "avg_ms": round(float(r.get("avg_ms") or 0), 1)}
            for r in status_rows
        ],
        "last_errors": [serialize_mongo(e) for e in last_errors],
    }


# ── Endpoint admin : ajout manuel d'une recette dans les deux stores ──────────

class AdminRecipePayload(BaseModel):
    title: str = Field(..., min_length=2, max_length=120)
    summary: str = Field(..., min_length=10)
    ingredients_required: list[str] = Field(..., min_length=1)
    ingredients_optional: list[str] = Field(default_factory=list)
    steps: list[str] = Field(..., min_length=1)
    prep_time_min: int = Field(..., ge=0)
    cook_time_min: int = Field(0, ge=0)
    difficulty: str = Field("easy", pattern="^(easy|medium|hard)$")
    tags: list[str] = Field(default_factory=list)
    meal_type: list[str] = Field(default_factory=list)
    servings: int = Field(2, ge=1)


@api_router.post("/admin/recipes", status_code=201)
async def admin_add_recipe(
    payload: AdminRecipePayload,
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Ajoute manuellement une recette dans MongoDB (recipes_col), source de vérité
    à l'exécution — voir _save_ai_recipe_to_stores pour le détail.
    Requiert un compte admin (is_admin=True).
    """
    slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFD", payload.title.lower()))[:40].strip("-")
    recipe_id = f"manual-{slug}-{secrets.token_hex(4)}"
    now_iso = utc_now().isoformat()

    # Sauvegarde MongoDB
    mongo_doc: dict[str, Any] = {
        "_id": recipe_id,
        "id": recipe_id,
        "title": payload.title,
        "description": payload.summary,
        "dish_type": payload.meal_type[0] if payload.meal_type else "plat",
        "duration_min": payload.prep_time_min + payload.cook_time_min,
        "difficulty": payload.difficulty,
        "ingredients": [{"name": i, "quantity": "", "optional": False} for i in payload.ingredients_required]
            + [{"name": i, "quantity": "", "optional": True} for i in payload.ingredients_optional],
        "steps": payload.steps,
        "tags": payload.tags,
        "is_active": True,
        "created_by": f"admin:{_admin_user.get('email', 'unknown')}",
        "created_at": now_iso,
        "updated_at": now_iso,
        "usage_count": 0,
        "view_count": 0,
    }
    try:
        await recipes_col.insert_one(mongo_doc)
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=409, detail="Une recette avec cet identifiant existe déjà.") from exc

    await _mark_coverable_gaps_after_recipe_insert(mongo_doc)
    logger.info(
        "ADMIN_ACTION action=add_recipe id=%s title=%s actor=%s",
        recipe_id, payload.title, _admin_user.get("email", "unknown"),
    )
    return {"id": recipe_id, "title": payload.title, "saved": True}


# ── Endpoint admin : import en masse depuis un tableau JSON ───────────────────

class AdminRecipeImportPayload(BaseModel):
    recipes: list[AdminRecipePayload] = Field(..., min_length=1, max_length=200)


@api_router.post("/admin/recipes/import", status_code=201)
async def admin_import_recipes(
    payload: AdminRecipeImportPayload,
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Importe un tableau de recettes dans MongoDB (recipes_col), source de vérité à
    l'exécution — voir _save_ai_recipe_to_stores pour le détail.
    Requiert un compte admin (is_admin=True).
    Retourne le détail de chaque recette : ajoutée, ignorée (doublon) ou en erreur.
    """
    now_iso = utc_now().isoformat()
    actor = _admin_user.get("email", "unknown")
    results: list[dict] = []

    for recipe in payload.recipes:
        slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFD", recipe.title.lower()))[:40].strip("-")
        recipe_id = f"manual-{slug}-{secrets.token_hex(4)}"

        mongo_doc: dict[str, Any] = {
            "_id": recipe_id,
            "id": recipe_id,
            "title": recipe.title,
            "description": recipe.summary,
            "dish_type": recipe.meal_type[0] if recipe.meal_type else "plat",
            "duration_min": recipe.prep_time_min + recipe.cook_time_min,
            "difficulty": recipe.difficulty,
            "ingredients": [{"name": i, "quantity": "", "optional": False} for i in recipe.ingredients_required]
                + [{"name": i, "quantity": "", "optional": True} for i in recipe.ingredients_optional],
            "steps": recipe.steps,
            "tags": recipe.tags,
            "is_active": True,
            "created_by": f"admin:{actor}",
            "created_at": now_iso,
            "updated_at": now_iso,
            "usage_count": 0,
            "view_count": 0,
        }
        try:
            await recipes_col.insert_one(mongo_doc)
        except DuplicateKeyError:
            results.append({"title": recipe.title, "status": "skipped", "reason": "duplicate"})
            continue
        except Exception as exc:
            results.append({"title": recipe.title, "status": "error", "reason": str(exc)})
            continue

        await _mark_coverable_gaps_after_recipe_insert(mongo_doc)
        results.append({"title": recipe.title, "id": recipe_id, "status": "added"})

    added = sum(1 for r in results if r["status"] == "added")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    errors = sum(1 for r in results if r["status"] == "error")
    logger.info("ADMIN_ACTION action=import_recipes added=%d skipped=%d errors=%d actor=%s", added, skipped, errors, actor)
    return {"added": added, "skipped": skipped, "errors": errors, "details": results}


# ── Endpoint admin : dédoublonnage MongoDB ────────────────────────────────────

@api_router.post("/admin/recipes/dedup", status_code=200)
async def admin_dedup_recipes(
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Supprime les recettes en double dans MongoDB (même titre, insensible à la casse).
    Pour chaque groupe de doublons, garde la recette la plus ancienne (par `created_at`,
    si disponible) et supprime les autres.
    Retourne le nombre de recettes supprimées et le nombre de groupes concernés.
    """
    pipeline: list[dict[str, Any]] = [
        {"$group": {
            "_id": {"$toLower": "$title"},
            "count": {"$sum": 1},
            "entries": {"$push": {"id": "$_id", "created_at": "$created_at"}},
        }},
        {"$match": {"count": {"$gt": 1}}},
    ]
    duplicates = await recipes_col.aggregate(pipeline).to_list(length=None)

    removed_total = 0
    groups: list[dict] = []
    for group in duplicates:
        # Les `_id` de recettes sont des chaînes libres (ex: "ai-slug-xxxx", "manual-slug-xxxx")
        # non chronologiques : on trie par `created_at` (les entrées sans date, legacy, sont
        # considérées les plus anciennes et donc conservées).
        entries = sorted(group["entries"], key=lambda e: e.get("created_at") or "")
        ids = [e["id"] for e in entries]
        ids_to_remove = ids[1:]
        result = await recipes_col.delete_many({"_id": {"$in": ids_to_remove}})
        removed_total += result.deleted_count
        groups.append({"title": group["_id"], "kept": ids[0], "removed": ids_to_remove})

    logger.info(
        "ADMIN_ACTION action=dedup_recipes groups=%d removed=%d actor=%s",
        len(groups), removed_total, _admin_user.get("email", "unknown"),
    )
    return {"groups": len(groups), "removed": removed_total, "details": groups}


# ── Endpoint utilisateur : upload logs de debug ──────────────────────────────

@api_router.post("/debug/logs/upload", status_code=200, response_model=DebugLogsUploadResponse)
async def upload_debug_logs(
    body: DebugLogsUploadBody,
    current_user: Dict[str, Any] = Depends(_get_current_user),
):
    """Upload les logs de debug de l'app mobile (généré par debugSwipeLogger).

    Les logs sont stockés localement dans le dossier LOGS/ du backend.
    Utile pour déboguer les problèmes de l'utilisateur ou du frontend.
    """
    user_email = current_user.get("email", "unknown")
    filename = body.filename

    # Validation du filename (éviter les chemins dangereux)
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")

    try:
        # Crée le dossier LOGS s'il n'existe pas
        logs_dir = os.path.join(os.getcwd(), "LOGS")
        os.makedirs(logs_dir, exist_ok=True)

        # Génère un nom de fichier unique avec email et timestamp
        timestamp = datetime.now(timezone.utc).isoformat().replace(":", "-").split(".")[0]
        unique_filename = f"{timestamp}_{user_email}_{filename}"
        filepath = os.path.join(logs_dir, unique_filename)

        # Écrit le fichier
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(body.content)

        logger.info(
            "DEBUG_LOGS uploaded user=%s filename=%s size=%d bytes",
            user_email, unique_filename, len(body.content)
        )

        return DebugLogsUploadResponse(
            ok=True,
            message="Debug logs uploaded successfully",
            filename=unique_filename
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to upload debug logs: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to upload logs: {str(e)}") from e


# ── Endpoint public : crash reporting frontend ────────────────────────────────

@api_router.post("/crash-reports", status_code=201, response_model=CrashReportResponse)
@_resolve_annotations
@limiter.limit("10/minute")
async def report_crash(request: Request, body: CrashReportBody):
    """Reçoit les erreurs JS non gérées capturées par ErrorBoundary côté app.

    Endpoint public (pas de dépendance d'auth) : un crash peut survenir avant
    connexion (écran de démarrage, écran de login). Rate-limité pour éviter
    tout abus. Alternative légère et sans risque de build natif à
    @sentry/react-native (non ajouté — impossible de valider un build natif
    dans cet environnement).
    """
    try:
        doc = {
            "message": body.message,
            "stack": body.stack,
            "screen": body.screen,
            "app_version": body.app_version,
            "platform": body.platform,
            "created_at": utc_now().isoformat(),
        }
        await crash_reports_col.insert_one(doc)
        logger.error(
            "FRONTEND_CRASH screen=%s platform=%s app_version=%s message=%s",
            body.screen, body.platform, body.app_version, body.message,
        )
    except Exception as exc:
        logger.error("Failed to store crash report: %s", exc)
    return CrashReportResponse(ok=True)


# ── Endpoint admin : enrichissement images ────────────────────────────────────

@api_router.post("/admin/recipes/fetch-images", status_code=200)
async def admin_fetch_recipe_images(
    _admin_user: Dict[str, Any] = Depends(_require_admin_user),
):
    """Enrichit les recettes MongoDB sans image en cherchant une URL photo sur Pexels
    Stocke uniquement l'URL (chaîne ~150 octets), pas le binaire.
    Nécessite la variable d'environnement PEXELS_API_KEY.
    """
    recipes_without_image = await recipes_col.find(
        {"is_active": True, "$or": [{"image": {"$exists": False}}, {"image": ""}, {"image": None}]},
        {"_id": 1, "title": 1},
    ).to_list(length=500)

    updated = 0
    skipped = 0
    errors = 0

    async with httpx.AsyncClient() as client:
        for recipe in recipes_without_image:
            title = recipe.get("title", "")
            if not title:
                skipped += 1
                continue
            url = await _fetch_recipe_image_url(client, title)
            if url:
                await recipes_col.update_one(
                    {"_id": recipe["_id"]},
                    {"$set": {"image": url, "updated_at": utc_now().isoformat()}},
                )
                updated += 1
            else:
                errors += 1
            # Pause courte pour respecter les rate limits (200 req/h Pexels, 50 req/h Unsplash)
            await asyncio.sleep(0.4)

    logger.info(
        "ADMIN_ACTION action=fetch_recipe_images updated=%d skipped=%d errors=%d actor=%s",
        updated, skipped, errors, _admin_user.get("email", "unknown"),
    )
    return {"updated": updated, "skipped": skipped, "errors": errors}


# ── Page admin : import de recettes ──────────────────────────────────────────

@app.get("/admin/recipes", response_class=HTMLResponse, include_in_schema=False)
async def admin_recipes_page():
    """Page web d'import de recettes pour les administrateurs KeepEat."""
    return HTMLResponse(content=ADMIN_RECIPES_HTML)


# ── Page admin : traitement tickets de caisse ─────────────────────────────────

@app.get("/admin/tickets", response_class=HTMLResponse, include_in_schema=False)
async def admin_tickets_page():
    """Page web de traitement des tickets de caisse pour les administrateurs KeepEat."""
    return HTMLResponse(content=ADMIN_TICKETS_HTML)


# ── Page admin : dashboard Vue d'ensemble / Santé système ─────────────────────

@app.get("/admin/dashboard", response_class=HTMLResponse, include_in_schema=False)
async def admin_dashboard_page():
    """Page web de dashboard Vue d'ensemble / Santé système pour les administrateurs KeepEat."""
    return HTMLResponse(content=ADMIN_DASHBOARD_HTML)


# Redirect pages (deep link fallback for email clients)
# -----------------------------------------------------------------------------
@app.get("/redirect/reset-password", response_class=HTMLResponse, include_in_schema=False)
async def redirect_reset_password(token: str = Query(...)):
    deep_link = f"keepeat://reset-password?token={token}"
    return redirect_html(
        title="KeepEat — Réinitialisation du mot de passe",
        icon="🔒",
        heading="Réinitialiser votre mot de passe",
        description="Cliquez sur le bouton ci-dessous pour ouvrir l'application KeepEat et choisir un nouveau mot de passe.",
        deep_link=deep_link,
    )


@app.get("/redirect/verify-email", response_class=HTMLResponse, include_in_schema=False)
async def redirect_verify_email(token: str = Query(...)):
    deep_link = f"keepeat://verify-email?token={token}"
    return redirect_html(
        title="KeepEat — Confirmation de l'email",
        icon="✉️",
        heading="Confirmer votre adresse email",
        description="Cliquez sur le bouton ci-dessous pour ouvrir l'application KeepEat et confirmer votre adresse email.",
        deep_link=deep_link,
    )


# Wire routes
# -----------------------------------------------------------------------------
app.include_router(api_router)
