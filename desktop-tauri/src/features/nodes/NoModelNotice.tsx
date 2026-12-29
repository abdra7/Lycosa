import { useRecommendationsV2 } from "../../api/queries";
import type { NodeInfo } from "../../api/types";
import { Banner, Button } from "../../components/ui";

/** "PC 2 has no local model": said as soon as the computer joins, with the best
 * one for its hardware (Sprint 18, phase 3e). It goes away by itself when a
 * model appears, from any program. */
export function NoModelNotice({ node, onOpen }: { node: NodeInfo; onOpen?: () => void }) {
  return node.has_model === false ? <Notice node={node} onOpen={onOpen} /> : null;
}

function Notice({ node, onOpen }: { node: NodeInfo; onOpen?: () => void }) {
  const recs = useRecommendationsV2(node.id, null, 4096);
  const best = recs.data?.models.find((m) => m.top_pick_for.length > 0 && m.verdict !== "no");
  const advice = best
    ? `Best for its hardware: ${best.name}.`
    : recs.data
      ? "No model in Lycosa's list fits its hardware. Use another computer, or connect a cloud account under Settings → Providers."
      : "";
  return (
    <Banner kind="warning">
      <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
        <span className="grow">
          {node.name} has no local model that can answer now. {advice}
        </span>
        {onOpen && (
          <Button variant="text" onClick={onOpen}>
            See what to do
          </Button>
        )}
      </div>
    </Banner>
  );
}
