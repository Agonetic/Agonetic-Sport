"""The spend guard (infra/aws/guard.yaml): what a budget mail cannot do, stop the spending while it happens.

On 28 December 2026 nothing on AWS stopped by itself: the budget only mails, hours late. The live
broadcast's key is public and each message delivered is billed; the distribution bills each byte.

Failure modes, and what is expected:
- the traffic is normal -> nothing is written on AWS, no mail, whatever the state was read;
- one figure passes its limit in 5 minutes, or over 24 hours -> what it measures closes, the other stays
  open, one mail; the next run finds it closed and neither writes nor mails again;
- the peak ends -> it opens again an hour after, by itself, exactly as the templates left it (else the
  next deploy of live.yaml or waf.yaml would see something else than what it wrote);
- an update of the web ACL that forgets a field erases it (the 429's body, the limits) -> every field
  read is written back, with the lock token;
- the watch mode writes -> it never does;
- the web ACL is taken off the distribution (SSM /vega/v2/waf-deploy off, then deleted) -> the API is still
  cut, by disabling the distribution, then given back exactly as the template wrote it; attached again
  while closed -> the distribution opens and the web ACL's rule closes instead;
- the owner disabled the distribution by hand -> the guard never enables it;
- an update of the distribution that forgets a field erases it -> all that was read is written back, with its ETag;
- the live namespace, the distribution or the attached web ACL cannot be read or no longer holds what the
  guard turns (a template changed, the web ACL was deleted while attached) -> the other door is still guarded, and the run fails: the
  alarm vega-v2-guard-down mails;
- a deploy opens a closed door -> the next run closes it (the figures alone decide);
- the workflow's roles could change the guard -> deploy.sh does not know it.
"""
import datetime
import json
import re
import textwrap
import types
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
AWS = ROOT / "infra/aws"
GUARD = (AWS / "guard.yaml").read_text() if (AWS / "guard.yaml").exists() else ""
LIVE = (AWS / "live.yaml").read_text()
WAF = (AWS / "waf.yaml").read_text()

IAM, KEY = {"authType": "AWS_IAM"}, {"authType": "API_KEY"}


def block(text, head):
    """The literal block (`|`) of a key, without its indentation."""
    found = re.search(rf"\n( *){head}: \|\n((?:\1 +.*\n|\n)+)", text)
    assert found, f"{head}: no literal block"
    return textwrap.dedent(found.group(2))


class Aws:
    """The six clients the guard uses, over one state."""

    def __init__(self, figures=None):
        self.figures = figures or {}  # metric: [(minutes ago, sum)]
        self.namespace = {"codeHandlers": block(LIVE, "CodeHandlers"), "subscribeAuthModes": [KEY], "publishAuthModes": [IAM]}
        self.api = {"name": "vega-v2-live", "eventConfig": {
            "authProviders": [KEY, IAM], "connectionAuthModes": [KEY, IAM], "defaultPublishAuthModes": [IAM], "defaultSubscribeAuthModes": [KEY]}}
        self.acl = {"Name": "vega-v2-api", "Id": "acl-1", "ARN": "arn", "Capacity": 60, "DefaultAction": {"Allow": {}}, "Description": "d",
                    "CustomResponseBodies": {"rate-limited": {"ContentType": "APPLICATION_JSON", "Content": "{}"}},
                    "VisibilityConfig": {"MetricName": "vega-v2-api"},
                    "Rules": [{"Name": "vega-v2-api-per-ip", "Priority": 2, "Action": {"Block": {}}},
                              {"Name": "vega-v2-shutoff", "Priority": 6, "Action": {"Count": {}}, "Statement": {"NotStatement": {}}}]}
        self.distribution = {"CallerReference": "r", "Comment": "Vega read API", "Enabled": True, "WebACLId": "arn", "Origins": {"Quantity": 1}}
        self.etag = 1
        self.acls, self.writes, self.mails, self.asked = True, [], [], []

    def client(self, service, region_name=None, config=None):
        if service == "sns":
            assert config.connect_timeout + config.read_timeout <= 5 and config.retries["total_max_attempts"] == 1
        return types.SimpleNamespace(**{name[len(service) + 1:]: getattr(self, name) for name in dir(self) if name.startswith(service + "_")}, **(
            {"get_metric_statistics": lambda **k: self.metric(region_name, **k)} if service == "cloudwatch" else {}))

    def metric(self, region, **k):
        self.asked.append((region, k["Namespace"], k["MetricName"], {d["Name"]: d["Value"] for d in k["Dimensions"]}))
        now = datetime.datetime.now(datetime.timezone.utc)
        points = [{"Timestamp": now - datetime.timedelta(minutes=m), "Sum": s} for m, s in self.figures.get(k["MetricName"], [])]
        return {"Datapoints": points}

    def appsync_get_channel_namespace(self, apiId, name):
        return {"channelNamespace": deepcopy(self.namespace)}

    def appsync_update_channel_namespace(self, apiId, name, **k):
        self.writes.append("namespace")
        self.namespace = deepcopy(k)

    def appsync_get_api(self, apiId):
        return {"api": deepcopy(self.api)}

    def appsync_update_api(self, apiId, **k):
        self.writes.append("api")
        self.api = deepcopy(k)

    def wafv2_list_web_acls(self, Scope):
        return {"WebACLs": [{"Name": "other", "Id": "0"}] + ([{"Name": "vega-v2-api", "Id": "acl-1"}] if self.acls else [])}

    def wafv2_get_web_acl(self, **ref):
        assert ref == {"Name": "vega-v2-api", "Scope": "CLOUDFRONT", "Id": "acl-1"}
        return {"WebACL": deepcopy(self.acl), "LockToken": "lock"}

    def wafv2_update_web_acl(self, Name, Scope, Id, LockToken, **k):
        assert LockToken == "lock"
        self.writes.append("acl")
        self.acl = {**{f: self.acl[f] for f in ("Name", "Id", "ARN", "Capacity")}, **deepcopy(k)}

    def cloudfront_get_distribution_config(self, Id):
        assert Id == "DIST"
        return {"DistributionConfig": deepcopy(self.distribution), "ETag": f"E{self.etag}"}

    def cloudfront_update_distribution(self, Id, IfMatch, DistributionConfig):
        assert (Id, IfMatch) == ("DIST", f"E{self.etag}")
        assert len(DistributionConfig["Comment"]) <= 128
        self.writes.append("distribution")
        self.distribution, self.etag = deepcopy(DistributionConfig), self.etag + 1

    def sns_publish(self, TopicArn, Subject, Message):
        assert len(Subject) < 100
        self.mails.append((Subject, Message))


