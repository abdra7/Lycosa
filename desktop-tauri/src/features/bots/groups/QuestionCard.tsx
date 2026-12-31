import type { GroupQuestion } from "../../../api/botGroups";
import { api } from "../../../api/client";
import { displayPath } from "../../../api/format";
import { Icon } from "../../../components/icons";
import { AgentEventRow, Arguments, Decision, editsOf } from "../../tasks/AgentTimeline";

const NO_ANSWERS = new Map<string, string>();

/** What a change to files does, in words. The rest of a call is shown as it is: a yes is for
 * exactly this action. */
const CHANGES: Record<string, string> = {
  create_file: "Create this file?",
  edit_file: "Change this file?",
  edit_files: "Change these files?",
  create_directory: "Make this folder?",
  move_file: "Move this file?",
  copy_file: "Copy this file?",
  delete_file: "Delete this file?",
  delete_directory: "Delete this folder?",
};

/** The open question of a bot, with the answers that a group has: yes for this once, or no. */
export function QuestionCard({ question, name, disabled, act }: { question: GroupQuestion; name: string; disabled: boolean; act: (what: () => Promise<unknown>) => Promise<boolean> }) {
  const { event, session_id } = question;
  const p = event.payload;
  const decide = (approval: string, decision: "approve" | "reject", extra?: { remember?: boolean; feedback?: string }) => void act(() => api.decideAgentApproval(session_id, approval, decision, extra));
  const change = event.kind === "approval_requested" ? CHANGES[String(p["tool"])] : undefined;
  if (!change) {
    return <AgentEventRow event={event} session={session_id} name={name} decided={false} waiting answers={NO_ANSWERS} undone={false} disabled={disabled} onDecide={decide} onAnswer={(id, text) => void act(() => api.answerAgentQuestion(session_id, id, text))} />;
  }
  const { path, overwrite, ...rest } = (p["arguments"] ?? {}) as Record<string, unknown>;
  const edits = editsOf(rest);
  const paths = edits ? [...new Set(edits.map((e) => String(e["path"])))] : path === undefined ? [] : [String(path)];
  return (
    <div className="cli-approval" role="group" aria-label={change}>
      <p><Icon name="shield" size={16} /> <strong>{overwrite ? "Write over this file?" : change}</strong></p>
      {paths.length > 0 && <pre className="cli-command">{paths.map(displayPath).join("\n")}</pre>}
      {Object.keys(rest).length > 0 && <Arguments args={rest} />}
      <p className="small muted">in {displayPath(question.folder)}. Undo can take it back.</p>
      <Decision p={p} open disabled={disabled} onDecide={decide} />
    </div>
  );
}
