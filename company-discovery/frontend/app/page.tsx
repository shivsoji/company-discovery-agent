import AgentShell from "@/components/AgentShell";
import ChatSurface from "@/components/ChatSurface";
import DashboardSurface from "@/components/DashboardSurface";
import cfg from "@/agent.config";

export default function Page() {
  return (
    <AgentShell>
      {cfg.surface === "dashboard" ? <DashboardSurface /> : <ChatSurface />}
    </AgentShell>
  );
}
