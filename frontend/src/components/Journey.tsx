import { Link } from "react-router-dom";
import chevron from "../assets/chevron-right.svg";

export const JOURNEY = ["Orientation", "Choix du parcours", "Pré-inscription", "QCM personnalisé", "Entretien IA", "Rendez-vous"];
/** Page of each step. Reached and current steps are links; steps still to come are not (the order of the journey is kept). */
const ROUTES = ["/espace/conversations", "/comparaison", "/espace/preinscription", "/espace/qcm", "/espace/entretien-ia", "/espace/entretien"];

/** 6-step candidate journey bar (step 5, the AI interview, comes from SA-79) (Figma screens 04, 05). `current` is 1-based. */
export default function Journey({ current, chevrons = false }: { current: number; chevrons?: boolean }) {
  return (
    <div className="journey">
      {JOURNEY.map((label, i) => {
        const n = i + 1;
        const state = n < current ? "done" : n === current ? "cur" : "todo";
        const body = (
          <>
            <span className="ind">{state === "done" ? "✓" : n}</span>
            <span className="lbl">{label}</span>
            {chevrons && n < JOURNEY.length && <img src={chevron} alt="" width={12} height={12} />}
          </>
        );
        return state === "todo" ? (
          <div className={`jstep ${state}`} key={label} aria-disabled="true" title="Étape à venir">{body}</div>
        ) : (
          <Link className={`jstep ${state}`} key={label} to={ROUTES[i]!} title={`Aller à l’étape « ${label} »`}
            aria-current={state === "cur" ? "step" : undefined} style={{ textDecoration: "none", color: "inherit", cursor: "pointer" }}>{body}</Link>
        );
      })}
    </div>
  );
}
