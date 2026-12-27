# Failure modes: the forecasts' fits read columns instead of looping over every match

26 December 2026. Tests: `backend/tests/test_forecast.py`, the two named in the table.

`forecast.fit`, `with_forms` and `fit_form` read every match since 2021 at each pass. The first tries 41 corrections of the low scores, the last about 220 weights of the form, each a sum over all matches. What they keep is only *which* candidate is the highest. So numpy adds the sums up quickly, and says how far it can be from the sum added one match at a time. When two candidates are closer than that, they are compared on the exact sums.

| # | What could go wrong | What must happen |
|---|---|---|
| PF1 | `np.exp` and `np.log` end on another digit from one processor to the next (x86 here, ARM in production) | the same coefficients everywhere: such a difference is inside the doubt, and what is stored comes from `math.exp` |
| PF2 | Two candidates so close that rounding alone decides | the exact sums decide, as before (`…to_the_last_digit`, `…too_close_to_tell…`) |
| PF3 | A correction no 0-0 allows (its probability would be negative) | ruled out, alone, as before |
| PF4 | Matches on neutral ground | both sides share the mean coefficients, as in `rates()` |
| PF5 | Fewer than 500 matches, or no match at all | no fit, and numpy is not even loaded, as before |
| PF6 | An xG missing on one side | the match enters nobody's form, as before |
