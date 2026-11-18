import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";

class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { error: Error | null }
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { error: null };
  }
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    if (this.state.error) {
      return (
        <div
          style={{
            minHeight: "100vh",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            gap: "16px",
            background: "#131314",
            color: "#e3e3e3",
            padding: "24px",
            fontFamily: "sans-serif",
          }}
        >
          <p style={{ color: "#f28b82", fontSize: "14px" }}>
            工作台遇到意外错误，请刷新页面重试。
          </p>
          <p style={{ fontSize: "12px", color: "#9aa0a6", maxWidth: "480px", textAlign: "center" }}>
            {this.state.error.message}
          </p>
          <div style={{ display: "flex", gap: "12px" }}>
            <button
              onClick={() => this.setState({ error: null })}
              style={{
                padding: "8px 20px",
                borderRadius: "6px",
                background: "#a8c7fa",
                color: "#062e6f",
                border: "none",
                fontWeight: 500,
                cursor: "pointer",
              }}
            >
              尝试恢复工作台
            </button>
            <button
              onClick={() => window.location.reload()}
              style={{
                padding: "8px 20px",
                borderRadius: "6px",
                background: "#282a2c",
                color: "#e3e3e3",
                border: "1px solid #3c4043",
                cursor: "pointer",
              }}
            >
              刷新页面
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </React.StrictMode>
);

