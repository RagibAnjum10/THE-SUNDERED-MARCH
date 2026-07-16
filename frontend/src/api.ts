// API client: auth, game state, and the SSE turn stream.

const BASE = "";

let token: string | null = localStorage.getItem("dm_token");

export function setToken(t: string | null) {
  token = t;
  if (t) localStorage.setItem("dm_token", t);
  else localStorage.removeItem("dm_token");
}

export function hasToken(): boolean {
  return !!token;
}

async function req(path: string, options: RequestInit = {}): Promise<any> {
  const res = await fetch(BASE + path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.headers || {}),
    },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(body.detail || `HTTP ${res.status}`);
  }
  return res.json();
}

export const api = {
  register: (email: string, password: string) =>
    req("/api/auth/register", { method: "POST", body: JSON.stringify({ email, password }) }),
  login: (email: string, password: string) =>
    req("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  campaigns: () => req("/api/campaigns"),
  createCampaign: (name: string) =>
    req("/api/campaigns", { method: "POST", body: JSON.stringify({ name }) }),
  creationOptions: () => req("/api/meta/creation-options"),
  createCharacter: (cid: string, body: object) =>
    req(`/api/campaigns/${cid}/character`, { method: "POST", body: JSON.stringify(body) }),
  state: (cid: string) => req(`/api/campaigns/${cid}/state`),
  log: (cid: string) => req(`/api/campaigns/${cid}/log`),
  cost: (cid: string) => req(`/api/campaigns/${cid}/cost`),
};

export type TurnEvent = { event: string; data: any };

// POST + parse the SSE stream manually (EventSource can't POST).
export async function streamTurn(
  cid: string,
  text: string,
  onEvent: (e: TurnEvent) => void,
): Promise<void> {
  const res = await fetch(`${BASE}/api/campaigns/${cid}/turn`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({ text }),
  });
  if (!res.ok || !res.body) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(body.detail || `HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const frame = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      let event = "message";
      let data = "";
      for (const line of frame.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7).trim();
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (data) {
        try {
          onEvent({ event, data: JSON.parse(data) });
        } catch {
          onEvent({ event, data: {} });
        }
      } else if (event) {
        onEvent({ event, data: {} });
      }
    }
  }
}
