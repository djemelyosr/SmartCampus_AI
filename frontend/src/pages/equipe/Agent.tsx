import AgentToolsManager from "../../components/AgentToolsManager";
import { useAuth } from "../../lib/auth";

/** Academic head: what the assistant may read and do for their institution. */
export default function Agent() {
  const { user } = useAuth();
  return (
    <div className="ws" style={{ gap: 18 }}>
      <div>
        <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Assistant IA · {user?.role === "isb_head" ? "ISB" : "IIT"}</h1>
        <p className="p-muted" style={{ margin: "6px 0 0", fontSize: 13, color: "var(--muted3)" }}>Choisissez les sources que l’assistant peut citer et les outils qu’il peut utiliser pour votre établissement</p>
      </div>
      <AgentToolsManager />
    </div>
  );
}
