"""
Fetch Rendalen cabin sensor datapoints from CDF and upload JSON to GCS.

Environment (Cognite — same pattern as cognite auth.py):
  ANDERSHAF_TENANTID, ANDERSHAF_CLIENTID, ANDERSHAF_CLIENTSECRET
  CDF_PROJECT (default: andershaf), CDF_CLUSTER (default: api)

Environment (GCS):
  GCS_BUCKET (default: rendalen-weather)
  GCS_OBJECT (default: rendalen/data.json)
  RENDALEN_GCS_CREDENTIALS — preferred locally: absolute or ~/ path to the service account JSON
    Uses that file only for this upload, so a
    wrong GOOGLE_APPLICATION_CREDENTIALS from another project does not break the run.
  GOOGLE_APPLICATION_CREDENTIALS — used by google-cloud-storage if RENDALEN_GCS_CREDENTIALS is unset;
    in CI use GCP_KEY via google-github-actions/auth instead.

Environment (wind — Netatmo module slug in CDF, same as extractor external_id prefix):
  RENDALEN_WIND_MODULE (default: smart_anemometer)
    Fetches {module}_windstrength, _guststrength, _windangle, _gustangle and merges them into
    sensors.ute in data.json (Hytta Vær shows them under Ute).

Local output instead of GCS:
  RENDALEN_OUTPUT_LOCAL=1 — write data only (default path ./data.json, override with RENDALEN_OUTPUT_PATH)
"""
from __future__ import annotations

import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone

from cognite.client import CogniteClient, ClientConfig
from cognite.client.credentials import OAuthClientCredentials
from cognite.client.data_classes.data_modeling import NodeId

SPACE = "nydalen"
MAX_MEASUREMENT_AGE = timedelta(minutes=30)

_WIND_SUFFIXES = ("windstrength", "guststrength", "windangle", "gustangle")


def _wind_time_series_external_ids() -> list[str]:
    raw = os.environ.get("RENDALEN_WIND_MODULE", "smart_anemometer")
    mod = raw.strip().lower().replace(" ", "_") if raw else ""
    if not mod:
        mod = "smart_anemometer"
    return [f"{mod}_{sfx}" for sfx in _WIND_SUFFIXES]


SENSORS = {
    "stua": [
        "stua_temperature",
        "stua_co2",
        "stua_humidity",
        "stua_noise",
        "stua_pressure",
    ],
    "ute": [
        "ute_temperature",
        "ute_humidity",
        "ute_battery_percent",
        *_wind_time_series_external_ids(),
    ],
    "kjøkkenet": [
        "kjøkkenet_temperature",
        "kjøkkenet_humidity",
        "kjøkkenet_battery_percent",
        "kjøkkenet_co2",
    ],
}


def create_cognite_client() -> CogniteClient:
    tenant_id = os.environ.get("ANDERSHAF_TENANTID") or os.environ.get("COGNITE_TENANT_ID")
    client_id = os.environ.get("ANDERSHAF_CLIENTID") or os.environ.get("COGNITE_CLIENT_ID")
    client_secret = os.environ.get("ANDERSHAF_CLIENTSECRET") or os.environ.get(
        "COGNITE_CLIENT_SECRET"
    )
    cluster = os.environ.get("CDF_CLUSTER", "api")
    project = os.environ.get("CDF_PROJECT", "andershaf")

    if not all([tenant_id, client_id, client_secret]):
        print(
            "Missing Cognite OAuth env: ANDERSHAF_TENANTID, ANDERSHAF_CLIENTID, "
            "ANDERSHAF_CLIENTSECRET",
            file=sys.stderr,
        )
        sys.exit(1)

    base_url = f"https://{cluster}.cognitedata.com"
    token_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
    scopes = [f"https://{cluster}.cognitedata.com/.default"]

    oauth = OAuthClientCredentials(
        token_url=token_url,
        client_id=client_id,
        client_secret=client_secret,
        scopes=scopes,
    )
    config = ClientConfig(
        project=project,
        client_name="rendalen-sensor-fetch",
        credentials=oauth,
        base_url=base_url,
        timeout=120,
    )
    return CogniteClient(config)


def _valid_value(key: str, value) -> bool:
    # Keep the numeric range and physical limits in sync with the dashboard.
    if type(value) not in (int, float) or abs(value) > 2**53 - 1 or not math.isfinite(value):
        return False
    if key.endswith(("humidity", "battery_percent")):
        return 0 <= value <= 100
    if key.endswith(("windangle", "gustangle")):
        return 0 <= value <= 360
    if key.endswith(("windstrength", "guststrength", "co2", "noise")):
        return value >= 0
    if key.endswith("pressure"):
        return value > 0
    if key.endswith("temperature"):
        return value >= -273.15
    return True


def _measurement_time(key: str, value, timestamp, now: datetime) -> datetime | None:
    """Validate a complete numeric sample. Never infer its time from the export or host timezone."""
    if not _valid_value(key, value):
        return None
    try:
        if isinstance(timestamp, datetime) and timestamp.utcoffset() is not None:
            measured_at = timestamp.astimezone(timezone.utc)
        elif type(timestamp) in (int, float) and math.isfinite(timestamp):
            measured_at = datetime.fromtimestamp(timestamp / 1000, tz=timezone.utc)
        else:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    return measured_at if measured_at <= now else None


