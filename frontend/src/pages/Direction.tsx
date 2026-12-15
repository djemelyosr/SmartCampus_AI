import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import Icon from "../components/Icon";
import { api, ApiError, type Stats } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fr, pct, RANGES, sinceDays } from "../lib/ranges";

type Totals = Stats["totals"];
const COLS = ["#f6e7b8", "#f6e7b8", "#78aecb", "#126f9f", "#00518c"];

/** Direction dashboard: aggregates only (no identifiable candidate), live from GET /api/stats/overview. */
export default function Direction() {
  const { user } = useAuth();
  const canOpen = user?.role === "admin"; // candidate files are for the academic team; direction only sees aggregates
  const [inst, setInst] = useState("IIT & ISB");
  const [range, setRange] = useState(RANGES[0]![0]);
  const [cmp, setCmp] = useState(true);
  const [live, setLive] = useState<Stats | null>(null);
  const [prev, setPrev] = useState<Totals | null>(null);
  const [err, setErr] = useState("");
  const days = RANGES.find(([l]) => l === range)?.[1] ?? null;
  const instQ = inst === "IIT & ISB" ? undefined : inst;

  useEffect(() => {
    setErr("");
    api.stats(instQ, sinceDays(days)).then(setLive).catch((e) => setErr(e instanceof ApiError ? e.message : "Le serveur est injoignable."));
    if (days !== null && cmp) {
      // previous period = [2N days ago, N days ago[ = stats since 2N − stats since N
      Promise.all([api.stats(instQ, sinceDays(2 * days)), api.stats(instQ, sinceDays(days))]).then(([a, b]) => {
        const out = {} as Totals;
        (Object.keys(a.totals) as (keyof Totals)[]).forEach((k) => { out[k] = Math.max(0, a.totals[k] - b.totals[k]); });
        setPrev(out);
      }).catch(() => setPrev(null));
    } else setPrev(null);
  }, [instQ, days, cmp]);

  const delta = (k: keyof Totals): string => {
    if (!live) return "—";
    if (!cmp || days === null || !prev) return days === null ? "Campagne complète" : `${days} derniers jours`;
    const d = live.totals[k] - prev[k];
    return `${d >= 0 ? "+" : ""}${fr(d)} vs période précédente`;
  };
  const funnel = useMemo(() => {
    if (!live) return [];
    const base = live.funnel[0]?.value || 1;
    return live.funnel.map((f, i) => ({ label: f.label, value: f.value, share: `${pct(Math.round((1000 * f.value) / base) / 10)} de la cohorte`, col: COLS[i] ?? "#00518c" }));
  }, [live]);
  const compare = useMemo(() => {
    const b = live?.by_institution;
    if (!b) return [];
    const row = (l: string, k: keyof Totals, isPct = false): [string, string, string] => [l, ...(["IIT", "ISB"] as const).map((i) => (isPct ? pct(b[i][k]) : fr(b[i][k])))] as [string, string, string];
    return [row("Conversations", "conversations"), row("Pré-inscriptions", "preinscriptions"), row("Entretiens", "interviews"), row("Inscriptions", "enrollments"), row("Conversion finale", "conversion", true)];
  }, [live]);

  if (err) return <p className="ws errbox" role="alert">{err}</p>;
  if (!live) return <p className="ws small">Chargement des indicateurs…</p>;
  const t = live.totals;
  const max = funnel[0]?.value || 1;
  const prog = live.programs;
  const pmax = Math.max(...prog.map((p) => p.interest), 1);
  const notInterviewed = Math.max(0, t.preinscriptions - t.interviews);
  const KPIS: [string, string, string, Parameters<typeof Icon>[0]["name"], string][] = [
    ["Conversations initiées", fr(t.conversations), delta("conversations"), "msg", ""],
    ["Pré-inscriptions", fr(t.preinscriptions), delta("preinscriptions"), "folder", ""],
    ["Conversion en inscription", pct(t.conversion), cmp && prev ? `${t.conversion - prev.conversion >= 0 ? "+" : ""}${String(Math.round((t.conversion - prev.conversion) * 10) / 10).replace(".", ",")} pts` : "inscriptions / conversations", "trend", ""],
    ["Dossiers en attente", fr(t.pending), "à suivre par l’équipe", "clock", "warn"],
  ];

  return (
    <div className="ws" style={{ gap: 18 }}>
      <div className="rowb" style={{ alignItems: "flex-start" }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Une vue d’ensemble, des actions ciblées</h1>
          <p className="p-muted" style={{ margin: "6px 0 0", fontSize: 13, color: "var(--muted3)" }}>{live.scope} · {range} · Données agrégées en direct</p>
        </div>
        <button className="b" onClick={() => window.print()}>Exporter le rapport <Icon name="ur" size={13} /></button>
      </div>
      <div className="rowb">
        <div className="rowg" style={{ gap: 8 }}>
          <select className="sel" value={inst} onChange={(e) => setInst(e.target.value)} aria-label="Établissement">{["IIT & ISB", "IIT", "ISB"].map((o) => <option key={o}>{o}</option>)}</select>
          <select className="sel" value={range} onChange={(e) => setRange(e.target.value)} aria-label="Période">{RANGES.map(([l]) => <option key={l}>{l}</option>)}</select>
        </div>
        <button className={`chip2 ${cmp ? "hl" : ""} line`} style={{ border: "1px solid var(--line)" }} disabled={days === null} title={days === null ? "Choisissez une période pour comparer" : undefined} onClick={() => setCmp(!cmp)}>Comparaison : période précédente</button>
      </div>

      <div className="grid g4" style={{ gap: 14 }}>
        {KPIS.map(([l, v, d, ic, tone]) => (
          <div className="stat" key={l}>
            <div className="rowb"><span className="l">{l}</span><Icon name={ic} size={15} color="var(--muted3)" /></div>
            <span className="v">{v}</span>
            <div><span className={`chip2 ${tone ? "warn" : "hl"}`} style={tone ? { background: "#fff4de", color: "#8d6417" } : { background: "var(--panel)" }}>{d}</span></div>
          </div>
        ))}
      </div>

      <div className="layout">
        <div className="panel" style={{ flex: "1 1 560px", gap: 12 }}>
          <h2 style={{ fontSize: 17 }}>Du premier échange à l’inscription</h2>
          <span className="small" style={{ fontSize: 12 }}>Effectifs par étape · {live.scope}</span>
          <div className="rowg" style={{ gap: 14, flexWrap: "nowrap" }}>{funnel.map((f) => <b key={f.label} style={{ flex: 1, fontSize: 22, color: "var(--ink2)", fontWeight: 600 }}>{fr(f.value)}</b>)}</div>
          <div className="bars">{funnel.map((f) => <div className="c" key={f.label}><i style={{ height: `${(f.value / max) * 100}%`, background: f.col }} title={`${f.label} : ${f.value}`} /></div>)}</div>
          <div className="rowg" style={{ gap: 14, flexWrap: "nowrap", alignItems: "flex-start" }}>{funnel.map((f) => <div key={f.label} style={{ flex: 1, fontSize: 11 }}><b style={{ display: "block", fontSize: 12, color: "var(--ink2)" }}>{f.label}</b><span style={{ color: "var(--muted3)" }}>{f.share}</span></div>)}</div>
          {notInterviewed > 0 && <p className="small" style={{ fontSize: 12 }}><Icon name="shield" size={13} /> Point d’attention : {fr(notInterviewed)} pré-inscrit(s) n’ont pas encore d’entretien.</p>}
        </div>
        {compare.length > 0 && (
          <div className="panel" style={{ flex: "0 1 460px", gap: 8 }}>
            <h2 style={{ fontSize: 17 }}>IIT / ISB</h2>
            <span className="small" style={{ fontSize: 12 }}>Comparer les dynamiques, pas les candidats</span>
            <div className="row-tbl head" style={{ gridTemplateColumns: "1.4fr 1fr 1fr" }}><span>Indicateur</span><b style={{ color: "var(--blue2)" }}>IIT</b><b style={{ color: "var(--blue2)" }}>ISB</b></div>
            {compare.map(([n, a, b]) => <div className="row-tbl" key={n} style={{ gridTemplateColumns: "1.4fr 1fr 1fr", fontSize: 13 }}><span>{n}</span><b style={{ color: "var(--blue2)" }}>{a}</b><b style={{ color: "var(--blue2)" }}>{b}</b></div>)}
          </div>
        )}
      </div>

      <div className="layout">
        <div className="panel" style={{ flex: "0 1 380px", gap: 12 }}>
          <h2 style={{ fontSize: 17 }}>Les parcours les plus demandés</h2>
          <span className="small" style={{ fontSize: 12 }}>Préférences exprimées · Ne vaut pas affectation</span>
          {prog.map((p) => <div className="col" key={`${p.institution}-${p.name}`} style={{ gap: 6 }}><div className="rowb" style={{ fontSize: 12.5 }}><span>{p.institution} · {p.name}</span><b>{p.interest}</b></div><div className="hbar"><i style={{ width: `${(p.interest / pmax) * 100}%` }} /></div></div>)}
          {prog.length === 0 && <p className="p-muted">Aucune formation active.</p>}
        </div>
        <div className="panel" style={{ flex: "1 1 520px", gap: 8 }}>
          <h2 style={{ fontSize: 17 }}>Dossiers en attente d’action</h2>
          <div className="row-tbl head" style={{ gridTemplateColumns: "1fr 1.2fr 1.2fr" }}><span>Candidat</span><span>Étape</span><span>Action attendue</span></div>
          {live.pending.map((p, i) => <div className="row-tbl" key={i} style={{ gridTemplateColumns: "1fr 1.2fr 1.2fr" }}><b style={{ fontSize: 13 }}>{p.candidate}</b><span style={{ fontSize: 12.5, color: "var(--muted3)" }}>{p.institution} · {p.step}</span>{canOpen ? <Link to="/equipe/examen" style={{ color: "var(--blue2)", fontWeight: 600, fontSize: 12.5 }}>{p.action} →</Link> : <span title="Action pour l’équipe habilitée" style={{ color: "var(--blue2)", fontWeight: 600, fontSize: 12.5 }}>{p.action}</span>}</div>)}
          {live.pending.length === 0 && <p className="p-muted">Aucun dossier en attente.</p>}
          <div className="notice" style={{ borderRadius: 8, justifyContent: "space-between", alignItems: "center" }}><span style={{ fontSize: 12.5, color: "var(--ink2)" }}><Icon name="bot" size={14} /> Agents IA · {live.agents.sourced_pct === null ? "—" : `${live.agents.sourced_pct} %`} de réponses avec source · {live.agents.handoffs} relais humains · {fr(live.agents.messages)} réponses</span>{canOpen && <Link to="/admin/journal" className="chip2 hl" style={{ background: "#fff" }}>Voir le détail</Link>}</div>
        </div>
      </div>
    </div>
  );
}
