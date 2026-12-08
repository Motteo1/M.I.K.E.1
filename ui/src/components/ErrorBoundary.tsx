import { Component } from "react";
import type { ErrorInfo, ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // Keep the failure in the console; the fallback is the user-facing surface.
    console.error("Mike UI crashed", error, info.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <main className="app error-boundary">
        <section className="card" role="alert">
          <p className="eyebrow">Recovery</p>
          <h1>Something went wrong</h1>
          <p className="page-subtitle">
            One screen failed, but your local data is unchanged. Reload the app to try again.
          </p>
          <pre className="error-detail">{this.state.error.message}</pre>
          <button type="button" className="button" onClick={() => window.location.reload()}>
            Reload Mike
          </button>
        </section>
      </main>
    );
  }
}