def run(aws, mode="cut", scale="1", event=None, log=None, context=None):
    env = {"EVENTS_API": "api1", "DISTRIBUTION": "DIST", "MODE": mode, "SCALE": scale, "TOPIC": "topic", "AWS_REGION": "us-east-2"}
    module = {}
    with mock.patch.dict("sys.modules", {"boto3": types.SimpleNamespace(client=aws.client)}), mock.patch.dict("os.environ", env), redirect_stdout(log or StringIO()) as out:
        exec(compile(block(GUARD, "ZipFile"), "guard", "exec"), module)
        module["handler"](event or {}, context)
    return out.getvalue()


NORMAL = {"OutboundMessages": [(5, 40_000), (700, 60_000)], "BytesDownloaded": [(m, 121e6) for m in range(5, 1440, 5)], "Requests": [(5, 7658)]}


class NormalDayTest(unittest.TestCase):
    def test_nothing_is_written(self):
        aws = Aws(NORMAL)
        run(aws)
        self.assertEqual((aws.writes, aws.mails), ([], []))

    def test_no_figure_at_all_is_a_quiet_night(self):
        aws = Aws()
        run(aws)
        self.assertEqual((aws.writes, aws.mails), ([], []))

    def test_each_metric_is_read_where_aws_keeps_it(self):
        aws = Aws()
        run(aws)
        self.assertEqual({(r, s, tuple(sorted(d.items()))) for r, s, _, d in aws.asked}, {
            (None, "AWS/AppSync", (("EventAPIId", "api1"),)),
            ("us-east-1", "AWS/CloudFront", (("DistributionId", "DIST"), ("Region", "Global")))})


