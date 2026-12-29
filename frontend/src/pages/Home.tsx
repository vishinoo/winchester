import { Link } from "react-router";
import { day, money, type Row, time, useData } from "../api";
import { Empty, List, Loading, Page, RunRow, Section, Sheet } from "../ui";
import { CommandBox } from "./Command";

export function GoalMeter({ goal }: { goal: Row }) {
  const p = goal.progress;
  const has = p.target && p.current !== null;
  return (
    <div>
      {has ? (
        <>
          <div className="flex items-baseline justify-between gap-3">
            <span className="text-xl font-semibold tabular-nums">{money(p.current, goal.unit || "USD")}</span>
            <span className="text-sm text-soft">of {money(p.target, goal.unit || "USD")} {goal.metric}, {p.window}</span>
          </div>
          <div className="mt-2 h-2.5 overflow-hidden rounded-full bg-page" role="progressbar" aria-valuenow={p.percent} aria-valuemin={0} aria-valuemax={100} aria-label={`${goal.title} progress`}>
            <div className="h-full rounded-full bg-fill" style={{ width: `${Math.min(100, Math.max(p.percent > 0 ? 1 : 0, p.percent))}%` }} />
          </div>
        </>
      ) : (
        <p className="text-soft">{p.entries ? `${p.entries} outcomes recorded` : "No outcomes recorded yet"}</p>
      )}
      <p className="mt-2 text-sm text-soft">
        {p.totals.conversation} conversations, {p.totals.customer} paying customers
        {goal.deadline ? `. Target date ${day(goal.deadline)}` : ""}
      </p>
    </div>
  );
}

export function Home() {
  const { data, error } = useData("/home", /^(run|task|approval|goal|outcome|item|project|schedule)\./);
  if (!data) return <Loading error={error} />;
  const { goals, blockers, active, recent, upcoming, activity } = data;
  return (
    <Page title="What should happen next?">
      <CommandBox />
      {blockers.length > 0 && (
        <Section title="Needs you">
          <List>
            {blockers.map((b: Row, i: number) => (
              <li key={i}>
                <Link to={b.link} className="block px-4 py-3 hover:bg-wash/50">
                  <span className="font-medium">{b.title}</span>
                  {b.detail && <span className="block text-sm text-soft">{b.detail}</span>}
                </Link>
              </li>
            ))}
          </List>
        </Section>
      )}
      {active.length > 0 && (
        <Section title="Working now">
          <List>{active.map((r: Row) => <RunRow key={r.id} run={r} />)}</List>
        </Section>
      )}
      <Section title="Real progress" note="Only outcomes you recorded. Agent activity never counts here.">
        {goals.length ? (
          <div className="grid gap-4 sm:grid-cols-2">
            {goals.map((g: Row) => (
              <Link key={g.id} to={`/goals/${g.id}`} className="rounded-lg border border-line bg-sheet p-4 hover:border-accent">
                <h3 className="mb-3">{g.title}</h3>
                <GoalMeter goal={g} />
              </Link>
            ))}
          </div>
        ) : (
          <Empty>No goals yet. Describe one above and Winchester will set it up with you.</Empty>
        )}
      </Section>
      <div className="grid gap-9 lg:grid-cols-2">
        <Section title="Agent activity, last 7 days" note="Work done, not results achieved.">
          <Sheet className="px-4 py-3">
            {activity.runs || activity.tasks || activity.documents ? (
              <p>{activity.runs} runs, {activity.tasks} tasks finished, {activity.documents} documents saved.</p>
            ) : (
              <p className="text-soft">Nothing has run this week.</p>
            )}
          </Sheet>
        </Section>
        <Section title="Coming up">
          {upcoming.length ? (
            <List>
              {upcoming.map((s: Row) => (
                <li key={s.id} className="flex justify-between gap-3 px-4 py-3">
                  <Link to="/schedules" className="hover:underline">{s.name}</Link>
                  <span className="text-sm text-soft">{time(s.next_run_at)}</span>
                </li>
              ))}
            </List>
          ) : (
            <Empty>Nothing is scheduled.</Empty>
          )}
        </Section>
      </div>
      {recent.length > 0 && (
        <Section title="Recently finished">
          <List>{recent.map((r: Row) => <RunRow key={r.id} run={r} />)}</List>
        </Section>
      )}
    </Page>
  );
}
