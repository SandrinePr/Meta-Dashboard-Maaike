import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { META_POPUP_BLOCKED, metaForDisplay } from "./metaLoginDisplay.js";

export { metaForDisplay };

/**
 * Shared Meta login attempt state for Klant inrichten (and any future client-settings embed).
 * Hides the previous attempt's error while a new popup/tab login is in progress.
 */
export function useMetaLogin({
  clientId,
  loadClients,
  refreshMeta,
  onMetaReturnHandled,
  onError,
  onClearMetaError,
  onNotice,
}) {
  const [busy, setBusy] = useState("");
  const [popupBlocked, setPopupBlocked] = useState(false);
  const [pageIndex, setPageIndex] = useState(null);
  const [linkPhase, setLinkPhase] = useState("idle"); // idle | linking | aborted
  const [attemptError, setAttemptError] = useState("");
  const popupRef = useRef(null);
  const timerRef = useRef(null);
  const settledRef = useRef(false);
  const linkingRef = useRef(false);
  const detailAtStartRef = useRef("");
  const checkSeqRef = useRef(0);

  const clearAttemptErrors = useCallback(() => {
    setAttemptError("");
    setLinkPhase("idle");
    onError?.("");
    onClearMetaError?.();
  }, [onError, onClearMetaError]);

  const markSettled = useCallback(() => {
    settledRef.current = true;
    linkingRef.current = false;
  }, []);

  const stopWatching = useCallback(() => {
    if (timerRef.current) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  useEffect(() => () => stopWatching(), [stopWatching]);

  const finishSuccess = useCallback(
    (notice) => {
      markSettled();
      stopWatching();
      setBusy("");
      setLinkPhase("idle");
      setAttemptError("");
      onClearMetaError?.();
      onError?.("");
      if (notice) onNotice?.(notice);
      onMetaReturnHandled?.();
    },
    [markSettled, stopWatching, onClearMetaError, onError, onNotice, onMetaReturnHandled],
  );

  const finishFailure = useCallback(
    (message) => {
      markSettled();
      stopWatching();
      setBusy("");
      setLinkPhase("idle");
      const text = message || "De koppeling is mislukt. Probeer het opnieuw.";
      setAttemptError(text);
      // Show only in MetaConnectFlow; clear App/page leftovers from the prior attempt.
      onClearMetaError?.();
      onError?.("");
    },
    [markSettled, stopWatching, onClearMetaError, onError],
  );

  const confirmAccounts = useCallback(async () => {
    const seq = ++checkSeqRef.current;
    linkingRef.current = true;
    setLinkPhase("checking");
    setBusy("recheck");
    setAttemptError("");
    onError?.("");
    let sawPages = false;
    for (let attempt = 0; attempt < 8; attempt += 1) {
      if (checkSeqRef.current !== seq) return;
      try {
        const payload = await refreshMeta?.(clientId);
        if (payload?.pages) {
          sawPages = true;
          break;
        }
      } catch (exc) {
        if (attempt === 7 && checkSeqRef.current === seq) {
          finishFailure(exc.message || "De koppeling controleren lukte niet.");
          return;
        }
      }
      if (attempt < 7) {
        await new Promise((resolve) => window.setTimeout(resolve, 700));
      }
    }
    if (checkSeqRef.current !== seq) return;
    if (sawPages) {
      finishSuccess("Inloggen gelukt. Kies hieronder de juiste accounts.");
      return;
    }
    linkingRef.current = false;
    setBusy("");
    setLinkPhase("idle");
    setAttemptError(
      "De nieuwe accounts zijn nog niet zichtbaar. Gebruik ‘Koppeling controleren’. Er start geen tweede login.",
    );
  }, [clientId, refreshMeta, finishSuccess, finishFailure, onError]);

  const watchPopup = useCallback(
    (popup) => {
      stopWatching();
      timerRef.current = window.setInterval(() => {
        if (!popup.closed) return;
        stopWatching();
        popupRef.current = null;
        // Give BroadcastChannel / postMessage a moment to settle the attempt.
        window.setTimeout(async () => {
          if (settledRef.current) {
            setBusy("");
            return;
          }
          try {
            await loadClients?.();
          } catch {
            // Account choice does not depend on the client list.
          }
          if (settledRef.current) return;
          const payload = await refreshMeta?.(clientId).catch(() => null);
          const detail = String(payload?.status_detail || "").trim();
          const prior = String(detailAtStartRef.current || "").trim();
          if (!payload?.pages && detail && detail !== prior) {
            finishFailure(detail);
            return;
          }
          await confirmAccounts();
        }, 400);
      }, 500);
    },
    [stopWatching, loadClients, refreshMeta, clientId, finishFailure, confirmAccounts],
  );

  const startLogin = useCallback(
    async ({ forceSameTab = false } = {}) => {
      if (!clientId || linkingRef.current) return;
      settledRef.current = false;
      setPopupBlocked(false);
      setAttemptError("");
      // Open the window during the click itself. After waiting for the server the
      // browser no longer sees it as the user's own action and blocks it.
      let popup = null;
      if (!forceSameTab) {
        popup = window.open("", "maaike-meta-login", "popup=yes,width=720,height=780");
        if (!popup || popup.closed) {
          setPopupBlocked(true);
          setLinkPhase("idle");
          onError?.("");
          onClearMetaError?.();
          setAttemptError(META_POPUP_BLOCKED);
          return;
        }
        try {
          popup.document.title = "Meta openen";
          popup.document.body.textContent = "Even geduld, de login van Meta wordt geopend…";
        } catch {
          // Only a waiting text.
        }
      }
      linkingRef.current = true;
      setPageIndex(null);
      setLinkPhase("linking");
      onError?.("");
      onClearMetaError?.();
      onNotice?.("");
      setBusy("start");
      try {
        // Snapshot prior failure text so a closed popup does not revive it.
        try {
          const current = await refreshMeta?.(clientId);
          detailAtStartRef.current = String(current?.status_detail || "").trim();
        } catch {
          detailAtStartRef.current = "";
        }
        const payload = await api(`/api/clients/${clientId}/meta/start`, {
          method: "POST",
          body: { popup: !forceSameTab },
        });
        const url = payload.login_url || "";
        if (!url) {
          throw new Error("Meta gaf geen login-adres terug.");
        }
        if (forceSameTab) {
          window.location.assign(url);
          return;
        }
        if (popup.closed) {
          throw new Error("Het venster van Meta is gesloten voordat je kon inloggen. Probeer het opnieuw.");
        }
        popup.location.replace(url);
        popupRef.current = popup;
        onNotice?.("Log in bij Meta in het geopende venster. Dit scherm werkt verder als je terugkomt.");
        watchPopup(popup);
      } catch (exc) {
        popup?.close();
        linkingRef.current = false;
        setBusy("");
        setLinkPhase("idle");
        setAttemptError(exc.message);
        onClearMetaError?.();
        onError?.("");
      }
    },
    [clientId, onError, onClearMetaError, onNotice, watchPopup, refreshMeta],
  );

  /** Call when the parent receives an OAuth return (success or error) for this attempt. */
  const applyOauthReturn = useCallback(
    ({ ok, error } = {}) => {
      if (ok) {
        confirmAccounts();
        return;
      }
      finishFailure(error || "De koppeling is mislukt. Probeer het opnieuw.");
    },
    [confirmAccounts, finishFailure],
  );

  return {
    busy,
    setBusy,
    popupBlocked,
    pageIndex,
    setPageIndex,
    linkPhase,
    attemptError,
    setAttemptError,
    clearAttemptErrors,
    startLogin,
    applyOauthReturn,
    finishSuccess,
    markSettled,
  };
}
