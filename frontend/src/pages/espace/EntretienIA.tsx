import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import Icon from "../../components/Icon";
import Journey from "../../components/Journey";
import { api, ApiError, type AiInterviewProgress, type AiInterviewView } from "../../lib/api";
import { useDossier } from "../../lib/dossier";
import lightbulb from "../../assets/lightbulb.svg";

const errText = (e: unknown) => (e instanceof ApiError ? e.message : "Le serveur est injoignable. Réessayez dans un instant.");
const MAX = 3000;

/** SA-79 - written interview led by the assistant: one question at a time, a follow-up when an answer is too short or vague,
 *  progress kept on the server (the candidate can stop and resume). No score is shown: the evaluation belongs to the team. */
export default function EntretienIA() {
  const { d: dossier, reload: reloadDossier } = useDossier();
  const [p, setP] = useState<AiInterviewProgress | null>(null);
  const [v, setV] = useState<AiInterviewView | null>(null);
  const [text, setText] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    api.aiInterview().then((x) => { setP(x); setV(x.interview); }).catch((e) => setErr(errText(e)));
  }, []);
  useEffect(() => { if (v?.current) area.current?.focus(); }, [v?.current?.text]);

  async function start() {
    setBusy(true); setErr("");
    try { setV(await api.startAiInterview()); } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  }
  async function send() {
    if (!v || !text.trim()) return;
    setBusy(true); setErr("");
    try {
      const next = await api.answerAiInterview(v.id, text.trim());
      setV(next); setText("");
      if (next.status === "completed") reloadDossier();  // the journey moves on to the meeting
    } catch (e) { setErr(`Réponse non envoyée : ${errText(e)}`); } finally { setBusy(false); }
  }

  const prog = v?.program ?? p?.program ?? (dossier?.program ? { name: dossier.program.name, institution: dossier.program.institution } : null);
  const header = (
    <>
      <div>
        <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Votre entretien avec l’assistant</h1>
        <p className="p-muted" style={{ margin: "6px 0 0", fontSize: 14, color: "var(--muted3)" }}>Entretien écrit{prog ? ` · ${prog.name}, ${prog.institution}` : ""}{dossier?.reference ? ` · Dossier ${dossier.reference}` : ""}</p>
      </div>
      <Journey current={v?.status === "completed" ? 6 : 5} chevrons />
    </>
  );

  if (!p) return <p className="ws small" role="status">{err || "Chargement de l’entretien…"}</p>;

  if (!p.eligible) {
    return (
      <div className="ws" style={{ gap: 22 }}>{header}
        <div className="panel" style={{ maxWidth: 620 }}>
          <h2>L’entretien n’est pas encore disponible</h2>
          <p className="p-muted">{p.reason}</p>
          <div><Link className="b pri" to={p.reason?.includes("QCM") ? "/espace/qcm" : "/espace/preinscription"}>{p.reason?.includes("QCM") ? "Aller au QCM" : "Aller à ma pré-inscription"}</Link></div>
        </div>
      </div>
    );
  }

  if (!v) {
    return (
      <div className="ws" style={{ gap: 22 }}>{header}
        {err && <p className="errbox" role="alert">{err}</p>}
        <div className="detail">
          <div className="l">
            <div className="panel" style={{ gap: 14 }}>
              <span className="chip2 hl" style={{ alignSelf: "flex-start" }}>Étape conseillée avant le rendez-vous</span>
              <h2 style={{ fontSize: 24, lineHeight: 1.3 }}>L’assistant vous pose {p.questions ?? 6} questions, une à la fois.</h2>
              <ul style={{ margin: 0, paddingLeft: 20, color: "var(--ink2)", fontSize: 14.5, lineHeight: 1.7 }}>
                <li>Répondez par écrit, avec vos mots : il n’y a pas de piège.</li>
                <li>Si une réponse est courte, l’assistant peut vous demander une précision.</li>
                <li>Comptez environ 15 minutes. Vous pouvez vous arrêter et reprendre plus tard, là où vous en étiez.</li>
                <li>Une réponse envoyée ne peut plus être modifiée.</li>
              </ul>
              <div><button className="b pri" style={{ borderRadius: 9 }} disabled={busy} onClick={start}>{busy ? "L’assistant choisit la première question…" : "Commencer l’entretien"} <Icon name="right" size={14} /></button></div>
            </div>
          </div>
          <div className="r"><Verdict /></div>
        </div>
      </div>
    );
  }

  if (v.status === "completed") {
    return (
      <div className="ws" style={{ gap: 22 }}>{header}
        <div className="panel" style={{ gap: 14, maxWidth: 820 }}>
          <span className="chip2 ok" style={{ alignSelf: "flex-start" }}>Entretien terminé</span>
          <h2 style={{ fontSize: 24 }}>Merci, vos {v.total} réponses ont été transmises.</h2>
          <p className="p-body" style={{ color: "var(--ink2)" }}>Le conseiller les lira avant votre rendez-vous. Il ne s’agit pas d’une note ni d’une décision d’admission.</p>
          <div><Link className="b pri" style={{ borderRadius: 9 }} to="/espace/entretien/reserver">Réserver mon rendez-vous <Icon name="right" size={14} /></Link></div>
        </div>
        <History v={v} />
      </div>
    );
  }

  const cur = v.current!;
  const pct = Math.round((v.answered / v.total) * 100);
  return (
    <div className="ws" style={{ gap: 22 }}>{header}
      {err && <p className="errbox" role="alert">{err}</p>}
      <div className="detail">
        <div className="l">
          <div className="panel">
            <div className="rowb">
              <span className={`chip2 ${cur.kind === "relance" ? "warn" : "hl"}`}>{cur.kind === "relance" ? "Précision demandée" : `Question ${cur.position} sur ${v.total}`}</span>
              <span className="small" style={{ fontSize: 13.5 }}>{v.answered} réponse{v.answered > 1 ? "s" : ""} sur {v.total}</span>
            </div>
            <div className="prog" style={{ background: "var(--line2)" }}><i style={{ width: `${pct}%`, background: "var(--link)" }} /></div>
            {cur.kind === "relance" && <p className="small" style={{ margin: 0, color: "var(--muted3)" }}>L’assistant aimerait en savoir un peu plus sur votre réponse à la question {cur.position}.</p>}
            <h2 style={{ fontSize: 23, lineHeight: 1.35 }}>{cur.text}</h2>
            <label className="fld" style={{ fontSize: 12 }}>Votre réponse
              <textarea ref={area} rows={6} maxLength={MAX} value={text} disabled={busy} onChange={(e) => setText(e.target.value)}
                placeholder="Écrivez votre réponse ici, avec un exemple si possible…" />
            </label>
            <div className="rowb">
              <span className="small" role="status" style={{ flex: 1 }}>
                {busy ? "L’assistant réfléchit à votre réponse… cela peut prendre jusqu’à une minute." : `${text.length} / ${MAX} caractères`}
              </span>
              <button className="b pri" style={{ borderRadius: 9 }} disabled={busy || text.trim().length < 2} onClick={send}>
                {busy ? "Envoi…" : "Envoyer ma réponse"} <Icon name="right" size={14} />
              </button>
            </div>
          </div>
          <History v={v} />
        </div>
        <div className="r">
          <div className="panel">
            <h2>Votre progression</h2>
            <div className="rowb"><span style={{ fontSize: 14, color: "var(--ink2)" }}>{v.answered} questions sur {v.total}</span><span className="chip2 hl">{pct} %</span></div>
            <p className="small" style={{ color: "var(--muted3)", fontSize: 12.5 }}>Chaque réponse est enregistrée dès l’envoi. Vous pouvez quitter et reprendre plus tard.</p>
            <div><Link className="b" style={{ borderRadius: 9 }} to="/espace">Enregistrer et quitter</Link></div>
          </div>
          <Verdict />
        </div>
      </div>
    </div>
  );
}

