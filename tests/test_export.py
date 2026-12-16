import importlib.util
import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from cognite.client.data_classes import datapoints as sdk

spec = importlib.util.spec_from_file_location(
    "exporter", Path(__file__).resolve().parents[1] / "scripts/fetch_sensor_data.py"
)
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)

NOW = datetime(2026, 10, 26, 20, 45, tzinfo=timezone.utc)
AT = NOW - timedelta(minutes=5)
AT_MS = int(AT.timestamp() * 1000)


def sdk_series(key, **fields):
    metadata = dict(id=1, instance_id=exporter.NodeId(exporter.SPACE, key), is_string=False, is_step=False)
    if hasattr(sdk, "LatestDatapoint"):
        metadata["type"] = "numeric"
        if "value" in fields:
            return sdk.LatestDatapoint(**metadata, before=None, **fields)
    if "value" in fields:
        fields = dict(value=[fields["value"]], timestamp=[int(fields["timestamp"].timestamp() * 1000)])
    return sdk.Datapoints(**metadata, **fields)


class LatestMeasurementTests(unittest.TestCase):
    def test_sdk7_lists_and_sdk8_scalar_match_real_installed_sdk(self):
        for point in (
            SimpleNamespace(value=[0.0], timestamp=[AT_MS]),
            SimpleNamespace(value=0.0, timestamp=AT.astimezone(timezone(timedelta(hours=2)))),
            sdk_series("ute_temperature", value=0.0, timestamp=AT),
        ):
            self.assertEqual(exporter.latest_measurement(point, now=NOW), (0.0, AT.isoformat()))

    def test_exact_cutoff_and_one_millisecond_over(self):
        at = NOW - timedelta(minutes=30)
        point = SimpleNamespace(value=-3.5, timestamp=at)
        self.assertEqual(exporter.latest_measurement(point, now=NOW), (-3.5, at.isoformat()))
        self.assertEqual(
            exporter.latest_measurement(point, now=NOW + timedelta(milliseconds=1)),
            (None, at.isoformat()),
        )

    def test_invalid_pairs_never_produce_a_measurement_time(self):
        bad_values = [None, True, "0", float("nan"), float("inf"), -float("inf"), 10**400]
        bad_times = [None, False, "now", NOW.replace(tzinfo=None), float("nan"), float("inf"),
                     10**40, NOW + timedelta(milliseconds=1)]
        pairs = [(v, AT) for v in bad_values] + [(0, t) for t in bad_times]
        pairs += [([], []), ([1], []), ([1, 2], [AT_MS]), ([1], AT_MS), (1, [AT_MS])]
        for value, timestamp in pairs:
            with self.subTest(value=value, timestamp=timestamp):
                point = SimpleNamespace(value=value, timestamp=timestamp)
                self.assertEqual(exporter.latest_measurement(point, now=NOW), (None, None))
        self.assertEqual(exporter.latest_measurement(None, now=NOW), (None, None))


