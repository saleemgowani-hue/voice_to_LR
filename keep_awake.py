"""
SN Softech Solutions - Streamlit Keep-Awake Script
Har run par saare apps ko browser se kholta hai. Agar app so gaya ho
to "Yes, get this app back up!" button dabakar use jaga deta hai.

Naye app add karne ke liye neeche APP_URLS list mein URL jod dijiye.
"""

import re
import sys
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

APP_URLS = [
    "https://cetolr.streamlit.app/",
    # "https://aapka-demo-app.streamlit.app/",
    # "https://aapka-dusra-app.streamlit.app/",
]

WAKE_BUTTON = re.compile(r"get this app back up", re.I)


def visit(page, url: str) -> bool:
    print(f"\n==> Opening {url}")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=90_000)
    except PWTimeout:
        print("   Page load timeout (phir bhi aage check kar rahe hain)")

    # App ko render hone ka time do
    page.wait_for_timeout(10_000)

    button = page.get_by_role("button", name=WAKE_BUTTON)
    if button.count() > 0:
        print("   App so raha tha -> wake-up button daba rahe hain")
        button.first.click()
        # Jaagne mein 1-2 minute lag sakte hain
        page.wait_for_timeout(90_000)
        if page.get_by_role("button", name=WAKE_BUTTON).count() > 0:
            print("   WARNING: app abhi bhi so raha lagta hai")
            return False
        print("   App jaag gaya")
    else:
        print("   App pehle se jaaga hua hai")
        # Thodi der connection khula rakho taaki visit count ho
        page.wait_for_timeout(20_000)
    return True


def main() -> int:
    all_ok = True
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        for url in APP_URLS:
            try:
                all_ok = visit(page, url) and all_ok
            except Exception as e:  # ek app fail ho to baaki chalte rahein
                print(f"   ERROR: {e}")
                all_ok = False
        browser.close()
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
