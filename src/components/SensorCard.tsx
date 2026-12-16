import { currentValue, measurementLabel } from '../freshness';
import type { SensorData, SensorName } from '../types';
import { degreesToCompassNorwegian, formatTemp, getTemperatureKey } from '../utils';

interface Props {
  name: SensorName;
  data: SensorData;
  now: number;
  selected: boolean;
  onClick: () => void;
}

const SENSOR_CONFIG: Record<SensorName, { label: string; icon: string }> = {
  ute: { label: 'Ute', icon: '☀️' },
  kjøkkenet: { label: 'Kjøkkenet', icon: '🫖' },
  stua: { label: 'Stua', icon: '🛋️' },
};

function uteWindSummary(data: SensorData, now: number): string | null {
  const speedEntry = Object.entries(data).find(([k]) => k.endsWith('_windstrength'));
  const angleEntry = Object.entries(data).find(([k]) => k.endsWith('_windangle'));
  const speed = currentValue(speedEntry?.[1], now);
  const angle = currentValue(angleEntry?.[1], now);
  if (typeof speed !== 'number' || Number.isNaN(speed)) {
    if (typeof angle !== 'number' || Number.isNaN(angle)) return null;
    return degreesToCompassNorwegian(angle);
  }
  const km = `${Math.round(speed * 10) / 10} km/h`;
  if (typeof angle === 'number' && !Number.isNaN(angle)) {
    return `${km} · ${degreesToCompassNorwegian(angle)}`;
  }
  return km;
}

export default function SensorCard({ name, data, now, selected, onClick }: Props) {
  const config = SENSOR_CONFIG[name];
  const tempKey = getTemperatureKey(name);
  const temp = currentValue(data[tempKey], now);
  const humidityKey = `${name}_humidity`;
  const humidity = currentValue(data[humidityKey], now);
  const windSummary = name === 'ute' ? uteWindSummary(data, now) : null;

  return (
    <button type="button" aria-pressed={selected} className={`sensor-card ${selected ? 'sensor-card--selected' : ''}`} onClick={onClick}>
      <div className="sensor-card__icon">{config.icon}</div>
      <div className="sensor-card__name">{config.label}</div>
      <div className="sensor-card__temp">{temp !== null ? formatTemp(temp) : '—'}</div>
      <div className="sensor-card__sync">{measurementLabel(data[tempKey], now)}</div>
      {temp === null && <div className="sensor-card__stale">Temperatur mangler</div>}
      {humidity !== null && (
        <div className="sensor-card__humidity">{Math.round(humidity)}% RH</div>
      )}
      {windSummary !== null && <div className="sensor-card__wind">💨 {windSummary}</div>}
    </button>
  );
}
