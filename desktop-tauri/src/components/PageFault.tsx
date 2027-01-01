import { Component, type ErrorInfo, type ReactNode } from "react";

import { Icon } from "./icons";
import { Button, useCopy } from "./ui";

interface Fault { error: unknown; where: string }

/** Around a page: when it has a fault, only this page says so. The menu and the other pages
 * go on. `page` names it; another page begins without the fault. */
export class PageFault extends Component<{ page: string; version?: string; children: ReactNode }, { fault: Fault | null }> {
  state: { fault: Fault | null } = { fault: null };

  static getDerivedStateFromError(error: unknown) { return { fault: { error, where: "" } }; }

  componentDidCatch(error: unknown, info: ErrorInfo) { this.setState({ fault: { error, where: info.componentStack ?? "" } }); }

  componentDidUpdate(before: { page: string }) { if (before.page !== this.props.page && this.state.fault) this.setState({ fault: null }); }

  render() {
    const { fault } = this.state;
    return fault ? <Said details={detailsOf(fault, this.props.page, this.props.version)} onAgain={() => this.setState({ fault: null })} /> : this.props.children;
  }
}

/** Where it happened in Lycosa's own code. It names no chat and no file of the user. */
function detailsOf({ error, where }: Fault, page: string, version?: string) {
  const what = error instanceof Error ? error.stack ?? String(error) : String(error);
  return `Lycosa ${version ?? ""} · page ${page}\n${what}\n${where.trim()}`;
}

function Said({ details, onAgain }: { details: string; onAgain: () => void }) {
  const copy = useCopy();
  return <div className="card page-fault" role="alert">
    <Icon name="warning" size={38} />
    <h2>This page has a fault</h2>
    <p className="muted">Nothing you saved is lost. Load the page again. If it comes back, copy the details and send them with your report.</p>
    <div className="row">
      <Button icon="refresh" onClick={onAgain}>Load again</Button>
      <Button variant="outlined" icon="copy" onClick={() => void copy(details)}>Copy the details</Button>
    </div>
  </div>;
}
