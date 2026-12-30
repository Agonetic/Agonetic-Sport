# Failure modes: one shared copy of the read API's answers (CloudFront Origin Shield)

Written with the setting (30 December 2026). Test: `backend/tests/test_api_origin_shield.py`.

An answer read in America is not in the copies that serve Europe: the first read there goes to Ohio again, often over a connection opened for it.
Measured from Paris on 30 December, one read at a time, 24 first reads (a first byte, less the 75 ms that separate that computer from the edge):

| | first byte |
| --- | --- |
| already in the Paris copy | about 0 ms |
| a first read, answered in 4 ms by the API, connection already open | about 130 ms |
| the same, connection to open | about 305 ms |
| a first read of a match page made live (340 ms of the API) | 480 to 820 ms |

Ten of the 24 had been read from America minutes before: ten were asked of the function again. With Origin Shield in the function's region, every region asks
one copy held beside it: what America has read is there, and the way across the ocean uses connections AWS keeps open.

**Cost.** Reported at $0.0075 for 10,000 requests that reach it (AWS's price page does not show it to a reader without scripts). An answer kept less than an
hour is counted each time it reaches the shield, one kept longer only when it comes from another region. All of December's 3.0 million requests, images and
copies included, would be $2.25; those that miss are a fraction of the API's: some tens of cents a month. The account was on a flat-rate plan that did
not offer it when `perf-ci-deploy-failure-modes.md` set it aside (1 December); it no longer is.

- **OS1.** The setting is lost in an edit, or names another region: each read crosses the ocean once more. The test reads both files.
- **OS2.** The live scores (`/live/*`, kept 2 s) or the images (97 % already served by the edge) go through it: later, and charged, for nothing. They do not.
- **OS3.** One more copy, one more delay: an answer kept 15 s at the edge may have waited in the shield before. The edge already asks a regional copy in the same
  way today. The score of a match being played comes from `/live/*`. AWS does not say whether the time spent in the shield is deducted from the
  time an edge then keeps an answer: if it is not, a corrected finished match (kept an hour) could stay old for a second hour.
- **OS4.** The function's address accepts only the distribution's signature. AWS documents neither a conflict nor the pair by name. After the Deploy: a read
  that no copy holds must answer 200, from America and from Europe. A refusal would be a 403, which no kept copy replaces (`stale-if-error` is for
  500 to 599): every read not yet kept would fail. The Deploy's own check reads `/api/health`, never kept, so it would turn red, but it undoes nothing.
  The function and the distribution are one stack: this change goes live alone, in a Deploy after the others, so that undoing it takes nothing else away.
- **OS5.** The shield's region fails: CloudFront sends the reads to another one by itself (its documentation).

**After the Deploy.** `x-cache` says `Hit from cloudfront` whichever copy answered. The shield's own share is `OriginShieldHit` in the field
`x-edge-detailed-result-type` of the access logs. `age` must never exceed the `s-maxage` of a kept answer (OS3).

**To undo it.** Write `OriginShield: {Enabled: false}` (the test's line with it) and deploy the API alone. Do not remove the line, and do not count on the Deploy of an
earlier commit: without the property, CloudFront has been seen keeping it on (aws-cdk issue 22233; not tried here). Faster, if reads are refused: the distribution's
page in the AWS console, origin `api`, Origin Shield: No; then the same change in the template.
