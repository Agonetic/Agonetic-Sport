# Match analysis

Filtered passing links infer the recipient from the next nearby touch. Progressive passes gain at least 10 metres toward goal in open play. Pass xT uses a 12 by 8 grid. The local action value is a smoothed estimate of the change in net chance of scoring within ten actions. Both use the previous three seasons and are frozen in `backend/api/src/action-reference.json` by `export-action-reference.py`. The zone average uses only earlier matches for that team in this season's competition file. No average is shown for a partial match. Model probabilities in rewind are recomputed from match state and can use a model fitted later. They cannot establish historical performance.

## Review

From the repository root with Playwright Chromium installed, run the following command. Set `PLAYWRIGHT_CORE` to the installed package path if needed.

```sh
node tests/e2e/match-analysis-review.e2e.mjs http://127.0.0.1:3282 dashboard/outputs/chances/review
```

The check uses Arsenal–Real Madrid on 9 December 2026, then Brentford–Newcastle (`m_19J23x`), which it expects to be upcoming. The supplied manual odds are test inputs. The output directory holds screenshots, CSV downloads, and a review manifest. Set `WIDTHS`, `LANG_CODE` and `THEME` for additional variants.
