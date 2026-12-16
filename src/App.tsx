import { currentValue, exportLabel, MAX_MEASUREMENT_AGE_MS, measurementTime } from './freshness';
import { readWeather, SENSORS } from './weather';
import { lazy, Suspense, useState, useEffect, useMemo, useCallback } from 'react';
import type { WeatherData, SensorName, TimeRange, TrendChartMetric } from './types';
import { getAvailableTrendMetrics, getSensorMetricKey } from './utils';
import SensorCard from './components/SensorCard';
import StatsTable from './components/StatsTable';
import MetricsPanel from './components/MetricsPanel';

const TrendChart = lazy(() => import('./components/TrendChart'));

const SENSOR_LABELS: Record<SensorName, string> = {
  ute: 'Ute',
  kjøkkenet: 'Kjøkkenet',
  stua: 'Stua',
};

const baseUrl = import.meta.env.BASE_URL.endsWith('/')
  ? import.meta.env.BASE_URL
  : `${import.meta.env.BASE_URL}/`;
const DATA_JSON_URL =
  import.meta.env.VITE_DATA_JSON_URL || `${baseUrl}data.json`;

export default function App() {
  const [data, setData] = useState<WeatherData | null>(null);
  const [selected, setSelected] = useState<SensorName>('ute');
  const [timeRange, setTimeRange] = useState<TimeRange>('24h');
  const [trendMetric, setTrendMetric] = useState<TrendChartMetric>('temperature');
  const [now, setNow] = useState(Date.now);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let pending: AbortController | undefined;
    const load = async () => {
      pending?.abort();
      const controller = new AbortController();
      pending = controller;
      const timeout = setTimeout(() => controller.abort(), 30_000);
      try {
        const response = await fetch(DATA_JSON_URL, { cache: 'no-store', signal: controller.signal });
        if (!response.ok) throw new Error();
        const input: unknown = await response.json();
        if (pending !== controller) return;
        const receivedAt = Date.now();
        setData(readWeather(input, receivedAt));
        setNow(receivedAt);
        setError(null);
      } catch {
        if (pending === controller) {
          setNow(Date.now());
          setError('Kunne ikke hente nye målinger. Prøver igjen automatisk.');
        }
      } finally {
        clearTimeout(timeout);
      }
    };
    const resume = () => {
      if (document.visibilityState === 'visible') {
        setNow(Date.now());
        void load();
      }
    };
    void load();
    const refresh = setInterval(load, 5 * 60 * 1000);
    document.addEventListener('visibilitychange', resume);
    return () => {
      pending?.abort();
      pending = undefined;
      clearInterval(refresh);
      document.removeEventListener('visibilitychange', resume);
    };
  }, []);

  // A card can expire between polls, even when the next request fails.
  useEffect(() => {
    if (!data) return;
    let next = Infinity;
    for (const sensor of Object.values(data.sensors)) {
      for (const metric of Object.values(sensor)) {
        const time = measurementTime(metric);
        if (time !== null && metric.latest !== null && time + MAX_MEASUREMENT_AGE_MS >= now) {
          next = Math.min(next, time + MAX_MEASUREMENT_AGE_MS + 1);
        }
      }
    }
    if (!Number.isFinite(next)) return;
    const timer = setTimeout(() => setNow(Date.now()), Math.max(0, next - Date.now()));
    return () => clearTimeout(timer);
  }, [data, now]);

  const selectedSensor = data?.sensors[selected];

  const availableTrendMetrics = useMemo(
    () => getAvailableTrendMetrics(selected, selectedSensor),
    [selected, selectedSensor],
  );

  const effectiveTrendMetric = useMemo((): TrendChartMetric => {
    if (!data) return trendMetric;
    const avail = getAvailableTrendMetrics(selected, data.sensors[selected]);
    if (avail.length === 0) return 'temperature';
    if (avail.includes(trendMetric)) return trendMetric;
    return avail.includes('temperature') ? 'temperature' : avail[0]!;
  }, [data, selected, trendMetric]);

  const selectSensor = useCallback(
    (sensor: SensorName) => {
      setSelected(sensor);
      if (!data) return;
      const avail = getAvailableTrendMetrics(sensor, data.sensors[sensor]);
      setTrendMetric(avail.includes('temperature') ? 'temperature' : (avail[0] ?? 'temperature'));
    },
    [data],
  );

  if (error && !data) {
    return (
      <div className="app">
        <div className="error-state">{error}</div>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="app">
        <div className="loading-state">Laster...</div>
      </div>
    );
  }

  const singleHistory =
    effectiveTrendMetric === 'wind'
      ? []
      : (data.sensors[selected]?.[getSensorMetricKey(selected, effectiveTrendMetric)]?.history ?? []);

  const metrics = Object.values(data.sensors).flatMap((sensor) => Object.values(sensor));
  const fresh = metrics.filter((metric) => currentValue(metric, now) !== null).length;

  return (
    <div className="app">
      <div className="container">
        <header className="header">
          <div className="header__icon">🏡</div>
          <div className="header__text">
            <h1 className="header__title">Hytta Vær</h1>
            <p className="header__sub">Rendalen · {exportLabel(data.updatedAt)}</p>
          </div>
        </header>

        {(fresh < metrics.length || error) && (
          <div className="freshness-notice" role="status">
            {error && <p>{error}</p>}
            {fresh < metrics.length && (
              <p>
                <strong>{fresh === 0 ? 'Ingen ferske målinger.' : 'Noen målinger mangler.'}</strong>
                {' '}Bare gyldige målinger fra de siste 30 minuttene vises som ferske.
              </p>
            )}
          </div>
        )}

        <section>
          <div className="section-header">
            <span className="section-header__title">SISTE MÅLINGER</span>
            <span className="section-header__sub">{fresh} AV {metrics.length} FERSKE</span>
          </div>
          <div className="sensor-grid">
            {SENSORS.map((sensor) => (
              <SensorCard
                key={sensor}
                name={sensor}
                now={now}
                data={data.sensors[sensor]}
                selected={selected === sensor}
                onClick={() => selectSensor(sensor)}
              />
            ))}
          </div>
        </section>

        <section>
          <div className="section-header">
            <span className="section-header__title">HISTORIKK & TRENDER</span>
            <span className="section-header__sub">GJENNOMSNITT PER TIME</span>
          </div>
          <div className="chart-card">
            <Suspense fallback={<div className="trend-chart__empty">Laster historikk…</div>}>
              <TrendChart
                sensor={selected}
                sensorLabel={SENSOR_LABELS[selected]}
                sensorData={data.sensors[selected]}
                timeRange={timeRange}
                onTimeRangeChange={setTimeRange}
                trendMetric={effectiveTrendMetric}
                onTrendMetricChange={setTrendMetric}
                availableTrendMetrics={availableTrendMetrics}
                singleHistory={singleHistory}
              />
            </Suspense>
            <MetricsPanel now={now} data={data.sensors[selected]} />
          </div>
        </section>

        <StatsTable data={data} />
      </div>
    </div>
  );
}
