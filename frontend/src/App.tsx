import { Activity, Bot, Brain, CalendarClock, FolderKanban, House, Menu, Network, Plug, Settings, Target, Terminal, Wrench } from "lucide-react";
import { Component, lazy, type ReactNode, Suspense, useEffect, useState } from "react";
import { NavLink, Route, Routes, useLocation } from "react-router";
import { useConnected, useData } from "./api";
import { Loading, Page } from "./ui";
import { ActivityPage } from "./pages/Activity";
import { AgentDetail, Agents } from "./pages/Agents";
import { Command } from "./pages/Command";
import { GoalDetail, Goals } from "./pages/Goals";
import { Home } from "./pages/Home";
import { Integrations } from "./pages/Integrations";
import { Memory } from "./pages/Memory";
import { ProjectDetail, Projects } from "./pages/Projects";
import { Schedules } from "./pages/Schedules";
import { SettingsPage } from "./pages/Settings";
import { Tools } from "./pages/Tools";

const RunDetail = lazy(() => import("./pages/Run").then((m) => ({ default: m.RunDetail })));
const Swarm = lazy(() => import("./pages/Swarm").then((m) => ({ default: m.Swarm })));

const NAV = [
  ["/", "Home", House], ["/command", "Command", Terminal], ["/goals", "Goals", Target], ["/projects", "Projects", FolderKanban],
  ["/agents", "Agent Factory", Bot], ["/swarm", "Swarm Room", Network], ["/schedules", "Schedules", CalendarClock], ["/memory", "Memory", Brain],
  ["/tools", "Skills & Tools", Wrench], ["/integrations", "Integrations", Plug], ["/activity", "Activity", Activity], ["/settings", "Settings", Settings],
] as const;

class Boundary extends Component<{ children: ReactNode }, { error: string }> {
  state = { error: "" };
  static getDerivedStateFromError(e: Error) {
    return { error: e.message };
  }
  render() {
    return this.state.error ? (
      <Page title="This screen broke">
        <p>
          {this.state.error}. Your data is safe. <button type="button" className="text-accent underline" onClick={() => location.reload()}>Reload the page</button>
        </p>
      </Page>
    ) : (
      this.props.children
    );
  }
}

export function App() {
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();
  const up = useConnected();
  const approvals = useData<unknown[]>("/approvals", /^(approval|run)\./);
  const waiting = approvals.data?.length ?? 0;
  useEffect(() => {
    setOpen(false);
    window.scrollTo(0, 0);
  }, [pathname]);
  return (
    <div className="min-h-screen md:grid md:grid-cols-[14.5rem_1fr]">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded focus:bg-sheet focus:px-3 focus:py-2">Skip to content</a>
      <aside className="z-20 bg-black text-[#ececec] md:sticky md:top-0 md:flex md:h-screen md:flex-col md:border-r md:border-[#2a303e]">
        <div className="flex items-center justify-between px-4 py-3 md:py-5">
          <NavLink to="/" className="flex items-center gap-2.5">
            <img src="/mark.png" alt="" width={48} height={33} />
            <span className="font-serif text-xl font-semibold">Winchester</span>
          </NavLink>
          <button type="button" className="rounded p-2 md:hidden" aria-expanded={open} aria-controls="nav" aria-label="Menu" onClick={() => setOpen(!open)}>
            <Menu size={22} />
          </button>
        </div>
        <nav id="nav" aria-label="Main" className={`${open ? "block" : "hidden"} flex-1 overflow-y-auto px-2 pb-4 md:block`}>
          {NAV.map(([to, label, Icon]) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              className={({ isActive }) => `flex items-center gap-3 rounded-md px-3 py-2 ${isActive ? "bg-[#0a4dff] text-white" : "text-[#b9c0cf] hover:bg-[#161b27] hover:text-white"}`}
            >
              <Icon size={18} aria-hidden />
              <span className="flex-1">{label}</span>
              {to === "/activity" && waiting > 0 && (
                <span className="rounded bg-[#f0c365] px-1.5 text-sm font-semibold text-black" title={`${waiting} waiting for approval`}>{waiting}</span>
              )}
            </NavLink>
          ))}
        </nav>
      </aside>
      <main id="main" className="min-w-0">
        {!up && (
          <p role="status" className="bg-amber-wash px-5 py-2 text-amber md:px-10">
            Not connected to Winchester. Trying again. If this stays, run ./winch start.
          </p>
        )}
        <Boundary key={pathname}>
          <Suspense fallback={<Loading />}>
            <Routes>
              <Route path="/" element={<Home />} />
              <Route path="/command" element={<Command />} />
              <Route path="/goals" element={<Goals />} />
              <Route path="/goals/:id" element={<GoalDetail />} />
              <Route path="/projects" element={<Projects />} />
              <Route path="/projects/:id" element={<ProjectDetail />} />
              <Route path="/agents" element={<Agents />} />
              <Route path="/agents/:id" element={<AgentDetail />} />
              <Route path="/swarm" element={<Swarm />} />
              <Route path="/runs/:id" element={<RunDetail />} />
              <Route path="/schedules" element={<Schedules />} />
              <Route path="/memory" element={<Memory />} />
              <Route path="/tools" element={<Tools />} />
              <Route path="/integrations" element={<Integrations />} />
              <Route path="/activity" element={<ActivityPage />} />
              <Route path="/settings" element={<SettingsPage />} />
              <Route path="*" element={<Page title="Nothing here">That address does not match any screen.</Page>} />
            </Routes>
          </Suspense>
        </Boundary>
      </main>
    </div>
  );
}