class LiveTest(unittest.TestCase):
    def test_a_flood_stops_the_broadcast_and_the_public_key_then_all_comes_back(self):
        aws = Aws({"OutboundMessages": [(3, 1_200_000)]})
        before = deepcopy((aws.namespace, aws.api))
        run(aws)
        self.assertIn("const BROADCAST = false;", aws.namespace["codeHandlers"])
        self.assertEqual(aws.namespace["subscribeAuthModes"], [IAM])
        self.assertEqual(aws.namespace["publishAuthModes"], [IAM])
        self.assertEqual(aws.api["eventConfig"]["connectionAuthModes"], [IAM])
        self.assertEqual(aws.api["eventConfig"]["authProviders"], [KEY, IAM])
        self.assertEqual([s for s, _ in aws.mails], ["Agonetic spend guard: live closed"])
        self.assertNotIn("acl", aws.writes)
        run(aws)
        self.assertEqual((len(aws.writes), len(aws.mails)), (2, 1), "already closed: nothing again")
        aws.figures = {"OutboundMessages": [(70, 1_200_000)]}
        run(aws)
        self.assertEqual((aws.namespace, aws.api), before)
        self.assertEqual(aws.mails[-1][0], "Agonetic spend guard: live open again")

    def test_a_slow_flood_is_seen_over_the_day(self):
        aws = Aws({"OutboundMessages": [(m, 80_000) for m in range(5, 1440, 5)]})
        run(aws)
        self.assertIn("false", aws.namespace["codeHandlers"].split("\n")[1])

    def test_a_flood_of_subscriptions_counts_too(self):
        aws = Aws({"SubscribeSuccess": [(3, 400_000)]})
        run(aws)
        self.assertEqual(aws.api["eventConfig"]["connectionAuthModes"], [IAM])

    def test_open_is_what_the_template_writes(self):
        self.assertEqual(block(LIVE, "CodeHandlers").count("const BROADCAST = true;"), 1)
        self.assertRegex(LIVE, r"ConnectionAuthModes: \[\{AuthType: API_KEY\}, \{AuthType: AWS_IAM\}\]")
        self.assertRegex(LIVE, r"\n      Name: live\n      PublishAuthModes: \[\{AuthType: AWS_IAM\}\]\n      SubscribeAuthModes: \[\{AuthType: API_KEY\}\]")


class ApiTest(unittest.TestCase):
    def test_a_terabyte_in_a_day_closes_the_api_and_keeps_every_other_field(self):
        aws = Aws({"BytesDownloaded": [(m, 4e9) for m in range(5, 1440, 5)]})
        before = deepcopy(aws.acl)
        run(aws)
        shut = aws.acl["Rules"][1]
        self.assertEqual(shut["Action"]["Block"]["CustomResponse"]["ResponseCode"], 429)
        self.assertIn(shut["Action"]["Block"]["CustomResponse"]["CustomResponseBodyKey"], aws.acl["CustomResponseBodies"])
        self.assertEqual({**aws.acl, "Rules": None}, {**before, "Rules": None})
        self.assertEqual(aws.acl["Rules"][0], before["Rules"][0])
        self.assertEqual(aws.writes, ["acl"], "the live goes on")
        run(aws)
        self.assertEqual((aws.writes, len(aws.mails)), (["acl"], 1))
        aws.figures = {}
        run(aws)
        self.assertEqual(aws.acl, before)

    def test_a_burst_of_requests_closes_it(self):
        aws = Aws({"Requests": [(10, 3_500_000)]})
        run(aws)
        self.assertIn("Block", aws.acl["Rules"][1]["Action"])

    def test_the_rule_it_turns_is_in_the_web_acl_and_refuses_nothing_by_itself(self):
        rule = re.search(r"- Name: vega-v2-shutoff\n(.*?)VisibilityConfig", WAF, re.S)
        self.assertTrue(rule, "waf.yaml: no rule vega-v2-shutoff")
        self.assertIn("Action: {Count: {}}", rule.group(1))
        self.assertIn("NotStatement", rule.group(1))
        self.assertIn("SearchString: !Ref SiteKey", rule.group(1))


