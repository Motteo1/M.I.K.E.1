import type { Meta, StoryObj } from "@storybook/react";
import { UploadWidget } from "./UploadWidget";

const meta: Meta<typeof UploadWidget> = { component: UploadWidget };
export default meta;

export const Empty: StoryObj<typeof UploadWidget> = {
  args: { onUpload: () => {} },
};
