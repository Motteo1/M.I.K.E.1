import type { ThemeMode } from "../theme";

interface Props {
  mode: ThemeMode;
  onChange: (mode: ThemeMode) => void;
}

const OPTIONS: { id: ThemeMode; label: string; title: string }[] = [
  { id: "system", label: "Auto", title: "Follow the operating-system theme" },
  { id: "light", label: "Light", title: "Calm Local light theme" },
  { id: "dark", label: "Dark", title: "Midnight Focus dark theme" },
];

export function ThemeToggle({ mode, onChange }: Props) {
  return (
    <div className="theme-toggle" role="group" aria-label="Theme">
      {OPTIONS.map((option) => (
        <button
          key={option.id}
          type="button"
          className="theme-option"
          aria-pressed={mode === option.id}
          title={option.title}
          onClick={() => onChange(option.id)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
