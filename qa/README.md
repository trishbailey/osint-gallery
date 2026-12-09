# Colour-frame QA (theme.md section 21, Dec 9, 2026)

Two checks for the colour rules Trish approved on Dec 9, 2026 ("Apply these principles to all graphics across all bots going forward"):

1. **Measured contrast.** Every visible text run (HTML and SVG) against its real rendered background, read from a screenshot taken with the text made transparent. Body text needs 4.5:1. Large text (24px or more) or bold text of 18.66px or more needs 3:1. Text inside closed `<details>` panels or scrolled out of an overflow container is skipped, and so are legend swatches such as ■.
2. **Greyscale test.** The page is rendered with `filter: grayscale(1)`. The key item is the headline number in the "Headline numbers" block (`.kpis`, or `aria-label` containing "Headline numbers" or "in numbers"), or any element marked `data-key-item`. Its grey is compared with the grey of its surroundings and needs 3:1. If no key item can be found, the result is a warning, not a failure.

**Going forward only.** By default, findings are warnings and the exit code is 0, so existing dashboards do not fail. Use `--strict` for new pages to make findings fail (exit 1). This check is not part of the GitHub CI workflow.

```
python3 -m http.server 8950            # from the repo root
python3 qa/color_frame.py http://127.0.0.1:8950/africa-brief/ http://127.0.0.1:8950/cartel/
python3 qa/color_frame.py http://127.0.0.1:8950/new-dashboard/ --strict --json results.json
python3 qa/test_color_frame.py         # self-test on the fixture pages in qa/fixtures/
```

Needs Playwright with Chromium and Pillow.
