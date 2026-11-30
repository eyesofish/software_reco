"""Geometry checks on the rendered chat pane, before Playwright scrolls to click."""

from playwright.sync_api import Locator, Page, expect


def check_layout(
    page: Page, stage: str, controls: list[Locator], containers: list[Locator]
) -> None:
    width = page.viewport_size["width"]
    label = f"{width}px / {stage}"
    for control in controls:
        expect(control, f"{label}: {control}").to_be_visible()
        expect(control, f"{label}: {control} outside the viewport").to_be_in_viewport(
            ratio=0.999, timeout=5000
        )
        problem = control.evaluate(
            """el => {
                const r = el.getBoundingClientRect();
                if (!r.width || !r.height || r.left < -1 || r.top < -1 ||
                    r.right > innerWidth + 1 || r.bottom > innerHeight + 1) {
                    return 'bounds ' + JSON.stringify(r.toJSON());
                }
                const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                if (!el.contains(hit)) return 'center covered by ' + (hit?.outerHTML.slice(0, 140) ?? 'nothing');
                return null;
            }"""
        )
        if problem:
            raise AssertionError(f"{label}: {control}: {problem}")

    for container in [page.locator("html"), *containers]:
        expect(container, f"{label}: {container}").to_be_visible()
        problem = container.evaluate(
            """el => {
                const r = el.getBoundingClientRect();
                if (el.scrollWidth > el.clientWidth + 1) {
                    return 'scrollWidth=' + el.scrollWidth + ', clientWidth=' + el.clientWidth;
                }
                if (r.left < -1 || r.right > document.documentElement.clientWidth + 1) {
                    return 'horizontal bounds [' + r.left + ', ' + r.right + ']';
                }
                return null;
            }"""
        )
        if problem:
            raise AssertionError(f"{label}: {container}: {problem}")
