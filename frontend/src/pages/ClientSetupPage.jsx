import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, apiUrl } from "../api.js";
import { planningMonthOptions } from "../planningMonths.js";
import { firstOpenSetupStep, setupStepAfterClick } from "../setupNavigation.js";
import MetaConnectFlow from "../components/MetaConnectFlow.jsx";
import { metaForDisplay } from "../metaLoginDisplay.js";
import { dashboardClientsUrl, notifyMetaOauthResult } from "../oauthBridge.js";
import { useMetaLogin } from "../useMetaLogin.js";
import { reconcileConfirmStatus, reconcilePdfStatus } from "../onboardingReconcile.js";
import { createClientOnce } from "../clientActions.js";
import { runVerified } from "../verifiedAction.js";

const STEPS = [
  { id: 1, title: "Klantgegevens en accounts", short: "Klant en accounts" },
  { id: 2, title: "Canva-onboarding", short: "Canva-onboarding" },
  { id: 3, title: "Gegevens controleren", short: "Gegevens controleren" },
  { id: 4, title: "Figma en afronden", short: "Figma en afronden" },
];
const FIGMA_PROGRESS = [
  { label: "URL controleren.", pct: 20 },
  { label: "Bestand openen.", pct: 55 },
  { label: "Inhoud ophalen.", pct: 80 },
  { label: "Gereed.", pct: 100 },
];

const STRATEGY_FOCUS = [
  {
    id: "doelgroep:0",
    tab: "Doelgroep",
    question: "Wie wil je bereiken?",
    keys: ["bedrijfsomschrijving", "doelgroep", "sectoren", "geografische_regio"],
  },
  {
    id: "doelgroep:1",
    tab: "Doelgroep",
    question: "Wat bieden jullie aan?",
    keys: ["producten_diensten"],
  },
  {
    id: "doelen:0",
    tab: "Doelen",
    question: "Wat wil je met de posts bereiken?",
    keys: ["gewenste_socialresultaten", "korte_termijn_doelen", "lange_termijn_doelen", "platforms"],
  },
  { id: "doelen:1", tab: "Doelen", question: "Welk cijfer wil je halen?", keys: [], panel: "targets" },
  {
    id: "strategie:0",
    tab: "Strategie",
    question: "Wat maakt dit merk onderscheidend?",
    keys: ["onderscheidend_vermogen", "contentkeuzes", "frequentie_beperkingen"],
  },
  {
    id: "strategie:1",
    tab: "Strategie",
    question: "Welk materiaal is er?",
    keys: ["beschikbaar_beeld", "nieuw_materiaal"],
  },
  { id: "strategie:2", tab: "Strategie", question: "Ontwerp en voorstellen", keys: [], panel: "design" },
  { id: "strategie:3", tab: "Strategie", question: "Wie zijn de concurrenten?", keys: [], panel: "competitors" },
  { id: "schrijfstijl:0", tab: "Schrijfstijl", question: "Hoe moeten de posts klinken?", keys: ["tone_of_voice"], panel: "prompt" },
];

const STRATEGY_TABS = ["Doelgroep", "Doelen", "Strategie", "Schrijfstijl"];
const REVIEW_GROUPS = [
  { tab: "Bedrijfsinformatie", keys: ["bedrijfsomschrijving", "website", "sectoren", "geografische_regio", "producten_diensten", "contactpersonen"] },
  { tab: "Doelgroep", keys: ["doelgroep"] },
  { tab: "Doelen en KPI's", keys: ["gewenste_socialresultaten", "korte_termijn_doelen", "lange_termijn_doelen"] },
  { tab: "Contentstrategie en contentpijlers", keys: ["contentkeuzes", "contentpijlers"] },
  { tab: "Tone of voice", keys: ["tone_of_voice"] },
  { tab: "Platforms", keys: ["platforms"] },
  { tab: "Credit verdeling", keys: ["frequentie_beperkingen"] },
  { tab: "Beschikbaar beeldmateriaal", keys: ["beschikbaar_beeld"] },
  { tab: "Samenwerkingen", keys: ["tags_samenwerkingen"] },
  { tab: "Concurrenten", keys: ["concurrenten"] },
  { tab: "Overige relevante gegevens", keys: ["onderscheidend_vermogen", "reactiebeleid"] },
];

function notApplicableMap(fields) {
  const raw = fields?.not_applicable;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const next = {};
  for (const [key, value] of Object.entries(raw)) {
    if (value) next[key] = true;
  }
  return next;
}

function incompleteReviewLabels(source, notApplicable) {
  return REVIEW_GROUPS.filter((group) => {
    if (notApplicable?.[group.keys[0]]) return false;
    return !reviewGroupValue(group, source, false).trim();
  }).map((group) => group.tab);
}

function reviewInfoMessage(labels) {
  if (!labels.length) return "";
  if (labels.length === 1) return `${labels[0]} is nog leeg. Je kunt toch verdergaan.`;
  return `Deze velden zijn nog leeg: ${labels.join(", ")}. Je kunt toch verdergaan.`;
}

function reviewGroupValue(group, source, editing) {
  const parts = group.keys.map((key) => String(source?.[key] ?? ""));
  const restEmpty = parts.slice(1).every((part) => !part.trim());
  if (editing && restEmpty) return parts[0];
  return parts
    .map((part) => part.trim())
    .filter(Boolean)
    .join("\n\n");
}

function reviewFieldSnapshot(fields) {
  const next = {};
  for (const group of REVIEW_GROUPS) {
    for (const key of group.keys) next[key] = String(fields?.[key] ?? "");
  }
  return next;
}

function proposalSnapshot(fields) {
  const pending = fields?.pending_proposal;
  if (!pending || typeof pending !== "object") return {};
  return {
    start_answers: pending.start_answers || {},
    strategy_fields: pending.strategy_fields || {},
  };
}

function GrowingText({ value, editing, placeholder, onChange }) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const field = ref.current;
    if (!field) return;
    field.style.height = "auto";
    field.style.height = `${field.scrollHeight}px`;
  }, [value, editing]);
  return (
    <textarea
      ref={ref}
      className="grow-field"
      rows={1}
      readOnly={!editing}
      value={value}
      placeholder={placeholder}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}
const PDF_PROGRESS = [
  { label: "PDF uploaden.", pct: 15 },
  { label: "Document uitlezen.", pct: 40 },
  { label: "Gegevens analyseren.", pct: 70, estimate: true },
  { label: "Gegevens klaarzetten.", pct: 90 },
  { label: "Gereed.", pct: 100 },
];

/** Strategy answers that feed AI as this client's prompt context. */
const CLIENT_PROMPT_KEYS = new Set([
  "tone_of_voice",
  "bedrijfsomschrijving",
  "onderscheidend_vermogen",
  "gewenste_socialresultaten",
  "platforms",
]);

function statusClass(kind) {
  if (kind === "ready") return "setup-status is-ready";
  if (kind === "review") return "setup-status is-review";
  if (kind === "todo") return "setup-status is-todo";
  if (kind === "optional") return "setup-status is-optional";
  return "setup-status";
}

function StatusPill({ kind, label }) {
  return <span className={statusClass(kind)}>{label}</span>;
}

/** Mirror backend _pending_user_questions required keys for live form state. */
function computeMissingRequired(answers, questions, notApplicable) {
  const missing = [];
  for (const question of questions || []) {
    if (!question.required_for_complete) continue;
    const key = question.key;
    if (notApplicable?.[key]) continue;
    const value = String(answers?.[key] || "").trim();
    if (!value) {
      missing.push(key);
      continue;
    }
    if (key === "geografische_regio") {
      const lowered = value.toLowerCase();
      if (
        lowered.includes("niet expliciet") ||
        lowered.includes("open") ||
        lowered.includes("onbekend")
      ) {
        missing.push(key);
      }
    }
  }
  return missing;
}

function mergeAnswersPreferLocal(serverAnswers, localAnswers) {
  const merged = { ...(serverAnswers || {}) };
  for (const [key, value] of Object.entries(localAnswers || {})) {
    if (String(value || "").trim()) merged[key] = value;
  }
  return merged;
}

function fillHint(label) {
  const text = String(label || "dit veld").trim();
  const lower = text.charAt(0).toLowerCase() + text.slice(1);
  return lower.startsWith("de ") ? `Vul ${lower} in` : `Vul de ${lower} in`;
}

const COMPANY_FIELDS = [
  { key: "bedrijfsomschrijving", label: "Bedrijfsomschrijving" },
  { key: "sectoren", label: "Sectoren" },
  { key: "geografische_regio", label: "Geografisch werkgebied" },
  { key: "producten_diensten", label: "Producten / diensten" },
  { key: "contactpersonen", label: "Contactpersonen" },
];