function Verdict() {
  return (
    <div className="panel tint" style={{ borderColor: "var(--line2)" }}>
      <h2>Ce n’est pas un verdict</h2>
      <img src={lightbulb} alt="" width={26} height={26} />
      <p className="p-body" style={{ fontSize: 14, color: "var(--ink2)" }}>Vos réponses aident le conseiller à préparer votre rendez-vous. Aucune note ne vous est donnée ici.</p>
      <p className="small" style={{ color: "var(--muted3)", fontSize: 12.5 }}>Aucune admission automatique : la décision reste humaine.</p>
    </div>
  );
}

function History({ v }: { v: AiInterviewView }) {
  if (!v.history.length) return null;
  return (
    <div className="panel" style={{ gap: 12 }}>
      <h2>Vos réponses</h2>
      {v.history.map((h, i) => (
        <div key={i} style={{ display: "flex", flexDirection: "column", gap: 4, paddingLeft: h.kind === "relance" ? 18 : 0 }}>
          <span className="small" style={{ color: "var(--muted3)", fontSize: 12 }}>{h.kind === "relance" ? `Précision · question ${h.position}` : `Question ${h.position}`}</span>
          <b style={{ fontSize: 14, color: "var(--ink2)", fontWeight: 600 }}>{h.question}</b>
          <p style={{ margin: 0, fontSize: 14, color: "var(--ink2)", whiteSpace: "pre-wrap" }}>{h.answer}</p>
        </div>
      ))}
    </div>
  );
}
