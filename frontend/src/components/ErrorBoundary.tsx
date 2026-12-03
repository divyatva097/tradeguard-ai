import { Component } from "react";
import type { ErrorInfo, ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  message: string | null;
}

/** Keeps one bad render from blanking the whole desk. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { message: null };

  static getDerivedStateFromError(error: unknown): State {
    return { message: error instanceof Error ? error.message : "Unexpected error" };
  }

  componentDidCatch(error: unknown, info: ErrorInfo): void {
    console.error("Dashboard render error", error, info.componentStack);
  }

  render(): ReactNode {
    if (this.state.message === null) return this.props.children;
    return (
      <div role="alert" className="mx-auto mt-16 max-w-lg rounded-md border border-line bg-panel p-6">
        <h1 className="text-lg font-semibold">The dashboard hit a display error</h1>
        <p className="mt-2 text-sm leading-relaxed text-ink-soft">
          The backend is unaffected and keeps triaging. Reload the page to continue. Error: {this.state.message}
        </p>
        <button
          type="button"
          onClick={() => window.location.reload()}
          className="mt-4 rounded bg-ink px-3.5 py-2 text-sm font-medium text-paper"
        >
          Reload the dashboard
        </button>
      </div>
    );
  }
}
