import re
from html import unescape
from urllib.parse import parse_qs, urlparse
from curl_cffi import requests


def run(headers, user_input):
    """List patients filtered by last name letter."""
    # Get filter parameter (A-Z or #123 for numeric names)
    filter_letter = user_input.get("filter", "A")
    if filter_letter not in list("ABCDEFGHIJKLMNOPQRSTUVWXYZ") + ["#123"]:
        return {"status_code": 400, "body": {"error": "filter must be A-Z or '#123'"}}

    show_inactive = user_input.get("show_inactive", False)
    patient_filter = user_input.get("patient_filter", "")

    # Extract sessionCacheKey from cookies
    cookie_str = headers.get("Cookie", "")
    session_cache_key_match = re.search(r"sessionCacheKey=([^;]+)", cookie_str)
    if not session_cache_key_match:
        return {"status_code": 401, "body": {"error": "Session expired - no sessionCacheKey"}}
    session_cache_key = session_cache_key_match.group(1)

    try:
        patients = _fetch_patients(
            headers, session_cache_key, filter_letter, show_inactive, patient_filter
        )
        return {
            "status_code": 200,
            "body": {
                "filter": filter_letter,
                "count": len(patients),
                "patients": patients,
            },
        }
    except SessionExpiredError:
        return {"status_code": 401, "body": {"error": "Session expired"}}
    except ApiError as e:
        return {"status_code": e.status_code, "body": {"error": str(e)}}
    except Exception as e:
        return {"status_code": 500, "body": {"error": str(e)}}


# === PRIVATE ===


class SessionExpiredError(Exception):
    pass


class ApiError(Exception):
    def __init__(self, message, status_code=500):
        super().__init__(message)
        self.status_code = status_code


def _fetch_patients(headers, session_cache_key, filter_letter, show_inactive, patient_filter):
    """Fetch patients from the API."""
    base_url = BASE_URL

    # First, fetch the patient listing page to get session parameters
    page_url = f"{base_url}/AM/Patient/patientbyletter.cfm?sessionCacheKey={session_cache_key}"
    page_response = requests.get(
        page_url,
        headers=headers,
        impersonate="chrome131",
        timeout=30,
    )

    # Check for session expiration (redirected to login)
    if "login" in page_response.url.lower() or "signon" in page_response.text.lower()[:1000]:
        raise SessionExpiredError("Session expired")

    if page_response.status_code != 200:
        raise ApiError(f"Failed to load patient page: {page_response.status_code}", page_response.status_code)

    page_html = page_response.text

    # Extract session parameters from page
    am_user_key_match = re.search(r"amUserKey[=:][\s\"']*(\d+)", page_html)
    clinic_key_match = re.search(r"clinicKey[=:][\s\"']*(\d+)", page_html)
    clinic_branch_match = re.search(r"clinicBranchList[=:][\s\"']*(\d+)", page_html)
    clinic_type_match = re.search(r"listclinictypekey[=:][\s\"']*(\d+)", page_html)

    if not all([am_user_key_match, clinic_key_match, clinic_branch_match, clinic_type_match]):
        raise ApiError("Could not extract session parameters")

    am_user_key = am_user_key_match.group(1)
    clinic_key = clinic_key_match.group(1)
    clinic_branch_list = clinic_branch_match.group(1)
    list_clinic_type_key = clinic_type_match.group(1)

    # Fetch patient list from API
    api_url = f"{base_url}/packages/ui/CharacterPicker/model/CharacterPickerPatient.cfc"
    params = {
        "sessionCacheKey": session_cache_key,
        "method": "getResults",
        "dsn": "Production",
        "amUserKey": am_user_key,
        "clinicKey": clinic_key,
        "clinicBranchList": clinic_branch_list,
        "filter": filter_letter,
        "showInactive": str(show_inactive).lower(),
        "patientFilter": patient_filter,
        "listclinictypekey": list_clinic_type_key,
    }

    api_response = requests.get(
        api_url,
        params=params,
        headers={
            **headers,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "*/*",
        },
        impersonate="chrome131",
        timeout=30,
    )

    if api_response.status_code != 200:
        raise ApiError(f"API request failed: {api_response.status_code}", api_response.status_code)

    # Parse HTML response to extract patient data
    html = api_response.text
    patients = []

    # Find all patient rows - each row has patientCol1 with name/link, patientCol2 with MR#, etc.
    row_pattern = re.compile(
        r'<tr[^>]*>.*?'
        r'<td class="patientCol1"[^>]*>.*?'
        r'<a href="EditEpisode\.cfm\?Episodekey=(\d+)"[^>]*id="R?(\d+)"[^>]*>([^<]+)</a>.*?'
        r'<td class="patientCol2">(\d+)</td>.*?'
        r'<td class="patientCol3">([^<]*)</td>.*?'
        r'<td class="patientCol4">([^<]*)</td>',
        re.DOTALL,
    )

    for match in row_pattern.finditer(html):
        episode_key = match.group(1)
        patient_id = match.group(2)
        name = unescape(match.group(3)).strip()
        mr_number = match.group(4)
        episode_dates = unescape(match.group(5)).strip()
        insurance = unescape(match.group(6)).strip()

        patients.append(
            {
                "name": name,
                "patient_id": patient_id,
                "mr_number": mr_number,
                "episode_key": episode_key,
                "episode_dates": episode_dates,
                "insurance": insurance,
            }
        )

    return patients
