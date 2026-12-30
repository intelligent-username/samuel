"use client";

import { useEffect, useRef, useState } from "react";
import { createGenerationStream, fetchGeneration, getDownloadUrl } from "@/lib/api";
import type { Generation, StepProgress } from "@/lib/types";

const BACKOFF_BASE_MS = 1000;
const BACKOFF_MAX_MS = 30000;

function parseEventData<T>(rawData: unknown): T {
  if (typeof rawData === "object" && rawData !== null) return rawData as T;
  if (typeof rawData !== "string") return {} as T;
  try {
    return JSON.parse(rawData) as T;
  } catch {
    console.warn("SSE non-JSON payload dropped");
    return {} as T;
  }
}

const INITIAL_STEPS: StepProgress[] = [
  { step: "jd_parser", label: "Analyze Job Description", status: "pending" },
  { step: "project_matcher", label: "Match GitHub Repositories", status: "pending" },
  { step: "rewrite_1", label: "Rewrite 1", status: "pending", iteration: 1 },
  { step: "ats_1", label: "ATS Audit 1", status: "pending", iteration: 1 },
];

export function useGenerationStream(generationId: string) {
  const [steps, setSteps] = useState<StepProgress[]>(INITIAL_STEPS);
  const [done, setDone] = useState(false);
  const [atsScore, setAtsScore] = useState<number | null>(null);
  const [rewrittenResume, setRewrittenResume] = useState<string | null>(null);
  const [pdfBlobUrl, setPdfBlobUrl] = useState<string | null>(null);
  const [pdfUnavailable, setPdfUnavailable] = useState(false);
  const [fatalError, setFatalError] = useState<string | null>(null);
  const [connectionRetrying, setConnectionRetrying] = useState(false);
  const [jobDescription, setJobDescription] = useState<string | null>(null);
  const [generationTitle, setGenerationTitle] = useState<string | null>(null);
  const [iterations, setIterations] = useState<Array<{ iteration: number; score: number }>>([]);
  const [exitReason, setExitReason] = useState<string | null>(null);
  const [atsScores, setAtsScores] = useState<number[]>([]);
  const [currentThreshold, setCurrentThreshold] = useState<number | null>(null);
  const [stateId, setStateId] = useState(generationId);

  const activeIterationRef = useRef<number>(1);
  const liveRef = useRef(false);

  const hydrate = (gen: Generation) => {
    setGenerationTitle(gen.title ?? null);
    setJobDescription(gen.job_description_text || null);
    setCurrentThreshold(gen.ats_threshold ?? null);
    if (gen.status === "completed") {
      const history = gen.iterations?.length
        ? gen.iterations
        : (gen.ats_scores ?? []).map((score, index) => ({ iteration: index + 1, score }));
      setIterations(history);
      setAtsScores(history.map((item) => item.score));
      setExitReason(gen.ats_exit_reason ?? null);
      setAtsScore(gen.ats_report?.score ?? gen.ats_score ?? null);
      setRewrittenResume(gen.rewritten_resume_text);
      setFatalError(null);
      setDone(true);
      setSteps((prev) => prev.map((step) => ({ ...step, status: "done" })));
    } else if (gen.status === "failed") {
      setFatalError(gen.error_message || "Generation failed.");
    }
  };

  // Initial check
  useEffect(() => {
    let active = true;
    liveRef.current = false;
    setStateId(generationId);
    activeIterationRef.current = 1;
    setSteps(INITIAL_STEPS);
    setDone(false);
    setAtsScore(null);
    setRewrittenResume(null);
    setPdfBlobUrl(null);
    setPdfUnavailable(false);
    setFatalError(null);
    setConnectionRetrying(false);
    setJobDescription(null);
    setGenerationTitle(null);
    setIterations([]);
    setExitReason(null);
    setAtsScores([]);
    setCurrentThreshold(null);
    fetchGeneration(generationId)
      .then((gen) => {
        if (!active) return;
        if (!liveRef.current) hydrate(gen);
        else {
          setGenerationTitle(gen.title ?? null);
          setJobDescription(gen.job_description_text || null);
          setCurrentThreshold((prev) => prev ?? gen.ats_threshold ?? null);
        }
      })
      .catch(() => null);
    return () => {
      active = false;
    };
  }, [generationId]);

  // Connect SSE stream
  useEffect(() => {
    if (!generationId || done) return;
    const controller = new AbortController();
    let backoffMs = BACKOFF_BASE_MS;
    let backoffTimer: ReturnType<typeof setTimeout> | null = null;
    let fetchPending = false;
    let closed = false;

    const es = createGenerationStream(generationId);

    function clearBackoff() {
      backoffMs = BACKOFF_BASE_MS;
      if (backoffTimer) clearTimeout(backoffTimer);
      backoffTimer = null;
    }

    const ensureIterationSteps = (iter: number) => {
      setSteps((prev) => {
        const next = [...prev];
        const rKey = `rewrite_${iter}`;
        const aKey = `ats_${iter}`;
        if (!next.some((s) => s.step === rKey)) {
          next.push({ step: rKey, label: `Rewrite ${iter}`, status: "pending", iteration: iter });
        }
        if (!next.some((s) => s.step === aKey)) {
          next.push({ step: aKey, label: `ATS Audit ${iter}`, status: "pending", iteration: iter });
        }
        return next;
      });
    };

    es.addEventListener("step-start", (e: MessageEvent) => {
      liveRef.current = true;
      setFatalError(null);
      setConnectionRetrying(false);
      const data = parseEventData<{ step?: string; message?: string }>(e.data);
      if (!data.step) return;

      const rawStep = data.step;
      const iter = activeIterationRef.current;
      const targetKey = rawStep === "resume_writer" ? `rewrite_${iter}` : rawStep === "ats_checker" ? `ats_${iter}` : rawStep;

      setSteps((prev) => {
        const exists = prev.some((s) => s.step === targetKey);
        if (exists) {
          return prev.map((s) =>
            s.step === targetKey ? { ...s, status: "running", message: data.message } : s
          );
        }
        const defaultLabel = rawStep === "resume_writer" ? `Rewrite ${iter}` : rawStep === "ats_checker" ? `ATS Audit ${iter}` : rawStep;
        return [...prev, { step: targetKey, label: defaultLabel, status: "running", message: data.message, iteration: iter }];
      });
    });

    es.addEventListener("step-done", (e: MessageEvent) => {
      setConnectionRetrying(false);
      clearBackoff();
      const data = parseEventData<{ step?: string; summary?: string }>(e.data);
      if (!data.step) return;

      const rawStep = data.step;
      const iter = activeIterationRef.current;
      const targetKey = rawStep === "resume_writer" ? `rewrite_${iter}` : rawStep === "ats_checker" ? `ats_${iter}` : rawStep;

      setSteps((prev) =>
        prev.map((s) => (s.step === targetKey ? { ...s, status: "done", summary: data.summary } : s))
      );
    });

    es.addEventListener("ats_loop", (e: MessageEvent) => {
      setConnectionRetrying(false);
      const data = parseEventData<{ iteration?: number; score?: number; threshold?: number }>(e.data);
      if (data.threshold !== undefined) setCurrentThreshold(data.threshold);
      if (data.iteration) {
        activeIterationRef.current = data.iteration;
        ensureIterationSteps(data.iteration);
      }
    });

    es.addEventListener("ats_evaluation", (e: MessageEvent) => {
      liveRef.current = true;
      setConnectionRetrying(false);
      const data = parseEventData<{ score?: number; threshold?: number; iteration?: number; will_retry?: boolean }>(e.data);
      if (data.score !== undefined) {
        const score = data.score;
        const iter = data.iteration ?? activeIterationRef.current;
        setIterations((prev) => {
          const next = [...prev.filter((item) => item.iteration !== iter), { iteration: iter, score }]
            .sort((a, b) => a.iteration - b.iteration);
          return next;
        });
        if (data.threshold !== undefined) setCurrentThreshold(data.threshold);

        const aKey = `ats_${iter}`;
        setSteps((prev) =>
          prev.map((s) =>
            s.step === aKey
              ? { ...s, status: "done", score: data.score, summary: `Score: ${data.score}/100${data.threshold ? ` · Target: ${data.threshold}` : ""}` }
              : s
          )
        );

        if (data.will_retry) {
          const nextIter = iter + 1;
          activeIterationRef.current = nextIter;
          ensureIterationSteps(nextIter);
        }
      }
    });

    es.addEventListener("ats_stagnation", () => {
      setExitReason((prev) => prev ?? "stagnation");
    });

    es.addEventListener("done", (e: MessageEvent) => {
      liveRef.current = true;
      clearBackoff();
      const data = parseEventData<{ ats_score?: number; ats_scores?: number[]; exit_reason?: string; iterations?: Array<{ iteration: number; score: number }>; threshold?: number; rewritten_resume?: string }>(e.data);
      if (data.rewritten_resume) {
        setRewrittenResume(data.rewritten_resume);
      }
      setDone(true);
      setFatalError(null);
      setConnectionRetrying(false);
      if (data.ats_score !== undefined) setAtsScore(data.ats_score);
      if (data.ats_scores && data.ats_scores.length > 0) setAtsScores(data.ats_scores);
      if (data.exit_reason) setExitReason(data.exit_reason);
      if (data.iterations && data.iterations.length > 0) {
        setIterations(data.iterations);
      } else if (data.ats_scores?.length) {
        setIterations(data.ats_scores.map((score, index) => ({ iteration: index + 1, score })));
      }
      if (data.threshold !== undefined) setCurrentThreshold(data.threshold);

      // Complete all steps
      setSteps((prev) => prev.map((s) => (s.status === "running" || s.status === "pending" ? { ...s, status: "done" } : s)));

      es.close();
    });

    es.addEventListener("step-error", (e: MessageEvent) => {
      const data = parseEventData<{ step?: string; error?: string; message?: string }>(e.data);
      if (data.step) {
        setSteps((prev) =>
          prev.map((s) => (s.step === data.step ? { ...s, status: "error" } : s))
        );
      }
      setFatalError(data.error || data.message || "A step failed during generation.");
      setRewrittenResume(null);
      es.close();
    });

    es.addEventListener("output", (e: MessageEvent) => {
      if (e.data) setRewrittenResume(e.data);
    });

    const checkStatus = () => {
      if (closed || controller.signal.aborted || fetchPending) return;
      fetchPending = true;
      fetchGeneration(generationId)
        .then((gen) => {
          if (closed || controller.signal.aborted) return;
          if (gen.status === "completed") {
            hydrate(gen);
            setConnectionRetrying(false);
            clearBackoff();
            es.close();
          } else if (gen.status === "failed") {
            setFatalError(gen.error_message || "Generation failed.");
            setConnectionRetrying(false);
            clearBackoff();
            es.close();
          }
        })
        .catch(() => null)
        .finally(() => {
          fetchPending = false;
        });
    };

    const scheduleBackoffPoll = () => {
      if (closed || controller.signal.aborted || backoffTimer) return;
      const jitter = Math.random() * 500;
      const delay = Math.min(backoffMs + jitter, BACKOFF_MAX_MS);
      backoffTimer = setTimeout(() => {
        backoffTimer = null;
        checkStatus();
        backoffMs = Math.min(backoffMs * 2, BACKOFF_MAX_MS);
        if (!closed && !controller.signal.aborted) scheduleBackoffPoll();
      }, delay);
    };

    es.onerror = () => {
      if (closed || controller.signal.aborted) return;
      setConnectionRetrying(true);
      checkStatus();
      scheduleBackoffPoll();
    };

    controller.signal.addEventListener("abort", () => {
      closed = true;
      clearBackoff();
      es.close();
    });

    return () => {
      closed = true;
      controller.abort();
      clearBackoff();
      es.close();
    };
  }, [generationId, done]);

  // PDF blob fetch
  useEffect(() => {
    if (stateId !== generationId || !done || !rewrittenResume) return;
    let active = true;
    let url: string | null = null;
    fetch(getDownloadUrl(generationId), { credentials: "include" })
      .then((res) => {
        if (!res.ok) throw new Error("Preview fetch failed");
        return res.blob();
      })
      .then((blob) => {
        if (!active) return;
        url = URL.createObjectURL(blob);
        setPdfBlobUrl(url);
      })
      .catch(() => { if (active) { setPdfBlobUrl(null); setPdfUnavailable(true); } });

    return () => {
      active = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [done, rewrittenResume, generationId, stateId]);

  return {
    steps: stateId === generationId ? steps : INITIAL_STEPS,
    done: stateId === generationId && done,
    atsScore: stateId === generationId ? atsScore : null,
    rewrittenResume: stateId === generationId ? rewrittenResume : null,
    pdfBlobUrl: stateId === generationId ? pdfBlobUrl : null,
    pdfUnavailable: stateId === generationId && pdfUnavailable,
    fatalError: stateId === generationId ? fatalError : null,
    setFatalError,
    connectionRetrying: stateId === generationId && connectionRetrying,
    jobDescription: stateId === generationId ? jobDescription : null,
    setJobDescription,
    generationTitle: stateId === generationId ? generationTitle : null,
    setGenerationTitle,
    iterations: stateId === generationId ? iterations : [],
    exitReason: stateId === generationId ? exitReason : null,
    atsScores: stateId === generationId ? (iterations.length ? iterations.map((item) => item.score) : atsScores) : [],
    currentThreshold: stateId === generationId ? currentThreshold : null,
  };
}
