import { useState } from "react";
import { Logo } from "../components/Layout";
import { Button, ErrorBox } from "../components/ui";
import { Api } from "../lib/api";

/** Shown without a token: how to open the console, and a field to paste a token. */
export function Login({ onToken, expired }: { onToken: (token: string) => void; expired?: boolean }) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const token = value.trim();
    if (!token) return;
    setBusy(true);
    setError(undefined);
    try {
      await new Api(token).agents(); // checks the token
      onToken(token);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login">
      <form className="login-card" onSubmit={submit}>
        <div className="brand login-brand">
          <Logo size={40} />
          <div className="brand-text">
            <span className="brand-name">Bob OS</span>
            <span className="brand-sub">Console</span>
          </div>
        </div>
        {expired && <div className="notice notice-warning">The API token was refused. Open the console again.</div>}
        <p>Open the console with the CLI, on any machine where the CLI is logged in to this server:</p>
        <pre className="code-block">bobos console</pre>
        <p className="muted">
          This opens your browser with the API token. The token stays in this browser tab only. For another local stack, add <code>--stack &lt;name&gt;</code>; for another server, add <code>--server &lt;name&gt;</code>.
        </p>
        <label className="field">
          <span className="field-label">Or paste the API token</span>
          <input type="password" autoComplete="off" spellCheck={false} value={value} onChange={(e) => setValue(e.target.value)} placeholder="bobos_…" />
          <span className="field-hint">
            <code>bobos console --print</code> prints a URL with the token.
          </span>
        </label>
        <ErrorBox error={error} title="The token does not work" />
        <Button variant="primary" type="submit" disabled={busy || !value.trim()}>{busy ? "Checking…" : "Open the console"}</Button>
      </form>
    </div>
  );
}
