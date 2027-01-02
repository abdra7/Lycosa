import type { ReactNode } from "react";

/** The Lycosa lockup: spider mark, then the wordmark. */
export function Brand() {
  return (
    <span className="brand">
      <img src="/lycosa_logo.png" alt="" />
      Lycosa
    </span>
  );
}

/** The pages before one is signed in (mockup 17): one card in the middle with the mark, what is to
 * be done, and the form. */
export function AuthCard({ title, about, children }: { title: string; about?: ReactNode; children: ReactNode }) {
  return <div className="auth-page"><main className="auth-card">
    <img src="/lycosa_logo.png" alt="" className="auth-mark" />
    <h1>{title}</h1>
    {about && <div className="muted auth-about">{about}</div>}
    {children}
  </main></div>;
}
