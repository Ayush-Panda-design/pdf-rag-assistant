import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AuthConfig, AuthUser, Usage } from "../../api/types";
import { apiError, installFakeApi, renderWithClient } from "../../test/utils";
import { AuthContext } from "./AuthContext";
import { AuthGate } from "./AuthGate";
import { UserMenu } from "./UserMenu";

afterEach(() => vi.unstubAllGlobals());

const SESSION: AuthConfig = { mode: "session", google_client_id: null, password_min_length: 8 };
const JANE: AuthUser = {
  id: "u1",
  email: "jane@example.com",
  name: "Jane Doe",
  picture_url: null,
  has_password: true,
  has_google: false,
};

function renderGate() {
  return renderWithClient(
    <AuthGate>
      <p>the app</p>
    </AuthGate>,
  );
}

describe("AuthGate", () => {
  it("shows the app straight away in demo mode, without asking who you are", async () => {
    const calls = installFakeApi((call) => {
      if (call.path === "/auth/config") {
        return { json: { ...SESSION, mode: "demo" } };
      }
      return apiError(404, "NOT_FOUND");
    });
    renderGate();

    expect(await screen.findByText("the app")).toBeInTheDocument();
    expect(calls.map((c) => c.path)).toEqual(["/auth/config"]);
  });

  it("shows the sign-in screen when nobody is signed in", async () => {
    installFakeApi((call) =>
      call.path === "/auth/config" ? { json: SESSION } : apiError(401, "UNAUTHENTICATED"),
    );
    renderGate();

    expect(await screen.findByRole("heading", { name: "Welcome back" })).toBeInTheDocument();
    expect(screen.queryByText("the app")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Continue with Google")).not.toBeInTheDocument();
  });

  it("signs in and then shows the app", async () => {
    let signedIn = false;
    const calls = installFakeApi((call) => {
      if (call.path === "/auth/config") return { json: SESSION };
      if (call.path === "/auth/login") {
        signedIn = true;
        return { json: JANE };
      }
      return signedIn ? { json: JANE } : apiError(401, "UNAUTHENTICATED");
    });
    renderGate();
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText("Email address"), "jane@example.com");
    await user.type(screen.getByLabelText("Password"), "blue-lantern-42");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByText("the app")).toBeInTheDocument();
    const login = calls.find((c) => c.path === "/auth/login");
    expect(login?.body).toEqual({ email: "jane@example.com", password: "blue-lantern-42" });
  });

  it("explains a wrong password and stays on the sign-in screen", async () => {
    installFakeApi((call) => {
      if (call.path === "/auth/config") return { json: SESSION };
      if (call.path === "/auth/login") return apiError(401, "INVALID_CREDENTIALS");
      return apiError(401, "UNAUTHENTICATED");
    });
    renderGate();
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText("Email address"), "jane@example.com");
    await user.type(screen.getByLabelText("Password"), "wrong-password");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("don't match");
    expect(screen.queryByText("the app")).not.toBeInTheDocument();
  });

  it("tells you how long to wait when too many attempts were made", async () => {
    installFakeApi((call) => {
      if (call.path === "/auth/config") return { json: SESSION };
      if (call.path === "/auth/login") {
        return {
          status: 429,
          json: {
            error: {
              code: "RATE_LIMITED",
              message: "x",
              request_id: "r",
              retry_after_seconds: 300,
              limit: "sign-in attempts for this account",
            },
          },
        };
      }
      return apiError(401, "UNAUTHENTICATED");
    });
    renderGate();
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText("Email address"), "jane@example.com");
    await user.type(screen.getByLabelText("Password"), "whatever-1");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Try again in 5 minutes");
  });

  it("creates an account from the sign-up form", async () => {
    let signedIn = false;
    const calls = installFakeApi((call) => {
      if (call.path === "/auth/config") return { json: SESSION };
      if (call.path === "/auth/signup") {
        signedIn = true;
        return { json: JANE };
      }
      return signedIn ? { json: JANE } : apiError(401, "UNAUTHENTICATED");
    });
    renderGate();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Sign up" }));
    expect(screen.getByText("At least 8 characters.")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Name"), "Jane Doe");
    await user.type(screen.getByLabelText("Email address"), "jane@example.com");
    await user.type(screen.getByLabelText("Password"), "blue-lantern-42");
    await user.click(screen.getByRole("button", { name: "Create account" }));

    expect(await screen.findByText("the app")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/auth/signup")?.body).toEqual({
      email: "jane@example.com",
      password: "blue-lantern-42",
      name: "Jane Doe",
    });
  });

  it("offers Google only when the server has a Google client id", async () => {
    installFakeApi((call) =>
      call.path === "/auth/config"
        ? { json: { ...SESSION, google_client_id: "client-id" } }
        : apiError(401, "UNAUTHENTICATED"),
    );
    renderGate();

    expect(await screen.findByLabelText("Continue with Google")).toBeInTheDocument();
  });

  it("lets the password be shown and hidden", async () => {
    installFakeApi((call) =>
      call.path === "/auth/config" ? { json: SESSION } : apiError(401, "UNAUTHENTICATED"),
    );
    renderGate();
    const user = userEvent.setup();
    const password = await screen.findByLabelText("Password");
    expect(password).toHaveAttribute("type", "password");

    await user.click(screen.getByRole("button", { name: "Show" }));

    expect(password).toHaveAttribute("type", "text");
  });
});

