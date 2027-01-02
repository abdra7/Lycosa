import { statusColor } from "../../api/format";
import type { NodeInfo } from "../../api/types";
import { Banner, Chip, StatusDot } from "../../components/ui";

/** `warning`: what is wrong although the computer has this status. */
export function StatusChip({ status, warning }: { status: string; warning?: string | null }) {
  return (
    <Chip small>
      <StatusDot color={warning ? "var(--warning)" : statusColor(status)} />
      {status}
      {warning && `, ${warning}`}
    </Chip>
  );
}

/** The agent reaches the controller, but not the other way round: online, and
 * still every task to it would fail. */
export function UnreachableNotice({ node }: { node: NodeInfo }) {
  return (
    <Banner kind="warning">
      {node.name} is online, but it can't receive tasks. {node.unreachable}
    </Banner>
  );
}
