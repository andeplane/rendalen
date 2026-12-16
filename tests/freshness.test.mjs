import test from 'node:test';
import assert from 'node:assert/strict';
import { currentValue, measurementTime } from '../src/freshness.ts';
import { readWeather } from '../src/weather.ts';
import { filterByTimeRange, formatTrendChartXAxisLabel } from '../src/utils.ts';

const now = Date.parse('2026-10-26T20:45:00Z');
const metric = (latestAt, latest = 10) => ({ latest, latestAt, history: [] });

test('age is inclusive at exactly 30 minutes and requires a finite value', () => {
  assert.equal(currentValue(metric('2026-10-26T22:15:00+02:00', 0), now), 0);
  assert.equal(currentValue(metric('2026-10-26T20:14:59.999Z'), now), null);
  assert.equal(currentValue(metric('2026-10-26T20:45:00.001Z'), now), null);
  assert.equal(currentValue(metric('2026-10-26T20:40:00.123456+00:00', -5.2), now), -5.2);
  for (const value of [null, NaN, Infinity, '10', false]) {
    assert.equal(currentValue(metric('2026-10-26T20:40:00Z', value), now), null);
  }
});

test('neither a new export nor a recent hourly average can date a measurement', () => {
  const updatedAt = new Date(now).toISOString();
  const history = [{ timestamp: updatedAt, value: 18.3 }];
  for (const latestAt of [null, undefined, '2026-07-09T08:00:00Z', '2026-10-26T20:46:00Z']) {
    const ute_temperature = { latest: 4, latestAt, history };
    const data = readWeather({ updatedAt, sensors: { ute: { ute_temperature } } }, now);
    const reading = data.sensors.ute.ute_temperature;
    assert.equal(currentValue(reading, now), null);
    assert.equal(currentValue(reading, now + 90_000), null);
    assert.deepEqual(reading.history, history);
  }
});

test('invalid calendar dates and ambiguous or malformed timestamps are rejected', () => {
  for (const at of [null, 0, [], {}, 'invalid', '2026-02-30T20:40:00Z', '2026-10-26T20:40:00',
    '2026-10-26T20:40:00+37:00', '2026-10-26T24:00:00Z']) {
    assert.equal(measurementTime(metric(at)), null);
  }
});

test('bad or absent data stays local to that metric or sensor', () => {
  const latestAt = new Date(now).toISOString();
  const point = { timestamp: latestAt, value: -1 };
  const data = readWeather({ updatedAt: {}, sensors: {
    ute: { ute_temperature: { latest: null, latestAt, history: [null, {}, point, { ...point, value: '2' }] },
      ute_humidity: null, custom_windstrength: { latest: 0, latestAt, history: 'bad' } },
    stua: null,
  } }, now);
  assert.equal(data.updatedAt, null);
  assert.deepEqual(data.sensors.ute.ute_temperature.history, [point]);
  assert.equal(currentValue(data.sensors.ute.custom_windstrength, now), 0);
  assert.deepEqual(data.sensors.ute.custom_windstrength.history, []);
  assert.equal(currentValue(data.sensors.kjøkkenet.kjøkkenet_temperature, now), null);
  assert.deepEqual(data.sensors.stua.stua_temperature.history, []);
  assert.throws(() => readWeather({ sensors: [] }, now), /Ugyldige/);
});

test('empty selected ranges stay empty rather than showing months of old data', () => {
  for (const range of ['24h', 'week', 'month']) {
    assert.deepEqual(filterByTimeRange([{ timestamp: '2000-01-01T00:00:00Z', value: 10 }], range), []);
  }
});

test('impossible values and post-export measurements cannot look current', () => {
  const updatedAt = new Date(now).toISOString();
  const ute = {
    ute_temperature: metric('2026-10-26T20:46:00Z', 8),
    ute_humidity: metric(updatedAt, 150),
    ute_battery_percent: metric(updatedAt, -1),
    module_windstrength: metric(updatedAt, -4),
    module_windangle: metric(updatedAt, 900),
    module_gustangle: metric(updatedAt, 360),
  };
  const data = readWeather({ updatedAt, sensors: { ute } }, now + 300_000);
  for (const [key, reading] of Object.entries(data.sensors.ute)) {
    if (key === 'module_gustangle') assert.equal(reading.latest, 360);
    else assert.equal(reading.latestAt, null);
  }
  const stua = { stua_temperature: metric('2026-10-26T18:00:00Z', null) };
  const old = readWeather({ updatedAt, sensors: { stua } }, now);
  assert.equal(old.sensors.stua.stua_temperature.latestAt, stua.stua_temperature.latestAt);
});

test('chart labels use cabin time in winter and summer', () => {
  assert.equal(formatTrendChartXAxisLabel('2026-12-16T03:40:15Z', '24h'), '04:40');
  assert.equal(formatTrendChartXAxisLabel('2026-07-16T03:40:15Z', '24h'), '05:40');
});
