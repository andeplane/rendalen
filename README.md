# Rendalen weather

[Dashboard](https://andeplane.github.io/rendalen/) · [Public measurements](https://storage.googleapis.com/rendalen-weather/rendalen/data.json) · [Actions history](https://github.com/andeplane/rendalen/actions/workflows/rendalen-sensor-data.yml)

The station extractor writes to Cognite Data Fusion (CDF). A separate publisher reads raw latest measurements and hourly averages from CDF and writes one JSON object to Google Cloud Storage (GCS). GitHub Pages serves the React dashboard. Ingestion success alone says nothing about when the public object changed.

## Freshness contract

- Each current value needs a finite, physically valid `latest` and its own timezone-qualified `latestAt`. The permitted age is 0 to 30 minutes inclusive. Neither `updatedAt` (export time) nor an hourly average can supply a missing measurement timestamp.
- The dashboard rechecks age between five-minute polls and on tab resume. It shows missing values as dashes, keeps valid history and uses Oslo time. Refresh failures leave the last snapshot subject to the same age limit.
- The publisher retains the last measurement time for expired samples but sets their value to null. Missing or invalid pairs become two nulls. No fresh measurements means no overwrite. A partial snapshot is published, then the job fails if any room lacks a fresh temperature. Other missing metrics are logged individually.
- Competing writes use the object generation read before the CDF query. A precondition failure means a competing write won. Leave that object in place and let the next cycle fetch again.

## Run locally

Use Node 22.13+ and Python 3.12. The Python tests mock all cloud requests. `npm run dev` downloads a public snapshot once into ignored `public/data.json`.

```sh
npm ci
npm test
npm run lint
python -m pip install -r scripts/requirements.txt
python -m unittest discover -s tests -p test_export.py
```

The browser regression test serves the built Pages entry point at `/rendalen/` and intercepts the production JSON URL with deterministic responses. It never publishes data.

```sh
python -m pip install playwright
python -m playwright install chromium
VITE_DATA_JSON_URL=https://storage.googleapis.com/rendalen-weather/rendalen/data.json npm run build
python tests/dashboard.py
```

For a local export with CDF access, configure the OAuth environment described in [the exporter](scripts/fetch_sensor_data.py) and run `RENDALEN_OUTPUT_LOCAL=1 python scripts/fetch_sensor_data.py`. Without that flag the CLI writes to GCS.

## Independent five-minute publication

The [Actions schedule](.github/workflows/rendalen-sensor-data.yml) has gone hours between successful uploads. [GitHub documents delays and dropped jobs](https://docs.github.com/en/actions/how-tos/troubleshoot-workflows). The offset cron, bounded runtime and non-cancelling concurrency reduce avoidable interruptions. The independent publisher below removes the need for scheduled Actions to meet the freshness target.

1. Run `python ops/package.py` to stage a Cognite Toolkit module under `tmp/rendalen/`. This only copies the function, dependency list and two YAML resources. It never deploys. The function uses the CDF client supplied at invocation and runs two minutes after each five-minute ingestion slot.
2. For an approved production rollout, add the staged module to the existing private Toolkit project. Set `RENDALEN_FUNCTION_SPACE` to the project's function file space. Supply `IDP_CLIENT_ID` and `IDP_CLIENT_SECRET` for a scheduling identity with read access to these time series. Supply `RENDALEN_GCS_KEY` as compact, single-line service-account JSON via the private deployment secret store. The publisher needs object read, create and overwrite permissions for `gs://rendalen-weather/rendalen/data.json`. Never commit credentials or put them in schedule data.
3. Review the Toolkit dry run and execution costs, then deploy only the publisher module. Confirm function calls complete and compare returned generations to the public object. Merging this repository deploys the Pages app, not the CDF module.
4. Run `node --experimental-strip-types scripts/check-public.mjs` across at least three five-minute intervals. Each interval should show an advancing generation and export time. Check that the three temperature timestamps advance as station samples arrive and remain within 30 minutes. The check also flags any other missing or stale metric. Cross-check the cards and charts on Pages.
5. Once verified, set the GitHub Actions repository variable `RENDALEN_PUBLISHER=cdf` to skip scheduled export jobs while keeping manual recovery available. To roll back, clear that variable and pause the CDF publisher schedule. Check the public feed again. The fallback remains best effort.
