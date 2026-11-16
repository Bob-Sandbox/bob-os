import { useState } from "react";
import { useCaller } from "../components/Layout";
import { Button, Confirm, Empty, ErrorBox, Field, Loading, Notice, PageHeader, RawJson, Select } from "../components/ui";
import { hasMembers, projectSecretBlock } from "../lib/access";
import type { Secret } from "../lib/api";
import { dateTime } from "../lib/format";
import { useAction, useApi, useAsync } from "../lib/hooks";

const NAME = /^[A-Z][A-Z0-9_]*$/;

type Kind = "mine" | "project";

export function Secrets() {
  const api = useApi();
  const caller = useCaller();
  const members = hasMembers(caller);
  const block = projectSecretBlock(caller);
  const secrets = useAsync(() => api.secrets(), []);
  const mine = useAsync(() => (members ? api.mySecrets() : Promise.resolve([])), []);
  const [kind, setKind] = useState<Kind>(members && block ? "mine" : "project");
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [saved, setSaved] = useState<string>();
  const [deleting, setDeleting] = useState<{ name: string; kind: Kind }>();
  const save = useAction();
  const list = secrets.data ?? [];
  const myList = mine.data ?? [];
  const target = kind === "mine" ? myList : list;
  const noKey = secrets.data && mine.data && ![...list, ...myList].some((s) => s.name === "BOB_API_KEY");
  const nameOk = NAME.test(name);
  const reload = () => {
    secrets.reload();
    mine.reload();
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!nameOk || !value) return;
    const r = await save.run(() => (kind === "mine" ? api.setMySecret(name, value) : api.setSecret(name, value)));
    if (r) {
      setSaved(r.name);
      setName("");
      setValue("");
      reload();
    }
  };

  const table = (rows: Secret[], k: Kind, canDelete: boolean) => (
    <div className="table-wrap">
      <table className="table">
        <thead><tr><th>Name</th><th>Updated</th>{canDelete && <th />}</tr></thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.name}>
              <td className="mono">{s.name}</td>
              <td>{dateTime(s.updated_at)}</td>
              {canDelete && <td className="num"><Button small variant="danger" onClick={() => setDeleting({ name: s.name, kind: k })}>Delete</Button></td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );

  return (
    <div className="page">
      <PageHeader title="Secrets" subtitle="The vault. Values are encrypted at rest and never shown again. A sandbox gets BOB_API_KEY and the secrets that its agent and environment name." />
      {noKey && (
        <Notice tone="warning">
          <div>
            <strong>BOB_API_KEY is missing.</strong> Sessions cannot start without it. Set it below with your Bob API key, or run <code>bobos secrets set BOB_API_KEY{kind === "mine" ? " --mine" : ""}</code>.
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
          {members && !block && (
            <Field label="Store in">
              <Select<Kind> value={kind} onChange={(v) => { setKind(v); setSaved(undefined); }}
                options={[{ value: "mine", label: "My secrets" }, { value: "project", label: "Project secrets" }]} />
            </Field>
          )}
        </div>
        <div className="muted small">
          <code>GIT_TOKEN</code>, with the optional <code>GIT_USERNAME</code> (default <code>x-access-token</code>), lets Bob clone, push and open pull requests in a session's repository. Only the git proxy of a session with a repository uses them, and they never enter the sandbox.
        </div>
        <div className="form-actions">
          <Button variant="primary" type="submit" disabled={!nameOk || !value || save.busy}>{save.busy ? "Saving…" : target.some((s) => s.name === name) ? "Replace the value" : "Set secret"}</Button>
          {saved && <span className="success-text">Saved {saved}.</span>}
        </div>
        <ErrorBox error={save.error} title="The secret was not saved" />
      </form>
      <ErrorBox error={secrets.error} title="Cannot load the secrets" onRetry={secrets.reload} />
      <ErrorBox error={mine.error} title="Cannot load your secrets" onRetry={mine.reload} />
      {members ? (
        <>
          <div className="card">
            <div className="card-title">My secrets</div>
            {mine.loading ? <Loading /> : myList.length ? table(myList, "mine", true) : !mine.error && <div className="muted small">None.</div>}
          </div>
          <div className="card">
            <div className="card-title">Project secrets</div>
            {block && <div className="muted small">{block}</div>}
            {secrets.loading ? <Loading /> : list.length ? table(list, "project", !block) : !secrets.error && <div className="muted small">None.</div>}
          </div>
        </>
      ) : secrets.loading ? <Loading /> : list.length ? table(list, "project", true) : !secrets.error && <Empty title="No secrets yet">Set BOB_API_KEY first.</Empty>}
      {secrets.data && <RawJson value={{ secrets: list }} label="bobos secrets list" />}
      {deleting && (
        <Confirm title={`Delete ${deleting.name}`} confirmLabel="Delete" danger onClose={() => setDeleting(undefined)} onConfirm={async () => {
          if (saved === deleting.name) setSaved(undefined);
          try {
            await (deleting.kind === "mine" ? api.deleteMySecret(deleting.name) : api.deleteSecret(deleting.name));
          } finally {
            reload(); // also after a failure, such as a secret that is already gone
          }
        }}>
          The value is deleted from the vault and cannot be restored. New sandboxes do not get it.
        </Confirm>
      )}
    </div>
  );
}
