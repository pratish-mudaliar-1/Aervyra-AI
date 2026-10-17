import React from "react";

export const ErrorPanel: React.FC<{
  title?: string;
  error: unknown;
  status?: number;
}> = ({ title = "Error", error, status }) => {
  let message = "An unexpected error occurred.";
  if (typeof error === "string") {
    message = error;
  } else if (error instanceof Error) {
    message = error.message;
  } else if (typeof error === "object" && error !== null) {
    message = JSON.stringify(error, null, 2);
  }

  return (
    <div className="error-panel" role="alert">
      <div style={{ fontWeight: 600, marginBottom: 4 }}>
        {title} {status ? `(HTTP ${status})` : ""}
      </div>
      <div style={{ fontSize: 13 }}>{message}</div>
    </div>
  );
};

export const NoData: React.FC<{ message?: string }> = ({ message = "No data yet" }) => {
  return (
    <div style={{ padding: "32px 16px", textAlign: "center", color: "var(--text-muted)", fontStyle: "italic" }}>
      {message}
    </div>
  );
};
