import { useEffect, useState } from "react";
import Icon from "../../components/Icon";
import { api, ApiError, type InterviewEvaluationView } from "../../lib/api";
import { fmtDayMonth, fmtTime } from "../../lib/dates";

const errText = (e: unknown) => (e instanceof ApiError ? e.message : "Le serveur est injoignable.");
const LABELS: Record<number, string> = { 1: "Insuffisant", 2: "Passable", 3: "Bien", 4: "Très bien" };
const TONE: Record<number, { background: string; color: string }> = {
  1: { background: "#fde8e8", color: "#9b2c2c" }, 2: { background: "#fff4de", color: "#8d6417" },
  3: { background: "#e6f0fb", color: "#1f4e78" }, 4: { background: "#e3f4ea", color: "#1b6b3a" },
};
const pct = (x: number | null | undefined) => (x === null || x === undefined ? "–" : `${Math.round(x * 100)} %`);

type Props = { preId: number; ev: InterviewEvaluationView | null; interviewDone: boolean; onChanged: () => void };

/** SA-80 - evaluation of the AI interview for the team: Gemma judges (LLM as a judge), the interviewer validates or corrects. */
export default function EvaluationIA({ preId, ev, interviewDone, onChanged }: Props) {
  const [levels, setLevels] = useState<Record<string, number | null>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  useEffect(() => {
    setLevels(Object.fromEntries((ev?.criteria ?? []).map((c) => [c.name, c.human_level ?? c.llm_level])));
    setNotes(Object.fromEntries((ev?.criteria ?? []).map((c) => [c.name, c.human_note ?? ""])));
  }, [ev]);
  useEffect(() => {  // the evaluation runs in the background: refresh until it is finished
    if (ev?.status !== "running") return;
    const t = setInterval(onChanged, 5000);
    return () => clearInterval(t);
  }, [ev?.status, onChanged]);

  async function act(fn: () => Promise<unknown>, ok: string) {
    setBusy(true); setMsg(""); setErr("");
    try { await fn(); setMsg(ok); onChanged(); } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  }

  const status = !ev ? (interviewDone ? "Pas encore évaluée" : "Après l’entretien IA")
    : ev.status === "running" ? "Évaluation en cours…"
    : ev.status === "pending" ? "En attente : Gemma injoignable"
    : ev.status === "failed" ? "Évaluation impossible"
    : ev.validated_at ? `Validée par ${ev.validated_by}` : "À valider par le conseiller";
  const m = ev?.metrics ?? {};
  const corrected = (ev?.criteria ?? []).filter((c) => c.llm_level && levels[c.name] && levels[c.name] !== c.llm_level);
  const missingNote = corrected.some((c) => !(notes[c.name] ?? "").trim());

  return (
    <div className="panel" style={{ gap: 12 }}>
      <div className="rowb"><div><h2>Évaluation de l’entretien IA</h2>
        <small className="small" style={{ fontSize: 11 }}>Gemma évalue avec la grille de la formation · le conseiller valide ou corrige</small></div>
        <span className="chip2 hl line">{status}</span></div>

      {!ev && <p className="p-muted" style={{ fontSize: 12.5 }}>{interviewDone
        ? "L’évaluation démarre automatiquement à la fin de l’entretien. Vous pouvez la lancer maintenant."
        : "L’évaluation sera faite automatiquement quand le candidat aura terminé son entretien IA."}</p>}
      {ev?.status === "running" && <p className="p-muted" style={{ fontSize: 12.5 }}>Gemma lit les réponses critère par critère. Cela peut prendre quelques minutes : la page se met à jour toute seule.</p>}
      {ev?.error && ev.status !== "running" && <p className="errbox" style={{ margin: 0 }}>{ev.error === "llm_unavailable" || ev.error === "llm_disabled"
        ? "Gemma n’a pas pu être joint (Kaggle éteint ?). Relancez l’évaluation quand il est disponible." : `Dernière tentative : ${ev.error}`}</p>}

      {ev && ev.criteria.length > 0 && <>
        <div className="grid g3" style={{ gap: 12 }}>
          <div className="kvx"><small>SCORE PROPOSÉ PAR GEMMA</small><b style={{ fontSize: 24, color: "var(--ink2)" }}>{ev.score_llm ?? "–"} / 100</b>
            {ev.score_basis && ev.score_basis.llm < ev.score_basis.criteria && <small style={{ color: "#8d6417" }}>Score partiel : {ev.score_basis.llm} critère(s) sur {ev.score_basis.criteria}</small>}</div>
          <div className="kvx"><small>SCORE APRÈS VALIDATION</small><b style={{ fontSize: 24, color: "var(--ink2)" }}>{ev.score_final ?? "–"} / 100</b>
            {ev.score_basis?.final !== null && ev.score_basis?.final !== undefined && ev.score_basis.final < ev.score_basis.criteria && <small style={{ color: "#8d6417" }}>Score partiel : {ev.score_basis.final} critère(s) sur {ev.score_basis.criteria}</small>}</div>
          <div className="kvx"><small>QCM (À PART, HORS SCORE)</small><b style={{ fontSize: 24, color: "var(--ink2)" }}>{ev.qcm ? `${ev.qcm.good} / ${ev.qcm.total}` : "–"}</b></div>
        </div>

        {ev.criteria.map((c) => {
          const lv = levels[c.name] ?? null;
          const changed = !!(c.llm_level && lv && lv !== c.llm_level);
          return (
            <div key={c.name} style={{ display: "flex", flexDirection: "column", gap: 5, borderTop: "1px solid var(--line)", paddingTop: 10 }}>
              <div className="rowb"><b style={{ fontSize: 13, color: "var(--ink2)" }}>{c.name} <small className="small">· {c.weight} %</small></b>
                <span className="chip2" style={c.llm_level ? TONE[c.llm_level] : undefined}>Gemma : {c.llm_level ? `${c.llm_level}/4 · ${c.llm_label}` : "Non évaluable"}</span></div>
              {c.quote && <p className="p-body" style={{ margin: 0, fontSize: 12.5, color: "var(--ink2)" }}>Preuve : « {c.quote} »</p>}
              <small className="small" style={{ fontSize: 11.5, color: "var(--muted3)" }}>{c.justification}</small>
              <div className="rowg" style={{ gap: 8 }}>
                <label className="fld" style={{ fontSize: 12, flexDirection: "row", alignItems: "center", gap: 8 }}>Niveau retenu
                  <select className="sel" style={{ width: 170 }} value={lv ?? ""} aria-label={`Niveau retenu pour ${c.name}`}
                    onChange={(e) => setLevels({ ...levels, [c.name]: e.target.value ? Number(e.target.value) : null })}>
                    {!c.llm_level && <option value="">Non évaluable</option>}
                    {[1, 2, 3, 4].map((n) => <option key={n} value={n}>{n} · {LABELS[n]}</option>)}
                  </select></label>
                {changed && <input className="sel" style={{ flex: 1, minWidth: 200 }} value={notes[c.name] ?? ""} aria-label={`Raison de la correction pour ${c.name}`}
                  onChange={(e) => setNotes({ ...notes, [c.name]: e.target.value })} placeholder="Raison de la correction (obligatoire)" />}
              </div>
            </div>
          );
        })}

        <div style={{ borderTop: "1px solid var(--line)", paddingTop: 10, display: "flex", flexDirection: "column", gap: 6 }}>
          <b style={{ fontSize: 13, color: "var(--ink2)" }}>Réponse par réponse</b>
          {ev.answers.map((a) => (
            <div key={a.position} className="rowb" style={{ fontSize: 12, alignItems: "flex-start", gap: 12 }}>
              <span style={{ flex: 1 }}>{a.position}. {a.question}
                {!!a.followups && <small className="small" style={{ display: "block", fontSize: 11, color: "#8d6417" }}>
                  Après relance · 1re réponse : « {a.first_answer} »{a.first_coverage !== null && a.first_coverage !== undefined ? ` (pertinence ${pct(a.first_pertinence)} · couverture ${a.first_coverage} %)` : ""}</small>}
                {a.missing.length > 0 && <small className="small" style={{ display: "block", fontSize: 11 }}>Absent : {a.missing.join(" ; ")}</small>}</span>
              <span className="small" style={{ whiteSpace: "nowrap" }}>{a.judged ? `Pertinence ${pct(a.pertinence)} · Couverture ${a.coverage ?? "–"} %` : "Non évaluée"}</span>
            </div>
          ))}
        </div>

        {(ev.report.strengths?.length || ev.report.to_check?.length) ? (
          <div className="grid g2" style={{ gap: 12, borderTop: "1px solid var(--line)", paddingTop: 10 }}>
            <div className="col" style={{ gap: 4 }}><b style={{ fontSize: 13, color: "#1b6b3a" }}>Points forts</b>
              {(ev.report.strengths ?? []).map((p, i) => <p key={i} style={{ margin: 0, fontSize: 12.5 }}>• {p.text}{p.proof && <small className="small"> (« {p.proof} »)</small>}</p>)}</div>
            <div className="col" style={{ gap: 4 }}><b style={{ fontSize: 13, color: "#8d6417" }}>À vérifier au rendez-vous</b>
              {(ev.report.to_check ?? []).map((p, i) => <p key={i} style={{ margin: 0, fontSize: 12.5 }}>• {p.text}{p.proof && <small className="small"> (« {p.proof} »)</small>}</p>)}</div>
          </div>) : null}
        {ev.report.source === "rule" && <small className="small" style={{ fontSize: 11 }}>Synthèse écrite par la règle (Gemma n’a pas fourni de synthèse vérifiable).</small>}

        <small className="small" style={{ fontSize: 11, color: "var(--muted3)" }}>
          Contrôle de Gemma : citations inventées {m.invented_quotes ?? 0} / {m.quotes ?? 0} · fidélité de la synthèse {pct(m.faithfulness)}
          {m.agreement_exact !== undefined && m.agreement_exact !== null ? ` · accord avec le conseiller ${pct(m.agreement_exact)} (±1 niveau : ${pct(m.agreement_within_one)})` : ""}
          {m.stability !== undefined && m.stability !== null ? ` · stabilité ${pct(m.stability)}` : ""}
          {ev.evaluated_at ? ` · évalué le ${fmtDayMonth(ev.evaluated_at)} à ${fmtTime(ev.evaluated_at)} (${ev.llm ?? "?"})` : ""}
        </small>
      </>}

      <div className="rowg" style={{ gap: 8 }}>
        {ev && ev.criteria.length > 0 && ev.status === "done" &&
          <button className="b dark" style={{ fontSize: 12.5, borderRadius: 8 }} disabled={busy || missingNote} title={missingNote ? "Expliquez chaque correction" : undefined}
            onClick={() => act(() => api.validateEvaluation(preId, { criteria: ev.criteria.map((c) => ({ criterion: c.name, level: levels[c.name] ?? null, note: notes[c.name] || null })) }),
              "Évaluation validée : le score final est recalculé avec vos niveaux.")}>
            {ev.validated_at ? "Mettre à jour la validation" : "Valider l’évaluation"} <Icon name="check" size={13} color="#fff" /></button>}
        {interviewDone && <button className="b" style={{ fontSize: 12.5 }} disabled={busy || ev?.status === "running"}
          onClick={() => act(() => api.regenerateEvaluation(preId), "Évaluation lancée : Gemma relit les réponses.")}>
          {ev ? "Régénérer l’évaluation" : "Lancer l’évaluation"}</button>}
        <button className="b" style={{ fontSize: 12.5 }} disabled={busy} onClick={() => api.exportEvaluations().catch((e) => setErr(errText(e)))}>
          Exporter toutes les évaluations (CSV) <Icon name="file" size={13} /></button>
      </div>
      {msg && <p className="okbox" role="status" style={{ margin: 0 }}>{msg}</p>}
      {err && <p className="errbox" role="alert" style={{ margin: 0 }}>{err}</p>}
      <p className="small" style={{ fontSize: 11 }}>{ev?.note ?? "Aide à la décision pour l’équipe : ce n’est ni une note officielle ni une décision d’admission."} Le candidat ne voit pas cette évaluation.</p>
    </div>
  );
}
