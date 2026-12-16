import { parseISO } from 'date-fns';
import type { Metric } from './types';

export const MAX_MEASUREMENT_AGE_MS = 30 * 60 * 1000;

// Require an explicit zone. parseISO also checks calendar dates that Date.parse rolls over.
const ZONED_ISO = /^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/;

export function timestampMs(timestamp: unknown): number | null {
  if (typeof timestamp !== 'string' || !ZONED_ISO.test(timestamp)) return null;
  const time = parseISO(timestamp).getTime();
  return Number.isFinite(time) ? time : null;
}

export function measurementTime(metric: Metric | undefined): number | null {
  // History is hourly averages. Its timestamps cannot date a raw reading.
  return timestampMs(metric?.latestAt);
}

export function currentValue(metric: Metric | undefined, now = Date.now()): number | null {
  const time = measurementTime(metric);
  const value = metric?.latest;
  if (time === null || time > now || now - time > MAX_MEASUREMENT_AGE_MS) return null;
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

const oslo = new Intl.DateTimeFormat('nb-NO', {
  day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Oslo',
});

export function measurementLabel(metric: Metric, now: number): string {
  const time = measurementTime(metric);
  if (time === null || time > now) return 'Måletid ukjent';
  return `Sist målt ${oslo.format(time)}`;
}

export function exportLabel(updatedAt: string | null): string {
  const time = timestampMs(updatedAt);
  return time === null ? 'Eksporttid ukjent' : `Sist eksportert ${oslo.format(time)}`;
}
