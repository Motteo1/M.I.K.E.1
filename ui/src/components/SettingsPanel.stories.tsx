import type { Meta, StoryObj } from "@storybook/react";
import { SettingsPanel } from "./SettingsPanel";

const meta: Meta<typeof SettingsPanel> = { component: SettingsPanel };
export default meta;

export const Default: StoryObj<typeof SettingsPanel> = {
  args: {
    interests: [
      { id: "i1", keyword: "compilers", weight: 0.9 },
      { id: "i2", keyword: "home automation", weight: 0.4 },
    ],
    weather: { location: "Lisbon", units: "metric" },
    onInterestChange: () => {},
    onWeatherChange: () => {},
  },
};
