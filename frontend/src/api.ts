// Thin API client. The token lives in sessionStorage (cleared when the tab closes), never in code or URLs.
export const TOKEN_KEY = 'tp_token';

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public details?: Record<string, unknown>,
  ) {
    super(message);
  }
}

export const getToken = (): string | null => sessionStorage.getItem(TOKEN_KEY);
export const setToken = (t: string) => sessionStorage.setItem(TOKEN_KEY, t);
export const clearToken = () => sessionStorage.removeItem(TOKEN_KEY);

type Query = Record<string, string | number | undefined | null>;

export function buildQuery(q?: Query): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q ?? {})) {
    if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : '';
}

async function request(method: string, path: string, body?: unknown, query?: Query, tokenOverride?: string): Promise<Response> {
  // The marker header lets the API serve this dashboard without a token while the mode is TEST (see TP_OPEN_TEST_MODE).
  const headers: Record<string, string> = { 'X-TP-Client': 'dashboard' };
  const token = tokenOverride ?? getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const res = await fetch(`${path}${buildQuery(query)}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let data: Record<string, unknown> = {};
    try {
      data = await res.json();
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, String(data.error ?? `request failed (${res.status})`), data);
  }
  return res;
}

export const api = {
  get: async <T>(path: string, query?: Query): Promise<T> => (await request('GET', path, undefined, query)).json() as Promise<T>,
  post: async <T>(path: string, body?: unknown, token?: string): Promise<T> =>
    (await request('POST', path, body ?? {}, undefined, token)).json() as Promise<T>,
  put: async <T>(path: string, body: unknown): Promise<T> => (await request('PUT', path, body)).json() as Promise<T>,
  /** Download a file (needs the Authorization header, so a plain link would not work). */
  download: async (path: string, query: Query, filename: string): Promise<void> => {
    const res = await request('GET', path, undefined, query);
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  },
};

export type Role = 'viewer' | 'operator' | 'admin';
export const roleRank: Record<Role, number> = { viewer: 1, operator: 2, admin: 3 };
export const canAct = (role: Role | null, needed: Role) => role !== null && roleRank[role] >= roleRank[needed];
