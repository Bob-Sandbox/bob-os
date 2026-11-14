import { useCallback, useEffect, useRef } from "react";
import { useBlocker } from "react-router";
import { Button, Modal } from "./ui";

/**
 * Keep unsaved editor text: while `dirty`, leaving the page in the app asks first, and a reload
 * or a closed tab gets the browser's own warning. `allowNext()` lets the next navigation pass,
 * for example the one after a successful apply.
 */
export function useUnsavedGuard(dirty: boolean, what = "your changes") {
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const allowRef = useRef(false);

  const blocker = useBlocker(({ currentLocation, nextLocation }) => {
    if (allowRef.current || !dirtyRef.current) return false;
    return currentLocation.pathname !== nextLocation.pathname || currentLocation.search !== nextLocation.search;
  });

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const allowNext = useCallback(() => {
    allowRef.current = true;
  }, []);

  const dialog =
    blocker.state === "blocked" ? (
      <Modal
        title="Leave without applying?"
        onClose={() => blocker.reset()}
        footer={
          <>
            <Button variant="primary" onClick={() => blocker.reset()}>Stay and keep editing</Button>
            <Button variant="danger" onClick={() => blocker.proceed()}>Leave and discard</Button>
          </>
        }
      >
        <p className="confirm-text">This page has edits that are not applied. If you leave, {what} are lost.</p>
      </Modal>
    ) : null;

  return { allowNext, dialog };
}
