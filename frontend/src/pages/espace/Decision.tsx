import { Link } from "react-router-dom";
import { useAuth } from "../../lib/auth";
import { fmtDayLong, fmtDayMonth, fmtTime } from "../../lib/dates";
import { useDossier } from "../../lib/dossier";

const openChat = () => document.querySelector<HTMLButtonElement>(".fab")?.click();

/** Screen 17: candidate follow-up until the institution's decision — read from the candidate's file (GET /api/dossier). */
export default function Decision() {
  const { user } = useAuth();
  const { d, error } = useDossier();
  if (error) return <p className="ws errbox" role="alert">{error}</p>;
  if (!d) return <p className="ws small">Chargement…</p>;

  if (!d.has_preinscription) {
    return (
      <div className="ws" style={{ gap: 22, maxWidth: 1000 }}>
        <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Votre candidature, jusqu’à la décision</h1>
        <div className="notice" style={{ padding: 20, flexDirection: "column", gap: 10 }}>
          <b style={{ fontSize: 16, color: "var(--ink2)" }}>Aucune pré-inscription pour le moment</b>
          <span style={{ fontSize: 13, color: "var(--ink2)" }}>Explorez les formations avec l’assistant, puis envoyez votre pré-inscription : son suivi apparaîtra ici.</span>
        </div>
        <div className="rowg" style={{ gap: 12 }}><Link className="b pri" to="/formations">Voir les formations</Link><button className="b" onClick={openChat}>Parler à l’assistant</button></div>
      </div>
    );
  }

  const f = d.follow_up!;
  const missing = d.missing_documents ?? [];
  const refused = d.documents.filter((x) => x.status === "refuse");
  const stamp = (iso: string | null | undefined) => (iso ? `${fmtDayMonth(iso)} · ${fmtTime(iso)}` : null);
  const steps: [string, string, boolean][] = [
    ["01 · Pré-inscription reçue", `${stamp(d.created_at) ?? ""} · Votre choix : ${d.program?.name}, ${d.program?.institution}.`, true],
    ["02 · QCM", d.qcm?.status === "done" ? `${stamp(d.qcm.finished_at)} · Bilan transmis au conseiller, sans décision automatique.` : d.qcm?.status === "in_progress" ? "En cours : terminez-le depuis votre espace." : "À passer depuis votre espace.", d.qcm?.status === "done"],
    ["03 · Entretien", f.interview_done ? `${d.appointment ? stamp(d.appointment.scheduled_at) : stamp(f.outcome_at)} · Entretien réalisé${f.outcome ? " ; compte rendu transmis à l’équipe" : ""}.`
      : d.appointment ? `Prévu le ${fmtDayLong(d.appointment.scheduled_at)} à ${fmtTime(d.appointment.scheduled_at)}${d.appointment.interviewer ? ` avec ${d.appointment.interviewer}` : ""}.`
      : (d.proposals ?? []).length ? "Une proposition de l’équipe attend votre réponse." : "À réserver depuis votre espace.", f.interview_done],
    [f.decision === "validated" ? "04 · Orientation validée" : f.decision === "adjusted" ? "04 · Orientation à ajuster" : "04 · Décision en attente",
      f.decision ? `${stamp(f.decided_at)} · ${f.decision === "validated" ? "Validée par l’équipe habilitée." : f.decision_note ?? "Un échange avec le conseiller permettra d’ajuster la proposition."}`
      : "Après examen humain du dossier et vérification des pièces.", f.decision === "validated"],
  ];
  const headline = f.decision === "validated" ? "Orientation validée par l’établissement"
    : f.decision === "adjusted" ? "Votre orientation est à ajuster"
    : f.interview_done ? "Entretien réalisé · Dossier en cours d’étude"
    : d.appointment ? "Entretien planifié" : "Dossier en cours";

  return (
    <div className="ws" style={{ gap: 22, maxWidth: 1000 }}>
      <div>
        <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Votre candidature, jusqu’à la décision</h1>
        <p className="p-muted" style={{ margin: "14px 0 0", fontSize: 13, color: "var(--muted3)" }}>{user?.full_name} · Dossier {d.reference} · {d.program?.name}, {d.program?.institution}</p>
      </div>
      <div className="notice" style={{ padding: 20, flexDirection: "column", gap: 10 }}>
        <b style={{ fontSize: 16, color: "var(--ink2)" }}>{headline}</b>
        <span style={{ fontSize: 13, color: "var(--ink2)" }}>{f.decision === "validated"
          ? "L’orientation proposée a été validée. L’inscription finale suit les formalités communiquées par l’établissement."
          : "L’équipe habilitée examine votre dossier. Aucune admission n’est confirmée à ce stade. Vous serez informé dans vos notifications."}</span>
      </div>

      <div className="grid g2">
        <div className="panel" style={{ gap: 14 }}>
          <h2 style={{ fontSize: 18, color: "var(--navy)" }}>Les étapes de votre dossier</h2>
          {steps.map(([t, txt, done]) => (
            <div className="kvx" key={t} style={{ gap: 5, opacity: done ? 1 : 0.8 }}><b style={{ fontSize: 13 }}>{done ? "✓ " : ""}{t}</b><small style={{ fontSize: 12 }}>{txt}</small></div>
          ))}
        </div>
        <div className="panel" style={{ gap: 14 }}>
          {missing.length || refused.length ? (
            <>
              <h2 style={{ fontSize: 18, color: "var(--navy)" }}>{missing.length + refused.length > 1 ? "Des pièces restent à fournir" : "Une pièce reste à fournir"}</h2>
              {missing.map((r) => <p key={r.at} className="p-muted" style={{ fontSize: 12.5 }}><b>{r.kind}</b> · demandé le {fmtDayMonth(r.at)}{r.note ? ` · ${r.note}` : ""}</p>)}
              {refused.map((x) => <p key={x.id} className="p-muted" style={{ fontSize: 12.5 }}><b>{x.kind}</b> · « {x.filename} » à remplacer.</p>)}
              <div><Link className="b pri" style={{ borderRadius: 6, fontSize: 12.5 }} to="/espace/documents">Ajouter un document</Link></div>
              <p className="p-muted" style={{ fontSize: 12.5 }}>Vous ne disposez pas encore du document ? Signalez-le au conseiller pour connaître la marche à suivre.</p>
            </>
          ) : (
            <>
              <h2 style={{ fontSize: 18, color: "var(--navy)" }}>Vos documents</h2>
              <p className="p-muted" style={{ fontSize: 12.5 }}>{d.documents.length ? `${d.documents.length} document(s) déposé(s) · ${d.documents.filter((x) => x.status === "conforme").length} vérifié(s).` : "Aucun document déposé. Vous pouvez ajouter votre relevé de notes pour préparer l’étude."}</p>
              <div><Link className="b" style={{ borderRadius: 6, fontSize: 12.5 }} to="/espace/documents">Gérer mes documents</Link></div>
            </>
          )}
          <div><button className="b" style={{ borderRadius: 6, fontSize: 12.5 }} onClick={openChat}>Contacter mon conseiller</button></div>
        </div>
      </div>

      {d.history.length > 0 && (
        <div className="panel" style={{ gap: 10 }}>
          <h2 style={{ fontSize: 18, color: "var(--navy)" }}>Historique</h2>
          {[...d.history].reverse().map((h, i) => <div key={i} className="rowb" style={{ fontSize: 12.5, borderBottom: "1px solid var(--line)", paddingBottom: 6 }}><span>{h.summary}</span><small className="small">{stamp(h.at)}</small></div>)}
        </div>
      )}

      <div className="panel" style={{ gap: 16 }}>
        <h2 style={{ fontSize: 20, color: "var(--navy)" }}>Et après la décision ?</h2>
        <div className="grid g2">
          <div className="panel tint" style={{ borderRadius: 6, gap: 10, borderColor: "transparent" }}>
            <b style={{ fontSize: 14, color: "var(--ink2)" }}>Si la décision est favorable</b>
            <span className="p-muted" style={{ fontSize: 12.5 }}>Consultez la notification officielle, les conditions et les pièces requises. Suivez ensuite les modalités d’inscription communiquées par l’établissement.</span>
          </div>
          <div className="panel tint" style={{ borderRadius: 6, gap: 10, borderColor: "transparent" }}>
            <b style={{ fontSize: 14, color: "var(--ink2)" }}>Si un complément est nécessaire</b>
            <span className="p-muted" style={{ fontSize: 12.5 }}>Ajoutez les informations demandées et suivez leur vérification. Une nouvelle orientation peut être discutée avec le conseiller.</span>
          </div>
        </div>
        <b style={{ fontSize: 12.5, color: "var(--ink2)" }}>Inscription finale : elle n’est confirmée qu’après validation des formalités par l’établissement. La préinscription, le QCM et l’entretien ne la remplacent pas.</b>
      </div>

      <div className="rowg" style={{ gap: 12 }}>
        <Link className="b pri" style={{ borderRadius: 6 }} to="/espace/notifications">Voir mes notifications</Link>
        <Link className="b" style={{ borderRadius: 6 }} to="/espace/documents">Consulter mes documents</Link>
        <Link className="b" style={{ borderRadius: 6 }} to="/espace">Retour à mon parcours</Link>
      </div>
    </div>
  );
}
