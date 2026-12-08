import {
  applyTheme,
  readThemeMode,
  resolveTheme,
  storeThemeMode,
  THEME_STORAGE_KEY,
} from "./theme";

describe("theme", () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
  });

  it("defaults to the system preference", () => {
    expect(readThemeMode()).toBe("system");
  });

  it("persists and reads a manual override", () => {
    storeThemeMode("dark");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(readThemeMode()).toBe("dark");
  });

  it("resolves system mode with matchMedia", () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn().mockReturnValue({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }),
    );
    expect(resolveTheme("system")).toBe("dark");
    vi.unstubAllGlobals();
  });

  it("writes the resolved theme for CSS tokens", () => {
    applyTheme("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.documentElement.style.colorScheme).toBe("light");
  });
});
