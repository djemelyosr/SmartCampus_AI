import AdminShell from "../../components/AdminShell";
import AgentToolsManager from "../../components/AgentToolsManager";

/** Administrator: sources and tools of the assistant, for each institution. */
export default function Outils() {
  return (
    <AdminShell title="Outils de l’assistant" sub="Sources que l’assistant peut citer et outils qu’il peut utiliser, par établissement">
      <AgentToolsManager />
    </AdminShell>
  );
}
