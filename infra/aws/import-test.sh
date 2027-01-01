#!/usr/bin/env bash
# Import test of the base (vega-football-db-postgres): one full league season through
# the backfill task, one archive season through the archive task, then the read API's
# answers for both. Run after deploy.sh, from the repository root:
#
#   AWS_PROFILE=agonetic bash infra/aws/import-test.sh
#
# Environment: LEAGUE (l_3FJFUl, Ligue 1), SEASON (2025, i.e. 2025/2026), ARCHIVE_SEASON
# (2019/2020), ARCHIVE_SOURCES_BUCKET (read only; the stack's release bucket when unset).
# Writes to the base through its own tasks.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-east-2}
LEAGUE=${LEAGUE:-l_3FJFUl}
SEASON=${SEASON:-2025}
LABEL="$SEASON/$((SEASON + 1))"
ARCHIVE_SEASON=${ARCHIVE_SEASON:-2019/2020}
ARCHIVES=${ARCHIVE_SOURCES_BUCKET:-vega-v2-releases-361769570630-$AWS_REGION}
SUBNETS=subnet-0233a9567335f56ce,subnet-04c9af303f55d9718,subnet-0e72516f361932c15
[ "$(aws sts get-caller-identity --query Account --output text)" = 361769570630 ] || { echo "wrong AWS account" >&2; exit 1; }
output() { aws cloudformation describe-stacks --stack-name "$1" --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
API=$(output vega-v2-api ApiOrigin)
SG=$(output vega-v2-database WorkerSecurityGroup)

# A one-off task with its command replaced; waits for it and prints how it ended.
run() {
  local family=$1 container=$2 command=$3 task state code missing=0
  task=$(aws ecs run-task --cluster vega-v2 --task-definition "$family" --launch-type FARGATE \
    --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$SG],assignPublicIp=ENABLED}" \
    --overrides "{\"containerOverrides\":[{\"name\":\"$container\",\"command\":$command}]}" \
    --query 'tasks[0].taskArn' --output text) || { echo "$family: task submission failed" >&2; return 1; }
  if [[ -z $task || $task == None ]]; then echo "$family: no task started" >&2; return 1; fi
  echo "   task $task (logs: /ecs/vega-v2-worker)"
  while :; do
    state=$(aws ecs describe-tasks --cluster vega-v2 --tasks "$task" --query 'tasks[0].lastStatus' --output text) ||
      { echo "$family: could not read task status" >&2; return 1; }
    case "$state" in
      STOPPED) break ;;
      None|'')
        # A newly acknowledged task can take time to appear in describe-tasks.
        missing=$((missing + 1))
        if (( missing > 12 )); then echo "$family: could not find accepted task $task" >&2; return 1; fi
        sleep 10 ;;
      PROVISIONING|PENDING|ACTIVATING|RUNNING|DEACTIVATING|STOPPING|DEPROVISIONING) missing=0; sleep 60 ;;
      *) echo "$family: unexpected task status '$state'" >&2; return 1 ;;
    esac
  done
  code=$(aws ecs describe-tasks --cluster vega-v2 --tasks "$task" \
    --query "tasks[0].containers[?name=='$container'].exitCode | [0]" --output text) ||
    { echo "$family: could not read exit code" >&2; return 1; }
  if [[ $code != 0 ]]; then echo "$family: $container failed, exit code '${code:-missing}'" >&2; return 1; fi
}
get() { curl -fsS --max-time 60 "$API$1"; }

echo "== 1. The read API answers"
get "/api/status" >/dev/null

echo "== 2. Backfill $LEAGUE $LABEL: the league in the catalogue (its seasons), its calendar, then the 13 families of every finished match"
run vega-v2-backfill backfill "[\"--lanes\",\"backfill\",\"--calc-work\",\"off\",\"--until-idle\",\"--backfill-from\",\"$SEASON\",\"--backfill-to\",\"$SEASON\",\"--backfill-competitions\",\"$LEAGUE\"]"

if [ -n "$ARCHIVES" ]; then
  echo "== 3. Archive season $ARCHIVE_SEASON"
  # --fresh: a season already holding archive matches is refused (a repair needs a reviewed plan, FAILURE_MODES.md §22).
  run vega-v2-archives archives "[\"--sources\",\"s3://$ARCHIVES/data/sources\",\"--seasons\",\"$ARCHIVE_SEASON\",\"--fresh\"]"
else
  echo "== 3. Archive season skipped (ARCHIVE_SOURCES_BUCKET not set)"
fi

echo "== 4. Read API checks ($API)"
python3 - "$API" "$LEAGUE" "$LABEL" "$ARCHIVE_SEASON" "${ARCHIVES:+yes}" <<'PY'
import json, sys, urllib.error, urllib.parse, urllib.request
api, league, label, archive, with_archive = sys.argv[1:6]
def get(path):
    with urllib.request.urlopen(api + path, timeout=60) as r:
        return json.load(r)
q = urllib.parse.quote
manifest = get("/api/dashboard/manifest")
chunk = next((c for s in manifest["seasons"] if s["id"] == label for c in s["chunks"] if c["leagueId"] == league), None)
if chunk is None:
    sys.exit(f"missing edition for {league} {label}")
print("edition:", chunk["meta"])
fixtures = get(f"/api/fixtures?league={league}&season={q(label)}&status=played&limit=100")["data"]["matches"]
print("played matches (first page):", len(fixtures))
if not fixtures:
    sys.exit("no played match of this season in the base: the backfill wrote nothing")
match = fixtures[0]["id"]
for family in ("", "/lineups", "/events", "/shots", "/stats", "/players", "/players/halves", "/momentum", "/advanced",
               "/advanced/players", "/advanced/network", "/heatmaps", "/h2h"):
    try:
        data = get(f"/api/matches/{match}{family}")["data"]
        if data is None:
            raise ValueError("missing data")
        print(f"  {match}{family or ' (match)'}: ok, {len(json.dumps(data))} bytes")
    except Exception as error:
        sys.exit(f"required match read failed for {match}{family}: {error}")
page = get(f"/api/seasons/partition?season={q(label)}&league={league}")
print("season loader, first page:", len(page["data"]["fixtures"]), "fixtures,", len(page["data"]["appearances"]), "appearances")
print("clubs read:", len(get(f"/api/read/clubs?season={q(label)}&leagues={league}")["data"]["clubs"]), "clubs")
standings = get(f"/api/standings?competition={league}&season={q(label)}")
print("standings rows:", sum(len(t["rows"]) for t in standings["tables"]))
for kind, path in (("players", "/api/rankings/level?"), ("clubs", "/api/rankings/power?kind=clubs&")):
    try:
        rows = get(f"{path}season={q(label)}&limit=5")["rows"]
        print(f"power ranking {kind}:", [(r["rank"], r["name"], r.get("score", r.get("elo"))) for r in rows])
    except urllib.error.HTTPError as error:
        if error.code != 404:
            sys.exit(f"power ranking {kind} failed: {error}")
        print(f"power ranking {kind}: awaiting the worker's daily pass")
if with_archive:
    read = get(f"/api/read/archive?season={q(archive)}")
    print("archive", archive, read["data"]["summary"])
PY
echo "done"
