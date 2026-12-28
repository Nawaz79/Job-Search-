import json, os, re, sys, time, requests

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
SEEN_FILE = "seen_jobs.json"

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; DevOpsJobRadar/1.0)"}

INCLUDE_KEYWORDS = [
    "devops", "systems integration", "build and release", "release engineer",
    "cloud operations", "cloud ops", "devops support", "environment management",
    "ci/cd", "deployment engineer", "cloud engineer", "aws", "azure",
    "site reliability", "sre", "platform engineer", "kubernetes"
]
EXCLUDE_KEYWORDS = [
    "senior", "sr.", "sr ", "lead", "staff", "principal", "architect",
    "manager", "director", "head of", "distinguished", "vp ", "intern",
    "iii", "iv", "fresher", "trainee"
]
CITIES = ["chennai", "bengaluru", "bangalore", "hyderabad"]

SMARTRECRUITERS_SLUGS = [
    "NielsenIQ",
    "BoschGroup",
    "Visa",
    "Eurofins",
    "PublicisSapient",
    "Experian",
]
GREENHOUSE_SLUGS = [
    "thoughtworks",
    "epamsystems",
    "gitlab",
    "datadog",
    "cloudflare",
    "postman",
    "razorpay",
    "freshworks",
]
LEVER_SLUGS = []

WORKDAY_TARGETS = [
    ("Trimble", "trimble.wd1.myworkdayjobs.com", "trimble", "TrimbleCareers"),
    ("Kyndryl", "kyndryl.wd5.myworkdayjobs.com", "kyndryl", "KyndrylProfessionalCareers"),
    ("DXC", "dxctechnology.wd1.myworkdayjobs.com", "dxctechnology", "DXCJobs"),
    ("Cognizant", "cognizant.wd1.myworkdayjobs.com", "cognizant", "CognizantCareers"),
]


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE) as f:
            return set(json.load(f))
    return set()


def save_seen(seen):
    with open(SEEN_FILE, "w") as f:
        json.dump(sorted(seen), f, indent=2)


def send_telegram(msg):
    for attempt in range(4):
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={"chat_id": CHAT_ID, "text": msg, "disable_web_page_preview": True},
                timeout=(10, 40),
            )
        except requests.exceptions.RequestException as e:
            print(f"Telegram network error (try {attempt + 1}): {e}")
            time.sleep(5)
            continue
        if r.ok:
            time.sleep(1.5)
            return True
        if r.status_code == 429:
            wait = r.json().get("parameters", {}).get("retry_after", 30)
            print(f"Telegram rate limit, waiting {wait + 1}s...")
            time.sleep(wait + 1)
            continue
        print(f"ERROR Telegram {r.status_code}: {r.text}")
        return False
    return False


def is_match(title, location, text=""):
    t, l = (title or "").lower(), (location or "").lower()
    if any(bad in t for bad in EXCLUDE_KEYWORDS):
        return False
    if not (any(k in t for k in INCLUDE_KEYWORDS) and any(c in l for c in CITIES)):
        return False
    # Filter out obvious 5+ yr descriptions if text is available
    desc = (text or "").lower()
    if desc and re.search(r"\b(5|6|7|8|9|10)\+?\s*(to|-|–)?\s*\d*\s*years?\b", desc):
        return False
    return True


def fetch_all():
    results = []
    run_ids = set()

    def add_job(job_id, label, link):
        if job_id not in run_ids:
            run_ids.add(job_id)
            results.append((job_id, label, link))

    for slug in SMARTRECRUITERS_SLUGS:
        try:
            offset = 0
            max_pages = 3  # up to 300 postings per company to stay fast
            for _ in range(max_pages):
                r = requests.get(
                    f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
                    params={"limit": 100, "offset": offset},
                    headers=HEADERS,
                    timeout=15,
                )
                if not r.ok:
                    print(f"SKIP SmartRecruiters {slug}: HTTP {r.status_code}")
                    break
                content = r.json().get("content", [])
                for j in content:
                    loc_obj = j.get("location", {}) or {}
                    city = loc_obj.get("city", "") or ""
                    full_loc = loc_obj.get("fullLocation", "") or city
                    if is_match(j.get("name", ""), full_loc):
                        add_job(
                            f"SR-{slug}-{j['id']}",
                            f"{slug}: {j['name']} ({city or full_loc})",
                            f"https://jobs.smartrecruiters.com/{slug}/{j['id']}",
                        )
                if len(content) < 100:
                    break
                offset += 100
        except Exception as e:
            print(f"ERROR SmartRecruiters {slug}: {e}")

    for slug in GREENHOUSE_SLUGS:
        try:
            r = requests.get(
                f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
                headers=HEADERS,
                timeout=15,
            )
            if not r.ok:
                print(f"SKIP Greenhouse {slug}: HTTP {r.status_code}")
                continue
            for j in r.json().get("jobs", []):
                loc = (j.get("location") or {}).get("name", "")
                if is_match(j.get("title", ""), loc):
                    add_job(
                        f"GH-{slug}-{j['id']}",
                        f"{slug.title()}: {j['title']} ({loc})",
                        j["absolute_url"],
                    )
        except Exception as e:
            print(f"ERROR Greenhouse {slug}: {e}")

    for slug in LEVER_SLUGS:
        try:
            data = requests.get(
                f"https://api.lever.co/v0/postings/{slug}?mode=json",
                headers=HEADERS,
                timeout=15,
            ).json()
            if not isinstance(data, list):
                print(f"SKIP Lever {slug}: not found on Lever ({data})")
                continue
            for j in data:
                loc = (j.get("categories") or {}).get("location", "") or ""
                if is_match(j.get("text", ""), loc, j.get("descriptionPlain", "")):
                    add_job(
                        f"LV-{slug}-{j['id']}",
                        f"{slug.title()}: {j['text']} ({loc})",
                        j["hostedUrl"],
                    )
        except Exception as e:
            print(f"ERROR Lever {slug}: {e}")

    for name, host, tenant, site_id in WORKDAY_TARGETS:
        try:
            for term in ["DevOps", "Release", "Cloud Operations"]:
                time.sleep(2)
                r = requests.post(
                    f"https://{host}/wday/cxs/{tenant}/{site_id}/jobs",
                    json={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": term},
                    headers=HEADERS,
                    timeout=15,
                )
                if not r.ok or "json" not in r.headers.get("content-type", ""):
                    print(f"SKIP Workday {name}: HTTP {r.status_code}, check host/site id")
                    break
                for j in r.json().get("jobPostings", []):
                    loc = j.get("locationsText", "")
                    if is_match(j.get("title", ""), loc):
                        path = j.get("externalPath", "")
                        add_job(
                            f"WD-{name}-{path}",
                            f"{name}: {j['title']} ({loc})",
                            f"https://{host}/en-US/{site_id}{path}",
                        )
        except Exception as e:
            print(f"ERROR Workday {name}: {e}")

    return results


def main():
    if "--test" in sys.argv or os.environ.get("TEST_TELEGRAM") == "true":
        ok = send_telegram("✅ Job watcher test: Telegram is connected.")
        print("Test message sent." if ok else "Test message FAILED.")
        return

    seen = load_seen()
    jobs = fetch_all()
    new_jobs = [j for j in jobs if j[0] not in seen]
    print(f"Matched {len(jobs)} jobs; {len(new_jobs)} new.")
    for job_id, label, link in new_jobs:
        if send_telegram(f"🚨 NEW 2-4 YOE DEVOPS ROLE:\n{label}\nApply: {link}"):
            seen.add(job_id)  # only mark seen if the alert actually went out
    save_seen(seen)


if __name__ == "__main__":
    main()
