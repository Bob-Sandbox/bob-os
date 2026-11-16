import { useRef, useState } from "react";
import { useCaller } from "../components/Layout";
import { Button, ErrorBox, Field, Modal, Select } from "../components/ui";
import { messageBlock } from "../lib/access";
import type { RestartSession, Session } from "../lib/api";
import { useAction, useApi, useAsync } from "../lib/hooks";

/** Restart a session in place: stop its turn, clear a stuck run, optionally change the agent version. */
export function RestartDialog({ session, onSession, onClose }: { session: Session; onSession: (s: Session) => void; onClose: () => void }) {
  const api = useApi();
  const noMessage = messageBlock(useCaller(), session);
  const versions = useAsync(() => api.agentVersions(session.agent), [session.agent]);
  const [agentVersion, setAgentVersion] = useState("");
  const [message, setMessage] = useState("");
  const action = useAction();
  const restarting = useRef(false);

  const restart = async () => {
    if (restarting.current || action.busy) return;
    restarting.current = true;
    const body: RestartSession = {};
    if (agentVersion) body.agent_version = agentVersion === "latest" ? "latest" : Number(agentVersion);
    if (message.trim() && !noMessage) body.message = message;
    const s = await action.run(() => api.restartSession(session.id, body));
    restarting.current = false;
    if (s) {
      onSession(s);
      onClose();
    }
  };

  return (
    <Modal
      title="Restart the session"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={restart} disabled={action.busy}>{action.busy ? "Restarting…" : "Restart"}</Button>
        </>
      }
    >
      <p className="muted">
        Bob OS stops a running turn, clears a run that is stuck in the runner, and leaves the session idle. The workspace and
        Bob's conversation stay. A new agent version applies from the next turn.
      </p>
      <Field label="Agent version">
        <Select value={agentVersion} onChange={setAgentVersion} aria-label="Agent version"
          options={[{ value: "", label: `Keep v${session.agent_version}` }, { value: "latest", label: "Latest version" },
            ...[...(versions.data ?? [])].reverse().map((v) => ({ value: String(v.version), label: `v${v.version}` }))]} />
      </Field>
      <Field label="Message" hint={noMessage ?? "Optional. With a message, a turn starts at once."}>
        <textarea rows={3} value={message} onChange={(e) => setMessage(e.target.value)} disabled={!!noMessage}
          placeholder="What should Bob do next?" />
      </Field>
      <ErrorBox error={action.error} title="The session was not restarted" />
    </Modal>
  );
}
