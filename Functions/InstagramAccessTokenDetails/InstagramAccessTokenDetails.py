import logging
import os
from datetime import datetime
import azure.functions as func
import requests

GRAPH_BASE = "https://graph.facebook.com"


def format_timestamp(ts):
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except:
        return "Invalid timestamp"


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

    output = ""

    # --- Page details
    page_url = f"{GRAPH_BASE}/me/accounts"
    page_params = {
        "fields": "id,name,access_token,category,category_list,tasks,instagram_business_account,about,phone,website,username",
        "access_token": access_token,
    }
    page_resp = requests.get(page_url, params=page_params)
    if page_resp.status_code == 200:
        page_data = page_resp.json()
        if "data" in page_data:
            output += f"FACEBOOK PAGES ({len(page_data['data'])}):\n"

    # --- Token debug info
    output += "Getting token debug information...\n"
    debug_url = f"{GRAPH_BASE}/debug_token"
    debug_params = {"input_token": access_token, "access_token": access_token}
    debug_resp = requests.get(debug_url, params=debug_params)

    output += "TOKEN DEBUG INFO:\n"

    if debug_resp.status_code == 200:
        d = debug_resp.json().get("data", {})
        output += f"  Valid: {d.get('is_valid', '')}\n"
        output += f"  App ID: {d.get('app_id', '')}\n"
        output += f"  Type: {d.get('type', '')}\n"
        output += f"  Application: {d.get('application', '')}\n"
        output += f"  User ID: {d.get('user_id', '')}\n"

        output += f"DEBUG - Available debug fields: {list(d.keys())}\n"
        output += f"DEBUG - expires_at value: {d.get('expires_at')}\n"
        output += f"DEBUG - data_access_expires_at value: {d.get('data_access_expires_at')}\n"
        output += f"DEBUG - issued_at value: {d.get('issued_at')}\n"

        expires_at = d.get("expires_at")
        data_access_expires_at = d.get("data_access_expires_at")
        if expires_at:
            if expires_at == 0:
                output += "  Token expiration: Never (long-lived token)\n"
            else:
                output += f"  Token expiration: {format_timestamp(expires_at)}\n"
        elif data_access_expires_at:
            output += f"  Token expiration: {format_timestamp(data_access_expires_at)} (data access)\n"
        else:
            output += "  Token expiration: Not available in debug response\n"

        scopes = d.get("scopes", [])
        output += f"  Scopes: {', '.join(scopes)}\n"
    else:
        output += "  Valid: \n  App ID: \n  Type: \n  Application: \n  User ID: \n"
        output += "  Token expiration: Debug endpoint failed - cannot determine expiration\n"
        output += "  Scopes: \n"

    return func.HttpResponse(output, status_code=200)