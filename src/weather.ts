import { MAX_MEASUREMENT_AGE_MS, timestampMs } from './freshness.ts';
import type { DataPoint, Metric, SensorData, SensorName, WeatherData } from './types';

export const SENSORS: SensorName[] = ['ute', 'kjøkkenet', 'stua'];
const fields: Record<SensorName, string[]> = {
  ute: ['temperature', 'humidity', 'battery_percent'],
  kjøkkenet: ['temperature', 'humidity', 'battery_percent', 'co2'],
  stua: ['temperature', 'co2', 'humidity', 'noise', 'pressure'],
};
const windFields = ['windstrength', 'guststrength', 'windangle', 'gustangle'];

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

// Reject future samples on receipt so they cannot become valid by waiting in an open tab.
function validTime(value: unknown, now: number): value is string {
  const time = timestampMs(value);
  return time !== null && time <= now;
}

function validValue(key: string, value: unknown): value is number {
  if (typeof value !== 'number' || !Number.isFinite(value) || Math.abs(value) > Number.MAX_SAFE_INTEGER) return false;
  if (key.endsWith('_humidity') || key.endsWith('_battery_percent')) return value >= 0 && value <= 100;
  if (key.endsWith('_windangle') || key.endsWith('_gustangle')) return value >= 0 && value <= 360;
  if (/_(windstrength|guststrength|co2|noise)$/.test(key)) return value >= 0;
  if (key.endsWith('_pressure')) return value > 0;
  if (key.endsWith('_temperature')) return value >= -273.15;
  return true;
}

function readMetric(key: string, input: unknown, cutoff: number): Metric {
  const metric = isRecord(input) ? input : {};
  const history = Array.isArray(metric.history) ? metric.history.filter(
    (point): point is DataPoint => isRecord(point) && validValue(key, point.value) && validTime(point.timestamp, cutoff),
  ) : [];
  if (validTime(metric.latestAt, cutoff)) {
    const { latestAt, latest } = metric;
    if (validValue(key, latest)) return { latest, latestAt, history };
    // The exporter deliberately retains only the timestamp for an expired reading.
    if (latest === null && cutoff - timestampMs(latestAt)! > MAX_MEASUREMENT_AGE_MS) {
      return { latest: null, latestAt, history };
    }
  }
  return { latest: null, latestAt: null, history };
}

function readSensor(name: SensorName, input: unknown, now: number): SensorData {
  const sensor = isRecord(input) ? input : {};
  const keys = fields[name].map((field) => `${name}_${field}`);
  if (name === 'ute') {
    // Preserve a configured anemometer prefix, even in a partial export.
    const windKey = Object.keys(sensor).sort().find((key) => windFields.some((field) => key.endsWith(`_${field}`)));
    const prefix = windKey?.slice(0, windKey.lastIndexOf('_')) ?? 'smart_anemometer';
    keys.push(...windFields.map((field) => `${prefix}_${field}`));
  }
  return Object.fromEntries(keys.map((key) => [key, readMetric(key, sensor[key], now)]));
}

export function readWeather(input: unknown, now: number): WeatherData {
  if (!isRecord(input) || !isRecord(input.sensors)) throw new Error('Ugyldige sensordata');
  const { sensors, updatedAt } = input;
  // A reading newer than the export is still invalid if we reload that file later.
  const cutoff = Math.min(now, timestampMs(updatedAt) ?? now);
  return {
    updatedAt: validTime(updatedAt, now) ? updatedAt : null,
    sensors: {
      ute: readSensor('ute', sensors.ute, cutoff),
      kjøkkenet: readSensor('kjøkkenet', sensors.kjøkkenet, cutoff),
      stua: readSensor('stua', sensors.stua, cutoff),
    },
  };
}
