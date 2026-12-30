"use client";

import React, { useEffect } from "react";

interface AtsDetailsModalProps {
  open: boolean;
  onClose: () => void;
  atsScore: number | null;
  currentThreshold: number | null;
  atsScores: number[];
  iterations: Array<{ iteration: number; score: number }>;
  exitReason: string | null;
}

export default function AtsDetailsModal({
  open,
  onClose,
  atsScore,
  currentThreshold,
  atsScores,
  iterations,
  exitReason,
}: AtsDetailsModalProps) {
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const hasTarget = currentThreshold !== null && currentThreshold > 0;
  const displayIterations =
    iterations && iterations.length > 0
      ? iterations
      : atsScores && atsScores.length > 0
      ? atsScores.map((score, i) => ({ iteration: i + 1, score }))
      : atsScore !== null
      ? [{ iteration: 1, score: atsScore }]
      : [];

  return (
    <div
      className="modal-backdrop"
      style={{ zIndex: 1000, padding: "1.5rem" }}
      onClick={onClose}
    >
      <div
        className="nm-card custom-scrollbar"
        role="dialog"
        aria-modal="true"
        aria-labelledby="ats-details-title"
        style={{
          maxWidth: "460px",
          width: "100%",
          maxHeight: "85vh",
          overflowY: "auto",
          position: "relative",
          display: "flex",
          flexDirection: "column",
          gap: "1rem",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="panel-header" style={{ marginBottom: 0, paddingBottom: "0.5rem" }}>
          <div>
            <h3 id="ats-details-title" style={{ fontSize: "1.05rem", fontWeight: 700, margin: 0 }}>
              ATS Score Details
            </h3>
            {atsScore !== null && <p className="text-muted text-xs" style={{ margin: "0.2rem 0 0" }}>Selected score: {atsScore} / 100</p>}
            {hasTarget && <p className="text-muted text-xs" style={{ margin: "0.2rem 0 0" }}>Target: {currentThreshold} / 100</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="btn btn-ghost btn-xs close-btn"
            style={{ fontSize: "1.1rem", padding: "0.2rem 0.5rem" }}
            title="Close (Esc)"
            aria-label="Close ATS score details"
          >
            ×
          </button>
        </div>

        {exitReason && (
          <div
            className="nm-card"
            style={{
              padding: "0.75rem 1rem",
              fontSize: "0.85rem",
              borderColor:
                exitReason === "threshold_met"
                  ? "var(--color-success)"
                  : exitReason === "stagnation"
                  ? "var(--color-accent)"
                  : "var(--color-border)",
            }}
          >
            {exitReason === "threshold_met" && (
              <span style={{ color: "var(--color-success)", fontWeight: 600 }}>
                {hasTarget ? "✓ Target met" : "Completed"}
              </span>
            )}
            {exitReason === "stagnation" && (
              <span>Stopped: improvement stalled</span>
            )}
            {exitReason === "max_iterations" && (
              <span>Reached maximum attempts</span>
            )}
            {exitReason === "single_pass" && (
              <span>Single pass completed</span>
            )}
          </div>
        )}

        {displayIterations.length > 0 ? (
          <div>
            <h4 style={{ fontSize: "0.8rem", fontWeight: 700, letterSpacing: "0.04em", textTransform: "uppercase", color: "var(--color-muted-fg)", marginBottom: "0.5rem" }}>
              Iterations
            </h4>
            <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: "0.4rem" }}>
              {displayIterations.map((it) => {
                const isMet = hasTarget && it.score >= currentThreshold;
                return (
                  <li
                    key={it.iteration}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      padding: "0.4rem 0.6rem",
                      borderRadius: 6,
                      background: "var(--color-muted)",
                      border: "1px solid var(--color-border)",
                      fontSize: "0.85rem",
                    }}
                  >
                    <span className="font-mono">
                      Iter {it.iteration} — {it.score}/100
                    </span>
                    <span
                      style={{
                        fontWeight: 600,
                        fontSize: "0.78rem",
                        color: isMet ? "var(--color-success)" : "var(--color-muted-fg)",
                      }}
                    >
                      {isMet ? "✓ met" : ""}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        ) : (
          <p className="text-muted text-xs">No iteration history recorded.</p>
        )}
      </div>
    </div>
  );
}
