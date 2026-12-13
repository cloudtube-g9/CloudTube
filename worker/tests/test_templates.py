"""Checks that the CloudFormation templates match what the Worker really emits.

A typo in a metric name gives an empty dashboard graph or an alarm that never
fires, and CloudFormation does not catch it. cfn-lint checks the template shape.
"""

import json
import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKER = Path(__file__).resolve().parents[1]
MONITORING = WORKER / "deploy" / "monitoring.yaml"
AUTOSCALE = WORKER / "dev" / "autoscale-dev.yaml"


class _CfnLoader(yaml.SafeLoader):
    pass


def _any_tag(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    return {suffix: value}


_CfnLoader.add_multi_constructor("!", _any_tag)


def _load(path):
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_CfnLoader)


def _emitted_metrics():
    """Metric names passed to metrics.put(...) anywhere in the Worker code."""
    names = set()
    for py in WORKER.glob("*.py"):
        names |= set(re.findall(r'metrics\.put\(\s*"(\w+)"', py.read_text(encoding="utf-8")))
    return names


def _dashboard(template, params):
    body = template["Resources"]["Dashboard"]["Properties"]["DashboardBody"]["Sub"]
    for name, value in params.items():
        body = body.replace("${" + name + "}", str(value))
    # Remaining ${X.Arn} / ${AWS::Region} placeholders are inside JSON strings.
    return json.loads(body)


def test_worker_emits_expected_metrics():
    assert _emitted_metrics() >= {
        "SplitSeconds",
        "ChunkTranscodeSeconds",
        "ChunksCompleted",
        "TaskFailures",
        "VideosReady",
        "VideosFailed",
        "VideoEndToEndSeconds",
    }


def test_dashboard_is_json_and_uses_real_metric_names():
    t = _load(MONITORING)
    ns = t["Parameters"]["MetricsNamespace"]["Default"]
    params = {
        "Prefix": "cloudtube",
        "WorkerAsgName": "cloudtube-worker-asg",
        "MetricsNamespace": ns,
        "TargetValue": 2,
    }
    board = _dashboard(t, params)
    emitted = _emitted_metrics()
    used = set()
    for w in board["widgets"]:
        for row in w["properties"].get("metrics", []):
            if isinstance(row[0], dict):  # expression row
                continue
            if row[0] == ns:
                used.add(row[1])
    assert used, "dashboard shows no custom metric"
    assert used <= emitted, f"dashboard uses metrics the Worker never sends: {used - emitted}"


def test_dashboard_queue_names_follow_contract():
    t = _load(MONITORING)
    body = t["Resources"]["Dashboard"]["Properties"]["DashboardBody"]["Sub"]
    queues = set(re.findall(r'"QueueName", "([^"]+)"', body))
    assert queues == {
        "${Prefix}-split",
        "${Prefix}-transcode",
        "${Prefix}-split-dlq",
        "${Prefix}-transcode-dlq",
    }


def test_error_rate_alarm_uses_real_metrics():
    t = _load(MONITORING)
    alarm = t["Resources"]["ErrorRateAlarm"]["Properties"]
    names = {m["MetricStat"]["Metric"]["MetricName"] for m in alarm["Metrics"] if "MetricStat" in m}
    assert names <= _emitted_metrics()
    assert alarm["TreatMissingData"] == "notBreaching"


def test_scaling_policy_matches_spec_asg04():
    t = _load(AUTOSCALE)
    cfg = t["Resources"]["WorkerScalingPolicy"]["Properties"]["TargetTrackingConfiguration"]
    metrics = {m["Id"]: m for m in cfg["CustomizedMetricSpecification"]["Metrics"]}
    m1 = metrics["m1"]["MetricStat"]
    m2 = metrics["m2"]["MetricStat"]
    assert m1["Metric"]["MetricName"] == "ApproximateNumberOfMessagesVisible"
    assert m1["Stat"] == "Sum"
    assert m2["Metric"]["MetricName"] == "GroupInServiceInstances"
    assert m2["Stat"] == "Average"
    assert metrics["e1"]["Expression"] == "m1 / m2"
    assert metrics["e1"]["ReturnData"] is True
    assert t["Parameters"]["TargetValue"]["Default"] == 2
    asg = t["Resources"]["WorkerAsg"]["Properties"]
    assert "GroupInServiceInstances" in asg["MetricsCollection"][0]["Metrics"]