@patch.dict(exporter.SENSORS, {"ute": ["temperature", "wind", "humidity", "battery"]}, clear=True)
class ExportTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.data = self.client.time_series.data
        self.data.retrieve.return_value = []
        self.data.retrieve_latest.return_value = []
        self.log = io.StringIO()
        self.enterContext(redirect_stdout(self.log))
        self.enterContext(redirect_stderr(self.log))

    def test_mixed_freshness_and_invalid_history_still_produce_strict_json(self):
        stale = NOW - timedelta(hours=6)
        self.data.retrieve_latest.return_value = [
            sdk_series("wind", timestamp=stale, value=3.0),
            sdk_series("humidity", timestamp=AT, value=float("nan")),
            sdk_series("temperature", timestamp=AT, value=0.0),
        ]
        self.data.retrieve.return_value = [
            sdk_series("battery", average=[78], timestamp=[AT_MS]),
            sdk_series("humidity", average=[60], timestamp=[AT_MS, AT_MS + 1]),
            sdk_series(
                "temperature",
                average=[0.0, float("inf"), None, True, 4, 5, -3],
                timestamp=[AT_MS, AT_MS, AT_MS, AT_MS, 10**40, AT_MS + 600_000, AT],
            ),
        ]
        payload = exporter.build_payload(self.client, now=NOW)
        self.assertEqual(payload["updatedAt"], NOW.isoformat())
        series = json.loads(json.dumps(payload, allow_nan=False))["sensors"]["ute"]
        self.assertEqual(series["temperature"]["latest"], 0)
        self.assertEqual(series["temperature"]["latestAt"], AT.isoformat())
        self.assertEqual(series["temperature"]["history"], [
            {"timestamp": AT.isoformat(), "value": 0},
            {"timestamp": AT.isoformat(), "value": -3},
        ])
        self.assertEqual(series["wind"], {"latest": None, "latestAt": stale.isoformat(), "history": []})
        self.assertEqual(series["humidity"], {"latest": None, "latestAt": None, "history": []})
        self.assertEqual(series["battery"], {
            "latest": None, "latestAt": None, "history": [{"timestamp": AT.isoformat(), "value": 78}]
        })
        self.assertIn("wind: stale", self.log.getvalue())
        self.assertIn("battery: missing or invalid", self.log.getvalue())

    def test_node_ids_respect_space_and_skip_malformed_series(self):
        self.data.retrieve_latest.return_value = [
            SimpleNamespace(instance_id={"space": exporter.SPACE, "externalId": "wind"}, value=1, timestamp=AT),
            SimpleNamespace(instance_id=exporter.NodeId("other", "wind"), external_id="wind", value=9, timestamp=AT),
            SimpleNamespace(instance_id=[], value=2, timestamp=AT),
            SimpleNamespace(external_id="humidity", type="state", value=3, timestamp=AT),
        ]
        series = exporter.build_payload(self.client, now=NOW)["sensors"]["ute"]
        self.assertEqual(series["wind"]["latest"], 1)
        self.assertIsNone(series["humidity"]["latest"])

    def test_latest_and_history_share_physical_limits(self):
        for key, valid, invalid in (
            ("ute_humidity", 100, 101), ("ute_battery_percent", 0, -1),
            ("wind_windangle", 360, 361), ("wind_gustangle", 0, -1),
            ("wind_windstrength", 0, -1), ("wind_guststrength", 0, -1),
            ("stua_co2", 0, -1), ("stua_noise", 0, -1), ("stua_pressure", 1, 0),
            ("ute_temperature", -273.15, -273.16), ("other", 2**53 - 1, 2**53),
        ):
            with self.subTest(key=key):
                exporter.SENSORS["ute"] = [key]
                self.data.retrieve_latest.return_value = [sdk_series(key, timestamp=AT, value=invalid)]
                self.data.retrieve.return_value = [
                    sdk_series(key, timestamp=[AT_MS - 1, AT_MS], average=[valid, invalid])
                ]
                metric = exporter.build_payload(self.client, now=NOW)["sensors"]["ute"][key]
                self.assertIsNone(metric["latest"])
                self.assertIsNone(metric["latestAt"])
                self.assertEqual([p["value"] for p in metric["history"]], [valid])

    @patch.dict(os.environ, {}, clear=True)
    @patch.object(exporter, "create_storage_client")
    @patch.object(exporter, "create_cognite_client")
    def test_no_fresh_measurements_preserves_previous_export(self, create_client, storage):
        create_client.return_value = self.client
        self.data.retrieve.return_value = [sdk_series("wind", timestamp=[AT_MS], average=[1])]
        old = datetime.now(timezone.utc) - timedelta(days=1)
        for points in ([], [sdk_series("wind", timestamp=old, value=1)]):
            self.data.retrieve_latest.return_value = points
            with self.assertRaisesRegex(RuntimeError, "No fresh measurements"):
                exporter.main()
        storage.return_value.bucket.return_value.blob.return_value.upload_from_string.assert_not_called()

    @patch.dict(os.environ, {}, clear=True)
    @patch.object(exporter, "create_storage_client")
    @patch.object(exporter, "create_cognite_client")
    def test_mixed_results_publish_current_zero_and_log_coverage(self, create_client, storage):
        create_client.return_value = self.client
        self.data.retrieve_latest.return_value = [
            sdk_series("wind", timestamp=datetime.now(timezone.utc), value=0.0),
        ]
        exporter.main()
        upload = storage.return_value.bucket.return_value.blob.return_value.upload_from_string
        upload.assert_called_once()
        series = json.loads(upload.call_args.args[0])["sensors"]["ute"]
        self.assertEqual(series["wind"]["latest"], 0)
        self.assertIsNone(series["humidity"]["latest"])
        self.assertIn("Fresh measurements: 1/4", self.log.getvalue())


@patch.dict(os.environ, {}, clear=True)
class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.storage = Mock()
        self.bucket = self.storage.bucket.return_value
        self.blob = self.bucket.blob.return_value
        self.bucket.get_blob.return_value.generation = 41
        self.blob.generation = 42
        self.client = Mock()
        self.measurements = self.client.time_series.data
        self.measurements.retrieve.return_value = []
        self.measurements.retrieve_latest.return_value = [
            sdk_series(key, value=0, timestamp=datetime.now(timezone.utc))
            for keys in exporter.SENSORS.values() for key in keys
        ]
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))

    @patch("google.cloud.storage.Client.from_service_account_info")
    def test_cdf_function_publishes_against_generation_read_before_retrieval(self, from_info):
        from_info.return_value = self.storage

        def fetch(**kwargs):
            self.bucket.get_blob.assert_called_once_with("rendalen/data.json")
            return []

        self.measurements.retrieve.side_effect = fetch
        result = exporter.handle(self.client, {"gcs-key": '{"project_id":"example"}'})
        from_info.assert_called_once_with({"project_id": "example"})
        self.storage.bucket.assert_called_once_with("rendalen-weather")
        self.assertEqual(result["generation"], 42)
        upload = self.blob.upload_from_string.call_args
        self.assertEqual(upload.kwargs["if_generation_match"], 41)
        self.assertIn("must-revalidate", self.blob.cache_control)
        data = json.loads(upload.args[0])
        self.assertEqual(result["updatedAt"], data["updatedAt"])
        self.assertEqual(data["sensors"]["ute"]["ute_temperature"]["latest"], 0)

    def test_partial_outage_publishes_valid_siblings_and_flags_missing_temperature(self):
        self.bucket.get_blob.return_value = None
        self.measurements.retrieve_latest.return_value = [
            sdk_series("ute_temperature", value=0, timestamp=datetime.now(timezone.utc))
        ]
        with self.assertRaisesRegex(RuntimeError, "Partial export uploaded.*stua_temperature"):
            exporter.publish(self.client, self.storage)
        upload = self.blob.upload_from_string.call_args
        self.assertEqual(upload.kwargs["if_generation_match"], 0)
        data = json.loads(upload.args[0])
        self.assertEqual(data["sensors"]["ute"]["ute_temperature"]["latest"], 0)
        self.assertIsNone(data["sensors"]["stua"]["stua_temperature"]["latest"])

    def test_generation_conflict_never_retries_an_unconditional_upload(self):
        from google.api_core.exceptions import PreconditionFailed

        self.blob.upload_from_string.side_effect = PreconditionFailed("generation changed")
        with self.assertRaises(PreconditionFailed):
            exporter.publish(self.client, self.storage)
        self.blob.upload_from_string.assert_called_once()


if __name__ == "__main__":
    unittest.main()
