import { useEffect, useState } from "react";
import Icon from "./Icon";
import { api, ApiError, type AgentConfig, type AgentEntry } from "../lib/api";
import { fmtStamp } from "../lib/dates";

type Draft = { sources: Record<string, boolean>; tools: Record<string, boolean> };
const onOff = (xs: AgentEntry[]) => Object.fromEntries(xs.map((x) => [x.key, x.enabled]));
const draftOf = (c: AgentConfig): Draft => ({ sources: onOff(c.sources), tools: onOff(c.tools) });
/** Only what changed is sent: two people editing different switches do not undo each other. */
const changes = (xs: AgentEntry[], d: Record<string, boolean>) => Object.fromEntries(xs.filter((x) => d[x.key] !== x.enabled).map((x) => [x.key, d[x.key]!]));
const reason = (e: unknown) => (e instanceof ApiError ? e.message : "Le serveur est injoignable.");

function Line({ entry, on, warn, onFlip }: { entry: AgentEntry; on: boolean; warn?: string; onFlip: () => void }) {
  return (
    <div className="rowb" style={{ flexWrap: "nowrap", alignItems: "flex-start", padding: "12px 0", borderBottom: "1px solid #eef3f8" }}>
      <div className="kvx">
        <span className="rowg" style={{ gap: 8 }}>
          <b style={{ fontSize: 13.5 }}>{entry.label}</b>
          {entry.requires_confirmation && <span className="chip2 amber" style={{ fontSize: 11 }}>Confirmation du candidat</span>}
          {entry.locked && <span className="chip2 hl line" style={{ fontSize: 11 }}>Toujours actif</span>}
        </span>
        <small>{entry.description}</small>
        {warn && <small style={{ color: "#8d6417" }}>{warn}</small>}
      </div>
      <button type="button" role="switch" aria-checked={on} aria-label={entry.label} disabled={entry.locked} className={`tog ${on ? "on" : ""}`}
        style={entry.locked ? { opacity: 0.45, cursor: "not-allowed" } : undefined} onClick={onFlip}><i /></button>
    </div>
  );
}

/** Sources and tools the assistant may use, per institution (GET/PATCH /api/agent/config). A head only receives their own institution. */
export default function AgentToolsManager() {
  const [configs, setConfigs] = useState<AgentConfig[] | null>(null);
  const [inst, setInst] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.agentConfigs().then((cs) => {
      setConfigs(cs);
      if (cs[0]) { setInst(cs[0].institution); setDraft(draftOf(cs[0])); }
    }).catch((e) => setErr(reason(e)));
  }, []);

  const cfg = configs?.find((c) => c.institution === inst);
  if (!configs || !cfg || !draft) return err ? <p className="errbox" role="alert">{err}</p> : <p className="small">Chargement…</p>;

  const diff = { sources: changes(cfg.sources, draft.sources), tools: changes(cfg.tools, draft.tools) };
  const count = Object.keys(diff.sources).length + Object.keys(diff.tools).length;
  const flip = (part: keyof Draft, key: string) => { setMsg(""); setDraft({ ...draft, [part]: { ...draft[part], [key]: !draft[part][key] } }); };
  const useless = (t: AgentEntry) => {
    const needs = t.requires_one_of ?? [];
    return draft.tools[t.key] && needs.length > 0 && !needs.some((s) => draft.sources[s])
      ? `Sans effet : activez au moins une source parmi ${cfg.sources.filter((s) => needs.includes(s.key)).map((s) => s.label).join(", ")}.` : undefined;
  };

  function choose(i: string) {
    setInst(i); setMsg(""); setErr("");
    setDraft(draftOf(configs!.find((c) => c.institution === i)!));
  }
  async function save() {
    setBusy(true); setErr(""); setMsg("");
    try {
      const saved = await api.saveAgentConfig(inst, diff);
      setConfigs(configs!.map((c) => (c.institution === saved.institution ? saved : c)));
      setDraft(draftOf(saved));
      setMsg("Enregistré. L’assistant en tient compte dès le prochain message.");
    } catch (e) { setErr(reason(e)); } finally { setBusy(false); }
  }

  return (
    <div className="col" style={{ gap: 18 }}>
      <div className="rowb">
        <div className="rowg" style={{ gap: 10 }}>
          {configs.length > 1 && (
            <select className="sel" value={inst} disabled={busy || count > 0} title={count > 0 ? "Enregistrez ou annulez d’abord vos modifications" : undefined}
              onChange={(e) => choose(e.target.value)} aria-label="Établissement">
              {configs.map((c) => <option key={c.institution}>{c.institution}</option>)}
            </select>
          )}
          <span className="small" style={{ fontSize: 12 }}>{cfg.updated_at ? `Modifié le ${fmtStamp(cfg.updated_at)}${cfg.updated_by ? ` par ${cfg.updated_by}` : ""}` : "Réglages d’origine"}</span>
        </div>
        <div className="rowg" style={{ gap: 10 }}>
          {count > 0 && <button className="b" disabled={busy} onClick={() => setDraft(draftOf(cfg))}>Annuler</button>}
          <button className="b gold" disabled={busy || count === 0} onClick={save}>{count > 1 ? `Enregistrer ${count} modifications` : "Enregistrer"} <Icon name="save" size={14} /></button>
        </div>
      </div>
      {msg && <p className="okbox" role="status">{msg}</p>}
      {err && <p className="errbox" role="alert">{err}</p>}

      <div className="layout">
        <div className="panel" style={{ flex: "1 1 420px", gap: 4 }}>
          <h2 style={{ fontSize: 17 }}>Sources consultables</h2>
          <span className="small" style={{ fontSize: 12 }}>Une source désactivée n’est plus jamais citée par l’assistant.</span>
          {cfg.sources.map((s) => <Line key={s.key} entry={s} on={!!draft.sources[s.key]} onFlip={() => flip("sources", s.key)} />)}
        </div>
        <div className="panel" style={{ flex: "1 1 420px", gap: 4 }}>
          <h2 style={{ fontSize: 17 }}>Outils autorisés</h2>
          <span className="small" style={{ fontSize: 12 }}>Si un outil est désactivé, l’assistant le dit et propose un conseiller.</span>
          {cfg.tools.map((t) => <Line key={t.key} entry={t} on={!!draft.tools[t.key]} warn={useless(t)} onFlip={() => flip("tools", t.key)} />)}
        </div>
      </div>
      <div className="notice" style={{ borderRadius: 8 }}><Icon name="shield" size={15} color="var(--blue2)" /><span style={{ fontSize: 13, color: "var(--ink2)" }}>L’assistant ne décide jamais d’une admission. Toute opération qui modifie des données demande la confirmation explicite du candidat.</span></div>
    </div>
  );
}
