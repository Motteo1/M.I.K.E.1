import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { UploadWidget } from "./UploadWidget";

describe("UploadWidget", () => {
  it("lists selected files and emits them on submit", async () => {
    const onUpload = vi.fn();
    render(<UploadWidget onUpload={onUpload} />);
    const input = screen.getByLabelText(/files/i) as HTMLInputElement;
    const file = new File(["hello"], "notes.txt", { type: "text/plain" });
    await userEvent.upload(input, file);
    expect(screen.getByText("notes.txt")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /upload/i }));
    await waitFor(() =>
      expect(onUpload).toHaveBeenCalledWith([
        { name: "notes.txt", size: file.size, type: "text/plain" },
      ]),
    );
  });

  it("disables the upload button until files are selected", async () => {
    const onUpload = vi.fn();
    render(<UploadWidget onUpload={onUpload} />);
    const button = screen.getByRole("button", { name: /upload/i });
    expect(button).toBeDisabled();
    const input = screen.getByLabelText(/files/i);
    await userEvent.upload(input, new File(["x"], "a.md", { type: "text/markdown" }));
    expect(button).toBeEnabled();
  });
});
