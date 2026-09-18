import type { Interest, WeatherSettings } from "../types";

interface Props {
  interests: Interest[];
  weather: WeatherSettings;
  onInterestChange: (interests: Interest[]) => void;
  onWeatherChange: (weather: WeatherSettings) => void;
}

export function SettingsPanel({
  interests,
  weather,
  onInterestChange,
  onWeatherChange,
}: Props) {
  const clampWeight = (index: number, raw: string) => {
    const value = Math.max(0, Math.min(1, Number(raw) || 0));
    const next = interests.map((it, i) =>
      i === index ? { ...it, weight: value } : it,
    );
    onInterestChange(next);
  };

  return (
    <section className="settings-panel" aria-label="Settings">
      <h3>Interests</h3>
      <ul className="interest-list">
        {interests.map((it, i) => (
          <li key={it.id}>
            <span>{it.keyword}</span>
            <input
              type="number"
              min={0}
              max={1}
              step={0.1}
              value={it.weight}
              onBlur={(e) => clampWeight(i, e.target.value)}
              onChange={(e) => clampWeight(i, e.target.value)}
              aria-label={`Weight for ${it.keyword}`}
            />
          </li>
        ))}
      </ul>

      <h3>Weather</h3>
      <label>
        Location
        <input
          value={weather.location}
          onChange={(e) => onWeatherChange({ ...weather, location: e.target.value })}
          aria-label="Location"
        />
      </label>
      <fieldset>
        <legend>Units</legend>
        <label>
          <input
            type="radio"
            name="units"
            checked={weather.units === "metric"}
            onChange={() => onWeatherChange({ ...weather, units: "metric" })}
          />
          Metric
        </label>
        <label>
          <input
            type="radio"
            name="units"
            checked={weather.units === "imperial"}
            onChange={() => onWeatherChange({ ...weather, units: "imperial" })}
          />
          Imperial
        </label>
      </fieldset>
    </section>
  );
}
