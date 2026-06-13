import html
import re
from curl_cffi import requests


def run(headers, user_input):
    """Get inbox messages (K-Mail) with pagination and sorting support."""
    base_url = BASE_URL

    # Parse inputs with defaults
    page = user_input.get("page", 1)
    sort_by = user_input.get("sort_by", "Date")
    sort_order = user_input.get("sort_order", "DESC")
    folder = user_input.get("folder", "inbox")
    rows_per_page = user_input.get("rows_per_page", 25)

    # Validate sort_by
    valid_sort_by = ["Date", "Sender", "Subject", "Patient"]
    if sort_by not in valid_sort_by:
        return {"status_code": 400, "body": {"error": f"sort_by must be one of: {valid_sort_by}"}}

    # Validate sort_order
    if sort_order not in ["ASC", "DESC"]:
        return {"status_code": 400, "body": {"error": "sort_order must be ASC or DESC"}}

    # Validate rows_per_page
    valid_rows = [5, 10, 25, 50]
    if rows_per_page not in valid_rows:
        return {"status_code": 400, "body": {"error": f"rows_per_page must be one of: {valid_rows}"}}

    # sessionCacheKey is required for all .cfm page access on this platform.
    # It must be extracted from browser sessionStorage during the login flow.
    session_cache_key = user_input.get("session_cache_key", "")
    if not session_cache_key:
        return {"status_code": 400, "body": {"error": "session_cache_key is required. This value must be extracted from the browser sessionStorage during login."}}

    cookie = headers.get("Cookie", "")
    if rows_per_page != 25:
        cookie += f"; numRowsPerPage={rows_per_page}"

    try:
        result = _fetch_inbox(base_url, cookie, session_cache_key, sort_by, sort_order, page, folder)
        return result
    except Exception as e:
        return {"status_code": 500, "body": {"error": str(e)}}


# === PRIVATE ===


def _fetch_inbox(base_url, cookie, session_cache_key, sort_by, sort_order, page, folder):
    """Fetch and parse inbox messages from the platform."""
    url = f"{base_url}/AM/Message/inbox.cfm"

    params = {
        "sessionCacheKey": session_cache_key,
        "sortby": sort_by,
        "sortorder": sort_order,
        "StartPage": str(page),
    }

    if folder == "sent":
        params["MessageFolderId"] = "sent"
    elif folder == "trash":
        params["MessageFolderId"] = "trash"

    response = requests.get(
        url,
        params=params,
        headers={
            "Cookie": cookie,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": f"{base_url}/AM/Message/inbox.cfm",
            "Upgrade-Insecure-Requests": "1",
        },
        impersonate="chrome136",
        timeout=30,
        allow_redirects=True,
    )

    # Check for auth failure (redirect to login page)
    if "login.cfm" in str(response.url) or response.status_code == 401:
        return {"status_code": 401, "body": {"error": "Session expired"}}

    # Check if we landed on sessionVerify (needs browser JS - means no valid key)
    if "sessionVerify" in str(response.url) or "reloadPageWithSessionCacheKey" in response.text:
        return {"status_code": 401, "body": {"error": "Session expired - sessionCacheKey unavailable"}}

    if response.status_code != 200:
        return {"status_code": response.status_code, "body": {"error": f"HTTP {response.status_code}"}}

    html_content = response.text

    # Parse messages from HTML table
    messages = _parse_messages(html_content)

    # Extract pagination info
    total_pages = 1
    pages_match = re.search(r"<strong>of</strong>\s*</span>\s*&nbsp;\s*(\d+)", html_content)
    if pages_match:
        total_pages = int(pages_match.group(1))

    return {
        "status_code": 200,
        "body": {
            "messages": messages,
            "current_page": page,
            "total_pages": total_pages,
        },
    }


def _parse_messages(html_content):
    """Parse message rows from the inbox HTML table."""
    messages = []

    # Each message row: <tr ... id="r{message_id}"> with 6 <td> cells
    row_pattern = re.compile(
        r'<tr[^>]*id="r([a-f0-9\-]+)"[^>]*>(.*?)</tr>', re.DOTALL
    )

    for match in row_pattern.finditer(html_content):
        message_id = match.group(1)
        row_html = match.group(2)

        # Extract cells
        td_pattern = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)
        cells = td_pattern.findall(row_html)

        if len(cells) < 5:
            continue

        # Cell 0: checkbox
        # Cell 1: sender (in <a> tag)
        # Cell 2: subject
        # Cell 3: patient
        # Cell 4: date

        # Extract sender from <a> tag
        sender_match = re.search(r"<a[^>]*>([^<]*)</a>", cells[1])
        sender = html.unescape(sender_match.group(1).strip()) if sender_match else ""

        # Extract subject (strip HTML tags, decode entities)
        subject_text = re.sub(r"<[^>]+>", "", cells[2]).strip()
        subject = html.unescape(subject_text)

        # Extract patient (may be empty)
        patient_text = re.sub(r"<[^>]+>", "", cells[3]).strip()
        patient = html.unescape(patient_text) if patient_text else ""

        # Extract date
        date_text = re.sub(r"<[^>]+>", "", cells[4]).strip()
        date = html.unescape(date_text)

        # Determine if unread (bold style indicates unread)
        is_unread = "font-weight: bold" in row_html or "font-weight:bold" in row_html

        messages.append(
            {
                "message_id": message_id,
                "sender": sender,
                "subject": subject,
                "patient": patient,
                "date": date,
                "is_unread": is_unread,
            }
        )

    return messages
