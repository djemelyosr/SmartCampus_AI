import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { api, ApiError, type InterviewDetail, type InterviewItem } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { fmtDayLong, fmtDayMonth, fmtTime } from "../../lib/dates";
import EvaluationIA from "./EvaluationIA";

const OUTCOMES: [string, string][] = [["favorable", "Avis favorable à l’étude"], ["other_orientation", "Autre orientation proposée"], ["document_requested", "Pièce complémentaire demandée"]];
const DOC_KINDS = ["Relevé de notes", "Pièce d’identité", "Attestation de réussite", "Autre document"];
const DOC_STATUS: Record<string, string> = { a_verifier: "À vérifier", conforme: "Conforme", refuse: "Refusé" };
const errText = (e: unknown) => (e instanceof ApiError ? e.message : "Le serveur est injoignable.");
const ini = (n: string) => n.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();

/** Interview file for the interviewer (and academic heads, read + document requests): everything comes from the API. */
export default function Entretien() {
  const { user } = useAuth();
  const isInterviewer = user?.role === "interviewer" || user?.role === "admin";
  const [params, setParams] = useSearchParams();
  const [list, setList] = useState<InterviewItem[] | null>(null);
  const [d, setD] = useState<InterviewDetail | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<boolean[]>([]);
  const [prep, setPrep] = useState("");
  const [cr, setCr] = useState("");
  const [dirty, setDirty] = useState(false);
  const [suite, setSuite] = useState(OUTCOMES[0]![0]);
  const [motif, setMotif] = useState("");
  const [read, setRead] = useState(false);
  const [reqKind, setReqKind] = useState(DOC_KINDS[0]!);
  const [reqNote, setReqNote] = useState("");

  useEffect(() => { api.interviewCandidates().then(setList).catch((e) => { setList([]); setErr(errText(e)); }); }, []);
  const withAppt = list?.find((x) => x.appointment);
  const curId = Number(params.get("id")) || withAppt?.id || list?.[0]?.id;

  const load = useCallback((id: number) => {
    api.interviewCandidate(id).then((x) => {
      setD(x); setPrep(x.interview.prep ?? ""); setCr(x.interview.report ?? ""); setDirty(false);
      setDone(x.points.map(() => false)); setSuite(x.interview.outcome ?? OUTCOMES[0]![0]); setMotif(x.interview.outcome_note ?? ""); setRead(false);
    }).catch((e) => { setD(null); setErr(errText(e)); });
  }, []);
  useEffect(() => { if (curId) load(curId); else setD(null); }, [curId, load]);
  // SA-80: refresh only the evaluation part, without touching the notes being typed
  const reload = useCallback(() => {
    if (curId) api.interviewCandidate(curId).then((x) => setD((old) => (old ? { ...old, ai_evaluation: x.ai_evaluation, history: x.history } : x))).catch(() => undefined);
  }, [curId]);

  async function run(fn: () => Promise<unknown>, ok: string) {
    setBusy(true); setMsg(""); setErr("");
    try { await fn(); setMsg(ok); if (curId) load(curId); } catch (e) { setErr(errText(e)); }
    finally { setBusy(false); }
  }

  if (list === null) return <p className="ws small">Chargement…</p>;
  if (!list.length) return (
    <div className="ws" style={{ gap: 16 }}>
      <h1 style={{ margin: 0, fontSize: 26, fontWeight: 600, color: "var(--navy)" }}>Un échange pour éclairer la suite</h1>
      <p className="p-muted">Aucun dossier de candidat pour le moment.{err && ` (${err})`}</p>
    </div>
  );
  if (!d) return <p className="ws small">{err || "Chargement du dossier…"}</p>;

  const a = d.appointment;
  const res = d.qcm_result;
  const c = d.constraints as Record<string, string>;
  const outcomeSent = !!d.interview.outcome;

  return (
    <div className="ws" style={{ gap: 16 }}>
      <div className="rowb">
        <div>
          <h1 style={{ margin: 0, fontSize: 26, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Un échange pour éclairer la suite</h1>
          <p className="p-muted" style={{ margin: "6px 0 0", fontSize: 12.5, color: "var(--muted3)" }}>Entretiens / {d.name}{a ? ` · ${fmtDayLong(a.scheduled_at)}` : ""} · Heure de Tunis (UTC+1)</p>
        </div>
        <div className="rowg" style={{ gap: 8 }}>
          <select className="sel" aria-label="Choisir un dossier" value={curId} onChange={(e) => setParams({ id: e.target.value })} style={{ maxWidth: 280 }}>
            {list.map((x) => <option key={x.id} value={x.id}>{x.name} · {x.reference} · {x.stage}</option>)}
          </select>
          <Link className="b" to="/equipe/planning">Retour au planning <Icon name="left" size={14} /></Link>
        </div>
      </div>

      <div className="panel" style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 16 }}>
        <div className="rowg" style={{ gap: 14, flexWrap: "nowrap" }}>
          <span className="avatar">{ini(d.name)}</span>
          <div className="kvx"><b style={{ fontSize: 20, fontWeight: 600 }}>{d.name}</b><small>{d.reference}{c.city ? ` · ${c.city}` : ""} · {d.program}, {d.institution}</small></div>
        </div>
        <div className="rowg" style={{ gap: 16 }}>
          {a ? <div className="kvx" style={{ textAlign: "right" }}><b>{fmtTime(a.scheduled_at)} · {a.mode}</b><small>{a.interviewer ? `Avec ${a.interviewer}` : "Conseiller à définir"} · {d.institution}</small></div>
            : <div className="kvx" style={{ textAlign: "right" }}><b>Aucun entretien planifié</b><small><Link to="/equipe/planning" style={{ color: "var(--blue2)" }}>Planifier depuis le planning</Link></small></div>}
          <span className={`chip2 ${d.tone === "ok" ? "hl" : ""} line`} style={d.tone === "warn" ? { background: "#fff4de", color: "#8d6417" } : undefined}>{d.stage}</span>
        </div>
      </div>

      <div className="layout">
        <div className="main" style={{ gap: 14 }}>
          <div className="panel" style={{ gap: 12 }}>
            <div className="rowb"><h2>Synthèse de la conversation</h2></div>
            <div className="rowb"><span className="chip2 hl line">Synthèse IA · À relire</span><Link to={`/equipe/examen?id=${d.id}`} className="lnk">Voir les échanges →</Link></div>
            <p className="p-body" style={{ fontSize: 13, color: "var(--ink2)" }}>{d.summary}</p>
            <div className="grid g3" style={{ gap: 12 }}>
              <div className="kvx"><small>NIVEAU DÉCLARÉ</small><b>{d.school_level ?? "Non renseigné"}{c.bac ? ` · Bac ${c.bac.toLowerCase()}` : ""}</b></div>
              <div className="kvx"><small>MOYENNE DÉCLARÉE</small><b>{c.moyenne ? `${c.moyenne} · non vérifiée` : "Non renseignée"}</b></div>
              <div className="kvx"><small>OBJECTIF</small><b>{d.career_goal ?? "Non renseigné"}</b></div>
            </div>
          </div>

          <div className="panel" style={{ gap: 12 }}>
            <div className="rowb"><h2>Entretien IA</h2>
              <span className={`chip2 ${d.ai_interview?.status === "completed" ? "ok" : "hl line"}`}>
                {!d.ai_interview ? "Pas encore passé" : d.ai_interview.status === "completed" ? `Terminé · ${d.ai_interview.total} questions` : `En cours · ${d.ai_interview.answered} / ${d.ai_interview.total}`}
              </span></div>
            {!d.ai_interview
              ? <p className="p-muted" style={{ fontSize: 12.5 }}>Le candidat n’a pas encore passé l’entretien écrit avec l’assistant (étape conseillée après le QCM).</p>
              : <>
                  {d.ai_interview.items.filter((it) => it.exchanges.length).map((it) => (
                    <div key={it.position} style={{ display: "flex", flexDirection: "column", gap: 4, borderTop: "1px solid var(--line)", paddingTop: 10 }}>
                      <div className="rowb"><b style={{ fontSize: 13, color: "var(--ink2)" }}>{it.position}. {it.question}</b>
                        <span className="small" style={{ fontSize: 11 }}>{it.difficulty} · {it.category.replace("_", " ")}{it.source === "ia" ? " · proposée par l’IA" : ""}</span></div>
                      {it.chosen_by && <small className="small" style={{ fontSize: 11, color: "var(--muted3)" }}>{it.chosen_by === "llm" ? `Choisie par l’agent : ${it.reason ?? ""}` : "Choisie par la règle de secours"}</small>}
                      {it.exchanges.map((x, j) => (
                        <div key={j} style={{ paddingLeft: x.kind === "relance" ? 16 : 0 }}>
                          {x.kind === "relance" && <small className="small" style={{ fontSize: 11 }}>Relance{x.followup_by === "llm" ? ` de l’agent${x.followup_reason ? ` (${x.followup_reason})` : ""}` : " automatique"} : {x.question}</small>}
                          <p className="p-body" style={{ margin: 0, fontSize: 13, color: "var(--ink2)", whiteSpace: "pre-wrap" }}>« {x.answer} »</p>
                        </div>
                      ))}
                      <small className="small" style={{ fontSize: 11, color: "var(--muted3)" }}>Attendu : {it.reference_answer}</small>
                    </div>
                  ))}
                  <p className="small" style={{ fontSize: 11 }}>{d.ai_interview.note}</p>
                </>}
          </div>

          <EvaluationIA preId={d.id} ev={d.ai_evaluation} interviewDone={d.ai_interview?.status === "completed"} onChanged={reload} />

          <div className="panel" style={{ gap: 12 }}>
            <h2>Recommandation et avis académique</h2>
            <div><span className="chip2" style={d.decision_detail.decision === "validated" ? { background: "#e3f4ea", color: "#1b6b3a" } : { background: "#fff4de", color: "#8d6417", border: "1px solid #f3c85b" }}>
              {d.decision_detail.decision === "validated" ? `Orientation validée par ${d.decision_detail.by}` : d.decision_detail.decision === "adjusted" ? "Orientation à ajuster" : "Validation humaine en attente"}</span></div>
            <b style={{ fontSize: 13 }}>Préférence candidat : {d.recommendation.chosen} · {d.institution}</b>
            <p className="p-muted" style={{ fontSize: 12.5 }}>{d.recommendation.shortlist.length ? `Pistes proposées par l’IA : ${d.recommendation.shortlist.join(", ")}.` : "Aucune autre piste n’a été proposée par l’IA."}</p>
            {d.decision_detail.note && <p className="small" style={{ fontSize: 12 }}>Avis du responsable : {d.decision_detail.note}</p>}
            <p className="small" style={{ fontSize: 11 }}>{d.disclaimer}</p>
          </div>

          <div className="panel" style={{ gap: 12 }}>
            <h2>Points à aborder pendant l’échange</h2>
            {d.points.map((p, i) => (
              <label key={p} className={`cbx ${done[i] ? "on" : ""}`} style={{ fontSize: 12.5, alignItems: "flex-start" }}>
                <input type="checkbox" checked={!!done[i]} onChange={() => setDone(done.map((x, j) => (j === i ? !x : x)))} /><i>{done[i] && <Icon name="check" size={12} color="#fff" />}</i>{p}
              </label>
            ))}
          </div>

          <div className="panel" style={{ gap: 12 }}>
            <div className="rowb"><div><h2>Notes d’entretien</h2><small className="small" style={{ fontSize: 11 }}>Notes internes · Équipe autorisée uniquement</small></div><span className="chip2 hl line">{dirty ? "Modifications non enregistrées" : d.interview.report || d.interview.prep ? "Enregistré" : "Vide"}</span></div>
            <label className="fld" style={{ fontSize: 12 }}>Préparation / observations<textarea rows={3} value={prep} onChange={(e) => { setPrep(e.target.value); setDirty(true); }} placeholder="Avant l’échange : points à clarifier, éléments du dossier à vérifier…" /></label>
            <label className="fld" style={{ fontSize: 12 }}>Compte rendu de l’entretien<textarea rows={4} value={cr} onChange={(e) => { setCr(e.target.value); setDirty(true); }} placeholder="Motivation, acquis, questions du candidat et points restant à vérifier…" /></label>
            <div><button className="b" style={{ fontSize: 12.5 }} disabled={busy || !dirty} onClick={() => run(() => api.saveInterviewNotes(d.id, { prep, report: cr }), "Notes enregistrées.")}>Enregistrer les notes <Icon name="save" size={14} /></button></div>
          </div>

          {d.history.length > 0 && (
            <div className="panel" style={{ gap: 8 }}>
              <h2>Historique du dossier</h2>
              {[...d.history].reverse().map((h, i) => <div key={i} className="rowb" style={{ fontSize: 12.5, borderBottom: "1px solid var(--line)", paddingBottom: 6 }}><span>{h.summary}<small className="small"> · {h.actor}</small></span><small className="small">{fmtDayMonth(h.at)} · {fmtTime(h.at)}</small></div>)}
            </div>
          )}
        </div>

        <aside className="side" style={{ width: 360, gap: 14 }}>
          <div className="panel" style={{ gap: 10 }}>
            <div className="rowb"><h2>{res ? `QCM · Terminé${d.qcm_finished_at ? ` le ${fmtDayMonth(d.qcm_finished_at)}` : ""}` : "QCM"}</h2></div>
            {res ? (
              <>
                <div className="rowb"><b style={{ fontSize: 28, color: "var(--ink2)" }}>{res.good} / {res.total}</b><span className="chip2 hl">Repère pédagogique</span></div>
                {res.by_section.map((s) => (
                  <div key={s.section} className="col" style={{ gap: 6 }}><div className="rowb" style={{ fontSize: 12.5 }}><span>{s.section}</span><span>{s.good} / {s.total}</span></div><div className="hbar"><i style={{ width: `${s.pct}%` }} /></div></div>
                ))}
                <p className="small" style={{ fontSize: 11 }}>Repère pédagogique · Ne vaut pas admission</p>
              </>
            ) : <p className="p-muted" style={{ fontSize: 12.5 }}>Le candidat n’a pas encore terminé son QCM.</p>}
          </div>

          <div className="panel tint" style={{ borderRadius: 12, gap: 10 }}>
            <h2 style={{ fontSize: 16 }}>Issue de l’entretien</h2>
            {outcomeSent && <p className="okbox" style={{ margin: 0 }}>Transmis le {fmtDayMonth(d.interview.reported_at!)} par {d.interview.reported_by} · {OUTCOMES.find(([k]) => k === d.interview.outcome)?.[1]}</p>}
            {isInterviewer ? (
              <>
                <label className="fld" style={{ fontSize: 12 }}>Suite proposée<select className="sel" value={suite} onChange={(e) => setSuite(e.target.value)}>{OUTCOMES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
                <label className="fld" style={{ fontSize: 12 }}>Motif / éléments à vérifier<textarea rows={3} value={motif} onChange={(e) => setMotif(e.target.value)} placeholder={suite === "favorable" ? "Facultatif" : "Obligatoire pour cette suite"} /></label>
                <hr className="hr" />
                <label className={`cbx ${read ? "on" : ""}`} style={{ fontSize: 12 }}><input type="checkbox" checked={read} onChange={() => setRead(!read)} /><i>{read && <Icon name="check" size={12} color="#fff" />}</i>J’ai relu le compte rendu et vérifié la suite proposée.</label>
                <button className="b dark" style={{ fontSize: 12.5, alignSelf: "flex-start", borderRadius: 8 }} disabled={busy || !read || dirty || !d.interview.report}
                  title={dirty ? "Enregistrez d’abord les notes" : !d.interview.report ? "Le compte rendu est vide" : undefined}
                  onClick={() => run(() => api.submitOutcome(d.id, { outcome: suite, note: motif, reviewed: read }), "Compte rendu transmis. Aucune décision d’admission n’est prise.")}>
                  {outcomeSent ? "Mettre à jour le compte rendu" : "Transmettre le compte rendu"} <Icon name="right" size={13} color="#fff" />
                </button>
              </>
            ) : <p className="p-muted" style={{ fontSize: 12 }}>À renseigner par le conseiller après l’échange.</p>}
            <p className="small" style={{ fontSize: 11 }}>La transmission est tracée. L’avis d’entretien ne constitue pas une admission officielle.</p>
          </div>

          <div className="panel" style={{ gap: 10 }}>
            <h2 style={{ fontSize: 16 }}>Documents du dossier ({d.documents.length})</h2>
            {d.documents.length === 0 && <p className="p-muted" style={{ fontSize: 12.5 }}>Aucun document déposé.</p>}
            {d.documents.map((doc) => (
              <div key={doc.id} className="col" style={{ gap: 6, borderBottom: "1px solid var(--line)", paddingBottom: 8 }}>
                <div className="rowg" style={{ gap: 10, flexWrap: "nowrap" }}><Icon name="file" size={16} /><div className="kvx"><b style={{ fontSize: 12.5 }}>{doc.kind}</b><small>{doc.filename} · {DOC_STATUS[doc.status] ?? doc.status}</small></div></div>
                <div className="rowg" style={{ gap: 6 }}>
                  <button className="b" style={{ fontSize: 11.5, padding: "5px 8px" }} onClick={() => api.openDocument(doc.id).catch((e) => setErr(errText(e)))}>Consulter</button>
                  {doc.status !== "conforme" && <button className="b" style={{ fontSize: 11.5, padding: "5px 8px" }} disabled={busy} onClick={() => run(() => api.setDocumentStatus(doc.id, "conforme"), "Document marqué conforme.")}>Conforme</button>}
                  {doc.status !== "refuse" && <button className="b" style={{ fontSize: 11.5, padding: "5px 8px" }} disabled={busy} onClick={() => run(() => api.setDocumentStatus(doc.id, "refuse"), "Document refusé : le candidat est invité à le remplacer.")}>Refuser</button>}
                </div>
              </div>
            ))}
            {d.requested_documents.length > 0 && <small className="small">Demandes : {d.requested_documents.map((r) => `${r.kind} (${r.fulfilled_at ? "reçu" : "en attente"})`).join(" · ")}</small>}
            <label className="fld" style={{ fontSize: 12 }}>Demander une pièce<select className="sel" value={reqKind} onChange={(e) => setReqKind(e.target.value)}>{DOC_KINDS.map((k) => <option key={k}>{k}</option>)}</select></label>
            <input className="sel" value={reqNote} onChange={(e) => setReqNote(e.target.value)} placeholder="Précision pour le candidat (facultatif)" aria-label="Précision pour le candidat" />
            <button className="b" style={{ fontSize: 12.5, alignSelf: "flex-start" }} disabled={busy} onClick={() => run(() => api.requestDocument(d.id, { kind: reqKind, note: reqNote || undefined }), `${reqKind} demandé : le candidat le voit dans son espace.`).then(() => setReqNote(""))}>Demander la pièce <Icon name="file" size={13} /></button>
          </div>
        </aside>
      </div>
      {msg && <p className="okbox" role="status">{msg}</p>}
      {err && <p className="errbox" role="alert">{err}</p>}
      <div className="notice" style={{ borderRadius: 9 }}><Icon name="shield" size={15} color="var(--blue2)" /><span style={{ fontSize: 12.5, color: "var(--ink2)" }}>Validation humaine obligatoire avant toute décision d’admission. Le compte rendu documente l’échange ; l’établissement garde la décision finale.</span></div>
    </div>
  );
}
