import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { apiError, installFakeApi, READY_DOC, renderWithClient } from "../../test/utils";
import { UploadPanel } from "./UploadPanel";

const pdf = () => new File(["%PDF-1.7"], "policy.pdf", { type: "application/pdf" });

describe("UploadPanel", () => {
  it("uploads a PDF and reports the new document", async () => {
    const calls = installFakeApi(() => ({ status: 202, json: { ...READY_DOC, duplicate: false } }));
    const onUploaded = vi.fn();
    renderWithClient(<UploadPanel onUploaded={onUploaded} />);

    await userEvent.setup().upload(screen.getByLabelText("Choose a PDF file"), pdf());

    await waitFor(() => expect(onUploaded).toHaveBeenCalledTimes(1));
    expect(onUploaded.mock.calls[0]?.[0]).toMatchObject({ id: "doc-1" });
    expect(calls[0]).toMatchObject({ method: "POST", path: "/documents" });
    expect((calls[0]?.body as FormData).get("file")).toBeInstanceOf(File);
  });

  it("uploads the bundled sample when asked", async () => {
    const calls = installFakeApi((call) =>
      call.path === "/documents"
        ? { status: 202, json: { ...READY_DOC, duplicate: false } }
        : { json: "%PDF-1.7 sample" },
    );
    const onUploaded = vi.fn();
    renderWithClient(<UploadPanel withSample onUploaded={onUploaded} />);

    await userEvent.setup().click(screen.getByRole("button", { name: "Try a sample" }));

    await waitFor(() => expect(onUploaded).toHaveBeenCalledTimes(1));
    const upload = calls.find((c) => c.method === "POST");
    expect((upload?.body as FormData).get("file")).toMatchObject({ name: "sample-member-guide.pdf" });
  });

  it("asks a visitor to sign in instead of loading the sample", async () => {
    const calls = installFakeApi(() => ({ json: {} }));
    const onBlocked = vi.fn();
    renderWithClient(<UploadPanel withSample onUploaded={vi.fn()} onBlocked={onBlocked} />);

    await userEvent.setup().click(screen.getByRole("button", { name: "Try a sample" }));

    expect(onBlocked).toHaveBeenCalled();
    expect(calls).toHaveLength(0);
  });

  it("rejects a non-PDF without contacting the server", async () => {
    const calls = installFakeApi(() => ({ json: {} }));
    renderWithClient(<UploadPanel onUploaded={vi.fn()} />);

    const user = userEvent.setup({ applyAccept: false });
    await user.upload(
      screen.getByLabelText("Choose a PDF file"),
      new File(["hi"], "notes.txt", { type: "text/plain" }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("Please choose a PDF file.");
    expect(calls).toHaveLength(0);
  });

  it("rejects a file over the size limit without contacting the server", async () => {
    const calls = installFakeApi(() => ({ json: {} }));
    renderWithClient(<UploadPanel onUploaded={vi.fn()} />);

    const huge = new File([new Uint8Array(21 * 1024 * 1024)], "huge.pdf", {
      type: "application/pdf",
    });
    await userEvent.setup().upload(screen.getByLabelText("Choose a PDF file"), huge);

    expect(await screen.findByRole("alert")).toHaveTextContent("larger than 20 MB");
    expect(calls).toHaveLength(0);
  });

  it("shows friendly wording for a server rejection", async () => {
    installFakeApi(() => apiError(422, "ENCRYPTED_PDF"));
    const onUploaded = vi.fn();
    renderWithClient(<UploadPanel onUploaded={onUploaded} />);

    await userEvent.setup().upload(screen.getByLabelText("Choose a PDF file"), pdf());

    expect(await screen.findByRole("alert")).toHaveTextContent(/password-protected/i);
    expect(onUploaded).not.toHaveBeenCalled();
  });

  it("tells the user when the file was uploaded before", async () => {
    installFakeApi(() => ({ status: 202, json: { ...READY_DOC, duplicate: true } }));
    const onUploaded = vi.fn();
    renderWithClient(<UploadPanel onUploaded={onUploaded} />);

    await userEvent.setup().upload(screen.getByLabelText("Choose a PDF file"), pdf());

    expect(await screen.findByRole("status")).toHaveTextContent("already uploaded");
    expect(onUploaded).toHaveBeenCalled();
  });

  it("says when other documents will be read first", async () => {
    installFakeApi(() => ({ status: 202, json: { ...READY_DOC, duplicate: false, queued_ahead: 3 } }));
    renderWithClient(<UploadPanel onUploaded={vi.fn()} />);

    await userEvent.setup().upload(screen.getByLabelText("Choose a PDF file"), pdf());

    expect(await screen.findByRole("status")).toHaveTextContent("3 other documents will be read first");
  });
});
