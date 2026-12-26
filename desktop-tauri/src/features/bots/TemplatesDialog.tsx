import { Icon } from "../../components/icons";
import { Button, Dialog } from "../../components/ui";
import { colorStyle } from "../workflows/board/color";
import { TEMPLATES, type BotTemplate, type Need } from "./templates";

const NEEDS: Record<Need, string> = { model: "a model", collection: "a collection in Knowledge", folder: "a folder on this computer", web: "web search" };

/** Every template, with what it needs and what one could ask. */
export function TemplatesDialog({ onClose, onUse }: { onClose: () => void; onUse: (template: BotTemplate) => void }) {
  return (
    <Dialog title="Templates" width={760} onClose={onClose} actions={<Button variant="text" onClick={onClose}>Close</Button>}>
      <p className="muted">A template fills in a new bot. You can change everything before you create it.</p>
      <ul className="bots-templates">
        {TEMPLATES.map((t) => (
          <li key={t.id} style={colorStyle(t.color)}>
            <span className="wf-avatar"><Icon name={t.icon} size={20} /></span>
            <div className="grow">
              <h3>{t.name}</h3>
              <p>{t.description}</p>
              <p className="small muted">Needs {t.needs.map((n) => NEEDS[n]).join(", ").replace(/, ([^,]*)$/, " and $1")}.{t.note ? ` ${t.note}` : ""}</p>
              <p className="small muted">You could ask:</p>
              <ul className="small">{t.examples.map((e) => <li key={e}>{e}</li>)}</ul>
            </div>
            <Button variant="tonal" aria-label={`Use Template: ${t.name}`} onClick={() => onUse(t)}>Use Template</Button>
          </li>
        ))}
      </ul>
    </Dialog>
  );
}
