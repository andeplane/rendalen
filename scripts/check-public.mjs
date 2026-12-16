// Read-only rollout check. Reuse the dashboard's validation and age cutoff.
import { readWeather } from '../src/weather.ts';
import { currentValue } from '../src/freshness.ts';

const url = 'https://storage.googleapis.com/rendalen-weather/rendalen/data.json';
const response = await fetch(url, { cache: 'no-store', signal: AbortSignal.timeout(30_000) });
if (!response.ok) throw new Error(`Could not fetch public data (HTTP ${response.status})`);
const input = await response.json();
const now = Date.now();
const { updatedAt, sensors } = readWeather(input, now);

console.log('Checked', new Date(now).toISOString(), 'generation', response.headers.get('x-goog-generation'));
console.log('Exported', updatedAt ?? 'unknown');
if (!updatedAt) process.exitCode = 1;
for (const sensor of Object.values(sensors)) {
  for (const [key, metric] of Object.entries(sensor)) {
    const fresh = currentValue(metric, now) !== null;
    console.log(key, metric.latestAt ?? 'unknown', fresh ? 'fresh' : 'unavailable');
    if (!fresh) process.exitCode = 1;
  }
}