function websiteCandidate(value) {
  const text = String(value || "").trim();
  const explicit = text.match(/https?:\/\/[^\s<>"')\]]+/i);
  if (explicit) return explicit[0].replace(/[.,;]+$/, "");
  const bare = text.match(/[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:\/[^\s<>"')\]]*)?/i);
  return bare ? bare[0].replace(/[.,;]+$/, "") : "";
}

function looksLikeWebsite(value) {
  const text = websiteCandidate(value);
  if (!text || /\s/.test(text)) return false;
  try {
    const withScheme = /^https?:\/\//i.test(text) ? text : `https://${text}`;
    const url = new URL(withScheme);
    const host = url.hostname.toLowerCase().replace(/\.$/, "");
    if (!host || host === "localhost" || host.endsWith(".local") || host.endsWith(".internal")) return false;
    if (/^(127\.|10\.|0\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[0-1])\.)/.test(host)) return false;
    if (host.includes(":")) return false;
    return host.includes(".");
  } catch {
    return false;
  }
}

function dutchSaveError(exc) {
  const raw = String(exc?.message || exc || "").trim();
  if (!raw || /failed to fetch|networkerror|load failed/i.test(raw)) {
    return "Er kwam geen antwoord van HAMSTER. Probeer het over een ogenblik opnieuw.";
  }
  return raw.length < 280 ? raw : "Opslaan lukte niet. Probeer het opnieuw.";
}

const AUTOSAVE_DELAY_MS = 800;
const DRAFT_STORAGE_PREFIX = "maaike.setup.draft.v1:";

function draftStorageKey(clientId) {
  return `${DRAFT_STORAGE_PREFIX}${clientId}`;
}

function readStoredDraft(clientId) {
  if (!clientId) return null;
  try {
    const raw = localStorage.getItem(draftStorageKey(clientId));
    const draft = raw ? JSON.parse(raw) : null;
    if (draft?.clientId != null && String(draft.clientId) !== String(clientId)) return null;
    return draft;
  } catch {
    return null;
  }
}

function writeStoredDraft(clientId, draft) {
  if (!clientId) return;
  try {
    localStorage.setItem(
      draftStorageKey(clientId),
      JSON.stringify({ ...draft, clientId, dirty: true, updatedAt: Date.now() }),
    );
  } catch {
    // private mode / quota
  }
}

function clearStoredDraft(clientId) {
  if (!clientId) return;
  try {
    localStorage.removeItem(draftStorageKey(clientId));
  } catch {
    // ignore
  }
}

function resolveFigma(urlValue, keyValue) {
  let key = String(keyValue || "").trim();
  const url = String(urlValue || "").trim();
  if (!key && url) {
    const match = url.match(/figma\.com\/(?:file|design)\/([a-zA-Z0-9]+)/);
    key = match ? match[1] : "";
  }
  return {
    key,
    url: url || (key ? `https://www.figma.com/design/${key}` : ""),
  };
}

function snapshotEquals(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

export default function ClientSetupPage({
  client,
  isNew = false,
  oauthClientId,
  chooseClient,
  loadClients,
  metaChoice,
  metaError,
  popupReturn = false,
  onMetaReturnHandled,
  onNotice,
  onError,
  onClearMetaError,
  onFinished,
  onFetchPosts,
  onOpenPrompts,
  onOpenFigmaPlanning,
  startOnAccounts = false,
}) {
  // A new client and a Meta return start on step 1. Any other client opens on the first
  // unfinished step, once its saved data is known (step 0 = still loading).
  const oauthReturn =
    typeof window !== "undefined" &&
    (new URLSearchParams(window.location.search).get("meta") === "choose" ||
      Boolean(new URLSearchParams(window.location.search).get("meta_error")) ||
      new URLSearchParams(window.location.search).get("step") === "2");
  const [step, setStep] = useState(
    startOnAccounts || oauthReturn || isNew || !(client || oauthClientId) ? 1 : 0,
  );
  const [strategyFocus, setStrategyFocus] = useState("doelgroep:0");
  const [name, setName] = useState(client?.name || "");
  const [clientId, setClientId] = useState(client?.id || null);
  const [busy, setBusy] = useState("");
  const [localError, setLocalError] = useState("");
  const [localNotice, setLocalNotice] = useState("");
  const [meta, setMeta] = useState(null);
  const [disconnectOpen, setDisconnectOpen] = useState(false);
  const [popupStuck, setPopupStuck] = useState(false);
  const [strategy, setStrategy] = useState(null);
  const [figma, setFigma] = useState(null);
  const [comparison, setComparison] = useState(null);
  const [canvaUrl, setCanvaUrl] = useState("");
  const [figmaUrl, setFigmaUrl] = useState("");
  const [figmaKey, setFigmaKey] = useState("");
  const [competitorInput, setCompetitorInput] = useState("");
  const [importPreview, setImportPreview] = useState(null);
  const [importNote, setImportNote] = useState("");
  const [proposalDraft, setProposalDraft] = useState(null);
  const [pdfPhase, setPdfPhase] = useState("");
  const [nameWarning, setNameWarning] = useState("");
  const [editingGroup, setEditingGroup] = useState("");
  const [figmaPhase, setFigmaPhase] = useState("");
  const [setupComplete, setSetupComplete] = useState(false);
  const nameChoiceRef = useRef(null);
  const [canvaImportHint, setCanvaImportHint] = useState("");
  const [canvaConnect, setCanvaConnect] = useState(null);
  const pdfInputRef = useRef(null);
  const [saveStatus, setSaveStatus] = useState("idle"); // idle | saving | saved | error
  const [targetDraft, setTargetDraft] = useState({
    metric_name: "",
    target_value: "",
    unit: "",
    platform: "instagram",
    notes: "",
  });
  const nameRef = useRef(null);
  const [websiteDraft, setWebsiteDraft] = useState("");
  const websiteDraftRef = useRef("");
  const lastReadWebsiteRef = useRef("");
  const websiteReadInflightRef = useRef(null);
  const oauthSettledFromProps = useRef(false);
  const answersDraftRef = useRef({});
  const canvaDraftRef = useRef("");
  const figmaUrlDraftRef = useRef("");
  const figmaKeyDraftRef = useRef("");
  const nameDraftRef = useRef(client?.name || "");
  const autosaveTimerRef = useRef(null);
  const saveChainRef = useRef(Promise.resolve());
  const lastSyncedRef = useRef(null);
  const strategyRef = useRef(null);
  const dirtyRef = useRef(false);
  const viewGenerationRef = useRef(0);
  const boundClientRef = useRef(client?.id || null);
  const pdfLockRef = useRef(false);
  const pdfWatchRef = useRef(0);
  const suspendAutosaveRef = useRef(false);
  const saveEpochRef = useRef(0);
  const metaSeqRef = useRef(0);
  const reloadSeqRef = useRef(0);

  // oauthClientId is only for OAuth return; never reuse the sidebar selection for a new client.
  const activeId = clientId || client?.id || (isNew ? null : oauthClientId) || null;
  const returnHref = dashboardClientsUrl({
    clientId: activeId,
    metaChoose: !metaError,
    error: metaError || "",
  });

  const reportError = useCallback(
    (message) => {
      const text = message || "";
      setLocalError(text);
      onError(text);
    },
    [onError],
  );

  const reportNotice = useCallback(
    (message) => {
      const text = message || "";
      setLocalNotice(text);
      onNotice(text);
    },
    [onNotice],
  );

  const refreshMeta = useCallback(
    async (id = activeId) => {
      if (!id) {
        setMeta(null);
        return null;
      }
      const seq = ++metaSeqRef.current;
      const payload = await api(`/api/clients/${id}/meta`);
      if (seq !== metaSeqRef.current) return payload;
      setMeta(payload);
      return payload;
    },
    [activeId],
  );

  const {
    busy: loginBusy,
    popupBlocked,
    pageIndex,
    setPageIndex,
    linkPhase,
    attemptError,
    startLogin,
    applyOauthReturn,
  } = useMetaLogin({
    clientId: activeId,
    loadClients,
    refreshMeta,
    onMetaReturnHandled,
    onError: reportError,
    onClearMetaError,
    onNotice: reportNotice,
  });

  const actionBusy = loginBusy || busy;

  const reloadContent = useCallback(
    async (id = activeId, { preserveDraft = true } = {}) => {
      if (!id) {
        setStrategy(null);
        strategyRef.current = null;
        setFigma(null);
        setComparison(null);
        return null;
      }
      const ticket = viewGenerationRef.current;
      const seq = ++reloadSeqRef.current;
      const [strat, fig, cmp] = await Promise.all([
        api(`/api/clients/${id}/strategy`),
        api(`/api/clients/${id}/figma-planning`),
        api(`/api/clients/${id}/comparison`),
      ]);
      if (
        seq !== reloadSeqRef.current ||
        ticket !== viewGenerationRef.current ||
        String(boundClientRef.current) !== String(id)
      ) {
        return null;
      }
      const stored = preserveDraft ? readStoredDraft(id) : null;
      const memoryAnswers =
        preserveDraft && String(boundClientRef.current) === String(id) ? answersDraftRef.current : {};
      const draftAnswers = stored?.start_answers || {};
      const mergedAnswers = preserveDraft
        ? mergeAnswersPreferLocal(
            mergeAnswersPreferLocal(strat.start_answers, draftAnswers),
            memoryAnswers,
          )
        : strat.start_answers || {};
      const nextStrategy = {
        ...strat,
        start_answers: mergedAnswers,
        missing_required: computeMissingRequired(
          mergedAnswers,
          strat.questions || [],
          notApplicableMap(strat.strategy_fields),
        ),
      };
      answersDraftRef.current = mergedAnswers;
      strategyRef.current = nextStrategy;
      setStrategy(nextStrategy);
      const nextWebsite = String(mergedAnswers.website || "").trim();
      websiteDraftRef.current = nextWebsite;
      setWebsiteDraft(nextWebsite);
      if (!lastReadWebsiteRef.current && nextWebsite) lastReadWebsiteRef.current = nextWebsite;
      setProposalDraft(strat.pending_proposal || null);
      setFigma(fig);
      setComparison(cmp);

      const fields = strat.strategy_fields || {};
      const serverCanva = String(fields.canva_strategy_url || fields.canva_url || "").trim();
      const draftCanva = preserveDraft
        ? String(stored?.canvaUrl || canvaDraftRef.current || "").trim()
        : "";
      const nextCanva = draftCanva || serverCanva;
      canvaDraftRef.current = nextCanva;
      setCanvaUrl(nextCanva);

      const conn = fig.connection || {};
      const serverFigmaUrl = String(conn.source_url || "").trim();
      const serverFigmaKey = String(conn.file_key || "").trim();
      const draftFigmaUrl = preserveDraft
        ? String(stored?.figmaUrl || figmaUrlDraftRef.current || "").trim()
        : "";
      const draftFigmaKey = preserveDraft
        ? String(stored?.figmaKey || figmaKeyDraftRef.current || "").trim()
        : "";
      const nextFigmaUrl = draftFigmaUrl || serverFigmaUrl;
      const nextFigmaKey = draftFigmaKey || serverFigmaKey;
      figmaUrlDraftRef.current = nextFigmaUrl;
      figmaKeyDraftRef.current = nextFigmaKey;
      setFigmaUrl(nextFigmaUrl);
      setFigmaKey(nextFigmaKey);

      lastSyncedRef.current = {
        name: nameDraftRef.current || "",
        start_answers: strat.start_answers || {},
        notApplicable: notApplicableMap(strat.strategy_fields),
        reviewFields: reviewFieldSnapshot(strat.strategy_fields),
        proposalFields: proposalSnapshot(strat.strategy_fields),
        canvaUrl: serverCanva,
        figmaUrl: serverFigmaUrl,
        figmaKey: serverFigmaKey,
      };
      return nextStrategy;
    },
    [activeId],
  );

  useEffect(() => {
    if (client?.id && client.id !== clientId) {
      setClientId(client.id);
      setName(client.name || "");
      nameDraftRef.current = client.name || "";
    }
  }, [client?.id, client?.name, clientId]);

  useEffect(() => {
    viewGenerationRef.current += 1;
    boundClientRef.current = activeId;
    answersDraftRef.current = {};
    setImportPreview(null);
    setImportNote("");
    setSaveStatus("idle");
    setBusy("");
    dirtyRef.current = false;
    lastReadWebsiteRef.current = "";
    if (autosaveTimerRef.current) {
      window.clearTimeout(autosaveTimerRef.current);
      autosaveTimerRef.current = null;
    }
  }, [activeId]);

  useEffect(() => {
    if (popupReturn) return;
    if (!activeId) {
      setStep(1);
      window.setTimeout(() => nameRef.current?.focus(), 50);
      return;
    }
    const fail = (exc) => {
      reportError(exc.message);
      setStep((current) => current || 1);
    };
    refreshMeta()
      .then((payload) => {
        const first = payload?.pages?.selectable?.[0];
        if (first) setPageIndex(first.index);
      })
      .catch(fail);
    // Drafts are cleared when activeId changes; preserveDraft keeps in-progress
    // answers across Meta OAuth returns (metaChoice) and sibling reloads.
    reloadContent(activeId, { preserveDraft: true }).catch(fail);
  }, [activeId, metaChoice, popupReturn, refreshMeta, reloadContent, reportError, setPageIndex]);

  const refreshCanvaConnect = useCallback(() => {
    return api("/api/canva/status")
      .then((payload) => {
        setCanvaConnect(payload);
        return payload;
      })
      .catch(() => {
        setCanvaConnect(null);
        return null;
      });
  }, []);

  useEffect(() => {
    refreshCanvaConnect();
    try {
      const params = new URLSearchParams(window.location.search);
      const canvaFlag = params.get("canva");
      if (canvaFlag === "connected") {
        setLocalNotice("Canva-account gekoppeld. Je kunt nu voorstellen ophalen uit een ontwerplink.");
        refreshCanvaConnect();
      } else if (canvaFlag === "denied" || canvaFlag === "error") {
        setCanvaImportHint(
          params.get("detail") ||
            "Canva-koppeling mislukt of geweigerd. PDF-import blijft beschikbaar.",
        );
      }
    } catch {
      /* ignore */
    }
  }, [refreshCanvaConnect]);

  async function connectCanvaAccount() {
    setBusy("canva-oauth");
    setLocalError("");
    try {
      const started = await api("/api/canva/oauth/start", { method: "POST", body: {} });
      if (started?.authorize_url) {
        window.location.assign(started.authorize_url);
        return;
      }
      setCanvaImportHint("Canva OAuth start gaf geen authorize_url.");
    } catch (exc) {
      setCanvaImportHint(exc.message || dutchSaveError(exc));
    } finally {
      setBusy("");
    }
  }

  async function disconnectCanvaAccount() {
    setBusy("canva-oauth");
    setLocalError("");
    try {
      const status = await api("/api/canva/oauth/disconnect", { method: "POST", body: {} });
      setCanvaConnect(status);
      setLocalNotice("Canva-koppeling verbroken. PDF-import blijft beschikbaar.");
    } catch (exc) {
      setLocalError(exc.message || dutchSaveError(exc));
    } finally {
      setBusy("");
    }
  }

  useEffect(() => {
    if (!popupReturn) return;
    notifyMetaOauthResult({
      ok: !metaError,
      clientId: activeId,
      error: metaError || null,
    });
    window.setTimeout(() => {
      try {
        window.close();
      } catch {
        // browsers may block close
      }
      window.setTimeout(() => setPopupStuck(true), 250);
    }, 150);
  }, [popupReturn, metaError, activeId]);

  // Apply OAuth result from the opener (BroadcastChannel / query) once per return.
  useEffect(() => {
    if (popupReturn) return;
    if (!metaChoice && !metaError) {
      oauthSettledFromProps.current = false;
      return;
    }
    if (oauthSettledFromProps.current) return;
    oauthSettledFromProps.current = true;
    if (metaChoice) {
      applyOauthReturn({ ok: true });
      setStep(1);
      refreshMeta()
        .then((payload) => {
          const first = payload?.pages?.selectable?.[0];
          if (first) setPageIndex(first.index);
        })
        .catch((exc) => reportError(exc.message));
      return;
    }
    applyOauthReturn({ ok: false, error: metaError });
    setStep(1);
  }, [popupReturn, metaChoice, metaError, applyOauthReturn, refreshMeta, reportError, setPageIndex]);

  const answers = strategy?.start_answers || {};
  const questions = strategy?.questions || [];
  const notApplicable = notApplicableMap(strategy?.strategy_fields);
  const targets = strategy?.targets || [];
  const competitors = (comparison?.competitors || [])
    .map((c) => (typeof c === "string" ? c : c.username || c.name || ""))
    .filter(Boolean);
  const figmaConnected = Boolean(figma?.connection?.last_synced_at);
  const canvaFilled = Boolean(canvaUrl.trim());
  const figmaFilled = figmaConnected;
  const metaConnected = Boolean(meta?.connected);
  const nameOk = Boolean((name || "").trim()) && Boolean(activeId);
  const websiteValue = String(answers.website || websiteDraft || "").trim();
  const websiteOk = looksLikeWebsite(websiteValue);
  const serverProposal =
    strategy?.pending_proposal && typeof strategy.pending_proposal === "object"
      ? strategy.pending_proposal
      : null;
  const activeProposal = proposalDraft || serverProposal;
  const reviewSource = activeProposal
    ? {
        ...(activeProposal.start_answers || {}),
        ...(activeProposal.strategy_fields || {}),
      }
    : {
        ...(answers || {}),
        ...(strategy?.strategy_fields || {}),
      };
  const firstStepsReady =
    nameOk && websiteOk && metaConnected && Boolean(strategy?.strategy_pdf?.available);
  const canFinish = firstStepsReady && figmaConnected;
  const pdfMissing = Boolean(strategy?.strategy_pdf?.needs_reupload);
  // Confirmed data only needs its file back; reading the PDF again is not necessary.
  const pdfReplaceOnly =
    pdfMissing && Boolean(strategy?.strategy_fields?.proposal_confirmed_at) && !activeProposal;
  const reviewInfo = reviewInfoMessage(incompleteReviewLabels(reviewSource, notApplicable));

  function stepStatus(stepId) {
    if (stepId === 1) {
      if (!nameOk || !websiteOk) return { kind: "todo", label: "Nog invullen" };
      if (metaConnected) return { kind: "ready", label: "Klaar" };
      if (meta?.pages) return { kind: "review", label: "Controleren" };
      return { kind: "todo", label: "Nog koppelen" };
    }
    if (stepId === 2) {
      return strategy?.strategy_pdf?.available
        ? { kind: "ready", label: "Klaar" }
        : { kind: "todo", label: pdfMissing ? "Opnieuw uploaden" : "Nog uploaden" };
    }
    if (stepId === 3) {
      if (activeProposal) return { kind: "review", label: "Controleren" };
      if (strategy?.strategy_fields?.proposal_confirmed_at) return { kind: "ready", label: "Klaar" };
      if (!incompleteReviewLabels(reviewSource, notApplicable).length) {
        return { kind: "ready", label: "Klaar" };
      }
      return { kind: "todo", label: "Nog controleren" };
    }
    return canFinish ? { kind: "ready", label: "Klaar" } : { kind: "todo", label: "Nog afronden" };
  }

  const openStep = firstOpenSetupStep({
    nameOk,
    websiteOk,
    metaConnected,
    pdfAvailable: Boolean(strategy?.strategy_pdf?.available),
    reviewReady: stepStatus(3).kind === "ready",
    finished: !activeProposal && Boolean(strategy?.strategy_fields?.setup_finished_at),
  });
  const setupLoaded = Boolean(client && strategy && meta && figma);
  useEffect(() => {
    if (step === 0 && setupLoaded) setStep(openStep);
  }, [step, setupLoaded, openStep]);

  function currentDraftPayload() {
    return {
      name: String(nameDraftRef.current || "").trim(),
      start_answers: {
        ...((strategyRef.current || strategy)?.start_answers || {}),
        ...(answersDraftRef.current || {}),
      },
      canvaUrl: String(canvaDraftRef.current || "").trim(),
      figmaUrl: String(figmaUrlDraftRef.current || "").trim(),
      figmaKey: String(figmaKeyDraftRef.current || "").trim(),
    };
  }

  function persistClientDraft(id = activeId) {
    if (!id) return;
    writeStoredDraft(id, currentDraftPayload());
  }

  function markDirtyAndSchedule() {
    if (!activeId) return;
    dirtyRef.current = true;
    persistClientDraft(activeId);
    if (autosaveTimerRef.current) window.clearTimeout(autosaveTimerRef.current);
    autosaveTimerRef.current = window.setTimeout(() => {
      flushAutosave().catch(() => {});
    }, AUTOSAVE_DELAY_MS);
  }

  async function flushAutosave() {
    if (!activeId) return true;
    if (autosaveTimerRef.current) {
      window.clearTimeout(autosaveTimerRef.current);
      autosaveTimerRef.current = null;
    }
    const run = async () => {
      const epoch = saveEpochRef.current;
      if (suspendAutosaveRef.current) return true;
      const clientAtStart = activeId;
      const ticket = viewGenerationRef.current;
      const draft = currentDraftPayload();
      const stratSnapshot = strategyRef.current || strategy || {
        account_info: {},
        strategy_fields: {},
        source_notes: [],
        questions: [],
      };
      const stillHere = () =>
        viewGenerationRef.current === ticket &&
        String(boundClientRef.current) === String(clientAtStart);
      const previous = lastSyncedRef.current;
      const needsName =
        draft.name && (!previous || draft.name !== String(previous.name || "").trim());
      const notApplicable = notApplicableMap((strategyRef.current || {}).strategy_fields);
      const reviewFields = reviewFieldSnapshot((strategyRef.current || {}).strategy_fields);
      const proposalFields = proposalSnapshot((strategyRef.current || {}).strategy_fields);
      const needsStrategy =
        !previous ||
        !snapshotEquals(draft.start_answers, previous.start_answers || {}) ||
        !snapshotEquals(notApplicable, previous.notApplicable || {}) ||
        !snapshotEquals(reviewFields, previous.reviewFields || {}) ||
        !snapshotEquals(proposalFields, previous.proposalFields || {}) ||
        draft.canvaUrl !== String(previous.canvaUrl || "").trim();
      const figmaResolved = resolveFigma(draft.figmaUrl, draft.figmaKey);
      const prevFigma = resolveFigma(previous?.figmaUrl, previous?.figmaKey);
      const needsFigma =
        Boolean(figmaResolved.key) &&
        (!previous ||
          figmaResolved.key !== prevFigma.key ||
          figmaResolved.url !== prevFigma.url);

      if (!needsName && !needsStrategy && !needsFigma) {
        if (stillHere()) {
          dirtyRef.current = false;
          if (previous) setSaveStatus("saved");
        }
        return true;
      }

      if (stillHere()) {
        setSaveStatus("saving");
        setLocalError("");
      }
      try {
        let lastPersist = null;
        if (needsName) {
          const renamed = await api(`/api/clients/${clientAtStart}`, {
            method: "PATCH",
            body: { name: draft.name },
          });
          lastPersist = renamed?.persist || lastPersist;
          if (stillHere()) await loadClients();
        }

        if (needsStrategy) {
          const latest = await api(`/api/clients/${clientAtStart}/strategy`);
          const keptPrompt = String((latest.start_answers || {}).feedback_post_instruction || "");
          const startAnswers = { ...draft.start_answers, feedback_post_instruction: keptPrompt };
          const fields = {
            ...(stratSnapshot.strategy_fields || {}),
            canva_strategy_url: draft.canvaUrl,
          };
          const payload = await api(`/api/clients/${clientAtStart}/strategy`, {
            method: "PUT",
            body: {
              account_info: stratSnapshot.account_info || {},
              start_answers: startAnswers,
              strategy_fields: fields,
              source_notes: stratSnapshot.source_notes || [],
              mark_complete: false,
            },
          });
          lastPersist = payload?.persist || lastPersist;
          if (stillHere()) {
            const nextAnswers = payload.start_answers || draft.start_answers;
            answersDraftRef.current = nextAnswers;
            const nextStrategy = {
              ...payload,
              start_answers: nextAnswers,
              missing_required: computeMissingRequired(
                nextAnswers,
                payload.questions || [],
                notApplicableMap(payload.strategy_fields),
              ),
            };
            strategyRef.current = nextStrategy;
            setStrategy(nextStrategy);
            canvaDraftRef.current = String(
              payload.strategy_fields?.canva_strategy_url || draft.canvaUrl || "",
            ).trim();
            setCanvaUrl(canvaDraftRef.current);
          }
        }

        if (needsFigma) {
          const figmaSaved = await api(`/api/clients/${clientAtStart}/figma-planning/connection`, {
            method: "PUT",
            body: {
              file_key: figmaResolved.key,
              file_name: "",
              source_url: figmaResolved.url,
            },
          });
          lastPersist = figmaSaved?.persist || lastPersist;
          if (stillHere()) {
            figmaKeyDraftRef.current = figmaResolved.key;
            figmaUrlDraftRef.current = figmaResolved.url;
            setFigmaKey(figmaResolved.key);
            setFigmaUrl(figmaResolved.url);
            const fig = await api(`/api/clients/${clientAtStart}/figma-planning`);
            if (stillHere()) setFigma(fig);
          }
        }

        if (lastPersist && lastPersist.durable !== true) {
          if (stillHere()) {
            lastSyncedRef.current = {
              name: draft.name,
              start_answers: draft.start_answers,
              notApplicable,
              reviewFields,
              proposalFields,
              canvaUrl: draft.canvaUrl,
              figmaUrl: figmaResolved.url || draft.figmaUrl,
              figmaKey: figmaResolved.key || draft.figmaKey,
            };
            dirtyRef.current = false;
            writeStoredDraft(clientAtStart, draft);
            setSaveStatus("saved");
            setLocalError("");
          }
          return true;
        }

        if (stillHere()) {
          lastSyncedRef.current = {
            name: draft.name,
            start_answers: draft.start_answers,
            notApplicable,
            reviewFields,
            proposalFields,
            canvaUrl: draft.canvaUrl,
            figmaUrl: figmaResolved.url || draft.figmaUrl,
            figmaKey: figmaResolved.key || draft.figmaKey,
          };
          dirtyRef.current = false;
          clearStoredDraft(clientAtStart);
          setSaveStatus("saved");
        }
        return true;
      } catch (exc) {
        writeStoredDraft(clientAtStart, draft);
        if (stillHere() && epoch === saveEpochRef.current && !suspendAutosaveRef.current) {
          dirtyRef.current = true;
          setSaveStatus("error");
          setLocalError(dutchSaveError(exc));
        }
        throw exc;
      }
    };

    const queued = saveChainRef.current.then(run, run);
    saveChainRef.current = queued.catch(() => {});
    return queued;
  }

  function onWebsiteChange(value) {
    websiteDraftRef.current = value;
    setWebsiteDraft(value);
    answersDraftRef.current = { ...(answersDraftRef.current || {}), website: value };
    if (activeId && (strategyRef.current || strategy)) setAnswer("website", value);
  }

  async function readWebsite(id, rawWebsite, { force = false, manageBusy = true } = {}) {
    const website = websiteCandidate(rawWebsite ?? websiteDraftRef.current ?? "");
    if (!id) {
      const message = "Maak eerst de klant aan.";
      setLocalError(message);
      throw new Error(message);
    }
    if (!looksLikeWebsite(website)) {
      const message = "Vul een geldig webadres in, bijvoorbeeld www.voorbeeld.nl.";
      setLocalError(message);
      throw new Error(message);
    }
    if (!force && website.replace(/\/$/, "") === websiteCandidate(lastReadWebsiteRef.current).replace(/\/$/, "")) return null;
    if (websiteReadInflightRef.current) return websiteReadInflightRef.current;
    const ticket = viewGenerationRef.current;
    const seenWebsite = String(
      strategyRef.current?.start_answers?.website || lastReadWebsiteRef.current || "",
    );
    const stillThisClient = () =>
      ticket === viewGenerationRef.current && String(boundClientRef.current) === String(id);
    const run = (async () => {
      if (manageBusy && stillThisClient()) setBusy("website");
      if (stillThisClient()) setLocalError("");
      try {
        if (id === activeId && stillThisClient()) await flushAutosave().catch(() => {});
        const before = String(strategyRef.current?.updated_at || "");
        const { result: payload } = await runVerified(
          () =>
            api(`/api/clients/${id}/strategy/website-company`, {
              method: "POST",
              body: { website, refresh: Boolean(force), seen_website: seenWebsite },
            }),
          async () => {
            const latest = await api(`/api/clients/${id}/strategy`, { retry: false });
            const saved = websiteCandidate(latest?.start_answers?.website);
            const changed = latest?.updated_at && String(latest.updated_at) !== before;
            return changed && saved && saved.replace(/\/$/, "") === website.replace(/\/$/, "")
              ? { strategy: latest, note: "" }
              : null;
          },
          { settleMs: 20000 },
        );
        if (!stillThisClient() || payload?.ignored || payload?.cause === "stale") return payload;
        const next = payload.strategy || {};
        const savedWebsite = String(next.start_answers?.website || website).trim();
        lastReadWebsiteRef.current = savedWebsite;
        websiteDraftRef.current = savedWebsite;
        setWebsiteDraft(savedWebsite);
        answersDraftRef.current = next.start_answers || {};
        strategyRef.current = next;
        setStrategy(next);
        lastSyncedRef.current = {
          ...(lastSyncedRef.current || {}),
          name: String(nameDraftRef.current || "").trim(),
          start_answers: next.start_answers || {},
          notApplicable: notApplicableMap(next.strategy_fields),
          reviewFields: reviewFieldSnapshot(next.strategy_fields),
          proposalFields: proposalSnapshot(next.strategy_fields),
          canvaUrl: String(next.strategy_fields?.canva_strategy_url || canvaDraftRef.current || "").trim(),
          figmaUrl: figmaUrlDraftRef.current || "",
          figmaKey: figmaKeyDraftRef.current || "",
        };
        dirtyRef.current = false;
        setSaveStatus("saved");
        if (payload.note) setLocalNotice(payload.note);
        return payload;
      } catch (exc) {
        const message = exc.message || dutchSaveError(exc);
        if (stillThisClient()) setLocalError(message);
        throw exc instanceof Error ? exc : new Error(message);
      } finally {
        if (manageBusy && stillThisClient()) setBusy("");
      }
    })();
    websiteReadInflightRef.current = run;
    try {
      return await run;
    } finally {
      if (websiteReadInflightRef.current === run) websiteReadInflightRef.current = null;
    }
  }

  async function createClient(event) {
    event?.preventDefault?.();
    setLocalError("");
    onError("");
    const trimmed = String(nameDraftRef.current || name || "").trim();
    const website = String(websiteDraftRef.current || "").trim();
    if (!trimmed) {
      setLocalError("Vul een klantnaam in.");
      return;
    }
    if (!looksLikeWebsite(website)) {
      setLocalError("Vul een geldig webadres in, bijvoorbeeld www.voorbeeld.nl.");
      return;
    }
    if (activeId) {
      markDirtyAndSchedule();
      await flushAutosave().catch(() => {});
      return;
    }
    setBusy("name");
    try {
      const created = await createClientOnce(trimmed);
      let readNote = "";
      try {
        const read = await readWebsite(created.id, website, { force: true, manageBusy: false });
        readNote = read?.note ? ` ${read.note}` : "";
      } catch (exc) {
        const message = exc.message || dutchSaveError(exc);
        setLocalError(message);
        onError(message);
        // Keep the typed address, so step 1 does not come back empty.
        writeStoredDraft(created.id, { start_answers: { website } });
      }
      setClientId(created.id);
      nameDraftRef.current = created.name;
      setName(created.name);
      await loadClients();
      chooseClient(created.id, { stayOnAccounts: true });
      setStep(1);
      const notice = created.already_exists
        ? `“${created.name}” stond er al. Je gaat verder met die klant.${readNote}`
        : `“${created.name}” is aangemaakt.${readNote}`;
      setLocalNotice(notice);
      onNotice(notice);
    } catch (exc) {
      const message = dutchSaveError(exc);
      setSaveStatus("error");
      setLocalError(message);
      onError(message);
    } finally {
      setBusy("");
    }
  }

  const setupLocked =
    busy === "import" ||
    busy === "proposal" ||
    busy === "recheck" ||
    linkPhase === "checking" ||
    linkPhase === "linking";
  const setupLockLabel =
    busy === "import"
      ? "PDF verwerken…"
      : busy === "proposal"
        ? "Gegevens opslaan…"
        : "Koppeling controleren…";

  async function goToStep(nextStep) {
    if (setupLocked) return;
    if (nextStep < step) {
      const back = setupStepAfterClick({
        current: step,
        requested: nextStep,
        nameOk: true,
        websiteOk: true,
        saveSucceeded: true,
      });
      setLocalError("");
      setStep(back.step);
      if (activeId && dirtyRef.current) flushAutosave().catch(() => {});
      return;
    }
    const ticket = viewGenerationRef.current;
    let saveSucceeded = true;
    if (activeId) {
      try {
        saveSucceeded = Boolean(await flushAutosave());
      } catch {
        saveSucceeded = false;
      }
    }
    if (ticket !== viewGenerationRef.current) return;
    const decision = setupStepAfterClick({
      current: step,
      requested: nextStep,
      nameOk,
      websiteOk,
      saveSucceeded,
    });
    if (decision.error) setLocalError(decision.error);
    else if (decision.step !== step) setLocalError("");
    if (decision.step === step) return;
    const website = websiteCandidate(websiteDraftRef.current);
    const previous = websiteCandidate(lastReadWebsiteRef.current);
    setStep(decision.step);
    if (
      step === 1 &&
      activeId &&
      website &&
      website.replace(/\/$/, "") !== previous.replace(/\/$/, "")
    ) {
      readWebsite(activeId, websiteDraftRef.current, { force: false }).catch(() => {});
    }
  }

  function openStrategy(focusId) {
    setStrategyFocus(focusId);
    goToStep(2);
  }

  function moveStrategy(delta) {
    const index = STRATEGY_FOCUS.findIndex((item) => item.id === strategyFocus);
    const next = STRATEGY_FOCUS[index + delta];
    if (!next) {
      goToStep(delta < 0 ? 1 : 3);
      return;
    }
    if (activeId) flushAutosave().catch(() => {});
    setStrategyFocus(next.id);
  }

  async function confirmPage() {
    if (!activeId || pageIndex == null || busy) return;
    const chosen = (meta?.pages?.selectable || []).find((page) => page.index === pageIndex);
    setBusy("confirm");
    setLocalError("");
    try {
      const { result: payload } = await runVerified(
        () =>
          api(`/api/clients/${activeId}/meta/confirm`, {
            method: "POST",
            body: { page_index: Number(pageIndex) },
          }),
        async () => {
          const latest = await api(`/api/clients/${activeId}/meta`, { retry: false });
          // The login choice disappears as soon as the link is stored.
          const stored = latest?.connected && !latest.pages && latest.page_name === chosen?.page_name;
          return stored ? { message: `Gekoppeld met ${latest.page_name}.` } : null;
        },
      );
      await loadClients();
      await refreshMeta();
      setLocalNotice(payload.message || "Gekoppeld.");
      onNotice(payload.message || "Gekoppeld.");
    } catch (exc) {
      // A restart also drops the pending Meta login; show the state that is really there.
      await refreshMeta().catch(() => {});
      setLocalError(exc.message);
      onError(exc.message);
    } finally {
      setBusy("");
    }
  }

  async function cancelLogin() {
    if (!activeId) return;
    setBusy("cancel");
    try {
      await api(`/api/clients/${activeId}/meta/cancel`, { method: "POST", body: {} });
      await refreshMeta();
      setLocalNotice("Koppelen geannuleerd. Je kunt het opnieuw proberen. Ingevulde gegevens blijven staan.");
    } catch (exc) {
      setLocalError(exc.message);
    } finally {
      setBusy("");
    }
  }

  async function recheck() {
    if (!activeId || busy === "recheck" || linkPhase === "checking") return;
    setBusy("recheck");
    setLocalError("");
    try {
      for (let attempt = 0; attempt < 6; attempt += 1) {
        const latest = await refreshMeta();
        if (latest?.pages?.selectable?.length) {
          setLocalNotice("De accounts van Meta staan hieronder. Kies de pagina voor deze klant.");
          return;
        }
        if (attempt < 5) await new Promise((resolve) => window.setTimeout(resolve, 700));
      }
      const payload = await api(`/api/clients/${activeId}/meta/recheck`, { method: "POST", body: {} });
      await loadClients();
      await refreshMeta();
      setLocalNotice(payload.message || "Koppeling gecontroleerd.");
    } catch (exc) {
      await loadClients();
      const latest = await refreshMeta().catch(() => null);
      if (latest?.pages?.selectable?.length) {
        setLocalNotice("De accounts van Meta staan hieronder. Kies de pagina voor deze klant.");
        return;
      }
      setLocalError(exc.message);
    } finally {
      setBusy("");
    }
  }

  async function disconnectMeta() {
    if (!activeId) return;
    setBusy("disconnect");
    try {
      const payload = await api(`/api/clients/${activeId}/meta/disconnect`, { method: "POST", body: {} });
      setDisconnectOpen(false);
      await loadClients();
      await refreshMeta();
      setLocalNotice(payload.message || "Meta ontkoppeld voor deze klant.");
    } catch (exc) {
      setLocalError(exc.message);
    } finally {
      setBusy("");
    }
  }

  function setNotApplicable(keys, checked) {
    const current = strategyRef.current || strategy;
    const map = notApplicableMap(current?.strategy_fields);
    for (const key of keys) {
      if (checked) map[key] = true;
      else delete map[key];
    }
    const strategy_fields = { ...(current?.strategy_fields || {}), not_applicable: map };
    const start_answers = {
      ...(current?.start_answers || {}),
      ...(answersDraftRef.current || {}),
    };
    const next = {
      ...(current || {}),
      start_answers,
      strategy_fields,
      missing_required: computeMissingRequired(start_answers, current?.questions || questions, map),
    };
    answersDraftRef.current = start_answers;
    strategyRef.current = next;
    setStrategy(next);
    markDirtyAndSchedule();
  }

  function setAnswer(key, value) {
    const current = strategyRef.current || strategy;
    const questionKeys = new Set((current?.questions || questions || []).map((item) => item.key));
    const inAnswers = key !== "contactpersonen" && (questionKeys.has(key) || key in (current?.start_answers || {}));
    const start_answers = inAnswers
      ? { ...(current?.start_answers || {}), [key]: value }
      : { ...(current?.start_answers || {}) };
    const strategy_fields = inAnswers
      ? { ...(current?.strategy_fields || {}) }
      : { ...(current?.strategy_fields || {}), [key]: value };
    if (key === "contactpersonen") {
      strategy_fields.contactpersonen = value;
      strategy_fields.field_provenance = {
        ...(strategy_fields.field_provenance || {}),
        contactpersonen: "editor",
      };
    }
    answersDraftRef.current = start_answers;
    const next = {
      ...(current || {}),
      start_answers,
      strategy_fields,
      missing_required: computeMissingRequired(
        start_answers,
        current?.questions || questions,
        notApplicableMap(strategy_fields),
      ),
    };
    strategyRef.current = next;
    setStrategy(next);
    markDirtyAndSchedule();
  }

  function adoptStrategy(saved) {
    const next = {
      ...(saved || {}),
      start_answers: mergeAnswersPreferLocal(saved?.start_answers || {}, answersDraftRef.current || {}),
      missing_required: computeMissingRequired(
        mergeAnswersPreferLocal(saved?.start_answers || {}, answersDraftRef.current || {}),
        saved?.questions || [],
        notApplicableMap(saved?.strategy_fields),
      ),
    };
    answersDraftRef.current = next.start_answers;
    strategyRef.current = next;
    setStrategy(next);
    setProposalDraft(saved?.pending_proposal || null);
    return next;
  }

  function sleep(ms) {
    return new Promise((resolve) => window.setTimeout(resolve, ms));
  }

  async function fileSha256(file) {
    const bytes = await file.arrayBuffer();
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(digest)].map((part) => part.toString(16).padStart(2, "0")).join("");
  }

  async function pollPdfStrategy(clientId, sha256 = "") {
    const started = Date.now();
    let latest = null;
    let state = { kind: "absent" };
    let sawServer = false;
    while (Date.now() - started < 90000) {
      try {
        latest = await api(`/api/clients/${clientId}/strategy`, { retry: false });
        sawServer = true;
      } catch (exc) {
        // A restart or a dropped status call is not yet the result of this upload.
        if (exc?.uncertain === false && exc?.status && exc.status < 500) throw exc;
        await sleep(1500);
        continue;
      }
      state = reconcilePdfStatus(latest, { sha256 });
      if (state.kind === "processing") {
        await sleep(1500);
        continue;
      }
      if (state.kind === "absent" && Date.now() - started < 1200) {
        await sleep(400);
        continue;
      }
      return { latest, state, unreachable: false };
    }
    return { latest, state, unreachable: !sawServer };
  }

  async function stagePdfPreview(clientId, preview) {
    if (!preview?.proposed) return api(`/api/clients/${clientId}/strategy`);
    try {
      return await api(`/api/clients/${clientId}/strategy/import/apply`, {
        method: "POST",
        body: {
          proposed: preview.proposed,
          preserve_manual: true,
          stage_only: true,
          source_kind: preview.source_kind || "strategy_pdf",
          filename: preview.filename || "",
          file_ref: preview.file_ref || "",
        },
      });
    } catch (exc) {
      if (!exc.uncertain) throw exc;
      const { latest, state } = await pollPdfStrategy(clientId);
      if (state.kind === "ready") return latest;
      throw exc;
    }
  }

  function showPdfConcept(saved, notice) {
    const next = adoptStrategy(saved);
    const proposal = next?.pending_proposal || saved?.pending_proposal || null;
    if (proposal) setProposalDraft(proposal);
    setPdfPhase("Gereed.");
    setLocalError("");
    setSaveStatus("saved");
    if (proposal) {
      setStep(3);
      setLocalNotice(notice || "De gegevens staan klaar. Controleer en bevestig ze in de laatste stap.");
      return;
    }
    setLocalNotice(notice || "De PDF is opgeslagen.");
  }

  function applySettledPdf(polled) {
    if (polled?.state?.kind !== "ready" || !polled.latest) return false;
    showPdfConcept(polled.latest);
    return true;
  }

  function watchDroppedPdf(clientId, sha256, watchId) {
    pollPdfStrategy(clientId, sha256)
      .then((polled) => {
        if (watchId !== pdfWatchRef.current) return;
        if (polled.state.kind === "ready") {
          applySettledPdf(polled);
          return;
        }
        if (polled.state.kind === "failed") {
          setLocalError(polled.state.message);
          setPdfPhase("");
        }
      })
      .catch(() => {});
  }

  function warnWhenPdfIsTemporary(persist) {
    const localOnly = ["disabled", "local_push_blocked"].includes(persist?.reason);
    if (!persist || localOnly) return;
    if (persist.durable && !persist.unsaved_files?.length) return;
    setLocalError(
      "De PDF is ontvangen, maar nog niet veilig bewaard. Na een herstart kan het bestand weg zijn. Upload de PDF straks nog een keer. Je gegevens blijven staan.",
    );
  }

  /** Put the missing file back. Confirmed data stays as it is and no AI is used. */
  async function replaceMissingPdf(file) {
    if (!activeId || !file || pdfLockRef.current) return;
    pdfLockRef.current = true;
    const id = activeId;
    setBusy("import");
    setLocalError("");
    try {
      await flushAutosave().catch(() => {});
      const body = new FormData();
      body.append("file", file);
      const { result: saved } = await runVerified(
        () => api(`/api/clients/${id}/strategy/pdf`, { method: "POST", body, raw: true }),
        async () => {
          const latest = await api(`/api/clients/${id}/strategy`, { retry: false });
          return latest?.strategy_pdf?.available ? latest : null;
        },
        { settleMs: 20000 },
      );
      if (String(boundClientRef.current) !== String(id)) return;
      adoptStrategy(saved);
      setLocalNotice("De PDF is weer opgeslagen. Je bevestigde gegevens zijn niet gewijzigd.");
      warnWhenPdfIsTemporary(saved.persist);
    } catch (exc) {
      setLocalError(dutchSaveError(exc));
    } finally {
      pdfLockRef.current = false;
      setBusy("");
    }
  }

  async function previewPdfImport(file) {
    if (!activeId || !file || pdfLockRef.current) return;
    pdfLockRef.current = true;
    suspendAutosaveRef.current = true;
    saveEpochRef.current += 1;
    const watchId = ++pdfWatchRef.current;
    setBusy("import");
    setPdfPhase("PDF uploaden.");
    setLocalError("");
    setImportNote("");
    setCanvaImportHint("");
    let digest = "";
    try {
      digest = await fileSha256(file);
      const body = new FormData();
      body.append("file", file);
      setPdfPhase("Document uitlezen.");
      window.setTimeout(() => {
        setPdfPhase((current) => (current === "Document uitlezen." ? "Gegevens analyseren." : current));
      }, 700);
      let preview = null;
      try {
        preview = await api(`/api/clients/${activeId}/strategy/import/pdf-preview`, {
          method: "POST",
          body,
          raw: true,
        });
      } catch (exc) {
        if (!exc?.uncertain) throw exc;
        const polled = await pollPdfStrategy(activeId, digest);
        if (applySettledPdf(polled)) return;
        if (polled.state.kind === "failed") {
          setLocalError(polled.state.message);
          setPdfPhase("");
          return;
        }
        if (polled.unreachable) watchDroppedPdf(activeId, digest, watchId);
        setLocalError(dutchSaveError(exc));
        setPdfPhase("");
        return;
      }
      if (preview?.status === "processing") {
        setPdfPhase("Gegevens analyseren.");
        const polled = await pollPdfStrategy(activeId, digest);
        if (polled.state.kind === "failed") throw new Error(polled.state.message);
        if (!applySettledPdf(polled)) {
          if (polled.unreachable) watchDroppedPdf(activeId, digest, watchId);
          const error = new Error(
            "De PDF wordt nog verwerkt. Status ophalen start geen tweede verwerking.",
          );
          error.retrySafe = "status";
          throw error;
        }
        return;
      }
      const stored = await api(`/api/clients/${activeId}/strategy`);
      const persist = preview?.persist;
      if (preview?.status === "stored") {
        adoptStrategy(stored);
        setPdfPhase("");
        setLocalNotice("De PDF is weer opgeslagen. Je bevestigde gegevens zijn niet gewijzigd.");
        warnWhenPdfIsTemporary(persist);
        return;
      }
      const already = reconcilePdfStatus(stored, { sha256: digest });
      if (already.kind === "ready" && already.proposal) {
        preview = already.preview || preview;
      } else {
        adoptStrategy(stored);
      }
      setImportPreview(preview);
      const haystack = `${preview?.excerpt || ""} ${preview?.filename || ""}`.toLowerCase().replace(/\s+/g, "");
      const clientName = String(nameDraftRef.current || name || "").trim();
      const compactName = clientName.toLowerCase().replace(/\s+/g, "");
      if (compactName.length >= 3 && haystack && !haystack.includes(compactName)) {
        setPdfPhase("Gegevens analyseren.");
        const proceed = await new Promise((resolve) => {
          nameChoiceRef.current = resolve;
          setNameWarning(clientName);
        });
        setNameWarning("");
        nameChoiceRef.current = null;
        if (!proceed) {
          await api(`/api/clients/${activeId}/strategy/proposal/discard`, { method: "POST", body: {} }).catch(
            () => {},
          );
          const cleared = await api(`/api/clients/${activeId}/strategy`);
          adoptStrategy(cleared);
          setProposalDraft(null);
          setLocalNotice("PDF bewaard. De gegevens zijn niet klaargezet.");
          setPdfPhase("Gereed.");
          return;
        }
      }
      setPdfPhase("Gegevens analyseren.");
      setPdfPhase("Gegevens klaarzetten.");
      const staged = await stagePdfPreview(activeId, preview);
      const confirmed = staged?.pending_proposal ? staged : await api(`/api/clients/${activeId}/strategy`);
      showPdfConcept(confirmed);
      warnWhenPdfIsTemporary(persist);
    } catch (exc) {
      if (exc?.uncertain && digest) {
        const polled = await pollPdfStrategy(activeId, digest).catch(() => null);
        if (polled && applySettledPdf(polled)) return;
        if (polled?.state?.kind === "failed") {
          setLocalError(polled.state.message);
          setImportPreview(null);
          setPdfPhase("");
          return;
        }
        if (polled?.unreachable) watchDroppedPdf(activeId, digest, watchId);
      }
      setLocalError(exc?.message || dutchSaveError(exc));
      setImportPreview(null);
      setPdfPhase("");
    } finally {
      pdfLockRef.current = false;
      suspendAutosaveRef.current = false;
      setBusy("");
    }
  }

  async function stageImportProposal() {
    if (!activeId || !importPreview?.proposed) return;
    setBusy("import");
    setLocalError("");
    try {
      await flushAutosave().catch(() => {});
      const payload = await api(`/api/clients/${activeId}/strategy/import/apply`, {
        method: "POST",
        body: {
          proposed: importPreview.proposed,
          preserve_manual: true,
          stage_only: true,
          source_kind: importPreview.source_kind || "strategy_pdf",
          filename: importPreview.filename || "",
          file_ref: importPreview.file_ref || "",
        },
      });
      const next = {
        ...payload,
        start_answers: mergeAnswersPreferLocal(
          payload.start_answers || {},
          answersDraftRef.current || {},
        ),
      };
      answersDraftRef.current = next.start_answers;
      strategyRef.current = next;
      setStrategy(next);
      setProposalDraft(payload.pending_proposal || null);
      setImportPreview(null);
      setLocalNotice(
        payload.pending_proposal
          ? "Voorstellen klaargezet ter controle. Handmatige antwoorden blijven staan tot je goedkeurt."
          : "Bron bewaard. Geen nieuwe voorstellen — lege of al gevulde velden leverden niets nieuws op.",
      );
    } catch (exc) {
      setLocalError(dutchSaveError(exc));
    } finally {
      setBusy("");
    }
  }

  async function previewFigmaProposals() {
    if (!activeId) return;
    setBusy("figma-import");
    setLocalError("");
    setImportNote("");
    try {
      await flushAutosave().catch(() => {});
      const preview = await api(`/api/clients/${activeId}/strategy/import/figma-preview`, {
        method: "POST",
        body: {},
      });
      setImportPreview(preview);
      setImportNote(
        preview.note ||
          (preview.filled_keys?.length
            ? `Figma gelezen. Gevonden: ${preview.filled_keys.join(", ")}.`
            : "Geen strategie-informatie in dit Figma-bestand."),
      );
    } catch (exc) {
      setLocalError(exc.message || dutchSaveError(exc));
      setImportPreview(null);
    } finally {
      setBusy("");
    }
  }

  async function previewCanvaProposals() {
    if (!activeId) return;
    const url = String(canvaDraftRef.current || canvaUrl || "").trim();
    setBusy("canva-import");
    setLocalError("");
    setImportNote("");
    setCanvaImportHint("");
    try {
      await flushAutosave().catch(() => {});
      if (!url) {
        setCanvaImportHint(
          "Plak eerst een Canva-link. Zonder Canva Connect-token blijft de PDF-route beschikbaar.",
        );
        document.getElementById("setup-pdf-import")?.scrollIntoView({
          behavior: "smooth",
          block: "start",
        });
        pdfInputRef.current?.focus?.();
        return;
      }
      const preview = await api(`/api/clients/${activeId}/strategy/import/canva-preview`, {
        method: "POST",
        body: { url },
      });
      if (preview.content_extracted && (preview.filled_keys || []).length) {
        setImportPreview(preview);
        setCanvaImportHint("");
        setImportNote(
          preview.note ||
            `Canva gelezen. Gevonden: ${(preview.filled_keys || []).join(", ")}.`,
        );
        return;
      }
      // No Connect access or no strategy text — keep PDF path available.
      setImportPreview(null);
      setCanvaImportHint(
        preview.note ||
          preview.access?.requirements_nl ||
          "Canva-link kon niet worden uitgelezen. PDF-import blijft beschikbaar.",
      );
      setImportNote(
        "Canva-link bewaard als bron. Voor veldvoorstellen zonder Connect-toegang: exporteer als tekst-PDF en kies ‘Voorstellen ophalen via PDF’.",
      );
      try {
        document.getElementById("setup-pdf-import")?.scrollIntoView({
          behavior: "smooth",
          block: "start",
        });
      } catch {
        /* ignore */
      }
      pdfInputRef.current?.focus?.();
    } catch (exc) {
      const message = exc.message || dutchSaveError(exc);
      setLocalError(message);
      setImportPreview(null);
      setCanvaImportHint(
        `${message} PDF-import blijft beschikbaar onder ‘Voorstellen ophalen via PDF’.`,
      );
      try {
        document.getElementById("setup-pdf-import")?.scrollIntoView({
          behavior: "smooth",
          block: "start",
        });
      } catch {
        /* ignore */
      }
    } finally {
      setBusy("");
    }
  }

  function setProposalAnswer(key, value) {
    setProposalDraft((cur) => {
      if (!cur) return cur;
      return {
        ...cur,
        start_answers: { ...(cur.start_answers || {}), [key]: value },
      };
    });
  }

  function setReviewGroup(group, value) {
    const fieldKeys = new Set([
      "doelgroep",
      "contentkeuzes",
      "contentpijlers",
      "concurrenten",
      "korte_termijn_doelen",
      "lange_termijn_doelen",
      "contactpersonen",
      "tags_samenwerkingen",
      "reactiebeleid",
    ]);
    const primary = group.keys[0];
    if (activeProposal) {
      const start = { ...(activeProposal.start_answers || {}) };
      const fields = { ...(activeProposal.strategy_fields || {}) };
      group.keys.forEach((key, index) => {
        const nextValue = index === 0 ? value : "";
        if (fieldKeys.has(key)) fields[key] = nextValue;
        else start[key] = nextValue;
      });
      const nextProposal = { ...activeProposal, start_answers: start, strategy_fields: fields };
      setProposalDraft(nextProposal);
      const current = strategyRef.current || strategy;
      const next = {
        ...(current || {}),
        strategy_fields: { ...(current?.strategy_fields || {}), pending_proposal: nextProposal },
      };
      strategyRef.current = next;
      setStrategy(next);
      markDirtyAndSchedule();
      return;
    }
    const start = { ...(strategy?.start_answers || {}) };
    const fields = { ...(strategy?.strategy_fields || {}) };
    group.keys.forEach((key, index) => {
      const next = index === 0 ? value : "";
      if (fieldKeys.has(key)) fields[key] = next;
      else start[key] = next;
    });
    const next = { ...strategy, start_answers: start, strategy_fields: fields };
    answersDraftRef.current = start;
    strategyRef.current = next;
    setStrategy(next);
    markDirtyAndSchedule();
  }

  function setProposalField(key, value) {
    setProposalDraft((cur) => {
      if (!cur) return cur;
      return {
        ...cur,
        strategy_fields: { ...(cur.strategy_fields || {}), [key]: value },
      };
    });
  }

  function applyConfirmedStrategy(payload) {
    const next = {
      ...payload,
      start_answers: mergeAnswersPreferLocal(
        payload.start_answers || {},
        answersDraftRef.current || {},
      ),
    };
    answersDraftRef.current = next.start_answers;
    strategyRef.current = next;
    setStrategy(next);
    setProposalDraft(null);
    setSaveStatus("saved");
    setLocalError("");
    writeStoredDraft(activeId, {
      start_answers: next.start_answers,
      canvaUrl: canvaDraftRef.current,
      figmaUrl: figmaUrlDraftRef.current,
      figmaKey: figmaKeyDraftRef.current,
    });
    setLocalNotice("Voorstel goedgekeurd. Alleen eerder lege velden zijn bijgewerkt.");
  }

  async function approveOnce(proposal) {
    const { result } = await runVerified(
      () =>
        api(`/api/clients/${activeId}/strategy/proposal/approve`, {
          method: "POST",
          body: { proposal },
        }),
      async () => {
        const latest = await api(`/api/clients/${activeId}/strategy`, { retry: false });
        return reconcileConfirmStatus(latest).kind === "saved" ? latest : null;
      },
    );
    return result;
  }

  async function approveProposal() {
    const proposal = proposalDraft || strategyRef.current?.pending_proposal;
    if (!activeId || !proposal || busy === "proposal") return;
    suspendAutosaveRef.current = true;
    saveEpochRef.current += 1;
    setBusy("proposal");
    setLocalError("");
    try {
      const payload = await approveOnce(proposal);
      const state = reconcileConfirmStatus(payload);
      if (state.kind === "retry") {
        const error = new Error("De bevestiging is nog niet opgeslagen. Opnieuw proberen is veilig.");
        error.retrySafe = "confirm";
        throw error;
      }
      applyConfirmedStrategy(payload);
    } catch (exc) {
      const latest = await api(`/api/clients/${activeId}/strategy`).catch(() => null);
      if (latest && reconcileConfirmStatus(latest).kind === "saved") {
        applyConfirmedStrategy(latest);
        return;
      }
      setLocalError(dutchSaveError(exc));
    } finally {
      suspendAutosaveRef.current = false;
      setBusy("");
    }
  }

  async function discardProposal() {
    if (!activeId) return;
    setBusy("proposal");
    setLocalError("");
    try {
      const payload = await api(`/api/clients/${activeId}/strategy/proposal/discard`, {
        method: "POST",
        body: {},
      });
      const next = { ...(strategyRef.current || {}), ...payload, start_answers: answersDraftRef.current };
      strategyRef.current = next;
      setStrategy(next);
      setProposalDraft(null);
      setLocalNotice("Voorstel verworpen. Handmatige antwoorden ongewijzigd.");
    } catch (exc) {
      setLocalError(dutchSaveError(exc));
    } finally {
      setBusy("");
    }
  }

  function applyImportDraftLocally() {
    // Kept as alias for the staged approval flow (point 9).
    return stageImportProposal();
  }

  async function addTarget() {
    if (!activeId) return;
    if (!targetDraft.metric_name.trim()) {
      setLocalError("Vul een doelnaam in (verplicht voor een doel).");
      return;
    }
    setBusy("target");
    setLocalError("");
    try {
      await flushAutosave();
      await api(`/api/clients/${activeId}/targets`, {
        method: "POST",
        body: {
          account_key: "",
          platform: targetDraft.platform || "instagram",
          metric_name: targetDraft.metric_name.trim(),
          target_kind: "absolute",
          baseline_value: null,
          target_value: targetDraft.target_value === "" ? null : Number(targetDraft.target_value),
          unit: targetDraft.unit || "",
          period_year: new Date().getFullYear(),
          period_quarter: null,
          notes: targetDraft.notes || "",
        },
      });
      setTargetDraft({ metric_name: "", target_value: "", unit: "", platform: "instagram", notes: "" });
      await reloadContent(activeId, { preserveDraft: true });
      setLocalNotice("Doel toegevoegd.");
    } catch (exc) {
      setLocalError(dutchSaveError(exc));
      setSaveStatus("error");
    } finally {
      setBusy("");
    }
  }

  async function addCompetitor() {
    if (!activeId) return;
    setBusy("competitor");
    setLocalError("");
    try {
      await flushAutosave();
      await api(`/api/clients/${activeId}/comparison/competitors`, {
        method: "POST",
        body: { name: competitorInput.trim() },
      });
      setCompetitorInput("");
      await reloadContent(activeId, { preserveDraft: true });
      setLocalNotice("Concurrent toegevoegd.");
    } catch (exc) {
      setLocalError(dutchSaveError(exc));
      setSaveStatus("error");
    } finally {
      setBusy("");
    }
  }

  async function connectFigma() {
    if (!activeId || busy) return;
    const resolved = resolveFigma(figmaUrl, figmaKey);
    if (!resolved.key) {
      setLocalError("Plak de Figma-URL van het planningbestand.");
      return;
    }
    setBusy("figma");
    setLocalError("");
    setFigmaPhase("URL controleren.");
    try {
      const readFigma = () => api(`/api/clients/${activeId}/figma-planning`, { retry: false });
      await runVerified(
        () =>
          api(`/api/clients/${activeId}/figma-planning/connection`, {
            method: "PUT",
            body: { file_key: resolved.key, file_name: "", source_url: resolved.url },
          }),
        async () => {
          const latest = await readFigma();
          return latest?.connection?.file_key === resolved.key ? latest : null;
        },
      );
      const syncedBefore = String(figma?.connection?.last_synced_at || "");
      setFigmaPhase("Bestand openen.");
      window.setTimeout(() => {
        setFigmaPhase((current) => (current === "Bestand openen." ? "Inhoud ophalen." : current));
      }, 600);
      const { result: synced } = await runVerified(
        () => api(`/api/clients/${activeId}/figma-planning/sync`, { method: "POST", body: {} }),
        async () => {
          const latest = await readFigma();
          const link = latest?.connection;
          const done = link?.file_key === resolved.key && link.last_synced_at;
          return done && String(link.last_synced_at) !== syncedBefore ? latest : null;
        },
        { settleMs: 30000, waitMs: 90000 },
      );
      setFigma({ connection: synced.connection, items: synced.items || [] });
      figmaKeyDraftRef.current = resolved.key;
      figmaUrlDraftRef.current = resolved.url || synced.connection?.source_url || "";
      setFigmaKey(figmaKeyDraftRef.current);
      setFigmaUrl(figmaUrlDraftRef.current);
      setFigmaPhase("Gereed.");
    } catch (exc) {
      setFigmaPhase("");
      setLocalError(dutchSaveError(exc));
    } finally {
      setBusy("");
    }
  }

  async function finishSetup() {
    if (!canFinish) {
      setLocalError("Rond eerst de verplichte onderdelen af voordat je afrondt.");
      setStep(openStep);
      return;
    }
    setBusy("finish");
    setLocalError("");
    try {
      await flushAutosave();
      if (activeProposal) {
        await approveOnce(activeProposal);
      }
      const strat = (await api(`/api/clients/${activeId}/strategy`)) || strategyRef.current || strategy;
      if (strat) {
        const start_answers = {
          ...(strat.start_answers || {}),
          ...(answersDraftRef.current || {}),
        };
        const fields = {
          ...(strat.strategy_fields || {}),
          canva_strategy_url: String(canvaDraftRef.current || canvaUrl || "").trim(),
          setup_finished_at: new Date().toISOString(),
        };
        const flags = notApplicableMap(fields);
        const source = { ...start_answers, ...fields };
        for (const question of strat.questions || []) {
          if (!question.required_for_complete) continue;
          if (String(source[question.key] || "").trim()) continue;
          const group = REVIEW_GROUPS.find((item) => item.keys.includes(question.key));
          if (!group) continue;
          flags[question.key] = true;
        }
        fields.not_applicable = flags;
        await runVerified(
          () =>
            api(`/api/clients/${activeId}/strategy`, {
              method: "PUT",
              body: {
                account_info: strat.account_info || {},
                start_answers,
                strategy_fields: fields,
                source_notes: strat.source_notes || [],
                mark_complete: true,
              },
            }),
          async () => {
            const latest = await api(`/api/clients/${activeId}/strategy`, { retry: false });
            const same = latest?.strategy_fields?.setup_finished_at === fields.setup_finished_at;
            return same && latest.completed_at ? latest : null;
          },
        );
      }
      clearStoredDraft(activeId);
      await loadClients();
      await reloadContent(activeId, { preserveDraft: false });
      setLocalNotice("");
      setSetupComplete(true);
    } catch (exc) {
      setSaveStatus("error");
      setLocalError(dutchSaveError(exc));
      onError(dutchSaveError(exc));
      setStep(4);
    } finally {
      setBusy("");
    }
  }

  if (popupReturn) {
    return (
      <div className="stack card meta-step">
        <h2>{popupStuck ? "Ga verder in het dashboard" : "Even geduld…"}</h2>
        <p className="hint">
          {metaError
            ? "Inloggen is niet gelukt. Sluit dit venster of ga terug naar de klantinrichting. Je eerdere gegevens blijven bewaard."
            : popupStuck
              ? "Dit venster kon niet automatisch sluiten. Open de klantinrichting om de Facebook-pagina te kiezen. Pas daarna wordt de status Gekoppeld."
              : "Inloggen gelukt. Dit venster sluit en het dashboard gaat verder."}
        </p>
        <p>
          <a className="primary facebook-login" href={returnHref}>
            Terug naar klantinrichting
          </a>
        </p>
      </div>
    );
  }

  const focus = STRATEGY_FOCUS.find((item) => item.id === strategyFocus) || STRATEGY_FOCUS[0];

  return (
    <div className="stack client-setup">
      <div className="page-toolbar">
        <div>
          <h3>
            {activeId
              ? `Klant bewerken · ${name || client?.name || ""}`
              : "Nieuwe klant toevoegen"}
          </h3>
        </div>
      </div>

      <nav className="setup-steps" aria-label="Stappen klantinrichting">
        {STEPS.map((item) => {
          const st = stepStatus(item.id);
          const locked = item.id > 1 && !activeId;
          return (
            <button
              key={item.id}
              type="button"
              className={`setup-step${step === item.id ? " is-active" : ""}${locked ? " is-locked" : ""}`}
              disabled={locked || setupLocked || step === 0}
              onClick={() => goToStep(item.id)}
            >
              <span className="setup-step-num">{item.id}</span>
              <span className="setup-step-body">
                <strong>{item.short}</strong>
                {(item.id === 2 || item.id === 3) && st.kind === "ready" ? (
                  <span
                    className="setup-status is-ready setup-status-check"
                    aria-label={item.id === 2 ? "Geüpload" : "Gecontroleerd"}
                  >
                    ✓
                  </span>
                ) : (
                  <StatusPill kind={st.kind} label={st.label} />
                )}
              </span>
            </button>
          );
        })}
      </nav>

      {setupLocked ? (
        <p className="action-lock-banner" role="status" aria-live="polite">
          {setupLockLabel}
        </p>
      ) : null}

      {activeId ? (
        <div className="setup-save-status" aria-live="polite">
          {saveStatus === "saving" ? <span className="setup-save-saving">Wordt opgeslagen</span> : null}
          {saveStatus === "saved" ? <span className="setup-save-ok">Opgeslagen</span> : null}
          {saveStatus === "error" ? (
            <span className="setup-save-error">
              Opslaan mislukt – probeer opnieuw{" "}
              <button
                type="button"
                className="linkish"
                onClick={() => {
                  flushAutosave().catch(() => {});
                }}
              >
                Opnieuw proberen
              </button>
            </span>
          ) : null}
        </div>
      ) : null}

      {localNotice && linkPhase !== "linking" ? <p className="banner">{localNotice}</p> : null}
      {localError && linkPhase !== "linking" && linkPhase !== "checking" && !attemptError ? (
        <p className="banner error">{localError}</p>
      ) : null}

      {step === 0 ? (
        <p className="muted" role="status">
          Opgeslagen gegevens laden…
        </p>
      ) : null}

      {step === 1 ? (
        <section className="card stack">
          <h3>1. Klantnaam</h3>
          <p className="hint">
            Vul de klantnaam en de website in. HAMSTER leest de website en vult de bedrijfsinformatie in.
            Die velden kun je daarna zelf aanpassen.
          </p>
          <StatusPill
            kind={nameOk && websiteOk ? "ready" : "todo"}
            label={nameOk && websiteOk ? "Klaar" : "Nog invullen"}
          />
          <form className="form-grid" onSubmit={createClient}>
            <label>
              Klantnaam <span className="required-mark">verplicht</span>
              <input
                ref={nameRef}
                value={name}
                onChange={(e) => {
                  const value = e.target.value;
                  nameDraftRef.current = value;
                  setName(value);
                  if (activeId) markDirtyAndSchedule();
                }}
                onBlur={() => {
                  if (activeId) flushAutosave().catch(() => {});
                }}
                disabled={busy === "name"}
                required
                autoComplete="organization"
                placeholder="Bijvoorbeeld BBQube"
              />
              {!name.trim() ? (
                <span className="hint">Vul een klantnaam in om verder te gaan.</span>
              ) : null}
            </label>
            <label>
              Website <span className="required-mark">verplicht</span>
              <input
                value={websiteDraft}
                onChange={(event) => onWebsiteChange(event.target.value)}
                onBlur={() => {
                  if (!activeId || !looksLikeWebsite(websiteDraftRef.current)) return;
                  if (websiteDraftRef.current.trim() === lastReadWebsiteRef.current) return;
                  readWebsite(activeId, websiteDraftRef.current).catch(() => {});
                }}
                disabled={busy === "name" || busy === "website"}
                required
                inputMode="url"
                autoComplete="url"
                placeholder="www.voorbeeld.nl"
              />
              {!websiteValue ? (
                <span className="hint">Vul het webadres in, bijvoorbeeld www.voorbeeld.nl.</span>
              ) : null}
            </label>
            {activeId ? (
              <button
                className="secondary"
                type="button"
                disabled={busy === "website" || busy === "name" || !websiteOk}
                onClick={() => readWebsite(activeId, websiteDraftRef.current, { force: true }).catch(() => {})}
              >
                {busy === "website" ? "Website wordt uitgelezen…" : "Website uitlezen"}
              </button>
            ) : null}
            {!activeId ? (
              <button
                className="primary"
                type="submit"
                disabled={busy === "name" || busy === "website" || !name.trim() || !websiteOk}
              >
                {busy === "name" || busy === "website" ? "Bezig…" : "Klant aanmaken en verder"}
              </button>
            ) : null}
          </form>
          {activeId && strategy ? (
            <div className="stack">
              <p className="hint">
                Bedrijfsinformatie van de website. Pas een veld aan als het niet klopt; je wijziging blijft staan.
              </p>
              {busy === "website" ? <p className="hint">Website wordt uitgelezen…</p> : null}
              {COMPANY_FIELDS.map((field) => {
                const value =
                  field.key === "contactpersonen"
                    ? String(strategy?.strategy_fields?.contactpersonen || "")
                    : String(answers[field.key] || "");
                return (
                  <label key={field.key}>
                    {field.label}
                    <textarea
                      rows={3}
                      value={value}
                      disabled={busy === "website"}
                      onChange={(event) => setAnswer(field.key, event.target.value)}
                      onBlur={() => flushAutosave().catch(() => {})}
                    />
                  </label>
                );
              })}
            </div>
          ) : null}
        </section>
      ) : null}

      {step === 1 ? (
        <section className="stack">
          <div className="card stack">
            <h3>Facebook en Instagram koppelen</h3>
            <p className="hint">
              <strong>Jij doet:</strong> inloggen bij Meta en de juiste pagina + Instagram kiezen.
              <br />
              <strong>HAMSTER doet:</strong> de login openen en de koppeling veilig bewaren.
              <br />
              <strong>Nog nodig:</strong> een bevestigde koppeling (niet alleen de klant selecteren).
            </p>
          </div>
          {!activeId ? (
            <p className="banner">Maak eerst de klant aan in stap 1.</p>
          ) : meta ? (
            <MetaConnectFlow
              client={{ id: activeId, name: name || client?.name || "" }}
              meta={metaForDisplay(meta, { linkPhase, attemptError })}
              pageIndex={pageIndex}
              setPageIndex={setPageIndex}
              busy={actionBusy}
              popupBlocked={popupBlocked}
              highlightConnect={!meta.connected}
              compact
              linkPhase={linkPhase}
              attemptError={attemptError}
              metaError={linkPhase === "linking" ? "" : metaError}
              onStart={() => {
                oauthSettledFromProps.current = false;
                startLogin({ forceSameTab: false });
              }}
              onSameTab={() => {
                oauthSettledFromProps.current = false;
                startLogin({ forceSameTab: true });
              }}
              onConfirm={confirmPage}
              onCancel={cancelLogin}
              onRecheck={recheck}
              onDisconnect={() => setDisconnectOpen(true)}
            />
          ) : (
            <p className="muted">Koppelstatus laden…</p>
          )}
        </section>
      ) : null}

      {step === 2 ? (
        <section className="stack">
          <div className="stack">
            <section className="card stack" id="setup-onboarding-pdf">
              <div className="setup-block-head">
                <h4>Canva-onboarding-PDF</h4>
                <StatusPill
                  kind={strategy?.strategy_pdf?.available ? "ready" : "todo"}
                  label={strategy?.strategy_pdf?.available ? "Opgeslagen" : "Verplicht"}
                />
              </div>
              <p className="hint">
                Upload het onboardingdocument als PDF. AI vult alleen velden in die letterlijk in het
                bestand staan. Je controleert de voorstellen voordat bestaande gegevens worden vervangen.
              </p>
              {strategy?.strategy_pdf?.filename ? (
                <p>
                  Bestand: <strong>{strategy.strategy_pdf.filename}</strong>
                  {strategy.strategy_pdf.available ? " · opgeslagen" : " · bestand ontbreekt"}
                </p>
              ) : (
                <p className="hint">Nog geen PDF opgeslagen.</p>
              )}
              {pdfMissing ? (
                <p className="banner error" role="alert">
                  Deze PDF is niet bewaard gebleven. Upload het bestand opnieuw om de inrichting af te ronden.
                  {pdfReplaceOnly ? " Je bevestigde gegevens blijven precies zoals ze zijn." : ""}
                </p>
              ) : null}
              {pdfPhase ? (
                <div className="stack">
                  <div className="pdf-progress" aria-live="polite">
                    {pdfPhase === "Gereed." ? <span aria-hidden="true">✓</span> : <span className="pdf-spin" aria-hidden="true" />}
                    <div className="pdf-bar" aria-hidden="true">
                      <span style={{ width: `${(PDF_PROGRESS.find((item) => item.label === pdfPhase) || PDF_PROGRESS[0]).pct}%` }} />
                    </div>
                    <span>
                      {(PDF_PROGRESS.find((item) => item.label === pdfPhase) || PDF_PROGRESS[0]).pct}%
                      {pdfPhase === "Gegevens analyseren." ? " · indicatie" : ""}
                    </span>
                  </div>
                  <ol className="plain-list">
                    {PDF_PROGRESS.map((item) => {
                      const current = PDF_PROGRESS.findIndex((step) => step.label === pdfPhase);
                      const index = PDF_PROGRESS.findIndex((step) => step.label === item.label);
                      const done = index < current || pdfPhase === "Gereed.";
                      const active = item.label === pdfPhase && pdfPhase !== "Gereed.";
                      return (
                        <li key={item.label}>
                          {done ? "✓ " : active ? "… " : ""}
                          {item.label}
                          {active && item.estimate ? " (indicatie)" : ""}
                        </li>
                      );
                    })}
                  </ol>
                </div>
              ) : null}
              <div className="row-actions wrap">
                <label className="secondary file-btn">
                  {strategy?.strategy_pdf?.available
                    ? "Gegevens vernieuwen"
                    : pdfMissing
                      ? "PDF opnieuw uploaden"
                      : "PDF uploaden"}
                  <input
                    type="file"
                    accept="application/pdf,.pdf"
                    hidden
                    disabled={busy === "import" || setupLocked || !activeId}
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      if (file) (pdfReplaceOnly ? replaceMissingPdf : previewPdfImport)(file);
                      event.target.value = "";
                    }}
                  />
                </label>
                {strategy?.strategy_pdf?.available ? (
                  <>
                    <a className="button secondary" href={apiUrl(strategy.strategy_pdf.view_url)} target="_blank" rel="noreferrer">
                      Bekijken
                    </a>
                    <a className="button secondary" href={apiUrl(strategy.strategy_pdf.download_url)}>
                      Downloaden
                    </a>
                  </>
                ) : null}
              </div>
              {pdfPhase === "Gereed." ? (
                <p className="banner pdf-ready">Gereed. De gegevens staan klaar bij Controleren.</p>
              ) : null}
            </section>
            {false ? (
            <>
            <div className="filter-chips" role="tablist" aria-label="Onderdelen strategie">
              {STRATEGY_TABS.map((tab) => {
                const first = STRATEGY_FOCUS.find((item) => item.tab === tab);
                const active = focus.tab === tab;
                return (
                  <button
                    key={tab}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    className={active ? "chip is-on" : "chip"}
                    onClick={() => {
                      if (activeId) flushAutosave().catch(() => {});
                      setStrategyFocus(first.id);
                    }}
                  >
                    {tab}
                  </button>
                );
              })}
            </div>
            <h4 style={{ margin: 0 }}>{focus.question}</h4>
            {focus.keys.map((key) => {
              const question = questions.find((item) => item.key === key);
              if (!question) return null;
              return (
                <label key={key}>
                  {question.label}
                  <textarea
                    rows={4}
                    value={answers[key] || strategy?.strategy_fields?.[key] || ""}
                    onChange={(e) => setAnswer(key, e.target.value)}
                    onBlur={() => flushAutosave().catch(() => {})}
                    placeholder={question.short_question || ""}
                  />
                </label>
              );
            })}
            {focus.panel === "prompt" ? (
              <button className="linkish" type="button" onClick={onOpenPrompts}>
                Bewerk feedbackprompt
              </button>
            ) : null}
            </>
            ) : null}
          </div>

          {focus.panel === "design" ? (
          <section className="card stack" id="setup-strategy-status" aria-label="Strategiestatus">
            <div className="setup-block-head">
              <h4>Strategie</h4>
              <StatusPill
                kind={strategy?.review_status === "definitief" ? "ready" : "todo"}
                label={strategy?.review_status_label || "Concept"}
              />
            </div>
            <p className="hint">
              {strategy?.next_step ||
                "Vul de vragen in, bekijk voorstellen en keur ze goed voordat de strategie definitief is."}
            </p>
            <div className="row-actions wrap" role="list" aria-label="Status van de strategie">
              {["Concept", "Te controleren", "Definitief"].map((label) => {
                const current = strategy?.review_status_label || "Concept";
                const active = current.toLowerCase().includes(label.toLowerCase().slice(0, 6));
                return (
                  <span key={label} className={active ? "badge badge-active" : "badge"}>
                    {label}
                  </span>
                );
              })}
            </div>
            <div className="row-actions wrap">
              {canvaUrl ? (
                <a className="button secondary" href={canvaUrl} target="_blank" rel="noreferrer">
                  Openen in Canva
                </a>
              ) : null}
              {strategy?.strategy_pdf?.available || strategy?.strategy_pdf?.filename ? (
                <>
                  <button
                    type="button"
                    className="secondary"
                    onClick={() =>
                      window.open(`/api/clients/${activeId}/strategy/pdf?disposition=inline`, "_blank", "noopener")
                    }
                  >
                    PDF bekijken
                  </button>
                  <a className="button secondary" href={`/api/clients/${activeId}/strategy/pdf?disposition=attachment`}>
                    PDF downloaden
                  </a>
                </>
              ) : (
                <span className="hint">Nog geen opgeslagen strategie-PDF. Die verschijnt na een PDF-import.</span>
              )}
            </div>
          </section>
          ) : null}

          {focus.panel === "targets" ? (
          <section className="card stack" id="setup-targets">
            <div className="setup-block-head">
              <h4>Doelen</h4>
              <StatusPill
                kind={targets.length ? "ready" : "optional"}
                label={targets.length ? "Klaar" : "Optioneel"}
              />
            </div>
            <p className="hint">Optioneel. Voorbeeld: bereik, volgers of leads.</p>
            {targets.length ? (
              <ul className="plain-list">
                {targets.map((t) => (
                  <li key={t.id}>
                    <strong>{t.metric_name}</strong>
                    {t.target_value != null ? ` · doel ${t.target_value}${t.unit ? ` ${t.unit}` : ""}` : ""}
                    {t.platform ? ` · ${t.platform}` : ""}
                  </li>
                ))}
              </ul>
            ) : null}
            <div className="form-grid">
              <label>
                Doelnaam
                <input
                  value={targetDraft.metric_name}
                  onChange={(e) => setTargetDraft({ ...targetDraft, metric_name: e.target.value })}
                  placeholder="Bijvoorbeeld bereik"
                />
              </label>
              <label>
                Doelwaarde
                <input
                  value={targetDraft.target_value}
                  onChange={(e) => setTargetDraft({ ...targetDraft, target_value: e.target.value })}
                  placeholder="10000"
                />
              </label>
              <label>
                Eenheid
                <input
                  value={targetDraft.unit}
                  onChange={(e) => setTargetDraft({ ...targetDraft, unit: e.target.value })}
                  placeholder="volgers"
                />
              </label>
              <label>
                Platform
                <select
                  value={targetDraft.platform}
                  onChange={(e) => setTargetDraft({ ...targetDraft, platform: e.target.value })}
                >
                  <option value="instagram">Instagram</option>
                  <option value="facebook">Facebook</option>
                </select>
              </label>
            </div>
            <button className="secondary" type="button" disabled={busy === "target"} onClick={addTarget}>
              {busy === "target" ? "Bezig…" : "Doel toevoegen"}
            </button>
          </section>
          ) : null}

          {focus.panel === "design" ? (
          <>
          <section className="card stack" id="setup-planning">
            <h4>Planning & ontwerpen</h4>
            <div className="setup-block-head">
              <h4>{canvaFilled ? "Canva-link" : "Canva-link toevoegen"}</h4>
              <StatusPill
                kind={canvaFilled ? "ready" : "optional"}
                label={canvaFilled ? "Klaar" : "Optioneel"}
              />
            </div>
            <p className="hint">
              Optioneel — blokkeert afronden niet. <strong>Link bewaren</strong> onthoudt alleen het
              adres van het ontwerp. Daarmee haalt HAMSTER de tekst nog niet op.
            </p>
            <p className="hint">
              {canvaConnect?.connected
                ? "Canva is gekoppeld. Je kunt voorstellen ophalen uit het ontwerp."
                : "De tekst uit Canva ophalen kan nu niet. Kies hieronder een PDF van het ontwerp. De link zelf wordt alleen bewaard."}
            </p>
            <div className="row-actions wrap">
              {canvaConnect?.connected ? (
                <button
                  className="secondary"
                  type="button"
                  disabled={busy === "canva-oauth"}
                  onClick={disconnectCanvaAccount}
                >
                  {busy === "canva-oauth" ? "Bezig…" : "Canva ontkoppelen"}
                </button>
              ) : (
                <button
                  className="secondary"
                  type="button"
                  disabled={busy === "canva-oauth" || canvaConnect?.app_configured === false}
                  onClick={connectCanvaAccount}
                  title={
                    canvaConnect?.app_configured === false
                      ? "Directe import is nog niet beschikbaar. Gebruik de PDF hieronder."
                      : "Koppel je Canva-account om de tekst uit het ontwerp te halen."
                  }
                >
                  {busy === "canva-oauth"
                    ? "Bezig…"
                    : canvaConnect?.app_configured === false
                      ? "Directe Canva-import niet beschikbaar"
                      : "Canva-account koppelen"}
                </button>
              )}
            </div>
            <label>
              Canva-URL
              <input
                value={canvaUrl}
                onChange={(e) => {
                  const value = e.target.value;
                  canvaDraftRef.current = value;
                  setCanvaUrl(value);
                  markDirtyAndSchedule();
                }}
                onBlur={() => {
                  flushAutosave().catch(() => {});
                }}
                placeholder="https://www.canva.com/design/…"
              />
            </label>
            <button
              className="secondary"
              type="button"
              disabled={!activeId || busy === "canva-import"}
              onClick={previewCanvaProposals}
            >
              {busy === "canva-import" ? "Canva lezen…" : "Voorstellen ophalen uit Canva"}
            </button>
            {canvaImportHint ? <p className="banner warn-soft">{canvaImportHint}</p> : null}
            {importNote && importPreview?.source_kind === "canva" ? (
              <p className="hint">{importNote}</p>
            ) : null}
            {importPreview?.source_kind === "canva" ? (
              <div className="stack">
                <p className="banner">
                  Bron: Canva
                  {importPreview.canva_url ? ` · ${importPreview.canva_url}` : ""}
                  {(importPreview.filled_keys || []).length
                    ? ` · gevonden: ${(importPreview.filled_keys || []).join(", ")}`
                    : " · geen veldvoorstellen"}
                </p>
                {(importPreview.filled_keys || []).length ? (
                  <ul className="plain-list">
                    {(importPreview.filled_keys || []).map((key) => (
                      <li key={`canva-src-${key}`}>
                        {key}
                        <span className="hint">
                          {" "}
                          · bron:{" "}
                          {(importPreview.proposed?.field_sources || {})[key] || "Canva Connect"}
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : null}
                <div className="row-actions">
                  <button
                    className="primary"
                    type="button"
                    disabled={busy === "import" || !(importPreview.filled_keys || []).length}
                    onClick={stageImportProposal}
                  >
                    Voorstellen klaarzetten ter controle
                  </button>
                  <button className="secondary" type="button" onClick={() => setImportPreview(null)}>
                    Annuleren
                  </button>
                </div>
              </div>
            ) : null}
          </section>

          <section className="card stack" id="setup-pdf-import">
            <div className="setup-block-head">
              <h4>Voorstellen ophalen via PDF</h4>
              <StatusPill kind="optional" label="Optioneel" />
            </div>
            <p className="hint">
              Gebruik dit voor een Canva-strategie-PDF (of een andere tekst-PDF). Alleen informatie
              die in de PDF staat, wordt voorgesteld. Handmatige antwoorden blijven staan tot je
              goedkeurt.
            </p>
            <label className="secondary file-btn">
              {busy === "import" ? "PDF lezen…" : "PDF kiezen / Voorstellen ophalen via PDF"}
              <input
                ref={pdfInputRef}
                type="file"
                accept="application/pdf,.pdf"
                hidden
                disabled={busy === "import" || !activeId}
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) previewPdfImport(file);
                  event.target.value = "";
                }}
              />
            </label>
            {importNote &&
            importPreview?.source_kind !== "figma" &&
            importPreview?.source_kind !== "canva" ? (
              <p className="hint">{importNote}</p>
            ) : null}
            {importPreview &&
            importPreview.source_kind !== "figma" &&
            importPreview.source_kind !== "canva" ? (
              <div className="stack">
                <p className="banner">
                  Bron: {importPreview.source_kind}
                  {importPreview.filename ? ` · ${importPreview.filename}` : ""}
                  {(importPreview.filled_keys || []).length
                    ? ` · gevonden: ${(importPreview.filled_keys || []).join(", ")}`
                    : " · geen veldvoorstellen"}
                </p>
                {(importPreview.filled_keys || []).length ? (
                  <ul className="plain-list">
                    {(importPreview.filled_keys || []).map((key) => (
                      <li key={`pdf-src-${key}`}>
                        {key}
                        <span className="hint">
                          {" "}
                          · bron:{" "}
                          {(importPreview.proposed?.field_sources || {})[key] ||
                            importPreview.source_kind ||
                            "PDF"}
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : null}
                {(importPreview.missing || []).length ? (
                  <p className="banner warn-soft">
                    Niet inleesbaar / niet gevonden: {(importPreview.missing || []).slice(0, 8).join(" · ")}
                    {(importPreview.missing || []).length > 8
                      ? ` · +${(importPreview.missing || []).length - 8}`
                      : ""}
                  </p>
                ) : null}
                <div className="row-actions">
                  <button
                    className="primary"
                    type="button"
                    disabled={busy === "import"}
                    onClick={stageImportProposal}
                  >
                    Voorstellen klaarzetten ter controle
                  </button>
                  <button className="secondary" type="button" onClick={() => setImportPreview(null)}>
                    Annuleren
                  </button>
                </div>
              </div>
            ) : null}
          </section>

          <section className="card stack">
            <div className="setup-block-head">
              <h4>{figmaFilled ? "Figma-link" : "Figma-link toevoegen"}</h4>
              <StatusPill
                kind={figmaFilled ? "ready" : "optional"}
                label={figmaFilled ? "Klaar" : "Optioneel"}
              />
            </div>
            <p className="hint">
              Optioneel — blokkeert afronden niet. Plak een volledige URL of alleen de file key; de
              koppeling wordt automatisch bewaard. Voorstellen komen alleen uit tekst of
              planninglabels die aantoonbaar in Figma staan (geen verzonnen doelgroep).
            </p>
            <label>
              Figma-URL
              <input
                value={figmaUrl}
                onChange={(e) => {
                  const value = e.target.value;
                  figmaUrlDraftRef.current = value;
                  setFigmaUrl(value);
                  markDirtyAndSchedule();
                }}
                onBlur={() => {
                  flushAutosave().catch(() => {});
                }}
                placeholder="https://www.figma.com/design/…"
              />
            </label>
            <label>
              Of Figma file key
              <input
                value={figmaKey}
                onChange={(e) => {
                  const value = e.target.value;
                  figmaKeyDraftRef.current = value;
                  setFigmaKey(value);
                  markDirtyAndSchedule();
                }}
                onBlur={() => {
                  flushAutosave().catch(() => {});
                }}
                placeholder="bestandssleutel"
              />
            </label>
            {figmaFilled ? (
              <button
                className="secondary"
                type="button"
                disabled={!activeId || busy === "figma-import"}
                onClick={previewFigmaProposals}
              >
                {busy === "figma-import" ? "Figma lezen…" : "Voorstellen ophalen uit Figma"}
              </button>
            ) : (
              <p className="hint">Bewaar eerst een Figma-URL of file key om voorstellen op te halen.</p>
            )}
            {importNote && importPreview?.source_kind === "figma" ? (
              <p className="hint">{importNote}</p>
            ) : null}
            {importPreview?.source_kind === "figma" ? (
              <div className="stack">
                <p className="banner">
                  Bron: Figma
                  {importPreview.source_url ? ` · ${importPreview.source_url}` : ""}
                  {(importPreview.filled_keys || []).length
                    ? ` · gevonden: ${(importPreview.filled_keys || []).join(", ")}`
                    : " · geen veldvoorstellen"}
                </p>
                {(importPreview.filled_keys || []).length ? (
                  <ul className="plain-list">
                    {(importPreview.filled_keys || []).map((key) => (
                      <li key={`figma-src-${key}`}>
                        {key}
                        <span className="hint">
                          {" "}
                          · bron:{" "}
                          {(importPreview.proposed?.field_sources || {})[key] || "Figma"}
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="hint">
                    Geen strategie-informatie gevonden. Handmatige invoer blijft beschikbaar.
                  </p>
                )}
                <div className="row-actions">
                  <button
                    className="primary"
                    type="button"
                    disabled={busy === "import" || !(importPreview.filled_keys || []).length}
                    onClick={stageImportProposal}
                  >
                    Voorstellen klaarzetten ter controle
                  </button>
                  <button className="secondary" type="button" onClick={() => setImportPreview(null)}>
                    Annuleren
                  </button>
                </div>
              </div>
            ) : null}
          </section>

          {proposalDraft ? (
            <section className="card stack" aria-label="Voorstel ter controle">
              <div className="setup-block-head">
                <h4>Voorstel ter controle</h4>
                <StatusPill kind="review" label="Te controleren" />
              </div>
              <p className="hint">
                Pas voorstellen aan en keur goed. Alleen lege velden worden overgenomen.
                Bron: {proposalDraft.source_kind || "import"}
                {proposalDraft.filename ? ` · ${proposalDraft.filename}` : ""}.
              </p>
              {Object.keys(proposalDraft.start_answers || {}).length ? (
                <div className="stack">
                  {questions
                    .filter((q) => (proposalDraft.start_answers || {})[q.key])
                    .map((question) => (
                      <label key={`prop-${question.key}`}>
                        {question.label}
                        <span className="hint">
                          {" "}
                          · bron:{" "}
                          {(proposalDraft.field_sources || {})[question.key] ||
                            proposalDraft.source_kind ||
                            "import"}
                        </span>
                        <textarea
                          rows={3}
                          value={(proposalDraft.start_answers || {})[question.key] || ""}
                          onChange={(e) => setProposalAnswer(question.key, e.target.value)}
                        />
                      </label>
                    ))}
                </div>
              ) : null}
              {Object.entries(proposalDraft.strategy_fields || {})
                .filter(
                  ([key]) =>
                    !["canva_strategy_url", "canva_url", "contentkeuzes", "contentpijlers"].includes(key),
                )
                .map(([key, value]) => (
                  <label key={`prop-field-${key}`}>
                    {key}
                    <span className="hint">
                      {" "}
                      · bron: {(proposalDraft.field_sources || {})[key] || proposalDraft.source_kind || "import"}
                    </span>
                    <textarea
                      rows={3}
                      value={value || ""}
                      onChange={(e) => setProposalField(key, e.target.value)}
                    />
                  </label>
                ))}
              {["contentkeuzes", "contentpijlers"].some((key) =>
                Object.prototype.hasOwnProperty.call(proposalDraft.strategy_fields || {}, key),
              ) ? (
                <label>
                  Contentstrategie en contentpijlers
                  <span className="hint">
                    {" "}
                    · bron:{" "}
                    {(proposalDraft.field_sources || {}).contentkeuzes ||
                      (proposalDraft.field_sources || {}).contentpijlers ||
                      proposalDraft.source_kind ||
                      "import"}
                  </span>
                  <textarea
                    rows={3}
                    value={reviewGroupValue(
                      { keys: ["contentkeuzes", "contentpijlers"] },
                      proposalDraft.strategy_fields,
                      !String(proposalDraft.strategy_fields?.contentpijlers || "").trim(),
                    )}
                    onChange={(event) =>
                      setReviewGroup(
                        { keys: ["contentkeuzes", "contentpijlers"] },
                        event.target.value,
                      )
                    }
                  />
                </label>
              ) : null}
              {!Object.keys(proposalDraft.start_answers || {}).length &&
              !Object.keys(proposalDraft.strategy_fields || {}).length ? (
                <p className="muted">Geen nieuwe voorstellen (velden waren al gevuld).</p>
              ) : null}
              <div className="row-actions wrap">
                <button
                  className="primary"
                  type="button"
                  disabled={busy === "proposal"}
                  onClick={approveProposal}
                >
                  Voorstel goedkeuren
                </button>
                <button
                  className="secondary"
                  type="button"
                  disabled={busy === "proposal"}
                  onClick={discardProposal}
                >
                  Voorstel verwerpen
                </button>
              </div>
            </section>
          ) : null}
          </>
          ) : null}

          {focus.panel === "competitors" ? (
          <section className="card stack" id="setup-competitors">
            <div className="setup-block-head">
              <h4>Concurrenten</h4>
              <StatusPill
                kind={competitors.length ? "ready" : "optional"}
                label={competitors.length ? "Klaar" : "Optioneel"}
              />
            </div>
            <p className="hint">Optioneel. Instagram-gebruikersnaam van een concurrent.</p>
            {competitors.length ? (
              <ul className="plain-list">
                {competitors.map((c) => (
                  <li key={c}>@{String(c).replace(/^@/, "")}</li>
                ))}
              </ul>
            ) : null}
            <label>
              Instagram-gebruikersnaam
              <input
                value={competitorInput}
                onChange={(e) => setCompetitorInput(e.target.value)}
                placeholder="@concurrent"
              />
            </label>
            <button
              className="secondary"
              type="button"
              disabled={busy === "competitor" || !competitorInput.trim()}
              onClick={addCompetitor}
            >
              {busy === "competitor" ? "Bezig…" : "Concurrent toevoegen"}
            </button>
          </section>
          ) : null}
        </section>
      ) : null}

      {step === 3 ? (
        <section className="card stack">
          <p className="hint">
            {activeProposal
              ? "Dit is het concept uit de PDF. Bestaande gegevens blijven staan tot je bevestigt."
              : strategy?.strategy_fields?.proposal_confirmed_at
                ? "De gegevens zijn bevestigd. Alleen eerder lege velden zijn ingevuld."
                : "Er staat nog geen PDF-concept klaar. Upload eerst de onboarding-PDF."}
          </p>
          {reviewInfo ? <p className="banner">{reviewInfo}</p> : null}
          <div className="stack">
            {REVIEW_GROUPS.map((group) => {
              const source = activeProposal
                ? {
                    ...(activeProposal.start_answers || {}),
                    ...(activeProposal.strategy_fields || {}),
                  }
                : {
                    ...(answers || {}),
                    ...(strategy?.strategy_fields || {}),
                  };
              const editing = editingGroup === group.tab;
              const text = reviewGroupValue(group, source, editing);
              const shown = text.trim() ? text : "Niet gevonden in de PDF";
              return (
                <div key={group.tab} className="review-block">
                  <div className="setup-block-head">
                    <h4>{group.tab}</h4>
                    <div className="review-field-tools">
                      <button
                        className="secondary"
                        type="button"
                        aria-label={`${group.tab} aanpassen`}
                        onClick={() => setEditingGroup(editing ? "" : group.tab)}
                      >
                        ✎
                      </button>
                      <label className="review-na">
                        <input
                          type="checkbox"
                          checked={Boolean(notApplicable[group.keys[0]])}
                          onChange={(event) => setNotApplicable(group.keys, event.target.checked)}
                        />
                        <span>Niet van toepassing</span>
                      </label>
                    </div>
                  </div>
                  <GrowingText
                    value={editing ? text : shown}
                    editing={editing}
                    placeholder="Niet gevonden in de PDF"
                    onChange={(value) => setReviewGroup(group, value)}
                  />
                </div>
              );
            })}
          </div>
          {activeProposal ? (
            <div className="row-actions">
              <button className="primary" type="button" disabled={busy === "proposal"} onClick={approveProposal}>
                {busy === "proposal" ? "Gegevens opslaan…" : "Gegevens bevestigen"}
              </button>
              <button className="secondary" type="button" disabled={busy === "proposal"} onClick={discardProposal}>
                Concept niet gebruiken
              </button>
            </div>
          ) : null}
        </section>
      ) : null}

      {step === 4 ? (
        <section className="card stack">
          <div className="setup-block-head">
            <h4>Figma-koppeling</h4>
            <StatusPill kind={figmaConnected ? "ready" : "todo"} label={figmaConnected ? "Uitgelezen" : "Verplicht"} />
          </div>
          <p className="hint">
            Plak de Figma-URL en laat HAMSTER het bestand uitlezen. Je hoeft hier geen maand te kiezen.
            Op Figma-planning kies je een maand om alleen de kaarten van die maand te zien.
          </p>
          <label>
            Figma-URL
            <input
              value={figmaUrl}
              onChange={(event) => {
                figmaUrlDraftRef.current = event.target.value;
                setFigmaUrl(event.target.value);
                const resolved = resolveFigma(event.target.value, "");
                if (resolved.key) {
                  figmaKeyDraftRef.current = resolved.key;
                  setFigmaKey(resolved.key);
                }
              }}
              placeholder="https://www.figma.com/design/…"
            />
          </label>
          <div className="row-actions">
            <button className="primary" type="button" disabled={busy === "figma" || !figmaUrl.trim()} onClick={connectFigma}>
              {busy === "figma" ? "Figma ophalen…" : figmaConnected ? "Opnieuw ophalen" : "URL bevestigen en ophalen"}
            </button>
          </div>
          {figmaPhase ? (
            <div className="pdf-progress" aria-live="polite">
              {figmaPhase === "Gereed." ? <span aria-hidden="true">✓</span> : <span className="pdf-spin" aria-hidden="true" />}
              <div className="pdf-bar" aria-hidden="true">
                <span style={{ width: `${(FIGMA_PROGRESS.find((item) => item.label === figmaPhase) || FIGMA_PROGRESS[0]).pct}%` }} />
              </div>
              <span>{(FIGMA_PROGRESS.find((item) => item.label === figmaPhase) || FIGMA_PROGRESS[0]).pct}%</span>
            </div>
          ) : null}
          {figmaPhase === "Gereed." ? (
            <p className="banner pdf-ready">
              Figma is gekoppeld en uitgelezen
              {figma?.connection?.file_name ? `: ${figma.connection.file_name}` : ""}.
            </p>
          ) : null}
          {figmaConnected ? (
            <p className="hint">
              {planningMonthOptions(figma?.items).length
                ? `Ingelezen maanden: ${planningMonthOptions(figma?.items).map((item) => `${item.label} (${item.count})`).join(", ")}.`
                : "Er zijn nog geen kaarten op een pagina die exact een maandnaam is."}
            </p>
          ) : null}
          <div className="row-actions setup-nav">
            {figmaConnected && onOpenFigmaPlanning ? (
              <button className="secondary" type="button" onClick={onOpenFigmaPlanning}>
                Figma-planning openen
              </button>
            ) : null}
            <button className="primary" type="button" disabled={!canFinish || busy === "finish"} onClick={finishSetup}>
              {busy === "finish" ? "Bezig…" : "Inrichting afronden"}
            </button>
          </div>
        </section>
      ) : null}

      {step > 0 && step < 4 ? (
        <div className="row-actions setup-nav">
          <button
            className="secondary"
            type="button"
            onClick={() => goToStep(step - 1)}
            disabled={step === 1}
          >
            Vorige
          </button>
          <button
            className="primary"
            type="button"
            onClick={() => goToStep(step + 1)}
            disabled={(step === 1 && (!nameOk || !websiteOk)) || busy === "import" || busy === "website"}
          >
            Volgende
          </button>
        </div>
      ) : null}

      {setupComplete ? (
        <div className="modal-backdrop" role="presentation">
          <div className="modal-card" role="dialog" aria-modal="true">
            <h2>Klantinrichting compleet</h2>
            <p>De gegevens van {name || "deze klant"} zijn opgeslagen. Je kunt Klant inrichten later opnieuw openen zonder de koppelingen opnieuw te maken.</p>
            <div className="row-actions">
              <button className="primary" type="button" onClick={() => { setSetupComplete(false); onFinished?.(); }}>
                Sluiten
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {nameWarning ? (
        <div className="modal-backdrop" role="presentation">
          <div className="modal-card" role="dialog" aria-modal="true">
            <h2>PDF hoort mogelijk bij een andere klant</h2>
            <p>
              De tekst in deze PDF noemt <strong>{nameWarning}</strong> niet. De gegevens worden pas
              opgeslagen als je ze bij Controleren bevestigt.
            </p>
            <div className="row-actions">
              <button className="secondary" type="button" onClick={() => nameChoiceRef.current?.(false)}>
                Annuleren
              </button>
              <button className="primary" type="button" onClick={() => nameChoiceRef.current?.(true)}>
                Toch klaarzetten
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {disconnectOpen ? (
        <div className="modal-backdrop" role="presentation" onClick={() => setDisconnectOpen(false)}>
          <div
            className="modal-card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="setup-disconnect-title"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 id="setup-disconnect-title">Meta ontkoppelen?</h2>
            <p>
              Dit verwijdert alleen de Facebook/Instagram-koppeling voor{" "}
              <strong>{name || client?.name}</strong>. De klant en andere gegevens blijven bewaard.
            </p>
            <div className="row-actions">
              <button className="secondary" type="button" onClick={() => setDisconnectOpen(false)}>
                Annuleren
              </button>
              <button className="primary" type="button" disabled={busy === "disconnect"} onClick={disconnectMeta}>
                {busy === "disconnect" ? "Bezig…" : "Ontkoppelen"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