class ApiWithoutFirewallTest(unittest.TestCase):
    FLOOD = {"BytesDownloaded": [(3, 9e12)]}

    def bare(self, figures=None):
        aws = Aws(figures)
        aws.distribution["WebACLId"], aws.acls = "", False
        return aws

    def test_a_flood_disables_the_distribution_then_it_comes_back_as_it_was(self):
        aws = self.bare(self.FLOOD)
        before = deepcopy(aws.distribution)
        run(aws)
        self.assertFalse(aws.distribution["Enabled"])
        self.assertEqual({**aws.distribution, "Enabled": True, "Comment": before["Comment"]}, before)
        self.assertEqual((aws.writes, [s for s, _ in aws.mails]), (["distribution"], ["Agonetic spend guard: api closed"]))
        run(aws)
        self.assertEqual((len(aws.writes), len(aws.mails)), (1, 1), "already closed: nothing again")
        aws.figures = {}
        run(aws)
        self.assertEqual(aws.distribution, before)
        self.assertEqual(aws.mails[-1][0], "Agonetic spend guard: api open again")
        run(aws)
        self.assertEqual((len(aws.writes), len(aws.mails)), (2, 2))

    def test_a_normal_day_writes_nothing(self):
        aws = self.bare(NORMAL)
        run(aws)
        self.assertEqual((aws.writes, aws.mails), ([], []))

    def test_a_distribution_disabled_by_hand_stays_so(self):
        for figures in ({}, self.FLOOD):
            aws = self.bare(figures)
            aws.distribution["Enabled"] = False
            run(aws)
            self.assertEqual((aws.writes, aws.distribution["Enabled"]), ([], False))

    def test_a_deploy_or_a_hand_that_opens_it_is_closed_again(self):
        aws = self.bare(self.FLOOD)
        run(aws)
        closed = deepcopy(aws.distribution)
        aws.distribution["Enabled"] = True
        run(aws)
        self.assertEqual(aws.distribution, closed, "one mark, not two")

    def test_the_firewall_attached_again_takes_over(self):
        aws = self.bare(self.FLOOD)
        run(aws)
        aws.distribution["WebACLId"], aws.acls = "arn", True
        run(aws)
        self.assertEqual((aws.distribution["Enabled"], aws.distribution["Comment"]), (True, "Vega read API"))
        self.assertIn("Block", aws.acl["Rules"][1]["Action"])

    def test_the_rehearsal_writes_the_distribution_back_unchanged_and_nothing_else(self):
        aws = self.bare(self.FLOOD)
        before = deepcopy(aws.distribution)
        run(aws, event={"rehearse": True})
        self.assertEqual((aws.distribution, aws.writes, aws.mails), (before, ["distribution"], []))

    def test_the_template_leaves_room_for_the_mark(self):
        comment = re.search(r"\n        Comment: (Vega read API .*)\n        Enabled: true\n", (AWS / "api.yaml").read_text())
        self.assertTrue(comment)
        self.assertLessEqual(len(comment.group(1) + " [closed by vega-v2-guard]"), 128)


class OwnFailuresTest(unittest.TestCase):
    def test_a_late_api_read_cannot_hide_a_live_change_or_start_an_unfinishable_publish(self):
        aws = Aws({"OutboundMessages": [(3, 9e6)], "Requests": [(2, 8e6)]})
        context = mock.Mock()
        context.get_remaining_time_in_millis.return_value = 20000
        read = aws.cloudfront_get_distribution_config
        def late(**kwargs):
            context.get_remaining_time_in_millis.return_value = 2500
            return read(**kwargs)
        aws.cloudfront_get_distribution_config = late
        log = StringIO()
        with self.assertRaisesRegex(RuntimeError, "guard failed: api"):
            run(aws, log=log, context=context)
        self.assertEqual([s for s, _ in aws.mails], ["Agonetic spend guard: live closed"])
        self.assertIn("GuardNoticeFailed api closed", log.getvalue())
        self.assertIn("Block", aws.acl["Rules"][1]["Action"])

    def test_a_rejected_notice_is_retried_without_repeating_the_change(self):
        for door, writes in (("live", ["namespace", "api"]), ("api", ["acl"]), ("api", ["distribution"])):
            with self.subTest(writes=writes):
                aws = Aws({"OutboundMessages" if door == "live" else "Requests": [(2, 8e6)]})
                if writes == ["distribution"]:
                    aws.distribution["WebACLId"] = ""
                publish = aws.sns_publish
                for step, state in enumerate(("closed", "open again"), 1):
                    aws.sns_publish = mock.Mock(wraps=publish, side_effect=[RuntimeError("refused"), mock.DEFAULT])
                    run(aws)
                    run(aws)
                    first, retry = aws.sns_publish.call_args_list
                    self.assertEqual(first, retry)
                    self.assertEqual(aws.writes, writes * step)
                    self.assertEqual(len(aws.mails), step)
                    self.assertEqual(aws.mails[-1][0], f"Agonetic spend guard: {door} {state}")
                    aws.figures = {}

    def test_a_persistent_delivery_failure_reaches_the_notice_alarm_and_both_limits_still_apply(self):
        aws = Aws({"OutboundMessages": [(3, 9e6)], "BytesDownloaded": [(3, 9e12)]})
        aws.sns_publish = mock.Mock(side_effect=RuntimeError("unavailable"))
        log = StringIO()
        with self.assertRaisesRegex(RuntimeError, "guard failed: live, api"):
            run(aws, log=log)
        self.assertEqual(aws.writes, ["namespace", "api", "acl"])
        self.assertEqual(aws.sns_publish.call_count, 4)
        notices = [line for line in log.getvalue().splitlines() if "GuardNoticeFailed" in line]
        self.assertEqual(notices, ["GuardNoticeFailed live closed", "GuardNoticeFailed api closed"])
        self.assertIn("FilterPattern: '\"GuardNoticeFailed\"'", GUARD)
        self.assertEqual(GUARD.count("MetricName: GuardNoticeFailures"), 2)

    def test_watching_writes_nothing(self):
        aws = Aws({"OutboundMessages": [(3, 9e6)], "BytesDownloaded": [(3, 9e12)]})
        out = run(aws, mode="watch")
        self.assertEqual((aws.writes, aws.mails), ([], []))
        self.assertIn('"last_24h": 9000000.0', out)

    def test_the_scale_raises_every_limit(self):
        aws = Aws({"OutboundMessages": [(3, 1_200_000)]})
        run(aws, scale="2")
        self.assertEqual(aws.writes, [])

    def test_a_firewall_deleted_while_attached_fails_the_run_but_the_live_is_still_cut(self):
        aws = Aws({"OutboundMessages": [(3, 1_200_000)]})
        aws.acls = False
        with self.assertRaisesRegex(RuntimeError, "guard failed: api"):
            run(aws)
        self.assertIn("const BROADCAST = false;", aws.namespace["codeHandlers"])

    def test_partial_figures_still_apply_a_confirmed_limit_but_cannot_resume_service(self):
        for absent in ("ConnectSuccess", "OutboundMessages", "Requests", "BytesDownloaded"):
            with self.subTest(absent=absent):
                aws = Aws({"SubscribeSuccess": [(1, 900000)], "Requests": [(2, 8e6)], "BytesDownloaded": [(4, 90e9)]})
                read = aws.metric
                def missing(region, **args):
                    if args["MetricName"] == absent:
                        raise TimeoutError("unavailable")
                    return read(region, **args)
                aws.metric = missing
                affected = "api" if absent in ("Requests", "BytesDownloaded") else "live"
                with self.assertRaisesRegex(RuntimeError, "guard failed: " + affected):
                    run(aws)
                self.assertIn("const BROADCAST = false;", aws.namespace["codeHandlers"])
                self.assertIn("Block", aws.acl["Rules"][1]["Action"])
                self.assertEqual(len(aws.mails), 2)
                aws.figures = NORMAL
                with self.assertRaisesRegex(RuntimeError, "guard failed: " + affected):
                    run(aws)
                self.assertEqual("const BROADCAST = false;" in aws.namespace["codeHandlers"], affected == "live")
                self.assertEqual("Block" in aws.acl["Rules"][1]["Action"], affected == "api")
                aws.metric = read
                run(aws)
                self.assertEqual(len(aws.mails), 4)
                self.assertIn("const BROADCAST = true;", aws.namespace["codeHandlers"])
                self.assertIn("Count", aws.acl["Rules"][1]["Action"])

    def test_a_handler_without_its_line_fails_the_run_but_the_api_is_still_cut(self):
        aws = Aws({"BytesDownloaded": [(3, 9e12)]})
        aws.namespace["codeHandlers"] = "export function onPublish(ctx) { return ctx.events; }"
        with self.assertRaisesRegex(RuntimeError, "guard failed: live"):
            run(aws)
        self.assertIn("Block", aws.acl["Rules"][1]["Action"])


