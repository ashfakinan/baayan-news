"""Collect BAAYAN's Instagram, Facebook and website numbers and keep a running log.

GitHub Actions secrets used:
  FB_PAGE_TOKEN (the workflow passes FB_ANALYTICS_TOKEN here when that secret exists), FB_PAGE_ID, IG_USER_ID,
  VERCEL_TOKEN, VERCEL_PROJECT_ID, VERCEL_TEAM_ID (team projects only),
  FIREBASE_SERVICE_ACCOUNT_JSON (or FIREBASE_SERVICE_ACCOUNT)  [optional]

Outputs:
  data/metrics_log.json  one entry per day (Asia/Dhaka), committed to the repo, with goal progress
  Firestore social_analytics/latest and social_analytics/daily_YYYY_MM_DD  (only if the Firebase secret exists)

Every part is optional: a missing token or a failed API call is printed as a warning and the rest still runs.

Notes on the numbers:
  * Instagram reach for the trial is one deduplicated number for the whole window (Meta total_value).
  * Facebook has no single deduplicated trial number, so it is the SUM of daily unique media viewers.
    That can count one person on several days. The log labels it as such.
  * Website numbers are Vercel Web Analytics lifetime totals (counted since Web Analytics was installed).
"""
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

GRAPH_VERSION = os.environ.get("META_GRAPH_VERSION", "v27.0")
GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
VERCEL_API = "https://api.vercel.com/v1/query/web-analytics"
TIMEOUT = 45
BD_TZ = ZoneInfo("Asia/Dhaka")
IG_METRICS = ["reach", "views", "accounts_engaged", "total_interactions", "profile_views"]
IG_TRIAL_METRICS = ["reach", "views"]

TRIAL_START_BD = os.environ.get("TRIAL_START_BD", "2026-12-04")  # first day of the 14-day trial
BASELINE_IG_FOLLOWERS = int(os.environ.get("BASELINE_IG_FOLLOWERS", "1"))  # the founder's own follow
BASELINE_FB_FOLLOWERS = int(os.environ.get("BASELINE_FB_FOLLOWERS", "0"))
METRICS_LOG_PATH = os.environ.get("METRICS_LOG_PATH", "data/metrics_log.json")
GOALS = {"followers_floor": 100, "followers_stretch": 250, "reach_floor": 5000, "site_visits_stretch": 150}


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


def sum_metric_values(data: list, metric_name: str):
    """Sum of every daily value (for period=day responses)."""
    for metric in data:
        if metric.get("name") != metric_name:
            continue
        values = metric.get("values") or []
        nums = [v.get("value") for v in values if isinstance(v.get("value"), (int, float))]
        return sum(nums) if nums else None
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


def collect_instagram(token: str, ig_user_id: str, since: int, until: int, trial_since: int) -> dict:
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
        "trial_reach": None,
        "trial_views": None,
        "metric_errors": {},
    }
    # One call per metric, so one unsupported metric cannot hide the others.
    for metric in IG_METRICS:
        try:
            insights = graph_get(
                f"{ig_user_id}/insights",
                token,
                {"metric": metric, "period": "day", "metric_type": "total_value", "since": since, "until": until},
            )
            result[metric] = latest_metric_value(insights.get("data", []), metric)
        except MetaAPIError as exc:
            result["metric_errors"][metric] = str(exc)
    # Whole trial window (Meta allows at most 30 days per request).
    trial_from = max(trial_since, until - 29 * 86400)
    for metric in IG_TRIAL_METRICS:
        try:
            insights = graph_get(
                f"{ig_user_id}/insights",
                token,
                {"metric": metric, "period": "day", "metric_type": "total_value", "since": trial_from, "until": until},
            )
            result[f"trial_{metric}"] = latest_metric_value(insights.get("data", []), metric)
        except MetaAPIError as exc:
            result["metric_errors"][f"trial_{metric}"] = str(exc)
    return result


def collect_facebook(token: str, page_id: str, since: int, until: int, trial_since: int) -> dict:
    page_token = resolve_page_token(token, page_id)
    page = graph_get(page_id, page_token, {"fields": "name,followers_count"})
    result = {
        "page_name": page.get("name"),
        "followers": page.get("followers_count"),
        "period_days": 7,
        "unique_media_viewers": None,
        "trial_unique_viewers_daily_sum": None,
        "reach_metric_note": (
            "Unique media viewers; closest current Page-level reach proxy. "
            "Not directly interchangeable with legacy page_impressions_unique. "
            "The trial number is a sum of daily values and can count one person on several days."
        ),
    }
    try:
        insights = graph_get(
            f"{page_id}/insights",
            page_token,
            {"metric": "page_total_media_view_unique", "period": "week", "since": since, "until": until},
        )
        result["unique_media_viewers"] = latest_metric_value(insights.get("data", []), "page_total_media_view_unique")
    except MetaAPIError as exc:
        result["insights_error"] = str(exc)
    try:
        insights = graph_get(
            f"{page_id}/insights",
            page_token,
            {"metric": "page_total_media_view_unique", "period": "day", "since": trial_since, "until": until},
        )
        result["trial_unique_viewers_daily_sum"] = sum_metric_values(
            insights.get("data", []), "page_total_media_view_unique"
        )
    except MetaAPIError as exc:
        result["trial_error"] = str(exc)
    return result


