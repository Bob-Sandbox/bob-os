import { useState } from "react";
import { Button, Confirm, Empty, ErrorBox, Field, Loading, Notice, PageHeader, RawJson } from "../components/ui";
import { dateTime } from "../lib/format";
import { useAction, useApi, useAsync } from "../lib/hooks";

const NAME = /^[A-Z][A-Z0-9_]*$/;

export function Secrets() {
  const api = useApi();
  const secrets = useAsync(() => api.secrets(), []);
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [saved, setSaved] = useState<string>();
  const [deleting, setDeleting] = useState<string>();
  const save = useAction();
  const list = secrets.data ?? [];
  const noKey = secrets.data && !list.some((s) => s.name === "BOB_API_KEY");
  const nameOk = NAME.test(name);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!nameOk || !value) return;
    const r = await save.run(() => api.setSecret(name, value));
    if (r) {
      setSaved(r.name);
      setName("");
      setValue("");
      secrets.reload();
    }
  };

  return (
    <div className="page">
      <PageHeader title="Secrets" subtitle="The vault. Values are encrypted at rest and never shown again. A sandbox gets BOB_API_KEY and the secrets that its agent and environment name." />
      {noKey && (
        <Notice tone="warning">
          <div>
            <strong>BOB_API_KEY is missing.</strong> Sessions cannot start without it. Set it below with your Bob API key, or run <code>bobos secrets set BOB_API_KEY</code>.
            <div className="small"><Button small onClick={() => setName("BOB_API_KEY")}>Set BOB_API_KEY</Button></div>
          </div>
        </Notice>
      )}
      <form className="card secret-form" onSubmit={submit}>
        <div className="card-title">Set a secret</div>
        <div className="form-grid">
          <Field label="Name" hint={name && !nameOk ? "Use capital letters, digits and _, starting with a letter." : "For example BOB_API_KEY or GIT_TOKEN."}>
            <input className="mono" value={name} onChange={(e) => { setName(e.target.value.toUpperCase()); setSaved(undefined); }} placeholder="GIT_TOKEN" autoComplete="off" spellCheck={false} />
          </Field>
          <Field label="Value" hint="Stored encrypted. It cannot be read back.">
            <input type="password" value={value} onChange={(e) => setValue(e.target.value)} autoComplete="new-password" spellCheck={false} />
          </Field>
        </div>
        <div className="muted small">
          <code>GIT_TOKEN</code>, with the optional <code>GIT_USERNAME</code> (default <code>x-access-token</code>), lets Bob clone, push and open pull requests in a session's repository. Only the git proxy of a session with a repository uses them, and they never enter the sandbox.
        </div>
        <div className="form-actions">
          <Button variant="primary" type="submit" disabled={!nameOk || !value || save.busy}>{save.busy ? "Saving…" : list.some((s) => s.name === name) ? "Replace the value" : "Set secret"}</Button>
          {saved && <span className="success-text">Saved {saved}.</span>}
        </div>
        <ErrorBox error={save.error} title="The secret was not saved" />
      </form>
      <ErrorBox error={secrets.error} title="Cannot load the secrets" onRetry={secrets.reload} />
      {secrets.loading ? <Loading /> : list.length ? (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Name</th><th>Updated</th><th /></tr></thead>
            <tbody>
              {list.map((s) => (
                <tr key={s.name}>
                  <td className="mono">{s.name}</td>
                  <td>{dateTime(s.updated_at)}</td>
                  <td className="num"><Button small variant="danger" onClick={() => setDeleting(s.name)}>Delete</Button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : !secrets.error && <Empty title="No secrets yet">Set BOB_API_KEY first.</Empty>}
      {secrets.data && <RawJson value={{ secrets: list }} label="bobos secrets list" />}
      {deleting && (
        <Confirm title={`Delete ${deleting}`} confirmLabel="Delete" danger onClose={() => setDeleting(undefined)} onConfirm={async () => {
          if (saved === deleting) setSaved(undefined);
          try {
            await api.deleteSecret(deleting);
          } finally {
            secrets.reload(); // also after a failure, such as a secret that is already gone
          }
        }}>
          The value is deleted from the vault and cannot be restored. New sandboxes do not get it.
        </Confirm>
      )}
    </div>
  );
}
