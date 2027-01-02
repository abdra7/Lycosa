import { statusColor } from "../../api/format";
import { taskPrompt, taskStopped, type TaskInfo } from "../../api/types";
import { StatusDot } from "../../components/ui";
import { OwnPrompt } from "./AgentTimeline";
import { TaskAnswer } from "./TaskAnswer";

/** What came of one prompt: its answer, and the computers that were tried. */
export function TaskOutcome({ task }: { task: TaskInfo }) {
  return <>
    <TaskAnswer task={task} className="cli-output" named />
    {(task.executions?.length ?? 0) > 0 && <details className="cli-trace"><summary>Execution trace · {task.executions!.length} attempt(s)</summary>{task.executions!.map((attempt) => <p key={`${attempt.node_id}:${attempt.attempt}`}>attempt {attempt.attempt}: {attempt.status}{attempt.error ? ` — ${attempt.error}` : ""}</p>)}</details>}
  </>;
}

/** One prompt and its answer, as the history shows it. */
export function TaskTranscript({ task }: { task: TaskInfo }) {
  const stopped = taskStopped(task);
  return <div className="cli-turn">
    <OwnPrompt text={taskPrompt(task)} payload={task.payload} />
    <p className="cli-task-status"><StatusDot color={stopped ? "var(--text-2)" : statusColor(task.status)} />{stopped ? "stopped" : task.status}{task.result?.["model"] ? ` · ${String(task.result["model"])}` : ""}{task.result?.["node_name"] ? ` on ${String(task.result["node_name"])}` : ""}</p>
    <TaskOutcome task={task} />
  </div>;
}