describe("UserMenu", () => {
  const usage: Usage = {
    chat_per_minute: { used: 1, limit: 10, resets_in_seconds: 30 },
    chat_per_day: { used: 100, limit: 100, resets_in_seconds: 7200 },
    uploads_per_day: { used: 0, limit: 10, resets_in_seconds: 0 },
    documents: { used: 3, limit: 25, resets_in_seconds: 0 },
  };

  function renderMenu() {
    return renderWithClient(
      <AuthContext.Provider value={JANE}>
        <UserMenu />
      </AuthContext.Provider>,
    );
  }

  it("shows who is signed in and what has been used", async () => {
    installFakeApi((call) => (call.path === "/auth/usage" ? { json: usage } : apiError(404, "NOT_FOUND")));
    renderMenu();
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: /Jane Doe/ }));

    const menu = screen.getByRole("menu", { name: "Account" });
    expect(within(menu).getByText("jane@example.com")).toBeInTheDocument();
    expect(await within(menu).findByText("3 / 25")).toBeInTheDocument();
    expect(within(menu).getByText("100 / 100")).toBeInTheDocument();
    expect(within(menu).getByText("Frees up in 2 hours")).toBeInTheDocument();
  });

  it("signs out", async () => {
    const calls = installFakeApi((call) => {
      if (call.path === "/auth/usage") return { json: usage };
      if (call.path === "/auth/logout") return { status: 204, json: null };
      return apiError(404, "NOT_FOUND");
    });
    renderMenu();
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: /Jane Doe/ }));
    await user.click(screen.getByRole("menuitem", { name: "Log out" }));

    await waitFor(() =>
      expect(calls.some((c) => c.path === "/auth/logout" && c.method === "POST")).toBe(true),
    );
  });

  it("signs out of every device", async () => {
    const calls = installFakeApi((call) => {
      if (call.path === "/auth/usage") return { json: usage };
      return { status: 204, json: null };
    });
    renderMenu();
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: /Jane Doe/ }));
    await user.click(screen.getByRole("menuitem", { name: "Log out of all devices" }));

    await waitFor(() => expect(calls.some((c) => c.path === "/auth/logout-all")).toBe(true));
  });

  it("closes with Escape", async () => {
    installFakeApi(() => ({ json: usage }));
    renderMenu();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Jane Doe/ }));
    expect(screen.getByRole("menu")).toBeInTheDocument();

    await user.keyboard("{Escape}");

    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("is hidden when nobody signs in (demo mode)", () => {
    renderWithClient(<UserMenu />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
