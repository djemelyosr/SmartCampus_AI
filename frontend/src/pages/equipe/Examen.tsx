import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { api, ApiError, type InterviewDetail, type InterviewItem } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { fmtDayLong, fmtDayMonth, fmtTime } from "../../lib/dates";

const TABS = ["Synthèse du dossier", "Conversation", "Documents", "Historique"] as const;
const LEVEL: Record<string, string> = { licence: "Licence", prepa: "Préparatoire", ingenierie: "Ingénierie", other: "Autre" };
const DOC_STATUS: Record<string, string> = { a_verifier: "à vérifier", conforme: "conforme", refuse: "refusé" };
const errText = (e: unknown) => (e instanceof ApiError ? e.message : "Le serveur est injoignable.");
const ini = (n: string) => n.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
const chipStyle = (tone: string): React.CSSProperties => (tone === "warn" ? { background: "#fff4de", color: "#8d6417" } : tone === "ok" ? {} : { background: "#eef4f9" });

/** Files to review (team): list, synthesis, conversation, documents, history and the head's validation — all from the API. */
export default function Examen() {
  const { user } = useAuth();
  const canInterview = user?.role === "interviewer" || user?.role === "admin";
  const isHead = user?.role === "iit_head" || user?.role === "isb_head";
  const [params, setParams] = useSearchParams();
  const [list, setList] = useState<InterviewItem[] | null>(null);
  const [d, setD] = useState<InterviewDetail | null>(null);
  const [q, setQ] = useState("");
  const [inst, setInst] = useState("");
  const [tab, setTab] = useState<(typeof TABS)[number]>("Synthèse du dossier");
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const loadList = useCallback(() => { api.interviewCandidates().then(setList).catch((e) => { setList([]); setErr(errText(e)); }); }, []);
  useEffect(loadList, [loadList]);
  const filtered = useMemo(() => (list ?? []).filter((c) => `${c.name} ${c.reference} ${c.program}`.toLowerCase().includes(q.toLowerCase()) && (!inst || c.institution === inst)), [list, q, inst]);
  const sel = Number(params.get("id")) || filtered[0]?.id;
  const load = useCallback((id: number) => { api.interviewCandidate(id).then((x) => { setD(x); setNote(x.decision_detail.note ?? ""); }).catch((e) => { setD(null); setErr(errText(e)); }); }, []);
  useEffect(() => { if (sel) load(sel); else setD(null); }, [sel, load]);
  const toGo = (list ?? []).filter((x) => x.decision !== "validated").length;

  async function decide(decision: "validated" | "adjusted") {
    if (!d) return;
    setBusy(true); setMsg(""); setErr("");
    try {
      const x = await api.decide(d.id, { decision, note: note || undefined });
      setD(x); loadList();
      setMsg(decision === "validated" ? "Orientation validée. Cela ne confirme pas l’admission." : "Ajustement demandé : le candidat en est informé dans son espace.");
    } catch (e) { setErr(errText(e)); }
    finally { setBusy(false); }
  }
  async function requestTranscript() {
    if (!d) return;
    setBusy(true); setErr("");
    try { await api.requestDocument(d.id, { kind: "Relevé de notes" }); setMsg("Relevé de notes demandé : visible dans l’espace du candidat."); load(d.id); loadList(); }
    catch (e) { setErr(errText(e)); }
    finally { setBusy(false); }
  }

  const c = (d?.constraints ?? {}) as Record<string, string>;
  const res = d?.qcm_result;

  return (
    <div className="ws" style={{ gap: 18 }}>
      <div className="rowb">
        <div>
          <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Des données au dialogue</h1>
          <p className="p-muted" style={{ margin: "6px 0 0", fontSize: 14, color: "var(--muted3)" }}>Étudiez le dossier, préparez l’entretien et gardez la main sur l’orientation.</p>
        </div>
        <button className="b" onClick={() => window.print()}>Exporter le dossier <Icon name="ur" size={14} /></button>
      </div>

      <div className="layout">
        <aside className="side" style={{ width: 232 }}>
          <label className="search" style={{ height: 40 }}><Icon name="search" size={15} color="var(--muted3)" /><input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Rechercher un candidat" aria-label="Rechercher un candidat" /></label>
          <div className="rowg" style={{ gap: 6 }}>
            <span className="chip2 hl line">À traiter · {toGo}</span>
            {!isHead && (
              <select className="chip2 line" aria-label="Établissement" value={inst} onChange={(e) => setInst(e.target.value)} style={{ cursor: "pointer" }}>
                <option value="">IIT + ISB</option><option value="IIT">IIT</option><option value="ISB">ISB</option>
              </select>
            )}
          </div>
          {list === null && <p className="small">Chargement…</p>}
          {filtered.map((x) => (
            <button key={x.id} className={`cand ${x.id === sel ? "on" : ""}`} onClick={() => { setParams({ id: String(x.id) }); setTab("Synthèse du dossier"); setMsg(""); }}>
              <span className="ini">{ini(x.name)}</span>
              <span><b>{x.name}</b><small>{x.institution} · {x.program}</small><span className={`chip2 ${x.tone === "ok" ? "hl" : ""}`} style={{ fontSize: 11, padding: "3px 8px", ...chipStyle(x.tone) }}>{x.stage}</span></span>
            </button>
          ))}
          <p className="small" style={{ fontSize: 11.5 }}>{filtered.length} de {list?.length ?? 0} dossiers · Les plus récents d’abord</p>
        </aside>

        {!d ? <div className="main"><p className="p-muted">{list && !list.length ? "Aucun dossier à examiner pour le moment." : err || "Sélectionnez un dossier."}</p></div> : (
          <div className="main" style={{ gap: 14 }}>
            <div className="panel" style={{ gap: 12 }}>
              <div className="rowb">
                <div><h2 style={{ fontSize: 20, color: "var(--navy)" }}>{d.name}</h2><span className="small" style={{ fontSize: 12 }}>{d.reference}{c.city ? ` · ${c.city}` : ""}{d.created_at ? ` · Créé le ${fmtDayMonth(d.created_at)}` : ""} · {d.program}, {d.institution}</span></div>
                <span className="chip2 warn" style={d.decision_detail.decision === "validated" ? { background: "#e3f4ea", color: "#1b6b3a" } : { background: "#fff4de", color: "#8d6417" }}>
                  {d.decision_detail.decision === "validated" ? "Orientation validée" : d.decision_detail.decision === "adjusted" ? "Orientation à ajuster" : "Validation humaine en attente"}</span>
              </div>
              <div className="tabs2" role="tablist">{TABS.map((t) => <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} style={{ border: 0, background: "none", padding: "4px 8px" }} onClick={() => setTab(t)}>{t === "Documents" ? `Documents (${d.documents.length})` : t}</button>)}</div>
              {tab === "Synthèse du dossier" && (
                <div className="grid g3" style={{ gap: 12 }}>
                  <div className="kvx"><small>Niveau déclaré</small><b>{d.school_level ?? "Non renseigné"}{c.bac ? ` · Bac ${c.bac.toLowerCase()}` : ""}</b></div>
                  <div className="kvx"><small>Moyenne déclarée</small><b>{c.moyenne ? `${c.moyenne} · non vérifiée` : "—"}</b></div>
                  <div className="kvx"><small>Projet</small><b>{d.career_goal ?? "Non renseigné"}</b></div>
                </div>
              )}
              {tab === "Conversation" && (
                <div className="col" style={{ gap: 8, maxHeight: 320, overflow: "auto" }}>
                  {d.conversation.length === 0 && <p className="p-muted" style={{ fontSize: 13 }}>Aucun échange avec l’assistant.</p>}
                  {d.conversation.map((m, i) => <div key={i} className={m.role === "user" ? "conv-me" : "conv-bot"}><small>{m.role === "user" ? d.name : "SmartCampus AI"}{m.at ? ` · ${fmtDayMonth(m.at)} ${fmtTime(m.at)}` : ""}</small><span style={{ whiteSpace: "pre-wrap" }}>{m.content}</span></div>)}
                </div>
              )}
              {tab === "Documents" && (
                <div className="col" style={{ gap: 6 }}>
                  {d.documents.length === 0 && <p className="p-muted" style={{ fontSize: 13 }}>Aucun document déposé.</p>}
                  {d.documents.map((x) => <div key={x.id} className="rowb" style={{ fontSize: 13 }}><span>{x.kind} · {x.filename} · {DOC_STATUS[x.status] ?? x.status}</span><button className="lnk" onClick={() => api.openDocument(x.id).catch((e) => setErr(errText(e)))}>Consulter</button></div>)}
                  {d.requested_documents.map((r) => <small key={r.at} className="small">Demandé : {r.kind} · {r.fulfilled_at ? "reçu" : "en attente"}</small>)}
                </div>
              )}
              {tab === "Historique" && (
                <div className="col" style={{ gap: 6 }}>
                  {d.history.length === 0 && <p className="p-muted" style={{ fontSize: 13 }}>Aucun événement.</p>}
                  {[...d.history].reverse().map((h, i) => <div key={i} className="rowb" style={{ fontSize: 12.5 }}><span>{h.summary}<small className="small"> · {h.actor}</small></span><small className="small">{fmtDayMonth(h.at)} · {fmtTime(h.at)}</small></div>)}
                </div>
              )}
            </div>

            <div className="grid g2" style={{ gap: 14, alignItems: "stretch" }}>
              <div className="panel" style={{ gap: 12 }}>
                <h2>Orientation proposée par l’IA</h2>
                <div><span className="chip2 hl">Préférence candidat · {LEVEL[d.level] ?? d.level} {d.institution}</span></div>
                <p className="p-body" style={{ color: "var(--ink2)", fontSize: 13 }}>{d.summary}</p>
                <p className="small" style={{ fontSize: 12 }}>{d.recommendation.shortlist.length ? `Pistes discutées : ${d.recommendation.shortlist.join(", ")}.` : "Aucune autre piste discutée avec l’assistant."}</p>
                <p className="small" style={{ fontSize: 11.5 }}>Suggestion non décisionnelle · Sources à contrôler.</p>
              </div>
              <div className="panel" style={{ gap: 10 }}>
                <div className="rowb"><h2>{res ? `QCM · Terminé${d.qcm_finished_at ? ` le ${fmtDayMonth(d.qcm_finished_at)}` : ""}` : "QCM"}</h2></div>
                {res ? (
                  <>
                    <div className="rowb"><b style={{ fontSize: 28, color: "var(--ink2)" }}>{res.good} / {res.total}</b><span className="chip2 hl">Repère pédagogique</span></div>
                    {res.by_section.map((s) => <div key={s.section} className="col" style={{ gap: 6 }}><div className="rowb" style={{ fontSize: 12.5 }}><span>{s.section}</span><span>{s.good} / {s.total}</span></div><div className="hbar"><i style={{ width: `${s.pct}%` }} /></div></div>)}
                    <p className="small" style={{ fontSize: 11.5 }}>Ne vaut pas admission.</p>
                  </>
                ) : <p className="p-muted" style={{ fontSize: 12.5 }}>QCM non terminé.</p>}
              </div>
            </div>

            <div className="panel" style={{ gap: 12 }}>
              <h2>{d.appointment ? `Préparer l’entretien du ${fmtDayLong(d.appointment.scheduled_at)} · ${fmtTime(d.appointment.scheduled_at)}` : "Entretien non planifié"}</h2>
              <div className="grid g2" style={{ gap: 14 }}>
                <div className="kvx"><b style={{ fontSize: 12.5 }}>Synthèse des échanges</b><span style={{ fontSize: 12.5, color: "var(--muted3)" }}>{d.summary}</span></div>
                <div className="kvx"><b style={{ fontSize: 12.5 }}>Points à approfondir</b><span style={{ fontSize: 12.5, color: "var(--muted3)" }}>{d.points.join(" ")}</span></div>
              </div>
              {d.interview.outcome && <p className="small">Compte rendu transmis{d.interview.reported_by ? ` par ${d.interview.reported_by}` : ""} : {d.interview.outcome_note || d.interview.outcome}</p>}
              <div className="rowg" style={{ gap: 10 }}>
                {canInterview && <Link className="b" style={{ fontSize: 12.5, borderRadius: 8 }} to={`/equipe/entretien?id=${d.id}`}>{d.appointment ? "Ouvrir le rendez-vous" : "Ouvrir le dossier d’entretien"}</Link>}
                {!d.appointment && <Link className="b" style={{ fontSize: 12.5, borderRadius: 8 }} to="/equipe/planning">Planifier l’entretien</Link>}
                <button className="b" style={{ fontSize: 12.5, borderRadius: 8 }} disabled={busy} onClick={requestTranscript}>Demander le relevé de notes</button>
                {canInterview && <Link className="b" style={{ fontSize: 12.5, borderRadius: 8 }} to={`/equipe/entretien?id=${d.id}`}>Saisir le compte rendu</Link>}
              </div>
            </div>

            {isHead || user?.role === "admin" ? (
              <div className="panel tint" style={{ borderRadius: 12, gap: 10 }}>
                <h2 style={{ fontSize: 14 }}><Icon name="shield" size={14} /> Votre appréciation pédagogique</h2>
                <input className="sel" style={{ width: "100%" }} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Ajouter un avis motivé avant validation ou ajustement…" aria-label="Appréciation pédagogique" />
                <div className="rowb">
                  <span className="small" style={{ fontSize: 11.5 }}>{d.decision_detail.at ? `Dernière décision : ${fmtDayMonth(d.decision_detail.at)} par ${d.decision_detail.by}. ` : ""}Valider l’orientation ne confirme pas l’admission.</span>
                  <div className="rowg" style={{ gap: 10 }}>
                    <button className="b" style={{ fontSize: 12.5, borderRadius: 8 }} disabled={busy || !note.trim()} title={!note.trim() ? "Expliquez l’ajustement" : undefined} onClick={() => decide("adjusted")}>Ajuster la proposition</button>
                    <button className="b dark" style={{ fontSize: 12.5, borderRadius: 8 }} disabled={busy} onClick={() => decide("validated")}>Valider l’orientation <Icon name="check" size={13} color="#fff" /></button>
                  </div>
                </div>
              </div>
            ) : <p className="small" style={{ fontSize: 11.5 }}>La validation de l’orientation revient au responsable académique de l’établissement.</p>}
            {msg && <p className="okbox" role="status">{msg}</p>}
            {err && <p className="errbox" role="alert">{err}</p>}
          </div>
        )}
      </div>
    </div>
  );
}