class TemplateTest(unittest.TestCase):
    def test_the_owner_alone_deploys_it(self):
        self.assertNotIn("guard.yaml", (AWS / "deploy.sh").read_text())
        command = re.findall(r"aws cloudformation deploy [^\n]*--stack-name vega-v2-guard [^\n]*", (AWS / "README.md").read_text())
        self.assertTrue(command, "the owner's command is in the README")
        self.assertIn("--template-file infra/aws/guard.yaml", command[0])
        self.assertIn("--region us-east-2", command[0])

    def test_its_role_changes_the_two_doors_and_nothing_else(self):
        actions = set(re.findall(r"'((?:logs|cloudwatch|cloudfront|wafv2|appsync|sns|iam|lambda):\w+)'", GUARD.split("Policies:")[1].split("  Guard:\n")[0]))
        self.assertEqual({a for a in actions if not re.search(r":(Get|List)", a)}, {
            "logs:CreateLogStream", "logs:PutLogEvents", "wafv2:UpdateWebACL", "cloudfront:UpdateDistribution", "appsync:UpdateApi", "appsync:UpdateChannelNamespace", "sns:Publish"})
        self.assertIn("global/webacl/vega-v2-api/*", GUARD)
        self.assertIn(":distribution/${DistributionId}'", GUARD)

    def test_an_alarm_says_when_it_stops(self):
        alarm = GUARD.split("  GuardDownAlarm:\n")[1]
        self.assertIn("TreatMissingData: breaching", alarm)
        self.assertIn("vega-v2-alerts", alarm)
        self.assertIn("rate(1 minute)", GUARD)


if __name__ == "__main__":
    unittest.main()
