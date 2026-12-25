// A workflow to start from. Every agent can be renamed, moved or deleted.

export interface TemplateAgent { key: string; name: string; purpose: string; after?: string }

export const SOFTWARE_TEAM: TemplateAgent[] = [
  { key: "lead", name: "Project Manager Agent", purpose: "Split the project into clear parts for architecture, backend, UI and quality. Say what each part must deliver." },
  { key: "arch", after: "lead", name: "Architecture Agent", purpose: "Design the system architecture and the technical solutions." },
  { key: "back", after: "lead", name: "Backend Agent", purpose: "Implement backend services and APIs." },
  { key: "ui", after: "lead", name: "UI Agent", purpose: "Build the user interface and its components." },
  { key: "qa", after: "lead", name: "QA Agent", purpose: "Manage testing, quality and release." },
  { key: "db", after: "arch", name: "Database Agent", purpose: "Design the database schema and the data access layer." },
  { key: "api", after: "arch", name: "Integration Agent", purpose: "Design how the parts of the system talk to each other." },
  { key: "user", after: "back", name: "User Service Agent", purpose: "Develop the user service and authentication." },
  { key: "order", after: "back", name: "Order Service Agent", purpose: "Implement the order service and its rules." },
  { key: "web", after: "ui", name: "Web UI Agent", purpose: "Implement the screens." },
  { key: "ux", after: "ui", name: "UX Agent", purpose: "Design the user experience and the interactions." },
  { key: "it", after: "qa", name: "Integration Test Agent", purpose: "Write integration tests for the services." },
  { key: "e2e", after: "qa", name: "E2E Test Agent", purpose: "Write end-to-end tests that follow a user through the product." },
];
