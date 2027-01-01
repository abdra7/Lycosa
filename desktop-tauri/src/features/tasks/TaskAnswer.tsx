import { credentialProblem } from "../../api/errors";
import { taskOutput, taskStopped, type TaskInfo } from "../../api/types";
import { Answer } from "../../components/Answer";
import { CostLine, Thinking, type Spent, type Thought } from "../../components/AnswerExtras";
import { CredentialAction } from "../llm/UpdateKey";

/** A plain answer, with what stands around it: in the CLI, with a bot and in a workflow.
 * `named`: the model and its computer stand above it already. */
export function TaskAnswer({ task, className, named }: { task: TaskInfo; className: string; named?: boolean }) {
  const result = task.result ?? {};
  const output = taskOutput(task);
  const spent = result["spent"] as Spent | undefined;
  const thinking = result["thinking"] as Thought | undefined;
  const problem = task.status === "failed" ? credentialProblem(result["account_id"], result["fix"]) : null;
  const on = result["node_name"] ? String(result["node_name"]) : null;
  return <>
    {thinking && <Thinking thought={thinking} />}
    {!!result["blind"] && <p className="small muted">This model can't see pictures: it answered without them.</p>}
    {output !== null && <Answer className={className} text={output} />}
    {task.error && <p className={taskStopped(task) ? "small muted" : `error-text ${className}`}>{task.error}</p>}
    {problem && <CredentialAction problem={problem} />}
    {spent ? <CostLine spent={spent} on={named ? null : on} />
      : !named && !!result["model"] && <p className="answer-cost">{String(result["model"])}{on ? ` on ${on}` : ""}</p>}
  </>;
}