def vercel_get(path: str, params: dict) -> dict:
    token = os.environ.get("VERCEL_TOKEN", "").strip()
    try:
        r = requests.get(
            f"{VERCEL_API}/{path}",
            headers={"Authorization": f"Bearer {token}"},
            params=params,
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"Network error calling Vercel API: {type(exc).__name__}") from None
    if not r.ok:
        raise RuntimeError(f"Vercel API HTTP {r.status_code}: {r.text[:200].replace(chr(10), ' ')}")
    try:
        return r.json()
    except ValueError:
        raise RuntimeError("Vercel API returned non-JSON response") from None


def collect_website(since_date: str, until_date: str) -> dict:
    project_id = os.environ.get("VERCEL_PROJECT_ID", "").strip()
    team_id = os.environ.get("VERCEL_TEAM_ID", "").strip()
    base = {"projectId": project_id}
    if team_id:
        base["teamId"] = team_id
    total = vercel_get("visits/count", base).get("data") or {}
    result = {
        "pageviews_total": total.get("pageviews"),
        "visitors_total": total.get("visitors"),
        "note": "Vercel Web Analytics lifetime totals, counted since Web Analytics was installed (4 Dec). May include the founder's own visits.",
        "daily": None,
    }
    try:
        rows = vercel_get(
            "visits/aggregate", {**base, "since": since_date, "until": until_date, "by": "day"}
        ).get("data") or []
        result["daily"] = [
            {"date": str(row.get("timestamp", ""))[:10], "pageviews": row.get("pageviews"), "visitors": row.get("visitors")}
            for row in rows
        ]
    except Exception as exc:
        result["daily_error"] = str(exc)
    return result


def add_numbers(*values):
    nums = [v for v in values if isinstance(v, (int, float))]
    return sum(nums) if nums else None


def build_entry(snapshot: dict, bd_now: datetime) -> dict:
    ig = snapshot.get("instagram") or {}
    fb = snapshot.get("facebook") or {}
    site = snapshot.get("website") or {}
    ig_f, fb_f = ig.get("followers"), fb.get("followers")
    organic = None
    if isinstance(ig_f, (int, float)) and isinstance(fb_f, (int, float)):
        organic = (ig_f - BASELINE_IG_FOLLOWERS) + (fb_f - BASELINE_FB_FOLLOWERS)
    reach = add_numbers(ig.get("trial_reach"), fb.get("trial_unique_viewers_daily_sum"))
    visits = site.get("pageviews_total")
    return {
        "date_bd": f"{bd_now:%Y-%m-%d}",
        "collected_at_bd": bd_now.isoformat(),
        "ig_followers": ig_f,
        "fb_followers": fb_f,
        "followers_organic": organic,
        "ig_reach_trial": ig.get("trial_reach"),
        "fb_viewers_trial_daily_sum": fb.get("trial_unique_viewers_daily_sum"),
        "reach_total_trial": reach,
        "ig_views_trial": ig.get("trial_views"),
        "site_pageviews": visits,
        "site_visitors": site.get("visitors_total"),
        "goal_followers_floor_met": (organic >= GOALS["followers_floor"]) if organic is not None else None,
        "goal_reach_floor_met": (reach >= GOALS["reach_floor"]) if reach is not None else None,
        "stretch_followers_met": (organic >= GOALS["followers_stretch"]) if organic is not None else None,
        "stretch_site_visits_met": (visits >= GOALS["site_visits_stretch"]) if isinstance(visits, (int, float)) else None,
        "notes": "followers_organic = IG + FB followers minus baselines; reach = IG deduplicated window + FB daily sum (can double count); site = Vercel lifetime totals.",
        "errors": snapshot.get("errors") or {},
    }


