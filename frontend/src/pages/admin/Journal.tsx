import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import AdminShell from "../../components/AdminShell";
import Icon from "../../components/Icon";
import { api, ApiError, type AuditItem } from "../../lib/api";
import { fmtDayMonth, fmtStamp, fmtTime } from "../../lib/dates";

const CATS: [string, string][] = [["", "Tous"], ["dossier", "Dossiers"], ["agent", "Relais humains"], ["rights", "Droits & paramètres"], ["catalogue", "Catalogue"], ["account", "Connexions"]];
const CAT_LABEL: Record<string, string> = Object.fromEntries(CATS.filter(([k]) => k));
const PAGE = 25;
const TONE = (c: string): React.CSSProperties => (c === "agent" ? { background: "#fff4de", color: "#8d6417" } : { background: "var(--panel)", color: "var(--blue2)" });

/** Activity log (GET /api/admin/audit): every action of candidates, team, administrators and the assistant. */
export default function Journal() {
  const [cat, setCat] = useState("");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [inst, setInst] = useState("");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<{ total: number; counts: Record<string, number>; items: AuditItem[] } | null>(null);
  const [handoffs, setHandoffs] = useState<AuditItem[]>([]);
  const [sel, setSel] = useState<number | null>(null);
  const [err, setErr] = useState("");

  const load = useCallback(() => {
    api.audit({ category: cat || undefined, q: query || undefined, institution: inst || undefined, limit: PAGE, offset: page * PAGE })
      .then((d) => { setData(d); setSel((s) => (d.items.some((i) => i.id === s) ? s : d.items[0]?.id ?? null)); })
      .catch((e) => setErr(e instanceof ApiError ? e.message : "Le serveur est injoignable."));
  }, [cat, query, inst, page]);
  useEffect(load, [load]);
  useEffect(() => { api.audit({ category: "agent", limit: 5 }).then((d) => setHandoffs(d.items)).catch(() => setHandoffs([])); }, []);
  useEffect(() => { const t = setTimeout(() => { setQuery(q); setPage(0); }, 300); return () => clearTimeout(t); }, [q]);

  const cur = data?.items.find((i) => i.id === sel) ?? null;
  const counts = data?.counts ?? {};
  const all = Object.values(counts).reduce((a, b) => a + b, 0);
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE));

  return (
    <AdminShell title="Chaque action garde une trace" sub="Événements et relais IIT / ISB · Heure de Tunis (UTC+1) · Journal en direct"
      action={<button className="b" onClick={() => window.print()}>Exporter la sélection <Icon name="download" size={13} /></button>}>
      <div className="grid g3" style={{ gap: 14 }}>
        <div className="stat"><span className="l">Relais humains</span><span className="v">{counts.agent ?? 0}</span><small className="small" style={{ fontSize: 12 }}>Demandes de conseiller via l’assistant</small></div>
        <div className="stat"><span className="l">Actions sur les dossiers</span><span className="v">{counts.dossier ?? 0}</span><small className="small" style={{ fontSize: 12 }}>Pré-inscriptions, QCM, entretiens, pièces</small></div>
        <div className="stat"><span className="l">Droits & catalogue</span><span className="v">{(counts.rights ?? 0) + (counts.catalogue ?? 0)}</span><small className="small" style={{ fontSize: 12 }}>Comptes, paramètres, publications</small></div>
      </div>

      <div className="rowg" style={{ gap: 10, flexWrap: "nowrap" }}>
        <label className="search" style={{ height: 38 }}><Icon name="search" size={15} color="var(--muted3)" /><input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Rechercher un dossier, acteur ou action…" aria-label="Rechercher dans le journal" /></label>
        <select className="sel" value={inst} onChange={(e) => { setInst(e.target.value); setPage(0); }} aria-label="Établissement"><option value="">IIT & ISB</option><option value="IIT">IIT</option><option value="ISB">ISB</option></select>
      </div>
      <div className="tabs2">{CATS.map(([k, l]) => <button key={k} className={cat === k ? "on" : ""} style={{ border: 0, background: "none", color: cat === k ? "var(--blue2)" : "var(--muted3)", fontWeight: cat === k ? 600 : 400 }} onClick={() => { setCat(k); setPage(0); }}>{l} · {k ? counts[k] ?? 0 : all}</button>)}</div>
      {err && <p className="errbox" role="alert">{err}</p>}

      <div className="layout">
        <div className="main" style={{ gap: 14 }}>
          <div className="panel" style={{ padding: 0, gap: 0 }}>
            <div className="rowb" style={{ padding: "10px 16px", fontSize: 11.5, color: "var(--muted3)", borderBottom: "1px solid var(--line)" }}><span>Horodatage, action et acteur</span><span>Catégorie</span></div>
            {data?.items.map((e) => (
              <button key={e.id} onClick={() => setSel(e.id)} style={{ textAlign: "left", background: e.id === sel ? "var(--panel)" : "#fff", border: 0, borderBottom: "1px solid #eef3f8", padding: "14px 16px", display: "flex", justifyContent: "space-between", gap: 10 }}>
                <span className="kvx" style={{ gap: 4 }}><small style={{ fontSize: 11 }}>{fmtDayMonth(e.at)} · {fmtTime(e.at)} · UTC+1</small><b style={{ fontSize: 14 }}>{e.summary}</b><small>{e.actor}</small></span>
                <span className="chip2" style={{ alignSelf: "flex-start", fontSize: 11, ...TONE(e.category) }}>{CAT_LABEL[e.category] ?? e.category}</span>
              </button>
            ))}
            {data && data.items.length === 0 && <p className="p-muted" style={{ padding: 16 }}>Aucun événement.</p>}
            {!data && !err && <p className="small" style={{ padding: 16 }}>Chargement…</p>}
            <div className="rowb" style={{ padding: "10px 16px", fontSize: 11.5, color: "var(--muted3)" }}>
              <span>{data?.total ?? 0} événements · Page {page + 1} sur {pages}</span>
              <span className="rowg" style={{ gap: 6 }}>
                <button className="lnk" disabled={page === 0} onClick={() => setPage(page - 1)} aria-label="Page précédente">‹</button>
                <button className="lnk" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)} aria-label="Page suivante">›</button>
              </span>
            </div>
          </div>
          <div className="panel" style={{ gap: 10 }}>
            <h2 style={{ fontSize: 15 }}>Relais humains récents</h2>
            {handoffs.length === 0 && <p className="p-muted" style={{ fontSize: 12.5 }}>Aucune demande de relais pour le moment.</p>}
            {handoffs.map((h) => (
              <div key={h.id} className="rowb" style={{ fontSize: 12.5, borderBottom: "1px solid var(--line)", paddingBottom: 6 }}>
                <span className="rowg" style={{ gap: 8 }}><Icon name="users" size={14} color="var(--blue2)" />{h.summary}</span>
                <span className="rowg" style={{ gap: 8 }}><small className="small">{fmtDayMonth(h.at)} · {fmtTime(h.at)}</small>{h.pre_registration_id && <Link className="lnk" to={`/equipe/examen?id=${h.pre_registration_id}`}>Ouvrir le dossier</Link>}</span>
              </div>
            ))}
          </div>
        </div>

        <aside className="side" style={{ width: 420, gap: 14 }}>
          {cur ? (
            <div className="panel" style={{ gap: 12 }}>
              <h2 style={{ fontSize: 17 }}>{cur.summary}</h2>
              <div><span className="chip2" style={{ fontSize: 11, ...TONE(cur.category) }}>{CAT_LABEL[cur.category] ?? cur.category}</span></div>
              <div className="kvx"><small style={{ fontSize: 11 }}>ÉVÉNEMENT</small><b style={{ fontSize: 13 }}>EVT-{String(cur.id).padStart(6, "0")} · {cur.action}</b></div>
              <div className="kvx"><small style={{ fontSize: 11 }}>ACTEUR</small><b style={{ fontSize: 13 }}>{cur.actor}</b></div>
              <div className="kvx"><small style={{ fontSize: 11 }}>HORODATAGE</small><b style={{ fontSize: 13 }}>{fmtStamp(cur.at)} (UTC+1)</b></div>
              <div className="grid g2" style={{ gap: 10 }}>
                <div className="kvx"><small style={{ fontSize: 11 }}>OBJET</small><b style={{ fontSize: 13 }}>{cur.target_type ? `${cur.target_type} #${cur.target_id}` : "—"}</b></div>
                <div className="kvx"><small style={{ fontSize: 11 }}>PÉRIMÈTRE</small><b style={{ fontSize: 13 }}>{cur.institution ?? "IIT / ISB"}</b></div>
              </div>
              {Object.keys(cur.detail).length > 0 && <p className="small" style={{ fontSize: 12 }}>{Object.entries(cur.detail).map(([k, v]) => `${k} : ${String(v)}`).join(" · ")}</p>}
              {cur.pre_registration_id && <div><Link className="b" style={{ fontSize: 12.5 }} to={`/equipe/examen?id=${cur.pre_registration_id}`}>Ouvrir le dossier <Icon name="ur" size={13} /></Link></div>}
            </div>
          ) : <div className="panel"><p className="p-muted">Sélectionnez un événement.</p></div>}
        </aside>
      </div>
      <div className="notice" style={{ borderRadius: 8 }}><Icon name="shield" size={15} color="var(--blue2)" /><span style={{ fontSize: 12.5, color: "var(--ink2)" }}>Les traces facilitent le contrôle et le relais humain. Elles ne constituent pas une décision d’admission. Les mots de passe et secrets ne sont jamais journalisés.</span></div>
    </AdminShell>
  );
}
