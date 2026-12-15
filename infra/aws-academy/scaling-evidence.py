"""Collect read-only, timestamped evidence of one auto scaling demonstration.

Run it with the same lab credentials (local AWS CLI v2 or CloudShell) after the load
script finishes. It only calls Describe/Get APIs. It writes the raw responses and a
summary.md with one row per UTC minute, the target tracking alarm transitions and the
group's scaling activities, so the numbers on the slides can be checked against the
console screenshots. Activities started by a user request or an instance refresh are
labelled and must not be presented as auto scaling results.

Twelve-digit account IDs are masked in every file. The output directory must not exist
yet and should stay outside Git (for example under local-data/).
"""

import argparse
import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

ACCOUNT_ID = re.compile(r"(?<![0-9])[0-9]{12}(?![0-9])")
STACK_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,127}")
REGION = re.compile(r"[a-z]{2}(-[a-z]+)+-[0-9]")
REQUIRED_OUTPUTS = (
    "AutoScalingGroupName",
    "LoadBalancerMetricDimension",
    "TargetGroupMetricDimension",
    "AppTargetGroupArn",
)
METRICS = (
    ("requests_per_target", "AWS/ApplicationELB", "RequestCountPerTarget", "Sum", "target"),
    ("healthy_targets", "AWS/ApplicationELB", "HealthyHostCount", "Maximum", "target"),
    ("desired", "AWS/AutoScaling", "GroupDesiredCapacity", "Maximum", "group"),
    ("in_service", "AWS/AutoScaling", "GroupInServiceInstances", "Maximum", "group"),
)


def mask(text):
    return ACCOUNT_ID.sub("************", text)


def iso(moment):
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def classify(cause):
    """Say why a scaling activity happened, from its Cause text."""
    text = (cause or "").lower()
    if "instance refresh" in text:
        return "instance refresh (exclude)"
    if "user request" in text:
        return "manual change (exclude)"
    if "triggered policy" in text or "target tracking" in text:
        return "scaling policy"
    if "unhealthy" in text or "health check" in text:
        return "health replacement (exclude)"
    return "other (check)"


def aws_cli(region):
    def call(*args):
        completed = subprocess.run(
            ["aws", *args, "--region", region, "--output", "json"],
            check=True,
            capture_output=True,
            text=True,
        )
        return json.loads(completed.stdout or "null")

    return call


def metric_queries(outputs):
    dimensions = {
        "target": [
            {"Name": "TargetGroup", "Value": outputs["TargetGroupMetricDimension"]},
            {"Name": "LoadBalancer", "Value": outputs["LoadBalancerMetricDimension"]},
        ],
        "group": [{"Name": "AutoScalingGroupName", "Value": outputs["AutoScalingGroupName"]}],
    }
    return [
        {
            "Id": key,
            "MetricStat": {
                "Metric": {"Namespace": namespace, "MetricName": name, "Dimensions": dimensions[scope]},
                "Period": 60,
                "Stat": stat,
            },
            "ReturnData": True,
        }
        for key, namespace, name, stat, scope in METRICS
    ]


def collect(call, stack, start, end):
    stacks = call("cloudformation", "describe-stacks", "--stack-name", stack)["Stacks"]
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stacks[0].get("Outputs", [])}
    missing = [key for key in REQUIRED_OUTPUTS if key not in outputs]
    if missing:
        raise SystemExit(f"{stack} has no output {', '.join(missing)}. Use the stack that owns the Auto Scaling group.")
    group = outputs["AutoScalingGroupName"]
    policies = call("autoscaling", "describe-policies", "--auto-scaling-group-name", group)["ScalingPolicies"]
    alarms = sorted({alarm["AlarmName"] for policy in policies for alarm in policy.get("Alarms", [])})
    history = []
    for alarm in alarms:
        history += call(
            "cloudwatch",
            "describe-alarm-history",
            "--alarm-name",
            alarm,
            "--history-item-type",
            "StateUpdate",
            "--start-date",
            iso(start),
            "--end-date",
            iso(end),
        )["AlarmHistoryItems"]
    return {
        "stack": stack,
        "window": {"start": iso(start), "end": iso(end)},
        "outputs": outputs,
        "policies": policies,
        "alarm_history": history,
        "activities": call(
            "autoscaling", "describe-scaling-activities", "--auto-scaling-group-name", group, "--max-items", "50"
        )["Activities"],
        "group": call("autoscaling", "describe-auto-scaling-groups", "--auto-scaling-group-names", group)[
            "AutoScalingGroups"
        ],
        "target_health": call("elbv2", "describe-target-health", "--target-group-arn", outputs["AppTargetGroupArn"])[
            "TargetHealthDescriptions"
        ],
        "metrics": call(
            "cloudwatch",
            "get-metric-data",
            "--metric-data-queries",
            json.dumps(metric_queries(outputs)),
            "--start-time",
            iso(start),
            "--end-time",
            iso(end),
            "--scan-by",
            "TimestampAscending",
        )["MetricDataResults"],
    }


