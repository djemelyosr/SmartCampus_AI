import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import AdminShell from "../../components/AdminShell";
import Icon from "../../components/Icon";
import { api, ApiError, type AssistantState, type SourceRow, type Stats } from "../../lib/api";
import { fmtDayMonth } from "../../lib/dates";

const LEVEL: Record<string, string> = { licence: "Licence", prepa: "Prépa", ingenierie: "Ingénierie", other: "Autre" };
const KINDS = ["Frais", "Modalités de paiement", "Conditions d’admission"];

/** The assistant's knowledge base = the catalogue and its official information (GET /api/admin/sources), plus live agent supervision. */
export default function Rag() {
  const [rows, setRows] = useState<SourceRow[] | null>(null);
  const [asOf, setAsOf] = useState("");
  const [ai, setAi] = useState<AssistantState | null>(null);
  const [stats, setStats] = useState<Stats | null>(null);
  const [q, setQ] = useState("");
  const [inst, setInst] = useState("");
  const [err, setErr] = useState("");

  useEffect(() => {
    api.sources().then((r) => { setRows(r.programs); setAsOf(r.as_of); }).catch((e) => setErr(e instanceof ApiError ? e.message : "Le serveur est injoignable."));
    api.assistantState().then(setAi).catch(() => setAi(null));
    api.stats().then(setStats).catch(() => setStats(null));
  }, []);
  const list = useMemo(() => (rows ?? []).filter((r) => r.name.toLowerCase().includes(q.toLowerCase()) && (!inst || r.institution === inst)), [rows, q, inst]);
  const official = (r: SourceRow) => KINDS.reduce((s, k) => s + (r.items[k]?.official ?? 0), 0);
  const incomplete = (rows ?? []).filter((r) => r.active && (!r.has_description || official(r) === 0));
  const totalOfficial = (rows ?? []).reduce((s, r) => s + official(r), 0);
  const orientationActs = ai?.top_actions.filter(([a]) => ["shortlist", "compare", "recommend"].some((k) => a.includes(k))).reduce((s, [, n]) => s + n, 0) ?? 0;
  const AGENTS: [string, string, string][] = [
    ["Orientation", "Profil & recommandations", `${orientationActs} réponse(s) d’orientation · ${ai?.usage.handoffs ?? 0} relais`],
    ["Admission", "Pré-inscription & QCM", `${stats?.totals.pending ?? 0} dossier(s) en attente`],
    ["Suivi", "Rendez-vous & notifications", `${stats?.totals.interviews ?? 0} entretien(s) planifié(s) ou réalisé(s)`],
  ];

  return (
    <AdminShell title="La confiance se configure" sub={`Sources officielles, agents et règles de fonctionnement · État au ${asOf ? fmtDayMonth(asOf) : "…"}`}
      action={<Link className="b" to="/admin/journal">Journal d’activité <Icon name="ur" size={13} /></Link>}>
      <div className="grid g3" style={{ gap: 14 }}>
        <div className="stat"><span className="l">Formations sources</span><span className="v">{rows?.filter((r) => r.active).length ?? "…"}</span><small className="small" style={{ fontSize: 12 }}>{rows?.length ?? 0} au catalogue · {totalOfficial} informations officielles valides</small></div>
        <div className="stat"><span className="l">Réponses de l’assistant</span><span className="v">{ai?.usage.messages ?? "…"}</span><small className="small" style={{ fontSize: 12 }}>{ai ? `${ai.usage.with_sources} avec source · ${ai.usage.handoffs} relais humains` : ""}</small></div>
        <div className="stat"><span className="l">Sources à compléter</span><span className="v">{incomplete.length}</span><small style={{ fontSize: 12, color: incomplete.length ? "#8d6417" : "var(--muted3)" }}>{incomplete.length ? "Sans description ou sans information officielle" : "Rien à compléter"}</small></div>
      </div>
      {err && <p className="errbox" role="alert">{err}</p>}

      <div className="panel" style={{ gap: 12 }}>
        <div className="rowb" style={{ alignItems: "flex-start" }}>
          <div><h2 style={{ fontSize: 17 }}>Base de connaissances · Sources officielles</h2><span className="small" style={{ fontSize: 12 }}>L’assistant répond à partir du catalogue et des informations publiées et valides aujourd’hui. Les dossiers candidats ne sont jamais des sources.</span></div>
          <Link className="b dark" style={{ borderRadius: 8, background: "var(--blue2)", borderColor: "var(--blue2)" }} to="/admin/formations">Gérer le catalogue <Icon name="plus" size={14} color="#fff" /></Link>
        </div>
        <div className="rowg" style={{ gap: 10, flexWrap: "nowrap" }}>
          <label className="search" style={{ height: 38 }}><Icon name="search" size={15} color="var(--muted3)" /><input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Rechercher une formation…" aria-label="Rechercher une formation" /></label>
          <select className="sel" value={inst} onChange={(e) => setInst(e.target.value)} aria-label="Établissement"><option value="">Tous les établissements</option><option value="IIT">IIT</option><option value="ISB">ISB</option></select>
        </div>
        <div className="row-tbl head" style={{ gridTemplateColumns: "2.2fr .7fr 1fr 1fr 1fr" }}><span>Formation</span><span>Établissement</span>{KINDS.map((k) => <span key={k}>{k}</span>)}</div>
        {rows === null && !err && <p className="small">Chargement…</p>}
        {list.map((r) => (
          <div className="row-tbl" key={r.id} style={{ gridTemplateColumns: "2.2fr .7fr 1fr 1fr 1fr", opacity: r.active ? 1 : 0.55 }}>
            <div className="rowg" style={{ gap: 10, flexWrap: "nowrap" }}><Icon name="file" size={16} color="var(--blue2)" /><div className="kvx"><b style={{ fontSize: 13 }}>{r.name}</b><small>{LEVEL[r.level] ?? r.level}{r.active ? "" : " · inactive (exclue des réponses)"}{r.has_description ? "" : " · description manquante"}</small></div></div>
            <span>{r.institution}</span>
            {KINDS.map((k) => {
              const it = r.items[k] ?? { total: 0, official: 0, draft: 0, expired: 0 };
              return <span key={k}><span className="chip2" style={it.official ? { background: "var(--panel)", color: "var(--blue2)" } : { background: "#fff4de", color: "#8d6417" }}>{it.official ? `${it.official} officielle(s)` : "Aucune officielle"}</span>{(it.draft || it.expired) ? <small className="small" style={{ display: "block", fontSize: 11 }}>{it.draft ? `${it.draft} brouillon(s) ` : ""}{it.expired ? `${it.expired} expirée(s)` : ""}</small> : null}</span>;
            })}
          </div>
        ))}
        {rows && list.length === 0 && <p className="p-muted">Aucune formation ne correspond à la recherche.</p>}
        {incomplete.length > 0 && <div className="warnbox" style={{ borderRadius: 6 }}><Icon name="shield" size={15} color="#8d6417" />{incomplete.length} formation(s) sans information officielle : l’assistant indique alors qu’il n’a pas d’information validée et propose un conseiller.</div>}
      </div>

      <div className="panel" style={{ gap: 12 }}>
        <h2 style={{ fontSize: 17 }}>Supervision des agents</h2>
        <div className="grid g3" style={{ gap: 14 }}>
          {AGENTS.map(([n, d, r]) => (
            <div key={n} className="prev" style={{ borderRadius: 8 }}>
              <div className="rowb"><Icon name="bot" size={16} color="var(--muted3)" /><span className="chip2 hl" style={{ fontSize: 11 }}>Actif</span></div>
              <b>{n}</b><span style={{ fontSize: 12 }}>{d}</span><span style={{ fontSize: 12, color: "var(--ink2)" }}>{r}</span>
              <Link to="/admin/journal" style={{ fontSize: 12.5, fontWeight: 600, color: "var(--navy)" }}>Inspecter l’activité →</Link>
            </div>
          ))}
        </div>
        <hr className="hr" />
        <div className="rowb"><span style={{ fontSize: 12.5, color: "var(--ink2)" }}><Icon name="shield" size={14} /> Validation humaine obligatoire avant toute décision d’admission. Règle active pour tous les agents.</span><span className="chip2 hl line" style={{ fontSize: 11 }}>Règle verrouillée</span></div>
      </div>
    </AdminShell>
  );
}
