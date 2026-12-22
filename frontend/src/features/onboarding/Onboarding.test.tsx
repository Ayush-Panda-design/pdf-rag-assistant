import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import App from "../../App";
import type { AuthUser } from "../../api/types";
import { apiError, installFakeApi, renderWithClient } from "../../test/utils";
import { AuthContext } from "../auth/AuthContext";

const JANE: AuthUser = {
  id: "11111111-1111-4111-8111-111111111111",
  email: "jane@example.com",
  name: "Jane Doe",
  picture_url: null,
  has_password: true,
  has_google: false,
  is_admin: false,
  max_upload_mb: 20,
  max_pdf_pages: 300,
};

function renderAs(person: AuthUser | null) {
  installFakeApi((call) =>
    call.path === "/documents" ? { json: [] } : apiError(503, "DB_UNAVAILABLE"),
  );
  return renderWithClient(
    <AuthContext.Provider
      value={{ user: person, isGuest: person === null, openSignIn: () => undefined }}
    >
      <App />
    </AuthContext.Provider>,
  );
}

describe("the welcome cards", () => {
  it("greet someone who signed in, walk through the app and do not come back", async () => {
    const first = renderAs(JANE);
    const user = userEvent.setup();

    expect(screen.getByRole("dialog", { name: "Welcome, Jane" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Back" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("dialog", { name: "Ask in your own words" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("button", { name: "Next" })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("dialog", { name: "Draft letters you can check" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Get started" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    first.unmount();
    renderAs(JANE);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it.each([
    ["the close button", (user: ReturnType<typeof userEvent.setup>) =>
      user.click(screen.getByRole("button", { name: "Skip introduction" }))],
    ["Escape", (user: ReturnType<typeof userEvent.setup>) => user.keyboard("{Escape}")],
  ])("can be skipped with %s", async (_, skip) => {
    renderAs(JANE);
    await skip(userEvent.setup());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("are shown to another account in the same browser", async () => {
    const first = renderAs(JANE);
    await userEvent.setup().keyboard("{Escape}");
    first.unmount();
    renderAs({ ...JANE, id: "22222222-2222-4222-8222-222222222222", name: "Omar" });
    expect(screen.getByRole("dialog", { name: "Welcome, Omar" })).toBeInTheDocument();
  });

  it("open again from the account menu", async () => {
    renderAs(JANE);
    const user = userEvent.setup();
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: /Jane Doe/ }));
    await user.click(screen.getByRole("menuitem", { name: "How it works" }));
    expect(screen.getByRole("dialog", { name: "Welcome, Jane" })).toBeInTheDocument();
  });

  it("are not shown to visitors", () => {
    renderAs(null);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
