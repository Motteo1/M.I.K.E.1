import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError, login } from "../api";
import { LoginScreen } from "./LoginScreen";

vi.mock("../api", () => {
  class MockApiError extends Error {
    status: number;
    requiresTotp: boolean;

    constructor(status: number, message: string, requiresTotp = false) {
      super(message);
      this.status = status;
      this.requiresTotp = requiresTotp;
    }
  }
  return { login: vi.fn(), ApiError: MockApiError };
});

const loginMock = vi.mocked(login);
const FAKE_PASSWORD = "correct-horse-battery"; // # secrets-scan: ok fake test fixture

beforeEach(() => {
  loginMock.mockReset();
});

async function signIn(username = "mike", password = FAKE_PASSWORD) {
  await userEvent.type(screen.getByLabelText(/username/i), username);
  await userEvent.type(screen.getByLabelText(/^password$/i), password);
  await userEvent.click(screen.getByRole("button", { name: /sign in/i }));
}

describe("LoginScreen", () => {
  it("signs in and reports the authenticated state", async () => {
    loginMock.mockResolvedValue({ access_token: "a", refresh_token: "r" });
    const onAuthenticated = vi.fn();
    render(<LoginScreen onAuthenticated={onAuthenticated} />);

    await signIn();

    expect(loginMock).toHaveBeenCalledWith("mike", "correct-horse-battery", undefined);
    expect(onAuthenticated).toHaveBeenCalledTimes(1);
  });

  it("reveals the authenticator field when the account has TOTP", async () => {
    loginMock
      .mockRejectedValueOnce(new ApiError(401, "TOTP code required", true))
      .mockResolvedValueOnce({ access_token: "a", refresh_token: "r" });
    const onAuthenticated = vi.fn();
    render(<LoginScreen onAuthenticated={onAuthenticated} />);

    await signIn();
    expect(await screen.findByLabelText(/authenticator code/i)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/authenticator code/i), "123456");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));

    expect(loginMock).toHaveBeenLastCalledWith(
      "mike",
      "correct-horse-battery",
      "123456",
    );
    expect(onAuthenticated).toHaveBeenCalledTimes(1);
  });

  it("shows an error and stays signed out on bad credentials", async () => {
    loginMock.mockRejectedValueOnce(new ApiError(401, "Invalid credentials"));
    const onAuthenticated = vi.fn();
    render(<LoginScreen onAuthenticated={onAuthenticated} />);

    await signIn();

    expect(await screen.findByRole("alert")).toHaveTextContent(/invalid username or password/i);
    expect(onAuthenticated).not.toHaveBeenCalled();
  });

  it("explains an unreachable API", async () => {
    loginMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    render(<LoginScreen onAuthenticated={() => {}} />);

    await signIn();

    expect(await screen.findByRole("alert")).toHaveTextContent(/cannot reach the mike api/i);
  });
});
