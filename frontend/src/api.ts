import type { AnalysisResult } from "./types";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

export async function analyzeArticle(
  inputType: "url" | "text",
  content: string
): Promise<AnalysisResult> {
  const response = await fetch(`${API_BASE_URL}/analyze`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      input_type: inputType,
      content,
    }),
  });

  if (!response.ok) {
    let message = "Failed to analyze article.";

    try {
      const errorData = await response.json();
      if (typeof errorData.detail === "string") {
        message = errorData.detail;
      } else if (Array.isArray(errorData.detail) && errorData.detail[0]?.msg) {
        // FastAPI validation errors (422) come back as a list of {msg, loc, ...}.
        message = errorData.detail[0].msg;
      }
    } catch {
      // Ignore JSON parsing errors for non-JSON error responses.
    }

    throw new Error(message);
  }

  return response.json();
}