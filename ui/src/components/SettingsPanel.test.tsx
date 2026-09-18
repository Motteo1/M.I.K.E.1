import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SettingsPanel } from "./SettingsPanel";
import type { Interest, WeatherSettings } from "../types";

describe("SettingsPanel", () => {
  it("lists current interests with weights", () => {
    const interests: Interest[] = [{ id: "i1", keyword: "compilers", weight: 0.9 }];
    render(
      <SettingsPanel
        interests={interests}
        weather={{ location: "Lisbon", units: "metric" }}
        onInterestChange={() => {}}
        onWeatherChange={() => {}}
      />,
    );
    expect(screen.getByText("compilers")).toBeInTheDocument();
    expect(screen.getByDisplayValue("0.9")).toBeInTheDocument();
  });

  it("clamps interest weights into [0, 1]", async () => {
    const onInterestChange = vi.fn();
    const interests: Interest[] = [{ id: "i1", keyword: "compilers", weight: 0.5 }];
    render(
      <SettingsPanel
        interests={interests}
        weather={{ location: "Lisbon", units: "metric" }}
        onInterestChange={onInterestChange}
        onWeatherChange={() => {}}
      />,
    );
    const input = screen.getByDisplayValue("0.5");
    await userEvent.clear(input);
    await userEvent.type(input, "1.7");
    await userEvent.tab();
    const saved = onInterestChange.mock.calls.at(-1)![0] as Interest[];
    expect(saved[0].weight).toBeLessThanOrEqual(1);
  });

  it("edits weather location and units", async () => {
    const onWeatherChange = vi.fn();
    render(
      <SettingsPanel
        interests={[]}
        weather={{ location: "Lisbon", units: "metric" }}
        onInterestChange={() => {}}
        onWeatherChange={onWeatherChange}
      />,
    );
    await userEvent.type(screen.getByLabelText(/location/i), "2");
    expect(onWeatherChange).toHaveBeenCalled();
    await userEvent.click(screen.getByRole("radio", { name: /imperial/i }));
    const last = onWeatherChange.mock.calls.at(-1)![0] as WeatherSettings;
    expect(last.units).toBe("imperial");
  });
});
