import { useCallback, useEffect, useRef, useState } from "react";
import { api, hasToken, setToken, streamTurn, TurnEvent } from "./api";

type Msg = {
  kind: "player" | "dm" | "system";
  text: string;
  citations?: string[];
  tools?: { tool: string; ok: boolean }[];
};

export default function App() {
  const [authed, setAuthed] = useState(hasToken());
  const [campaignId, setCampaignId] = useState<string | null>(
    localStorage.getItem("dm_campaign"),
  );
  const [sheet, setSheet] = useState<any>(null);

  if (!authed) return <Auth onDone={() => setAuthed(true)} />;
  if (!campaignId)
    return (
      <Setup
        onReady={(cid) => {
          localStorage.setItem("dm_campaign", cid);
          setCampaignId(cid);
        }}
        onLogout={() => {
          setToken(null);
          setAuthed(false);
        }}
      />
    );
  return (
    <Game
      campaignId={campaignId}
      sheet={sheet}
      setSheet={setSheet}
      onExit={() => {
        localStorage.removeItem("dm_campaign");
        setCampaignId(null);
      }}
    />
  );
}

/* ---------------------------------------------------------------- auth */
function Auth({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mode, setMode] = useState<"login" | "register">("login");
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    try {
      const fn = mode === "login" ? api.login : api.register;
      const res = await fn(email, password);
      setToken(res.token);
      onDone();
    } catch (err: any) {
      setError(err.message);
    }
  }

  return (
    <div className="app">
      <form className="center-card" onSubmit={submit}>
        <h1>The Sundered March</h1>
        <div className="sub">An AI Dungeon Master. The model narrates; the code decides.</div>
        {error && <div className="error">{error}</div>}
        <label>Email</label>
        <input value={email} onChange={(e) => setEmail(e.target.value)} type="email" required />
        <label>Password (8+ characters)</label>
        <input
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          type="password"
          minLength={8}
          required
        />
        <button type="submit">{mode === "login" ? "Enter the March" : "Create account"}</button>{" "}
        <button
          type="button"
          className="linkish"
          onClick={() => setMode(mode === "login" ? "register" : "login")}
        >
          {mode === "login" ? "New here? Register" : "Have an account? Log in"}
        </button>
      </form>
    </div>
  );
}

/* --------------------------------------------------------------- setup */
function Setup({ onReady, onLogout }: { onReady: (cid: string) => void; onLogout: () => void }) {
  const [campaigns, setCampaigns] = useState<any[]>([]);
  const [options, setOptions] = useState<any>(null);
  const [name, setName] = useState("");
  const [charName, setCharName] = useState("");
  const [race, setRace] = useState("human");
  const [cls, setCls] = useState("fighter");
  const [origin, setOrigin] = useState("ledger_debtor");
  const [error, setError] = useState("");
  const [stage, setStage] = useState<"pick" | "character">("pick");
  const [cid, setCid] = useState("");

  useEffect(() => {
    api.campaigns().then(setCampaigns).catch(() => onLogout());
    api.creationOptions().then(setOptions).catch(() => {});
  }, []);

  async function createCampaign(e: React.FormEvent) {
    e.preventDefault();
    try {
      const c = await api.createCampaign(name || "The Widening");
      setCid(c.id);
      setStage("character");
    } catch (err: any) {
      setError(err.message);
    }
  }

  async function resumeCampaign(id: string) {
    try {
      await api.state(id); // throws 409 if no character yet
      onReady(id);
    } catch {
      setCid(id);
      setStage("character");
    }
  }

  async function createCharacter(e: React.FormEvent) {
    e.preventDefault();
    try {
      await api.createCharacter(cid, {
        name: charName,
        race,
        char_class: cls,
        origin,
      });
      onReady(cid);
    } catch (err: any) {
      setError(err.message);
    }
  }

  if (stage === "character" && options)
    return (
      <div className="app">
        <form className="center-card" onSubmit={createCharacter}>
          <h1>Who walks the March?</h1>
          <div className="sub">Stats are rolled by the rules engine — not by vibes.</div>
          {error && <div className="error">{error}</div>}
          <label>Name</label>
          <input value={charName} onChange={(e) => setCharName(e.target.value)} required />
          <label>Race</label>
          <select value={race} onChange={(e) => setRace(e.target.value)}>
            {options.races.map((r: string) => (
              <option key={r}>{r}</option>
            ))}
          </select>
          <label>Class</label>
          <select value={cls} onChange={(e) => setCls(e.target.value)}>
            {options.classes.map((c: string) => (
              <option key={c}>{c}</option>
            ))}
          </select>
          <label>Origin</label>
          {options.origins.map((o: any) => (
            <div
              key={o.slug}
              className={"origin-pick" + (origin === o.slug ? " sel" : "")}
              onClick={() => setOrigin(o.slug)}
            >
              <div className="name">{o.slug.replace(/_/g, " ")}</div>
              <div className="hook">{o.hook}</div>
            </div>
          ))}
          <button type="submit">Begin</button>
        </form>
      </div>
    );

  return (
    <div className="app">
      <form className="center-card" onSubmit={createCampaign}>
        <h1>Campaigns</h1>
        <div className="sub">Resume a campaign or found a new one.</div>
        {error && <div className="error">{error}</div>}
        {campaigns.map((c) => (
          <div key={c.id} className="origin-pick" onClick={() => resumeCampaign(c.id)}>
            <div className="name">{c.name}</div>
            <div className="hook">{c.created_at?.slice(0, 10)}</div>
          </div>
        ))}
        <label>New campaign name</label>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="The Widening" />
        <button type="submit">Found campaign</button>{" "}
        <button type="button" className="linkish" onClick={onLogout}>
          Log out
        </button>
      </form>
    </div>
  );
}