def update_metrics_log(entry: dict) -> None:
    log = []
    if os.path.exists(METRICS_LOG_PATH):
        try:
            with open(METRICS_LOG_PATH, "r", encoding="utf-8") as f:
                log = json.load(f)
        except Exception:
            log = []
    old = next((e for e in log if e.get("date_bd") == entry["date_bd"]), {})
    merged = dict(entry)
    for key, value in entry.items():  # a failed later run must not erase a good earlier number of the same day
        if value is None and old.get(key) is not None:
            merged[key] = old[key]
    log = [e for e in log if e.get("date_bd") != entry["date_bd"]] + [merged]
    log.sort(key=lambda e: e.get("date_bd", ""))
    os.makedirs(os.path.dirname(METRICS_LOG_PATH) or ".", exist_ok=True)
    with open(METRICS_LOG_PATH, "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=2)
    print(f"[Log] Saved {METRICS_LOG_PATH} ({len(log)} days).")


def save_to_firestore(payload: dict, daily_id: str) -> None:
    firebase_raw = (
        os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON") or os.environ.get("FIREBASE_SERVICE_ACCOUNT") or ""
    ).strip()
    if not firebase_raw:
        print("[Firestore] Skipped: no Firebase secret.")
        return
    try:
        service_info = json.loads(firebase_raw)
        from google.cloud import firestore
        from google.oauth2 import service_account

        credentials = service_account.Credentials.from_service_account_info(service_info)
        database_id = os.environ.get("FIREBASE_DATABASE_ID", "(default)")
        db = firestore.Client(project=service_info["project_id"], credentials=credentials, database=database_id)
        collection = db.collection("social_analytics")
        collection.document("latest").set(payload)
        collection.document(daily_id).set(payload)
        print(f"[Firestore] Saved social_analytics/latest and social_analytics/{daily_id}.")
    except Exception as exc:
        print(f"[Firestore WARNING] {type(exc).__name__}: {exc}")


def main() -> None:
    token = os.environ.get("FB_PAGE_TOKEN", "").strip()
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    ig_user_id = os.environ.get("IG_USER_ID", "").strip()
    vercel_ready = bool(os.environ.get("VERCEL_TOKEN", "").strip() and os.environ.get("VERCEL_PROJECT_ID", "").strip())

    now = datetime.now(timezone.utc)
    bd_now = now.astimezone(BD_TZ)
    start = now - timedelta(days=7)
    since, until = int(start.timestamp()), int(now.timestamp())
    trial_start_dt = datetime.fromisoformat(TRIAL_START_BD).replace(tzinfo=BD_TZ)
    trial_since = int(trial_start_dt.timestamp())

    snapshot = {
        "collected_at_utc": now.isoformat(),
        "window_start_utc": start.isoformat(),
        "window_end_utc": now.isoformat(),
        "window_days": 7,
        "trial_start_bd": TRIAL_START_BD,
        "instagram": None,
        "facebook": None,
        "website": None,
        "errors": {},
    }

    if not token:
        print("[Meta] FB_PAGE_TOKEN is missing: skipping Instagram and Facebook.")
    else:
        if ig_user_id:
            try:
                ig = collect_instagram(token, ig_user_id, since, until, trial_since)
                snapshot["instagram"] = ig
                print(
                    f"[Instagram] followers={ig['followers']} reach={ig['reach']} views={ig['views']} "
                    f"engaged={ig['accounts_engaged']} interactions={ig['total_interactions']} "
                    f"profile_views={ig['profile_views']} | trial_reach={ig['trial_reach']} trial_views={ig['trial_views']}"
                )
                for metric, err in ig["metric_errors"].items():
                    print(f"[Instagram WARNING] {metric}: {err}")
            except Exception as exc:
                snapshot["errors"]["instagram"] = str(exc)
                print(f"[Instagram ERROR] {exc}")
        if page_id:
            try:
                fb = collect_facebook(token, page_id, since, until, trial_since)
                snapshot["facebook"] = fb
                print(
                    f"[Facebook] followers={fb['followers']} unique_media_viewers={fb['unique_media_viewers']} "
                    f"| trial_daily_sum={fb['trial_unique_viewers_daily_sum']}"
                )
                for key in ("insights_error", "trial_error"):
                    if fb.get(key):
                        print(f"[Facebook WARNING] {fb[key]}")
            except Exception as exc:
                snapshot["errors"]["facebook"] = str(exc)
                print(f"[Facebook ERROR] {exc}")

    if not vercel_ready:
        print("[Website] VERCEL_TOKEN or VERCEL_PROJECT_ID is missing: skipping website numbers.")
    else:
        try:
            site = collect_website(TRIAL_START_BD, f"{bd_now:%Y-%m-%d}")
            snapshot["website"] = site
            print(f"[Website] pageviews={site['pageviews_total']} visitors={site['visitors_total']} (since Web Analytics install)")
            if site.get("daily_error"):
                print(f"[Website WARNING] daily breakdown: {site['daily_error']}")
        except Exception as exc:
            snapshot["errors"]["website"] = str(exc)
            print(f"[Website ERROR] {exc}")

    if snapshot["instagram"] is None and snapshot["facebook"] is None and snapshot["website"] is None:
        raise SystemExit("No metrics were collected. See messages above.")

    entry = build_entry(snapshot, bd_now)
    update_metrics_log(entry)
    print(
        f"[Goal] followers_organic={entry['followers_organic']}/{GOALS['followers_floor']} "
        f"reach={entry['reach_total_trial']}/{GOALS['reach_floor']} "
        f"site_pageviews={entry['site_pageviews']}/{GOALS['site_visits_stretch']} (stretch)"
    )

    payload = dict(snapshot)
    payload["collected_at_bangladesh"] = bd_now.isoformat()
    payload["goal_entry"] = entry
    save_to_firestore(payload, f"daily_{bd_now:%Y_%m_%d}")


if __name__ == "__main__":
    main()
