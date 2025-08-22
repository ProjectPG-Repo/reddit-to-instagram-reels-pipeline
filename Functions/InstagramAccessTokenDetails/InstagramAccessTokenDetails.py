import logging
import os
from datetime import datetime
import azure.functions as func
import requests

GRAPH_BASE = "https://graph.facebook.com"

def format_timestamp(ts):
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return "Invalid timestamp"

def get_pages_with_ig(user_token: str):
    url = f"{GRAPH_BASE}/me/accounts"
    params = {
        "fields": "id,name,access_token,instagram_business_account,category,username",
        "access_token": user_token,
    }
    r = requests.get(url, params=params, timeout=20)
    if r.status_code != 200:
        return None, f"{r.status_code} {r.text}"
    return r.json().get("data", []), None

def get_ig_account(ig_user_id: str, page_token: str):
    url = f"{GRAPH_BASE}/{ig_user_id}"
    params = {
        "fields": "id,username,name,profile_picture_url",
        "access_token": page_token,
    }
    r = requests.get(url, params=params, timeout=20)
    if r.status_code != 200:
        return None, f"{r.status_code} {r.text}"
    return r.json(), None

def main(req: func.HttpRequest) -> func.HttpResponse:
    logging.info("FB/IG token inspection function invoked.")

    access_token = os.getenv("InstagramAccessToken")
    override = req.params.get("access_token")
    if override:
        access_token = override

    if not access_token:
        return func.HttpResponse(
            "No access token provided. Set env var InstagramAccessToken or pass ?access_token=...",
            status_code=400,
        )

    output = []

    # --- Page + IG mapping
    pages, err = get_pages_with_ig(access_token)
    if err:
        output.append(f"FACEBOOK PAGES: failed to list pages -> {err}\n")
    else:
        output.append(f"FACEBOOK PAGES ({len(pages)}):")
        for p in pages:
            pid = p.get("id")
            pname = p.get("name")
            pusername = p.get("username")
            output.append(f"- {pname} (Page ID: {pid}{', @'+pusername if pusername else ''})")

            ig_info = p.get("instagram_business_account")
            p_token = p.get("access_token")
            if ig_info and ig_info.get("id"):
                ig_id = ig_info["id"]
                if p_token:
                    ig, ig_err = get_ig_account(ig_id, p_token)
                    if ig:
                        ig_user = ig.get("username")
                        ig_name = ig.get("name")
                        output.append(f"    Instagram: @{ig_user} (ID: {ig.get('id')})"
                                      f"{' — '+ig_name if ig_name else ''}")
                    else:
                        output.append(f"    Instagram: {ig_id} (failed to fetch: {ig_err})")
                else:
                    output.append(f"    Instagram: {ig_id} (no page token available)")
            else:
                output.append("    Instagram: not linked")

        output.append("")

    # --- Token debug info
    output.append("Getting token debug information...")
    debug_url = f"{GRAPH_BASE}/debug_token"
    debug_params = {"input_token": access_token, "access_token": access_token}
    try:
        debug_resp = requests.get(debug_url, params=debug_params, timeout=20)
    except Exception as ex:
        debug_resp = None
        output.append(f"TOKEN DEBUG INFO: request failed: {ex}")

    output.append("TOKEN DEBUG INFO:")
    if debug_resp is not None and debug_resp.status_code == 200:
        d = debug_resp.json().get("data", {})
        output.append(f"  Valid: {d.get('is_valid', '')}")
        output.append(f"  App ID: {d.get('app_id', '')}")
        output.append(f"  Type: {d.get('type', '')}")
        output.append(f"  Application: {d.get('application', '')}")
        output.append(f"  User ID: {d.get('user_id', '')}")

        output.append(f"DEBUG - Available debug fields: {list(d.keys())}")
        output.append(f"DEBUG - expires_at value: {d.get('expires_at')}")
        output.append(f"DEBUG - data_access_expires_at value: {d.get('data_access_expires_at')}")
        output.append(f"DEBUG - issued_at value: {d.get('issued_at')}")

        expires_at = d.get("expires_at")
        data_access_expires_at = d.get("data_access_expires_at")
        if expires_at:
            if expires_at == 0:
                output.append("  Token expiration: Never (long-lived token)")
            else:
                output.append(f"  Token expiration: {format_timestamp(expires_at)}")
        elif data_access_expires_at:
            output.append(f"  Token expiration: {format_timestamp(data_access_expires_at)} (data access)")
        else:
            output.append("  Token expiration: Not available in debug response")

        scopes = d.get("scopes", [])
        output.append(f"  Scopes: {', '.join(scopes)}")
    else:
        output.append("  Valid: ")
        output.append("  App ID: ")
        output.append("  Type: ")
        output.append("  Application: ")
        output.append("  User ID: ")
        output.append("  Token expiration: Debug endpoint failed - cannot determine expiration")
        output.append("  Scopes: ")

    return func.HttpResponse("\n".join(output), status_code=200)