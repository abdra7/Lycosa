import type { GroupQuestion } from "../../../api/botGroups";
import { api } from "../../../api/client";
import { useInView } from "../../../state/inView";
import { AgentEventRow, Asked, CHANGES, Decision } from "../../tasks/AgentTimeline";

const NO_ANSWERS = new Map<string, string>();

/** The open question of a bot, with the answers that a group has: yes for this once, or no. */
export function QuestionCard({ question, name, disabled, act }: { question: GroupQuestion; name: string; disabled: boolean; act: (what: () => Promise<unknown>) => Promise<boolean> }) {
  const { event, session_id } = question;
  const p = event.payload;
  const decide = (approval: string, decision: "approve" | "reject", extra?: { remember?: boolean; feedback?: string }) => void act(() => api.decideAgentApproval(session_id, approval, decision, extra));
  const change = event.kind === "approval_requested" ? CHANGES[String(p["tool"])] : undefined;
  const here = useInView(change ? String(p["approval_id"]) : null);
  if (!change) {
    return <AgentEventRow event={event} session={session_id} name={name} decided={false} waiting answers={NO_ANSWERS} undone={false} disabled={disabled} onDecide={decide} onAnswer={(id, text) => void act(() => api.answerAgentQuestion(session_id, id, text))} />;
  }
  return (
    <div ref={here} className="cli-approval" role="group" aria-label={change}>
      <Asked p={p} folder={question.folder} />
      <Decision p={p} open disabled={disabled} onDecide={decide} />
    </div>
  );
}
