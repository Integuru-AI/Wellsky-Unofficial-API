from curl_cffi import requests
from datetime import datetime, timedelta
import re

def run(headers, user_input):
    """
    Retrieves QA Manager records from Kinnser with optional filtering.

    Filters available:
    - Date range (start_date, end_date)
    - Visit type (visit_type)
    - Case manager (case_manager_id)
    - Text search for patient name or task name (search)
    """
    base_url = BASE_URL
    app_url = APP_URL

    # Extract sessionCacheKey from cookie
    cookie = headers.get("Cookie", "")
    session_cache_key_match = re.search(r'sessionCacheKey=([^;]+)', cookie)
    if not session_cache_key_match:
        return {'status_code': 401, 'body': {'error': 'Session expired - sessionCacheKey not found in cookie'}}

    session_cache_key = session_cache_key_match.group(1)

    # Fetch QA Manager page to extract context parameters (amUserKey, clinicKey, clinicBranchList)
    page_url = f"{app_url}/AM/hotboxcm.cfm?sessionCacheKey={session_cache_key}&cm=1"
    page_response = requests.get(
        page_url,
        headers={
            "Cookie": cookie,
            "Accept": "text/html"
        },
        impersonate="chrome131",
        timeout=30
    )

    if page_response.status_code != 200:
        return {'status_code': 401, 'body': {'error': 'Failed to load QA Manager page'}}

    # Check for login redirect - the page should contain the hotbox initialization
    if "login.cfm" in page_response.url.lower():
        return {'status_code': 401, 'body': {'error': 'Session expired - redirected to login'}}

    # If we got the session verify page with reload script but no actual content
    if "reloadPageWithSessionCacheKey" in page_response.text and "amuserkey" not in page_response.text.lower():
        return {'status_code': 401, 'body': {'error': 'Session expired - session verification failed'}}

    page_html = page_response.text

    # Extract context parameters from page
    am_user_key_match = re.search(r"amuserkey\s*:\s*['\"]?(\d+)['\"]?", page_html, re.IGNORECASE)
    clinic_key_match = re.search(r"clinickey\s*:\s*['\"]?(\d+)['\"]?", page_html, re.IGNORECASE)
    clinic_branch_match = re.search(r"clinicbranchlist\s*:\s*['\"]?(\d+)['\"]?", page_html, re.IGNORECASE)
    api_location_match = re.search(r"apiLocation\s*:\s*['\"]([^'\"]+)['\"]", page_html, re.IGNORECASE)

    if not all([am_user_key_match, clinic_key_match, clinic_branch_match]):
        return {'status_code': 500, 'body': {'error': 'Failed to extract context parameters from page'}}

    am_user_key = am_user_key_match.group(1)
    clinic_key = clinic_key_match.group(1)
    clinic_branch_list = clinic_branch_match.group(1)
    api_base = api_location_match.group(1) if api_location_match else base_url

    # Parse optional filters
    # Default date range: last 90 days to today
    today = datetime.now()
    default_start = (today - timedelta(days=90)).strftime("%m/%d/%Y")
    default_end = today.strftime("%m/%d/%Y")

    start_date_input = user_input.get("start_date")
    end_date_input = user_input.get("end_date")

    # Convert YYYY-MM-DD to MM/DD/YYYY format for API
    if start_date_input:
        try:
            start_dt = datetime.strptime(start_date_input, "%Y-%m-%d")
            start_date = start_dt.strftime("%m/%d/%Y")
        except ValueError:
            return {'status_code': 400, 'body': {'error': 'start_date must be in YYYY-MM-DD format'}}
    else:
        start_date = default_start

    if end_date_input:
        try:
            end_dt = datetime.strptime(end_date_input, "%Y-%m-%d")
            end_date = end_dt.strftime("%m/%d/%Y")
        except ValueError:
            return {'status_code': 400, 'body': {'error': 'end_date must be in YYYY-MM-DD format'}}
    else:
        end_date = default_end

    # Visit type mapping
    visit_type_map = {
        "all": -1,
        "admission_eval": 164915,
        "discharge": 164916,
        "recertification": 164918,
        "resumption": 164917,
        "routine_visit": 164919,
        "supervisory_visit": 164920
    }

    visit_type_input = user_input.get("visit_type", "all").lower().replace(" ", "_").replace("/", "_")
    if visit_type_input in visit_type_map:
        list_visit_type_key = visit_type_map[visit_type_input]
    elif visit_type_input.lstrip("-").isdigit():
        # Allow passing the numeric ID directly
        list_visit_type_key = int(visit_type_input)
    else:
        list_visit_type_key = -1  # Default to all

    # Case manager ID (-1 for all)
    case_manager_id = user_input.get("case_manager_id", -1)
    if isinstance(case_manager_id, str):
        case_manager_id = int(case_manager_id) if case_manager_id.lstrip("-").isdigit() else -1

    # Text search filter (applied client-side)
    search_term = user_input.get("search", "").lower().strip()

    # Build API request
    params = {
        "sessionCacheKey": session_cache_key,
        "method": "getQAHotbox",
        "returnformat": "json",
        "amUserKey": am_user_key,
        "clinicKeyList": clinic_key,
        "clinicBranchList": clinic_branch_list,
        "orderBy": 1,
        "amClinicBranchList": "",
        "showReferringAgency": "false",
        "isHospiceQAManager": "false",
        "amUserKeyCM": case_manager_id,
        "listVisitTypeKey": list_visit_type_key,
        "startDate": start_date,
        "endDate": end_date
    }

    api_url = f"{api_base}/API/services/Hotbox/HotboxService.cfc"

    response = requests.get(
        api_url,
        params=params,
        headers={
            "Cookie": cookie,
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": f"{app_url}/AM/hotboxcm.cfm"
        },
        impersonate="chrome131",
        timeout=60
    )

    # Check for auth errors
    if response.status_code == 401 or response.status_code == 403:
        return {'status_code': 401, 'body': {'error': 'Session expired'}}

    # Check for redirect to login page
    if "login.cfm" in response.url or "login" in response.text.lower()[:500]:
        return {'status_code': 401, 'body': {'error': 'Session expired - redirected to login'}}

    if response.status_code != 200:
        return {'status_code': response.status_code, 'body': {'error': f'API request failed: {response.status_code}'}}

    # Parse response - it may have "//" prefix
    response_text = response.text
    if response_text.startswith("//"):
        response_text = response_text[2:]

    try:
        data = response.json() if not response_text.startswith("//") else __import__('json').loads(response_text)
    except Exception as e:
        # Try parsing after removing prefix
        try:
            import json
            data = json.loads(response_text)
        except:
            return {'status_code': 500, 'body': {'error': f'Failed to parse response: {str(e)}'}}

    # Check for API-level errors
    if data.get("errorMessage"):
        return {'status_code': 400, 'body': {'error': data["errorMessage"]}}

    # Parse column-based response into records
    columns = data.get("data", {}).get("COLUMNS", [])
    rows = data.get("data", {}).get("DATA", [])

    if not columns or not rows:
        return {'status_code': 200, 'body': {'total_records': 0, 'records': []}}

    # Create column index map
    col_idx = {col: idx for idx, col in enumerate(columns)}

    records = []
    for row in rows:
        # Extract and clean values
        def get_val(col_name, default=None):
            idx = col_idx.get(col_name)
            if idx is None:
                return default
            val = row[idx]
            # Clean <*> prefix markers from strings
            if isinstance(val, str) and val.startswith("<*>"):
                val = val[3:]
            if val == "<*>null" or val == "null":
                val = None
            return val

        patient_name = f"{get_val('LASTNAME', '')}, {get_val('FIRSTNAME', '')}".strip(", ")
        task_name = get_val('TASKNAME', '')

        # Apply client-side search filter
        if search_term:
            if search_term not in patient_name.lower() and search_term not in (task_name or "").lower():
                continue

        clinician = f"{get_val('CLASTNAME', '')}, {get_val('CFIRSTNAME', '')}".strip(", ")
        current_location = f"{get_val('LASTNAMELOCATION', '')}, {get_val('FIRSTNAMELOCATION', '')}".strip(", ")

        record = {
            "patient_key": get_val('PATIENTKEY'),
            "patient_name": patient_name,
            "task_name": task_name,
            "task_status": get_val('PATIENTTASKSTATUS'),
            "task_date": get_val('TASKTARGETDATE'),
            "clinician": clinician,
            "current_location": current_location,
            "is_prn": bool(get_val('ISPRN', 0)),
            "is_telehealth": bool(get_val('ISTELEHEALTH', 0)),
            "episode_key": get_val('EPISODEKEY'),
            "patient_task_key": get_val('PATIENTTASKKEY'),
            "branch_name": get_val('BRANCHNAME'),
            "referring_agency": get_val('REFERRINGAGENCY'),
            "visit_type_key": get_val('LISTVISITTYPEKEY'),
            "case_manager_key": get_val('FAMUSERKEYCM')
        }
        records.append(record)

    return {
        'status_code': 200,
        'body': {
            'total_records': len(records),
            'records': records,
            'filters_applied': {
                'start_date': start_date,
                'end_date': end_date,
                'visit_type_key': list_visit_type_key,
                'case_manager_id': case_manager_id,
                'search': search_term if search_term else None
            }
        }
    }