def parse_time(text):
    return datetime.fromisoformat(text).astimezone(UTC)


def minute_rows(results):
    rows = {}
    for result in results:
        for stamp, value in zip(result.get("Timestamps", []), result.get("Values", [])):
            minute = parse_time(stamp).strftime("%Y-%m-%d %H:%M")
            rows.setdefault(minute, {})[result["Id"]] = value
    return dict(sorted(rows.items()))


def number(value):
    if value is None:
        return "-"
    return f"{value:.0f}" if float(value).is_integer() else f"{value:.1f}"


def in_window(stamp, window):
    moment = parse_time(stamp)
    return parse_time(window["start"]) <= moment <= parse_time(window["end"])


def render(data):
    window = data["window"]
    target = next(
        (
            policy.get("TargetTrackingConfiguration", {}).get("TargetValue")
            for policy in data["policies"]
            if policy.get("PolicyType") == "TargetTrackingScaling"
        ),
        None,
    )
    lines = [
        "# Auto scaling evidence",
        "",
        f"- Stack: `{data['stack']}`, group `{data['outputs']['AutoScalingGroupName']}`",
        f"- Window (UTC): {window['start']} - {window['end']}",
        f"- Target tracking value: {number(target)} requests per target per minute",
        "- Source: CloudWatch, Auto Scaling and ELB APIs (read-only). Compare with the console screenshots.",
        "",
        "## Per minute (UTC)",
        "",
        "| Minute | Requests per target (Sum) | Healthy targets (Max) | Desired (Max) | InService (Max) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for minute, values in minute_rows(data["metrics"]).items():
        cells = [number(values.get(key)) for key, *_ in METRICS]
        lines.append(f"| {minute} | " + " | ".join(cells) + " |")
    lines += ["", "## Target tracking alarm transitions", ""]
    transitions = sorted(data["alarm_history"], key=lambda item: item["Timestamp"])
    if not transitions:
        lines.append("No state change in this window.")
    for item in transitions:
        lines.append(f"- {item['Timestamp']} `{item['AlarmName']}`: {item['HistorySummary']}")
    lines += ["", "## Scaling activities in the window", ""]
    activities = [a for a in data["activities"] if in_window(a["StartTime"], window)]
    if not activities:
        lines.append("No activity in this window.")
    for activity in sorted(activities, key=lambda a: a["StartTime"]):
        lines.append(
            f"- {activity['StartTime']} -> {activity.get('EndTime', 'in progress')} "
            f"**{activity['StatusCode']}**, {classify(activity.get('Cause'))}: {activity.get('Description', '')}"
        )
        lines.append(f"  - Cause: {activity.get('Cause', '')}")
    lines += ["", "## State when collected", ""]
    for group in data["group"]:
        states = [f"{i['InstanceId']} {i['LifecycleState']} {i['HealthStatus']}" for i in group.get("Instances", [])]
        lines.append(f"- Group desired {group['DesiredCapacity']} (min {group['MinSize']}, max {group['MaxSize']})")
        lines += [f"  - {state}" for state in states]
    healthy = [t for t in data["target_health"] if t["TargetHealth"]["State"] == "healthy"]
    lines.append(f"- ALB targets: {len(healthy)} healthy of {len(data['target_health'])}")
    for target_health in data["target_health"]:
        lines.append(f"  - {target_health['Target']['Id']} {target_health['TargetHealth']['State']}")
    lines.append("")
    return mask("\n".join(lines))


def main(argv=None, call=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", help="new directory for the evidence, for example local-data/scaling-evidence-1")
    parser.add_argument("--stack", default="yeonieum-compute", help="stack with the Auto Scaling group outputs")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--minutes", type=int, choices=range(10, 181), default=60, metavar="10-180")
    args = parser.parse_args(argv)
    if not STACK_NAME.fullmatch(args.stack) or not REGION.fullmatch(args.region):
        parser.error("use a CloudFormation stack name and an AWS region name")
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    end = datetime.now(UTC).replace(microsecond=0)
    data = collect(call or aws_cli(args.region), args.stack, end - timedelta(minutes=args.minutes), end)
    (output / "evidence.json").write_text(mask(json.dumps(data, indent=2, default=str)) + "\n", encoding="utf-8")
    (output / "summary.md").write_text(render(data), encoding="utf-8")
    print(f"Wrote {output / 'summary.md'} and evidence.json (account IDs masked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
