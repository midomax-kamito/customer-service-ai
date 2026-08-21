/**
 * The single door out of the SPA.
 *
 * Three jobs, none of which any component should repeat:
 *
 *  1. Always send the session cookie (`credentials: "include"`).
 *  2. Turn a 401 into a redirect to the login screen. A session expires while a
 *     tab is open far more often than anyone plans for, and the alternative is a
 *     page of empty tables with no explanation.
 *  3. Normalise the backend's `{error: {code, message}}` envelope into a thrown
 *     `ApiError`, so every screen renders errors the same way and the Vietnamese
 *     message the server wrote is the one the operator reads.
 *
 * Field-level validation errors (422) keep their `details`, which is what lets
 * the config form highlight the offending field instead of showing one banner.
 */

export type FieldError = { path: string; message: string };

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string = "error",
    readonly details: FieldError[] = [],
  ) {
    super(message);
  }
}

export const LOGIN_PATH = "/admin/login";

function isLoginRequest(path: string): boolean {
  return path.includes("/auth/login");
}

/**
 * Flatten Pydantic's error list into `{path, message}`.
 *
 * The backend passes `exc.errors()` through untouched, so `loc` is a tuple like
 * `["body", "payload", "rag", "kb_top_k"]`. Joining it with dots gives the same
 * dotted path the config form uses for its field ids, which is what lets the
 * error land on the offending input instead of in a banner.
 */
function toFieldErrors(payload: unknown): FieldError[] {
  const raw = (payload as { error?: { details?: unknown } })?.error?.details;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((entry) => {
      const location = (entry as { loc?: unknown }).loc;
      const parts = Array.isArray(location) ? location.map(String) : [];
      // `body` / `payload` are transport wrappers, not part of the config tree.
      const path = parts.filter((part) => part !== "body" && part !== "payload").join(".");
      return { path, message: String((entry as { msg?: unknown }).msg ?? "") };
    })
    .filter((entry) => entry.path);
}

async function toApiError(response: Response): Promise<ApiError> {
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    /* an empty or non-JSON body is still an error we must report */
  }

  const envelope = (body as { error?: { code?: string; message?: string } })?.error;
  return new ApiError(
    envelope?.message || `Yêu cầu thất bại (${response.status})`,
    response.status,
    envelope?.code || "error",
    toFieldErrors(body),
  );
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...init,
    // The admin API authenticates with an httpOnly cookie; the SPA never sees
    // or stores a token, so there is nothing for an XSS to steal.
    credentials: "include",
    headers: {
      ...(init.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(init.headers ?? {}),
    },
  });

  if (response.status === 401 && !isLoginRequest(path)) {
    window.location.assign(LOGIN_PATH);
    throw new ApiError("Phiên đăng nhập đã hết hạn", 401, "unauthorized");
  }
  if (!response.ok) throw await toApiError(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** Query string builder that drops empty values instead of sending `?q=`. */
export function query(params: Record<string, string | number | boolean | null | undefined>) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
  put: <T>(path: string, body: unknown) =>
    request<T>(path, { method: "PUT", body: JSON.stringify(body) }),
  del: <T>(path: string) => request<T>(path, { method: "DELETE" }),
  upload: <T>(path: string, form: FormData) => request<T>(path, { method: "POST", body: form }),
};
