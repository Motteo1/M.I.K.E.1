import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  API_BASE,
  ApiError,
  UNAUTHORIZED_EVENT,
  apiFetch,
  getAccessToken,
  getRefreshToken,
  isAuthenticated,
  login,
  setTokens,
} from "./api";

interface FakeResponse {
  ok: boolean;
  status: number;
  headers: { get(name: string): string | null };
  json(): Promise<unknown>;
}

function jsonResponse(
  body: unknown,
  status = 200,
  headers: Record<string, string> = {},
): FakeResponse {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: (name: string) => headers[name] ?? null },
    json: async () => body,
  };
}

const fetchMock = vi.fn();

beforeEach(() => {
  localStorage.clear();
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("apiFetch", () => {
  it("addresses versioned endpoints under the same-origin proxy base", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ items: [] }));

    await apiFetch("/v1/tasks");

    expect(API_BASE).toBe("/api");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/tasks",
      expect.anything(),
    );
  });

  it("sends the stored bearer token", async () => {
    setTokens("access-1", "refresh-1");
    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }));

    await apiFetch("/v1/tasks");

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer access-1");
  });

  it("refreshes once on 401 and retries with the new access token", async () => {
    setTokens("expired", "refresh-1");
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Token expired" }, 401))
      .mockResolvedValueOnce(
        jsonResponse({ access_token: "new-access", refresh_token: "new-refresh" }),
      )
      .mockResolvedValueOnce(jsonResponse({ items: ["a"] }));

    const result = await apiFetch<{ items: string[] }>("/v1/tasks");

    expect(result.items).toEqual(["a"]);
    const refreshCall = fetchMock.mock.calls[1][1] as RequestInit;
    expect(fetchMock.mock.calls[1][0]).toBe("/auth/refresh");
    expect(JSON.parse(refreshCall.body as string)).toEqual({
      refresh_token: "refresh-1",
    });
    expect(getAccessToken()).toBe("new-access");
    expect(getRefreshToken()).toBe("new-refresh");
    const retryHeaders = new Headers(
      (fetchMock.mock.calls[2][1] as RequestInit).headers,
    );
    expect(retryHeaders.get("Authorization")).toBe("Bearer new-access");
  });

  it("clears the session and signals when the refresh fails", async () => {
    setTokens("expired", "refresh-1");
    const listener = vi.fn();
    window.addEventListener(UNAUTHORIZED_EVENT, listener);
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Token expired" }, 401))
      .mockResolvedValueOnce(jsonResponse({ detail: "Invalid refresh token" }, 401));

    await expect(apiFetch("/v1/tasks")).rejects.toBeInstanceOf(ApiError);

    expect(isAuthenticated()).toBe(false);
    expect(listener).toHaveBeenCalledTimes(1);
    window.removeEventListener(UNAUTHORIZED_EVENT, listener);
  });
});

describe("login", () => {
  it("posts credentials to the gateway auth surface and stores the pair", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ access_token: "a1", refresh_token: "r1" }),
    );

    await login("mike", "x".repeat(16));

    expect(fetchMock.mock.calls[0][0]).toBe("/auth/login");
    expect(getAccessToken()).toBe("a1");
    expect(getRefreshToken()).toBe("r1");
  });

  it("surfaces the TOTP requirement from the 401 header", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ detail: "TOTP code required" }, 401, {
        "X-Requires-Totp": "true",
      }),
    );

    await expect(login("mike", "x".repeat(16))).rejects.toMatchObject({
      status: 401,
      requiresTotp: true,
    });
  });
});
