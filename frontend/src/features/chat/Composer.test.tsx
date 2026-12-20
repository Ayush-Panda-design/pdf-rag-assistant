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

  it("limits the length and shows a counter when close to the limit", async () => {
    render(<Harness onSubmit={vi.fn()} maxChars={10} />);
    expect(box()).toHaveAttribute("maxlength", "10");
    await userEvent.setup().type(box(), "123456789");
    expect(screen.getByText("9/10")).toBeInTheDocument();
  });
});
