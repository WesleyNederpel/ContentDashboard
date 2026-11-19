export class ApiError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ApiError';
  }
}

const UNREACHABLE = 'De app is niet bereikbaar.';

/**
 * Most API answers are JSON, but the Origin gate and some 404/405s answer text/plain.
 * A body that is not JSON becomes `{ error: text }` (or `null` when empty), so callers can
 * always read `data.error` without a try/catch.
 */
async function readBody(res: Response): Promise<unknown> {
  const text = await res.text();
  if (text === '') return null;
  try {
    return JSON.parse(text);
  } catch {
    return { error: text };
  }
}

function errorText(data: unknown, status: number): string {
  if (typeof data === 'object' && data !== null) {
    const e = (data as { error?: unknown }).error;
    if (typeof e === 'string' && e !== '') return e;
  }
  return `Er ging iets mis (${status}).`;
}

/** GET a JSON endpoint. Throws ApiError when the app is unreachable or answers a non-2xx status. */
export async function getJson<T>(path: string, fetchImpl: typeof fetch = fetch): Promise<T> {
  let res: Response;
  try {
    res = await fetchImpl(path, { headers: { accept: 'application/json' } });
  } catch {
    throw new ApiError(UNREACHABLE);
  }
  const data = await readBody(res).catch(() => null);
  if (!res.ok) throw new ApiError(errorText(data, res.status));
  return data as T;
}

/**
 * PUT/POST/DELETE JSON. Non-2xx answers do not throw: the caller gets `{ status, data }` (validation
 * errors come back as `{ errors }`). Only a network failure throws ApiError.
 */
export async function sendJson<T>(
  method: 'PUT' | 'POST' | 'DELETE',
  path: string,
  body?: unknown,
  fetchImpl: typeof fetch = fetch,
): Promise<{ status: number; data: T }> {
  const headers: Record<string, string> = { accept: 'application/json' };
  const init: RequestInit = { method, headers };
  if (body !== undefined) {
    headers['content-type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let res: Response;
  try {
    res = await fetchImpl(path, init);
  } catch {
    throw new ApiError(UNREACHABLE);
  }
  const data = (await readBody(res).catch(() => null)) as T;
  return { status: res.status, data };
}
