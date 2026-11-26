"""Screenshot the dbt lineage graph and the HTML report into docs/img (needs Playwright + Chromium).

uv run --with playwright python -m playwright install chromium
uv run --with playwright python docs/screenshot.py lineage
uv run --with playwright python docs/screenshot.py report
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
IMG = ROOT / "docs" / "img"


def lineage(page) -> None:
    page.goto((ROOT / "dbt/target/static_index.html").as_uri() + "#!/overview?g_v=1")
    page.wait_for_timeout(2500)
    # show models and sources only; test nodes bury the lineage
    page.goto(
        (ROOT / "dbt/target/static_index.html").as_uri()
        + "#!/overview?g_v=1&g_i=source%3A*%2B&g_e=resource_type%3Atest"
    )
    page.reload()
    page.wait_for_timeout(5000)
    page.screenshot(path=IMG / "dbt_lineage.png")


def report(page) -> None:
    page.goto((ROOT / "report/site/index.html").as_uri())
    page.wait_for_timeout(3000)
    page.screenshot(path=IMG / "report_overview.png")
    for anchor, name in (("equipment", "report_equipment"), ("scenarios", "report_scenarios")):
        # the first card under the section heading
        page.locator(f"#{anchor} + .card").screenshot(path=IMG / f"{name}.png")


def main() -> None:
    target = sys.argv[1] if len(sys.argv) > 1 else "lineage"
    IMG.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        size = {"width": 1800, "height": 1000} if target == "lineage" else {"width": 1280, "height": 900}
        page = browser.new_page(viewport=size, device_scale_factor=1)
        {"lineage": lineage, "report": report}[target](page)
        browser.close()
    print(f"saved {target} screenshot(s) to {IMG}")


if __name__ == "__main__":
    main()
