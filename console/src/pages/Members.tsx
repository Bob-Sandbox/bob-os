import { useState } from "react";
import { useCaller } from "../components/Layout";
import { Badge, Button, Confirm, Empty, ErrorBox, Field, Loading, Modal, Notice, PageHeader, Select } from "../components/ui";
import type { ApiKey, Role } from "../lib/api";
import { ago, dateTime } from "../lib/format";
import { useAction, useApi, useAsync } from "../lib/hooks";

const KEY_NAME = /^[A-Za-z0-9._-]{1,40}$/;
const RESERVED = ["installation", "bobos"];

/** The keys of the project: one key for each member (PROJECTS section 5). */
export function Members() {
  const api = useApi();
  const caller = useCaller();
  const keys = useAsync(() => api.keys(), []);
  const [creating, setCreating] = useState(false);
  const [revoking, setRevoking] = useState<ApiKey>();
  const list = keys.data ?? [];
  return (
    <div className="page">
      <PageHeader
        title="Members"
        subtitle={<>Manage the API keys of <span className="mono">{caller.project}</span></>}
        actions={<Button variant="primary" onClick={() => setCreating(true)}>New key</Button>}
      />
      <ErrorBox error={keys.error} title="Cannot load the keys" onRetry={keys.reload} />
      {keys.loading ? <Loading /> : list.length ? (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Name</th><th>Role</th><th>Prefix</th><th>Created</th><th>Last used</th><th>Status</th><th /></tr></thead>
            <tbody>
              {list.map((k) => (
                <tr key={k.id}>
                  <td><span className="row-title">{k.name}</span><div className="row-sub mono">{k.id}</div></td>
                  <td>{k.role}</td>
                  <td className="mono">{k.prefix}…</td>
                  <td className="nowrap" title={dateTime(k.created_at)}>{ago(k.created_at)}</td>
                  <td className="nowrap" title={k.last_used_at ? dateTime(k.last_used_at) : undefined}>{k.last_used_at ? ago(k.last_used_at) : <span className="muted">never</span>}</td>
                  <td>{k.revoked_at ? <Badge title={dateTime(k.revoked_at)}>revoked</Badge> : <Badge tone="success">active</Badge>}</td>
                  <td className="num">{!k.revoked_at && <Button small variant="danger" onClick={() => setRevoking(k)}>Revoke</Button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : !keys.error && <Empty title="No keys yet" />}
      {creating && <NewKeyDialog onClose={() => { setCreating(false); keys.reload(); }} />}
      {revoking && (
        <Confirm title={`Revoke ${revoking.name}`} confirmLabel="Revoke" danger onClose={() => setRevoking(undefined)} onConfirm={async () => {
          try {
            await api.revokeKey(revoking.id);
          } finally {
            keys.reload();
          }
        }}>
          The key stops working at once. Its sessions and secrets stay.
        </Confirm>
      )}
    </div>
  );
}

function NewKeyDialog({ onClose }: { onClose: () => void }) {
  const api = useApi();
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("member");
  const [created, setCreated] = useState<ApiKey & { token: string }>();
  const create = useAction();
  const ok = KEY_NAME.test(name) && !RESERVED.includes(name.toLowerCase());

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ok) return;
    const k = await create.run(() => api.createKey(name, role));
    if (k) setCreated(k);
  };

  if (created) {
    const login = `bobos login ${window.location.origin} --token-stdin`;
    return (
      <Modal title={`Key for ${created.name}`} onClose={onClose} footer={<Button variant="primary" onClick={onClose}>Done</Button>}>
        <Notice tone="warning">Copy the token now. It cannot be shown again.</Notice>
        <CopyBlock label="Token" text={created.token} />
        <CopyBlock label="Command for the member" text={login} />
      </Modal>
    );
  }
  return (
    <Modal title="New key" onClose={onClose} footer={
      <>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" type="submit" form="new-key" disabled={!ok || create.busy}>{create.busy ? "Creating…" : "Create"}</Button>
      </>
    }>
      <form id="new-key" className="form-grid" onSubmit={submit}>
        <Field label="Name" hint={name && !ok ? "Letters, digits, dot, dash and underscore." : undefined}>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="dana" autoComplete="off" spellCheck={false} />
        </Field>
        <Field label="Role">
          <Select<Role> value={role} onChange={setRole} options={[{ value: "member", label: "member" }, { value: "admin", label: "admin" }]} />
        </Field>
      </form>
      <ErrorBox error={create.error} title="The key was not created" />
    </Modal>
  );
}

function CopyBlock({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="field">
      <span className="field-label">{label}</span>
      <div className="copy-row">
        <pre className="code-block mono">{text}</pre>
        <Button small onClick={() => navigator.clipboard?.writeText(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); })}>{copied ? "Copied" : "Copy"}</Button>
      </div>
    </div>
  );
}
