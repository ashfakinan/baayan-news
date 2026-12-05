"""Collect BAAYAN's Meta analytics and store a private snapshot in Firestore.

Required GitHub Actions secrets:
  FB_PAGE_TOKEN, FB_PAGE_ID, IG_USER_ID,
  FIREBASE_SERVICE_ACCOUNT_JSON (or FIREBASE_SERVICE_ACCOUNT)

FB_PAGE_TOKEN may be a Page token or a user token. If it is a user token, the real
Page token is looked up automatically (same idea as poster.py).

The Facebook metric page_total_media_view_unique is labelled as unique media
viewers, not legacy Page Reach. Meta deprecated page_impressions_unique in
Graph API v25+.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

GRAPH_VERSION = os.environ.get("META_GRAPH_VERSION", "v27.0")
GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
TIMEOUT = 45
BD_TZ = ZoneInfo("Asia/Dhaka")
IG_METRICS = ["reach", "views", "accounts_engaged", "total_interactions", "profile_views"]


class MetaAPIError(RuntimeError):
    pass


def graph_get(path: str, token: str, params: dict | None = None) -> dict:
    query = dict(params or {})
    query["access_token"] = token
    try:
        response = requests.get(f"{GRAPH}/{path.lstrip('/')}", params=query, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise MetaAPIError(f"Network error calling Meta API: {type(exc).__name__}") from None

    try:
        body = response.json()
    except ValueError:
        raise MetaAPIError(f"Meta API returned HTTP {response.status_code} with non-JSON response") from None

    if not response.ok or body.get("error"):
        error = body.get("error") or {}
        code = error.get("code", "unknown")
        subcode = error.get("error_subcode", "unknown")
        message = str(error.get("message", "Unknown Meta API error"))
        raise MetaAPIError(f"Meta API HTTP {response.status_code}; code={code}; subcode={subcode}; {message}")
    return body


def latest_metric_value(data: list, metric_name: str):
    """Reads both response shapes: total_value.value (day + total_value) and values[-1].value."""
    for metric in data:
        if metric.get("name") != metric_name:
            continue
        total = metric.get("total_value")
        if isinstance(total, dict) and "value" in total:
            return total["value"]
        values = metric.get("values") or []
        if not values:
            return None
        return values[-1].get("value")
    return None


def resolve_page_token(token: str, page_id: str) -> str:
    """If the token is a user token, ask Meta for the Page token. Otherwise keep it as is."""
    try:
        body = graph_get(page_id, token, {"fields": "access_token"})
        page_token = body.get("access_token")
        if page_token:
            print("[Facebook] Using Page token resolved from the supplied token.")
            return page_token
    except MetaAPIError as exc:
        print(f"[Facebook] Page token lookup skipped: {exc}")
    return token


def collect_instagram(token: str, ig_user_id: str, since: int, until: int) -> dict:
    account = graph_get(ig_user_id, token, {"fields": "username,followers_count"})
    result = {
        "username": account.get("username"),
        "followers": account.get("followers_count"),
        "period_days": 7,
        "reach": None,
        "views": None,
        "accounts_engaged": None,
        "total_interactions": None,
        "profile_views": None,
        "metric_errors": {},
    }
    # One call per metric, so one unsupported metric cannot hide the others.
    for metric in IG_METRICS:
        try:
            insights = graph_get(
                f"{ig_user_id}/insights",
                token,
                {
                    "metric": metric,
                    "period": "day",
                    "metric_type": "total_value",
                    "since": since,
                    "until": until,
                },
            )
            result[metric] = latest_metric_value(insights.get("data", []), metric)
        except MetaAPIError as exc:
            result["metric_errors"][metric] = str(exc)
    return result


def collect_facebook(token: str, page_id: str, since: int, until: int) -> dict:
    page_token = resolve_page_token(token, page_id)
    page = graph_get(page_id, page_token, {"fields": "name,followers_count"})
    result = {
        "page_name": page.get("name"),
        "followers": page.get("followers_count"),
        "period_days": 7,
        "unique_media_viewers": None,
        "reach_metric_note": (
            "Unique media viewers; closest current Page-level reach proxy. "
            "Not directly interchangeable with legacy page_impressions_unique."
        ),
    }
    try:
        insights = graph_get(
            f"{page_id}/insights",
            page_token,
            {
                "metric": "page_total_media_view_unique",
                "period": "week",
                "since": since,
                "until": until,
            },
        )
        result["unique_media_viewers"] = latest_metric_value(
            insights.get("data", []), "page_total_media_view_unique"
        )
    except MetaAPIError as exc:
        result["insights_error"] = str(exc)
    return result


def main() -> None:
    token = os.environ.get("FB_PAGE_TOKEN", "").strip()
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    ig_user_id = os.environ.get("IG_USER_ID", "").strip()
    firebase_raw = (
        os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON")
        or os.environ.get("FIREBASE_SERVICE_ACCOUNT")
        or ""
    ).strip()

    if not token:
        raise SystemExit("Missing GitHub Secret: FB_PAGE_TOKEN")
    if not page_id and not ig_user_id:
        raise SystemExit("Set FB_PAGE_ID and/or IG_USER_ID in GitHub Actions secrets.")
    if not firebase_raw:
        raise SystemExit("Missing FIREBASE_SERVICE_ACCOUNT_JSON / FIREBASE_SERVICE_ACCOUNT secret.")

    now = datetime.now(timezone.utc)
    start = now - timedelta(days=7)
    since, until = int(start.timestamp()), int(now.timestamp())
    snapshot = {
        "collected_at_utc": now.isoformat(),
        "window_start_utc": start.isoformat(),
        "window_end_utc": now.isoformat(),
        "window_days": 7,
        "instagram": None,
        "facebook": None,
        "errors": {},
    }

    if ig_user_id:
        try:
            ig = collect_instagram(token, ig_user_id, since, until)
            snapshot["instagram"] = ig
            print(
                f"[Instagram] followers={ig['followers']} reach={ig['reach']} views={ig['views']} "
                f"engaged={ig['accounts_engaged']} interactions={ig['total_interactions']} "
                f"profile_views={ig['profile_views']}"
            )
            for metric, err in ig["metric_errors"].items():
                print(f"[Instagram WARNING] {metric}: {err}")
        except Exception as exc:
            snapshot["errors"]["instagram"] = str(exc)
            print(f"[Instagram ERROR] {exc}")

    if page_id:
        try:
            fb = collect_facebook(token, page_id, since, until)
            snapshot["facebook"] = fb
            print(f"[Facebook] followers={fb['followers']} unique_media_viewers={fb['unique_media_viewers']}")
            if fb.get("insights_error"):
                print(f"[Facebook WARNING] {fb['insights_error']}")
        except Exception as exc:
            snapshot["errors"]["facebook"] = str(exc)
            print(f"[Facebook ERROR] {exc}")

    if snapshot["instagram"] is None and snapshot["facebook"] is None:
        raise SystemExit("No platform metrics were collected. See errors above.")

    try:
        service_info = json.loads(firebase_raw)
        from google.cloud import firestore
        from google.oauth2 import service_account

        credentials = service_account.Credentials.from_service_account_info(service_info)
        database_id = os.environ.get("FIREBASE_DATABASE_ID", "(default)")
        db = firestore.Client(
            project=service_info["project_id"],
            credentials=credentials,
            database=database_id,
        )
    except Exception as exc:
        raise SystemExit(f"Could not initialize Firestore: {type(exc).__name__}: {exc}") from None

    bd_now = now.astimezone(BD_TZ)
    daily_id = f"daily_{bd_now:%Y_%m_%d}"
    payload = dict(snapshot)
    payload["collected_at_bangladesh"] = bd_now.isoformat()

    collection = db.collection("social_analytics")
    collection.document("latest").set(payload)
    collection.document(daily_id).set(payload)
    print(f"[Firestore] Saved social_analytics/latest and social_analytics/{daily_id}.")


if __name__ == "__main__":
    main()