def latest_measurement(
    datapoint, *, key: str = "", now: datetime | None = None
) -> tuple[float | None, str | None]:
    """SDK 7 returns paired lists. SDK 8 returns a scalar LatestDatapoint."""
    if getattr(datapoint, "type", "numeric") != "numeric" or getattr(datapoint, "is_string", False):
        return None, None
    value = getattr(datapoint, "value", None)
    timestamp = getattr(datapoint, "timestamp", None)
    if isinstance(value, (list, tuple)):
        if not value or not isinstance(timestamp, (list, tuple)) or len(value) != len(timestamp):
            return None, None
        value, timestamp = value[-1], timestamp[-1]

    now = now or datetime.now(timezone.utc)
    measured_at = _measurement_time(key, value, timestamp, now)
    if measured_at is None:
        return None, None
    if now - measured_at > MAX_MEASUREMENT_AGE:
        return None, measured_at.isoformat()
    return value, measured_at.isoformat()


def _by_external_id(series) -> dict:
    """Match both SDK responses by node, even if unknown series were omitted."""
    result = {}
    for dp in series:
        node = getattr(dp, "instance_id", None)
        if isinstance(node, NodeId) and node.space == SPACE:
            key = node.external_id
        elif isinstance(node, dict) and node.get("space") == SPACE:
            key = node.get("externalId")
        elif node is None:
            key = getattr(dp, "external_id", None)
        else:
            continue
        if isinstance(key, str):
            result[key] = dp
    return result


def _history(key: str, dp, now: datetime) -> list[dict]:
    # Use the SDK's parallel arrays directly. Misaligned arrays cannot be paired safely.
    values = getattr(dp, "average", None)
    timestamps = getattr(dp, "timestamp", None)
    if not isinstance(values, (list, tuple)) or not isinstance(timestamps, (list, tuple)):
        return []
    if len(values) != len(timestamps):
        return []
    history = []
    for value, timestamp in zip(values, timestamps):
        measured_at = _measurement_time(key, value, timestamp, now)
        if measured_at is not None:
            history.append({"timestamp": measured_at.isoformat(), "value": value})
    return history


def build_payload(client: CogniteClient, *, now: datetime | None = None) -> dict:
    timeseries_node_ids = [NodeId(SPACE, key) for keys in SENSORS.values() for key in keys]
    print(f"Fetching data for {len(timeseries_node_ids)} time series...")
    dp_list = client.time_series.data.retrieve(
        instance_id=timeseries_node_ids,
        start="180d-ago",
        end="now",
        aggregates=["average"],
        granularity="1h",
        ignore_unknown_ids=True,
    )
    latest_points = client.time_series.data.retrieve_latest(
        instance_id=timeseries_node_ids, before="now", ignore_unknown_ids=True,
    )
    history_by_id = _by_external_id(dp_list)
    latest_by_id = _by_external_id(latest_points)
    now = now or datetime.now(timezone.utc)
    sensors = {}
    for asset, ts_list in SENSORS.items():
        sensors[asset] = {}
        for key in ts_list:
            latest, latest_at = latest_measurement(latest_by_id.get(key), key=key, now=now)
            if latest is None:
                reason = f"stale (last measured {latest_at})" if latest_at else "missing or invalid"
                print(f"{key}: {reason}", file=sys.stderr)
            sensors[asset][key] = {
                "latest": latest,
                "latestAt": latest_at,
                "history": _history(key, history_by_id.get(key), now),
            }
    return {"updatedAt": now.isoformat(), "sensors": sensors}


def create_storage_client():
    from google.cloud import storage

    cred_path = os.environ.get("RENDALEN_GCS_CREDENTIALS", "").strip()
    if cred_path:
        return storage.Client.from_service_account_json(os.path.expanduser(cred_path))
    return storage.Client()


def checked_payload(client: CogniteClient) -> dict:
    payload = build_payload(client)
    metrics = [m for sensor in payload["sensors"].values() for m in sensor.values()]
    fresh = sum(m["latest"] is not None for m in metrics)
    print(f"Fresh measurements: {fresh}/{len(metrics)} at {payload['updatedAt']}")
    if not fresh:
        raise RuntimeError("No fresh measurements. Keeping the previous export.")
    return payload


def publish(client: CogniteClient, storage_client) -> dict:
    bucket = storage_client.bucket(os.environ.get("GCS_BUCKET", "rendalen-weather"))
    name = os.environ.get("GCS_OBJECT", "rendalen/data.json")
    # Capture the generation BEFORE reading CDF. Never overwrite a competing
    # publisher's completed run with the results of a slower, earlier query.
    existing = bucket.get_blob(name)
    generation = existing.generation if existing is not None else 0
    payload = checked_payload(client)
    body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
    blob = bucket.blob(name)
    blob.cache_control = "no-cache, max-age=0, must-revalidate"
    blob.upload_from_string(
        body, content_type="application/json; charset=utf-8", if_generation_match=generation,
    )
    print(f"Uploaded gs://{bucket.name}/{name} ({len(body)} bytes, generation {blob.generation})")

    # Publish valid siblings even during a partial outage. A green run must
    # still mean that each of the three dashboard temperatures was current.
    missing = [
        key for sensor in payload["sensors"].values() for key, metric in sensor.items()
        if key.endswith("_temperature") and metric["latest"] is None
    ]
    if missing:
        raise RuntimeError("Partial export uploaded. No fresh temperature for " + ", ".join(missing))
    return {"updatedAt": payload["updatedAt"], "generation": blob.generation}


def handle(client, secrets):
    """Cognite Functions supplies a scoped client and private function secrets."""
    from google.cloud import storage

    credentials = json.loads(secrets["gcs-key"])
    return publish(client, storage.Client.from_service_account_info(credentials))


def main() -> None:
    client = create_cognite_client()
    if os.environ.get("RENDALEN_OUTPUT_LOCAL") == "1":
        payload = checked_payload(client)
        out = os.environ.get("RENDALEN_OUTPUT_PATH", "data.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, allow_nan=False)
        print(f"Wrote {out}")
        return
    publish(client, create_storage_client())


if __name__ == "__main__":
    main()
