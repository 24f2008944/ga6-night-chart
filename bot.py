import os
import re
import json
import sys
import requests
from playwright.sync_api import sync_playwright

CHART_URL = os.getenv("CHART_URL")
GA6_URL = os.getenv("GA6_URL")
GH_PAT = os.getenv("GH_PAT")
GH_USER = os.getenv("GH_USER")
GH_REPO = os.getenv("GH_REPO")
AUTH_JSON = os.getenv("AUTH_JSON")
# The secret is named GEMINI_API_KEY but holds the Groq key
GROQ_API_KEY = os.getenv("GEMINI_API_KEY")

GH_HEADERS = {
    "Authorization": f"token {GH_PAT}",
    "Accept": "application/vnd.github.v3+json",
}
API_BASE = f"https://api.github.com/repos/{GH_USER}/{GH_REPO}"


def extract_with_groq(html_content):
    """Uses Groq to extract the assignment ID and 12 whole-dollar values."""
    prompt = (
        "You are reading a web page with a revenue chart for 12 dates.\n"
        "Extract the exact `assignment` ID shown on the chart and the exact whole-dollar "
        "integer revenue for all 12 date codes (e.g., D01 to D12).\n"
        "Return ONLY valid JSON matching this exact format:\n"
        '{"assignment": "YOUR-ID", "values": {"D01": 12345, "D02": 67890}}\n'
        "Rules: values MUST be integers (no $, no commas, no decimals).\n\n"
        f"Page HTML:\n{html_content[:40000]}"
    )

    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": "openai/gpt-oss-120b",
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
            "temperature": 0,
        },
        timeout=120,
    )
    resp.raise_for_status()
    return json.loads(resp.json()["choices"][0]["message"]["content"])


def gh(method, path, **kwargs):
    """GitHub API call that fails loudly instead of returning an error body."""
    resp = requests.request(method, f"{API_BASE}{path}", headers=GH_HEADERS, timeout=30, **kwargs)
    resp.raise_for_status()
    return resp.json()


def push_files_to_github(report_data, script_text):
    """Pushes report.json, README.md and extract.txt in ONE commit; returns the commit permalink."""
    latest_sha = gh("GET", "/git/ref/heads/main")["object"]["sha"]
    base_tree = gh("GET", f"/git/commits/{latest_sha}")["tree"]["sha"]

    files = {
        "report.json": json.dumps(report_data, indent=2),
        "README.md": f"# Night Chart Report\n\nAssignment: `{report_data['assignment']}`\n",
        "extract.txt": script_text,
    }

    tree_items = []
    for path, content in files.items():
        blob = gh("POST", "/git/blobs", json={"content": content, "encoding": "utf-8"})
        tree_items.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})

    new_tree = gh("POST", "/git/trees", json={"base_tree": base_tree, "tree": tree_items})
    new_commit = gh("POST", "/git/commits", json={
        "message": f"Add report for {report_data['assignment']}",
        "tree": new_tree["sha"],
        "parents": [latest_sha],
    })
    gh("PATCH", "/git/refs/heads/main", json={"sha": new_commit["sha"]})

    return f"https://github.com/{GH_USER}/{GH_REPO}/commit/{new_commit['sha']}"


def submit_on_ga6(page, permalink):
    """Opens the GA6 page, fills the permalink box and clicks submit, with debug output."""
    page.goto(GA6_URL, wait_until="networkidle")
    page.screenshot(path="debug.png", full_page=True)
    print("GA6 URL:", page.url, "| title:", page.title())

    for fr in page.frames:
        for el in fr.query_selector_all("input, textarea, button"):
            print(
                " ",
                el.evaluate("e => e.tagName"),
                "|", el.get_attribute("placeholder"),
                "|", el.get_attribute("name"),
                "|", el.evaluate("e => (e.innerText || e.value || '').slice(0, 40)"),
                "|", el.is_visible(),
            )

    box = page.get_by_placeholder(re.compile(r"permalink|commit|github", re.I)).first
    box.wait_for(state="visible", timeout=60000)
    box.fill(permalink)
    page.get_by_role("button", name=re.compile("submit", re.I)).first.click()
    page.wait_for_timeout(5000)
    page.screenshot(path="after_submit.png", full_page=True)


def run_once():
    with open("auth.json", "w") as f:
        f.write(AUTH_JSON)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(storage_state="auth.json")
        page = context.new_page()

        page.goto(CHART_URL, wait_until="networkidle")
        body_text = page.inner_text("body")
        if "No chart currently available" in body_text:
            print("Chart is closed. Exiting until next check.")
            browser.close()
            sys.exit(0)

        print("CHART IS OPEN! Extracting data with Groq...")
        html_content = page.content()

        report_data = extract_with_groq(html_content)
        print("Extracted:", json.dumps(report_data))

        if not report_data.get("assignment") or len(report_data.get("values", {})) != 12:
            print("Warning: missing assignment ID or did not find 12 values! Aborting push.")
            print("Page text preview:", body_text[:500])
            browser.close()
            sys.exit(1)

        report_data["values"] = {k: int(v) for k, v in report_data["values"].items()}

        with open(__file__, "r") as f:
            script_text = f.read()

        permalink = push_files_to_github(report_data, script_text)
        print("Published to GitHub:", permalink)

        try:
            submit_on_ga6(page, permalink)
            print("Submitted successfully!")
        except Exception as e:
            print("SUBMIT FAILED:", e)
            print("Submit this manually:", permalink)
            page.screenshot(path="debug_fail.png", full_page=True)
            browser.close()
            sys.exit(1)

        browser.close()


if __name__ == "__main__":
    run_once()
