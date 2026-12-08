import type { Meta, StoryObj } from "@storybook/react";
import { ErrorBoundary } from "./ErrorBoundary";

const meta: Meta<typeof ErrorBoundary> = { component: ErrorBoundary };
export default meta;

function Explodes(): never {
  throw new Error("Example render failure");
}

export const Fallback: StoryObj<typeof ErrorBoundary> = {
  render: () => (
    <ErrorBoundary>
      <Explodes />
    </ErrorBoundary>
  ),
};
