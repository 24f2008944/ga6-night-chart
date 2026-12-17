import os
import json
import sys
import requests
from google import genai
from google.genai import types
from playwright.sync_api import sync_playwright

CHART_URL = os.getenv("CHART_URL")
GA6_URL = os.getenv("GA6_URL")
GH_PAT = os.getenv("GH_PAT")
GH_USER = os.getenv("GH_USER")
GH_REPO = os.getenv("GH_REPO")
AUTH_JSON = os.getenv("AUTH_JSON")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")


def extract_with_gemini(html_content, screenshot_path):
    """Uses Gemini to extract the exact assignment ID and 12 whole-dollar values."""
    client = genai.Client(vertexai=True, api_key=GEMINI_API_KEY)
    with open(screenshot_path, "rb") as f:
        img_bytes = f.read()

    prompt = (
        "You are reading a web page with a revenue chart for 12 dates.\n"
        "Extract the exact `assignment` ID shown on the chart and the exact whole-dollar "
        "integer revenue for all 12 date codes (e.g., D01 to D12).\n"
        "Return ONLY valid JSON matching this exact format:\n"
        '{"assignment": "YOUR-ID", "values": {"D01": 12345, "D02": 67890}}\n'
        "Rules: values MUST be integers (no $, no commas, no decimals). "
        "Do not include markdown code fences or extra text.\n\n"
        f"Page HTML:\n{html_content[:60000]}"
    )

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=[
            types.Part.from_bytes(data=img_bytes, mime_type="image/png"),
            prompt
        ],
        config=types.GenerateContentConfig(response_mime_type="application/json")
    )
    return json.loads(response.text)


def push_files_to_github(report_data, script_text):
    """Pushes report.json, README.md, and extract.txt in ONE commit and returns the permalink."""
    headers = {
        "Authorization": f"token {GH_PAT}",
        "Accept": "application/vnd.github.v3+json"
    }
    api_base = f"https://api.github.com/repos/{GH_USER}/{GH_REPO}"

    ref = requests.get(f"{api_base}/git/ref/heads/main", headers=headers).json()
    latest_sha = ref["object"]["sha"]
    base_tree = requests.get(f"{api_base}/git/commits/{latest_sha}", headers=headers).json()["tree"]["sha"]

    files = {
        "report.json": json.dumps(report_data, indent=2),
        "README.md": f"# Night Chart Report\n\nAssignment: `{report_data['assignment']}`\n",
        "extract.txt": script_text
    }

    tree_items = []
    for path, content in files.items():
        blob = requests.post(f"{api_base}/git/blobs", headers=headers, json={
            "content": content,
            "encoding": "utf-8"
        }).json()
        tree_items.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})

    new_tree = requests.post(f"{api_base}/git/trees", headers=headers, json={
        "base_tree": base_tree,
        "tree": tree_items
    }).json()

    new_commit = requests.post(f"{api_base}/git/commits", headers=headers, json={
        "message": f"Add report for {report_data['assignment']}",
        "tree": new_tree["sha"],
        "parents": [latest_sha]
    }).json()

    requests.patch(f"{api_base}/git/refs/heads/main", headers=headers, json={
        "sha": new_commit["sha"]
    })

    return f"https://github.com/{GH_USER}/{GH_REPO}/blob/{new_commit['sha']}/report.json"


def run_once():
    with open("auth.json", "w") as f:
        f.write(AUTH_JSON)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(storage_state="auth.json")
        page = context.new_page()

        page.goto(CHART_URL, wait_until="networkidle")
        if "No chart currently available" in page.inner_text("body"):
            print("Chart is closed. Exiting until next check.")
            browser.close()
            sys.exit(0)

        print("CHART IS OPEN! Capturing HTML and screenshot...")
        page.screenshot(path="chart.png", full_page=True)
        html_content = page.content()

        report_data = extract_with_gemini(html_content, "chart.png")
        print("Extracted:", json.dumps(report_data))

        if len(report_data.get("values", {})) != 12:
            print("Warning: Did not find 12 values! Aborting push.")
            browser.close()
            sys.exit(1)

        with open(__file__, "r") as f:
            script_text = f.read()

        permalink = push_files_to_github(report_data, script_text)
        print("Published to GitHub:", permalink)

        # Submit on GA6
        page.goto(GA6_URL, wait_until="networkidle")
        page.fill('input[placeholder*="permalink"]', permalink)
        page.click('button:has-text("Submit and grade")')
        page.wait_for_timeout(5000)
        print("Submitted successfully!")

        browser.close()


if __name__ == "__main__":
    run_once()
