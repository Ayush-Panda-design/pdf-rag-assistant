import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Composer } from "./Composer";

function Harness({
  onSubmit,
  disabled = false,
  maxChars = 50,
}: {
  onSubmit: () => void;
  disabled?: boolean;
  maxChars?: number;
}) {
  const [value, setValue] = useState("");
  return (
    <Composer
      value={value}
      onChange={setValue}
      onSubmit={onSubmit}
      disabled={disabled}
      disabledReason="Not ready yet"
      placeholder="Ask something"
      maxChars={maxChars}
    />
  );
}

const box = () => screen.getByRole("textbox", { name: "Your message" });

describe("Composer", () => {
  it("sends on Enter", async () => {
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    await userEvent.setup().type(box(), "hello{Enter}");
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it("adds a new line on Shift+Enter instead of sending", async () => {
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    await userEvent.setup().type(box(), "line one{Shift>}{Enter}{/Shift}line two");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(box()).toHaveValue("line one\nline two");
  });

  it("keeps Send disabled for an empty or whitespace-only message", async () => {
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    const send = screen.getByRole("button", { name: "Send" });
    expect(send).toBeDisabled();
    await userEvent.setup().type(box(), "   {Enter}");
    expect(send).toBeDisabled();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("is disabled, with the reason shown, when chatting isn't possible", () => {
    render(<Harness onSubmit={vi.fn()} disabled />);
    expect(box()).toBeDisabled();
    expect(box()).toHaveAttribute("placeholder", "Not ready yet");
  });

  it("shows a counter when close to the limit", async () => {
    render(<Harness onSubmit={vi.fn()} maxChars={10} />);
    await userEvent.setup().type(box(), "123456789");
    expect(screen.getByText("9 of 10")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps all of a pasted text that is too long, and says by how much", async () => {
    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<Harness onSubmit={onSubmit} maxChars={10} />);
    await user.click(box());
    await user.paste("1234567890abc");
    expect(box()).toHaveValue("1234567890abc");
    expect(screen.getByRole("alert")).toHaveTextContent("Shorten it by 3 characters");
    await user.keyboard("{Enter}");
    expect(onSubmit).not.toHaveBeenCalled();

    await user.keyboard("{Backspace}{Backspace}{Backspace}{Enter}");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });
});
