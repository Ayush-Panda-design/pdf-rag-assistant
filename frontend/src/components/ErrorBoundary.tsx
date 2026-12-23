import { Component } from "react";
import type { ReactNode } from "react";

/** Shows a way back instead of a blank page when a part of the screen fails. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <main className="screen-failed" role="alert">
        <h1>This screen didn't open properly</h1>
        <p>Your chats and drafts are saved. Open it again to carry on.</p>
        <button type="button" className="button primary" onClick={() => window.location.reload()}>
          Open again
        </button>
      </main>
    );
  }
}