/* ---------------------------------------------------------------- game */
function Game({
  campaignId,
  sheet,
  setSheet,
  onExit,
}: {
  campaignId: string;
  sheet: any;
  setSheet: (s: any) => void;
  onExit: () => void;
}) {
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [cost, setCost] = useState<any>(null);
  const chatRef = useRef<HTMLDivElement>(null);

  const refresh = useCallback(() => {
    api.state(campaignId).then(setSheet).catch(() => {});
    api.cost(campaignId).then(setCost).catch(() => {});
  }, [campaignId]);

  useEffect(() => {
    refresh();
    api
      .log(campaignId)
      .then((log) =>
        setMessages(
          log.map((e: any) => ({
            kind: e.kind === "player_action" ? "player" : "dm",
            text: e.text,
            citations: e.citations,
          })),
        ),
      )
      .catch(() => {});
  }, [campaignId]);

  useEffect(() => {
    chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, busy]);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    const text = input.trim();
    if (!text || busy) return;
    setInput("");
    setBusy(true);
    setMessages((m) => [...m, { kind: "player", text }]);
    const tools: { tool: string; ok: boolean }[] = [];
    try {
      await streamTurn(campaignId, text, (ev: TurnEvent) => {
        if (ev.event === "tool_result") {
          tools.push({ tool: ev.data.tool, ok: ev.data.result?.ok !== false });
          setMessages((m) => {
            const copy = [...m];
            const last = copy[copy.length - 1];
            if (last?.kind === "system") copy.pop();
            return [
              ...copy,
              {
                kind: "system",
                text: "",
                tools: [...tools],
              },
            ];
          });
        } else if (ev.event === "narration") {
          setMessages((m) => [
            ...m.filter((x) => x.kind !== "system" || x.tools === undefined),
            { kind: "dm", text: ev.data.text, citations: ev.data.citations, tools: [...tools] },
          ]);
        } else if (ev.event === "state") {
          setSheet(ev.data);
        } else if (ev.event === "budget_exceeded") {
          setMessages((m) => [
            ...m,
            {
              kind: "system",
              text: `Session budget exhausted ($${ev.data.spent?.toFixed(2)} of $${ev.data.budget?.toFixed(2)}).`,
            },
          ]);
        } else if (ev.event === "error") {
          setMessages((m) => [...m, { kind: "system", text: ev.data.message }]);
        }
      });
    } catch (err: any) {
      setMessages((m) => [...m, { kind: "system", text: err.message }]);
    } finally {
      setBusy(false);
      api.cost(campaignId).then(setCost).catch(() => {});
    }
  }

  const ch = sheet?.character;
  return (
    <div className="app">
      <div className="main">
        <div className="topbar">
          <span className="title">THE SUNDERED MARCH</span>
          <span>
            {ch && (
              <span style={{ color: "var(--text-dim)", marginRight: 16, fontSize: 13 }}>
                {ch.location?.name}
              </span>
            )}
            <button className="linkish" onClick={onExit}>
              campaigns
            </button>
          </span>
        </div>
        <div className="chat" ref={chatRef}>
          {messages.map((m, i) => (
            <div key={i} className={`msg ${m.kind}`}>
              {m.tools && m.tools.length > 0 && (
                <div>
                  {m.tools.map((t, j) => (
                    <span key={j} className={"toolchip" + (t.ok ? "" : " fail")}>
                      {t.ok ? "⚙" : "✕"} {t.tool}
                    </span>
                  ))}
                </div>
              )}
              {m.text}
              {m.citations && m.citations.length > 0 && (
                <div className="citations">
                  {m.citations.map((c, j) => (
                    <span key={j}>{c}</span>
                  ))}
                </div>
              )}
            </div>
          ))}
          {busy && <div className="typing">The DM considers…</div>}
        </div>
        <form className="composer" onSubmit={send}>
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={busy ? "…" : "What do you do?"}
            disabled={busy || !ch?.alive}
          />
          <button disabled={busy || !input.trim()}>Act</button>
        </form>
      </div>
      <div className="sidebar">
        {ch && (
          <>
            <h3>{ch.name}</h3>
            <div className="statrow">
              <span className="k">
                {ch.race} {ch.char_class}, level {ch.level}
              </span>
              <span>{ch.xp} XP</span>
            </div>
            <div className="hpbar">
              <div style={{ width: `${(100 * ch.hp) / ch.max_hp}%` }} />
            </div>
            <div className="statrow">
              <span className="k">HP</span>
              <span>
                {ch.hp}/{ch.max_hp}
              </span>
            </div>
            <div className="statrow">
              <span className="k">AC</span>
              <span>{ch.armor_class}</span>
            </div>
            <div className="statrow">
              <span className="k">Gold</span>
              <span>{ch.gold}</span>
            </div>
            <div className="abilities">
              {Object.entries(ch.abilities || {}).map(([k, v]) => (
                <div key={k} className="ability">
                  <div className="label">{k.toUpperCase()}</div>
                  <div className="val">{v as number}</div>
                </div>
              ))}
            </div>

            <h3>Inventory</h3>
            <ul className="inv">
              {sheet.inventory.map((i: any, idx: number) => (
                <li key={idx}>
                  {i.name} {i.quantity > 1 ? `×${i.quantity}` : ""}
                </li>
              ))}
              {sheet.inventory.length === 0 && <li style={{ color: "var(--text-dim)" }}>empty</li>}
            </ul>

            <h3>Quests</h3>
            {sheet.quests.map((q: any) => (
              <div key={q.slug} className={`quest ${q.status}`}>
                <div className="title">{q.title}</div>
                <div className="desc">{q.description}</div>
              </div>
            ))}

            <h3>Companions</h3>
            <ul className="party">
              {sheet.companions.map((n: any) => (
                <li key={n.slug}>
                  {n.name} {n.in_party ? "• in party" : `• ${n.location}`}{" "}
                  <span className="rel">({n.relationship})</span>
                </li>
              ))}
            </ul>

            {cost && (
              <>
                <h3>Session cost</h3>
                <div className="costmeter">
                  ${cost.spent_usd.toFixed(3)}
                  {cost.budget_usd > 0 && <> of ${cost.budget_usd.toFixed(2)}</>} ·{" "}
                  {cost.llm_calls} calls
                  {cost.budget_usd > 0 && (
                    <div className="bar">
                      <div
                        style={{
                          width: `${Math.min(100, (100 * cost.spent_usd) / cost.budget_usd)}%`,
                        }}
                      />
                    </div>
                  )}
                  {cost.by_model.map((m: any) => (
                    <div key={m.model} className="statrow">
                      <span className="k">{m.model}</span>
                      <span>
                        {m.calls} · ${m.usd.toFixed(3)}
                      </span>
                    </div>
                  ))}
                </div>
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}
