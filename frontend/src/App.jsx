import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import ClientPromptsPanel from "./components/ClientPromptsPanel.jsx";
import { subscribeMetaOauth } from "./oauthBridge.js";
import ClientsPage from "./pages/ClientsPage.jsx";
import ClientSetupPage from "./pages/ClientSetupPage.jsx";
import ComparisonPage from "./pages/ComparisonPage.jsx";
import ReportsAnalysisPage from "./pages/ReportsAnalysisPage.jsx";
import SettingsHubPage from "./pages/SettingsHubPage.jsx";
import PlanningenPanel from "./components/PlanningenPanel.jsx";
import TechAdminPage from "./pages/TechAdminPage.jsx";
import SocialPostsPage from "./pages/SocialPostsPage.jsx";
import StartPage from "./pages/StartPage.jsx";
import StrategyPage from "./pages/StrategyPage.jsx";

const APP_NAME = "HAMSTER";

/** Daily work for Jet/Mo after choosing a client (Maaike point 5). */
const DAILY_NAV = [
  ["start", "Start"],
  ["social_posts", "Posts"],
  ["results", "Resultaten"],
  ["comparison", "Concurrenten"],
  ["reports_analysis", "Rapporten"],
];

const TITLES = {
  start: "Start",
  strategy: "Doelen en strategie",
  reports_analysis: "Rapporten",
  comparison: "Concurrenten",
  social_posts: "Posts",
  results: "Resultaten",
  settings: "Instellingen",
  tech_admin: "Technisch beheer",
  client_settings: "Alle klanten",
  client_setup: "Klant inrichten",
  client_prompts: "Klantprompts",
  planning: "Planningen",
};

const DAILY_PAGES = new Set(["social_posts", "results", "reports_analysis"]);

const REPORTS_TABS = new Set(["reports"]);
const SETTINGS_TABS = new Set(["home", "legend", "prompts", "ai", "planning", "backup"]);
const TECH_TABS = new Set(["status", "prompts", "planning", "backup", "trial", "log", "formula"]);
const SOCIAL_TABS = new Set(["all_posts", "performance"]);

const NAV = [
  ["start", "Start"],
  ["social_posts", "Posts"],
  ["results", "Resultaten"],
  ["comparison", "Concurrenten"],
  ["reports_analysis", "Rapporten"],
  ["planning", "Planningen"],
  ["client_prompts", "Klantprompts"],
  ["client_setup", "Klant inrichten"],
  ["client_settings", "Klanten"],
  ["tech_admin", "Technisch beheer"],
];

// Capture deep-link query once at module load so React StrictMode remounts still
// see ?page=/client=/post= after the first effect clears the address bar.
const BOOT_PARAMS =
  typeof window !== "undefined" ? new URLSearchParams(window.location.search) : new URLSearchParams();

function resolveRoute(requestedPage) {
  const raw = requestedPage || "";
  if (
    raw === "posts" ||
    raw === "overview" ||
    raw === "zoeken" ||
    raw === "feeds" ||
    raw === "search" ||
    raw === "logs"
  ) {
    return {
      page: "social_posts",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  if (raw === "performance" || raw === "results" || raw === "resultaten") {
    return {
      page: "results",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "status",
      socialTab: "performance",
    };
  }
  if (raw === "weekly" || raw === "rapporten" || raw === "reports") {
    return {
      page: "reports_analysis",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  if (raw === "data" || raw === "export" || raw === "import" || raw === "backup" || raw === "backup_restore") {
    return {
      page: "tech_admin",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "backup",
      socialTab: "all_posts",
    };
  }
  if (raw === "image_test" || raw === "images" || raw === "beeldtest") {
    // Images hub removed — keep bookmark working by landing on Reports.
    return {
      page: "reports_analysis",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  if (raw === "ai_trial" || raw === "ai-proef") {
    return {
      page: "tech_admin",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "trial",
      socialTab: "all_posts",
    };
  }
  if (raw === "ai" || raw === "ai_connections" || raw === "technisch" || raw === "tech_admin" || raw === "technisch_beheer") {
    return {
      page: "tech_admin",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  if (raw === "prompts" || raw === "prompt_settings" || raw === "prompten") {
    return {
      page: "tech_admin",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "prompts",
      socialTab: "all_posts",
    };
  }
  if (raw === "legend" || raw === "legenda") {
    return {
      page: "settings",
      reportsTab: "reports",
      settingsTab: "legend",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  if (raw === "planning" || raw === "rapportplanning" || raw === "report_planning") {
    return {
      page: "tech_admin",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "planning",
      socialTab: "all_posts",
    };
  }
  if (raw === "clients" || raw === "client_settings") {
    return {
      page: "client_settings",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  if (raw === "client_setup" || raw === "klant_inrichten" || raw === "add_client") {
    return {
      page: "client_setup",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  if (raw === "comparison" || raw === "strategy") {
    // Editors land in Klant inrichten (point 4); admin may still open these pages.
    return {
      page: raw,
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  if (raw === "social_posts") {
    return {
      page: "social_posts",
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  if (raw === "prompts") {
    return {
      page: "settings",
      reportsTab: "reports",
      settingsTab: "prompts",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  if (raw === "reports_analysis" || raw === "settings") {
    return {
      page: raw,
      reportsTab: "reports",
      settingsTab: "home",
      techTab: "status",
      socialTab: "all_posts",
    };
  }
  return {
    page: "start",
    reportsTab: "reports",
    settingsTab: "home",
    techTab: "status",
    socialTab: "all_posts",
  };
}

export default function App() {
  const [page, setPage] = useState(() => {
    const saved =
      typeof window !== "undefined" ? window.sessionStorage.getItem("maaike-active-page") : "";
    return resolveRoute(BOOT_PARAMS.get("page") || saved || "").page;
  });
  const [reportsTab, setReportsTab] = useState("reports");
  const [settingsTab, setSettingsTab] = useState("home");
  const [techTab, setTechTab] = useState("log");
  const [socialTab, setSocialTab] = useState("all_posts");
  const [strategyTab, setStrategyTab] = useState("specialist");
  const [socialPeriod, setSocialPeriod] = useState("");
  const [clients, setClients] = useState([]);
  const [clientsLoaded, setClientsLoaded] = useState(false);
  const [clientId, setClientId] = useState(null);
  const [session, setSession] = useState(null);
  const [totalsLoading, setTotalsLoading] = useState(false);
  const [totalsError, setTotalsError] = useState("");
  const [pageChannelStatus, setPageChannelStatus] = useState(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const [theme, setTheme] = useState(() => {
    try {
      return window.localStorage.getItem("hamster-theme") === "light" ? "light" : "dark";
    } catch {
      return "dark";
    }
  });
  useEffect(() => {
    document.body.classList.toggle("theme-light", theme === "light");
    try {
      window.localStorage.setItem("hamster-theme", theme);
    } catch {
      /* theme stays for this visit */
    }
  }, [theme]);
  const [metaChoice, setMetaChoice] = useState(false);
  const [metaError, setMetaError] = useState("");
  const [popupReturn, setPopupReturn] = useState(false);
  const [focusPostId, setFocusPostId] = useState(null);
  const [postDrill, setPostDrill] = useState(null);
  const [setupIsNew, setSetupIsNew] = useState(false);
  const [totals, setTotals] = useState(null);
  const [syncing, setSyncing] = useState(false);
  const [lastSyncMessage, setLastSyncMessage] = useState("");

  const loadClients = useCallback(async () => {
    try {
      const payload = await api("/api/clients");
      const next = payload.clients || [];
      setClients(next);
      return next;
    } finally {
      setClientsLoaded(true);
    }
  }, []);

  const loadSession = useCallback(async () => {
    const payload = await api("/api/session");
    setSession(payload);
    return payload;
  }, []);

  // Do not auto-pick the first client: after delete / empty state the overview must stay open.
  const selected = clients.find((item) => item.id === clientId) || null;
  // Until /api/session returns, treat as least privilege (no write affordances).
  const role = session?.role || "viewer";
  const canEdit = true;
  const canTechAdmin = true;
  const navPages = NAV;

  const loadTotals = useCallback(async (id) => {
    if (!id) {
      setTotals(null);
      setTotalsLoading(false);
      setTotalsError("");
      return null;
    }
    setTotalsLoading(true);
    setTotalsError("");
    try {
      const payload = await api(`/api/clients/${id}/sync-totals`);
      setTotals(payload);
      return payload;
    } catch (exc) {
      setTotals(null);
      setTotalsError(exc.message || "Status laden mislukt.");
      throw exc;
    } finally {
      setTotalsLoading(false);
    }
  }, []);

  const handleMetaOauthReturn = useCallback(
    (data) => {
      const returnedId = Number(data?.clientId);
      if (Number.isInteger(returnedId) && returnedId > 0) {
        setClientId(returnedId);
        window.localStorage.setItem("maaike-client-id", String(returnedId));
      }
      setPage("client_setup");
      setSetupIsNew(false);
      setPopupReturn(false);
      if (data?.ok) {
        setMetaChoice(true);
        setMetaError("");
        setError("");
        setNotice("Inloggen bij Meta gelukt. Kies hieronder de juiste accounts.");
      } else {
        setMetaChoice(false);
        const message = data?.error || "Inloggen bij Meta is geannuleerd of geweigerd.";
        // Keep the message on metaError only; ClientSetupPage shows the attempt result
        // and clears prior banners when a new attempt starts.
        setMetaError(message);
        setError("");
        setNotice("");
      }
      loadClients().catch((exc) => setError(exc.message));
    },
    [loadClients],
  );

  useEffect(() => {
    document.title = APP_NAME;
    const params = BOOT_PARAMS;
    const requestedClient = Number(params.get("client"));
    const requestedPost = Number(params.get("post"));
    const savedPage =
      typeof window !== "undefined" ? window.sessionStorage.getItem("maaike-active-page") : "";
    const route = resolveRoute(params.get("page") || savedPage || "");
    setPage(route.page);
    setReportsTab(REPORTS_TABS.has(route.reportsTab) ? route.reportsTab : "reports");
    setSettingsTab(SETTINGS_TABS.has(route.settingsTab) ? route.settingsTab : "home");
    setTechTab(TECH_TABS.has(route.techTab) ? route.techTab : "status");
    setSocialTab(SOCIAL_TABS.has(route.socialTab) ? route.socialTab : "all_posts");
    if (params.get("meta") === "choose") {
      setMetaChoice(true);
      setPage("client_setup");
      setSetupIsNew(false);
    }
    if (params.get("meta_error")) {
      setMetaError(params.get("meta_error"));
      setError("");
      setPage("client_setup");
      setSetupIsNew(false);
    }
    if (params.get("popup") === "1") {
      setPopupReturn(true);
      setPage("client_setup");
      setSetupIsNew(false);
    }
    if (Number.isInteger(requestedClient) && requestedClient > 0) {
      setClientId(requestedClient);
      window.localStorage.setItem("maaike-client-id", String(requestedClient));
    } else {
      const stored = Number(window.localStorage.getItem("maaike-client-id"));
      if (Number.isInteger(stored) && stored > 0) {
        setClientId(stored);
      }
    }
    if (Number.isInteger(requestedPost) && requestedPost > 0) {
      setFocusPostId(requestedPost);
      if (!params.get("page") || params.get("page") === "logs" || params.get("page") === "search") {
        setPage("social_posts");
        setSocialTab("all_posts");
      }
    }
    window.history.replaceState({}, "", window.location.pathname);
    loadSession().catch((exc) => setError(exc.message));
    loadClients().catch((exc) => setError(exc.message));
  }, [loadClients, loadSession]);

  useEffect(() => {
    if (page === "strategy") {
      setSetupIsNew(false);
      setPage("client_setup");
    }
  }, [page]);

  useEffect(() => {
    if (popupReturn) return undefined;
    return subscribeMetaOauth(handleMetaOauthReturn);
  }, [popupReturn, handleMetaOauthReturn]);

  useEffect(() => {
    try {
      if (page && page !== "client_setup") {
        window.sessionStorage.setItem("maaike-active-page", page);
      }
    } catch {
      /* ignore */
    }
  }, [page]);

  useEffect(() => {
    if (!selected) {
      setTotals(null);
      setTotalsLoading(false);
      setTotalsError("");
      return undefined;
    }
    let cancelled = false;
    const activeClientId = selected.id;
    setTotals(null);
    setTotalsLoading(true);
    setTotalsError("");
    setLastSyncMessage("");
    api(`/api/clients/${activeClientId}/sync-totals`)
      .then((payload) => {
        if (cancelled) return;
        if (payload?.client_id != null && Number(payload.client_id) !== Number(activeClientId)) {
          return;
        }
        setTotals(payload);
        setTotalsError("");
      })
      .catch((exc) => {
        if (!cancelled) {
          setTotals(null);
          setTotalsError(exc.message || "Status laden mislukt.");
        }
      })
      .finally(() => {
        if (!cancelled) setTotalsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selected?.id]);

  function chooseClient(id) {
    if (id == null) {
      setClientId(null);
      window.localStorage.removeItem("maaike-client-id");
    } else {
      setClientId(id);
      window.localStorage.setItem("maaike-client-id", String(id));
    }
    setFocusPostId(null);
    setSocialPeriod("");
    setNotice("");
    setError("");
    setLastSyncMessage("");
    setTotals(null);
    setTotalsLoading(Boolean(id));
    setTotalsError("");
    setPageChannelStatus(null);
    setMenuOpen(false);
  }

  function openPage(next, postId = null) {
    if (next === "client_setup") {
      openClientSetup(selected);
      return;
    }
    if (next === "settings") {
      setSettingsTab("prompts");
    }
    if (next === "results") {
      setSocialTab("performance");
    } else if (next === "social_posts" && socialTab === "performance" && postId == null) {
      setSocialTab("all_posts");
    }
    setPage(next);
    setFocusPostId(postId);
    setMenuOpen(false);
  }

  function openSocialPost(postId) {
    setPostDrill(null);
    setSocialTab("all_posts");
    openPage("social_posts", postId);
  }

  function openResults() {
    setSocialTab("performance");
    openPage("results");
  }

  function clearMetaAttemptError() {
    setMetaError("");
    setError("");
  }

  function openAddClient() {
    setSetupIsNew(true);
    setPage("client_setup");
    setMenuOpen(false);
    setNotice("");
    setError("");
    setMetaError("");
    setMetaChoice(false);
  }

  function openClientSetup(client = null) {
    if (client?.id) {
      chooseClient(client.id);
    }
    setSetupIsNew(false);
    setPage("client_setup");
    setMenuOpen(false);
    setMetaError("");
    setMetaChoice(false);
  }

  function openClientsOverview() {
    setSetupIsNew(false);
    setPage("client_settings");
    setMenuOpen(false);
    setNotice("");
    setError("");
  }

  function openClientDashboard(client) {
    chooseClient(client.id);
    setSetupIsNew(false);
    setSocialTab("all_posts");
    setPage("social_posts");
  }

  async function syncMeta() {
    if (!selected || syncing) return;
    const targetId = selected.id;
    setSyncing(true);
    setError("");
    setNotice("");
    try {
      const payload = await api(`/api/clients/${targetId}/posts/fetch`, { method: "POST", body: {} });
      const msg = "Berichten zijn opgehaald en bijgewerkt.";
      setLastSyncMessage(msg);
      setNotice(msg);
      await loadClients();
      await loadTotals(targetId);
    } catch (exc) {
      const detail = String(exc?.message || "").trim();
      setError(
        detail && !/failed to fetch|networkerror/i.test(detail)
          ? detail
          : "Het ophalen van berichten is nog niet gelukt. Bestaande berichten blijven zichtbaar. Controleer per kanaal de koppeling.",
      );
      setLastSyncMessage("Ophalen mislukt.");
    } finally {
      setSyncing(false);
    }
  }

  const MONTHS_NL = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober", "november", "december"];
  const namedPages = {
    start: "Start",
    social_posts: "Posts",
    results: "Resultaten",
    comparison: "Concurrenten",
    reports_analysis: "Rapporten",
  };
  let pageTitle = TITLES[page] || APP_NAME;
  if (selected && namedPages[page]) pageTitle = `${namedPages[page]} van ${selected.name}`;
  if (/^\d{4}-\d{2}$/.test(socialPeriod || "") && ["start", "results", "social_posts"].includes(page)) {
    const [year, month] = socialPeriod.split("-");
    pageTitle += ` · ${MONTHS_NL[Number(month) - 1]} ${year}`;
  }

  if (popupReturn) {
    return (
      <div className="shell popup-return-shell">
        <main className="main">
          <section className="panel">
            <h1 className="rro-page-title">{APP_NAME}</h1>
            <ClientSetupPage
              client={selected}
              isNew={false}
              oauthClientId={clientId}
              chooseClient={chooseClient}
              loadClients={loadClients}
              metaChoice={metaChoice}
              metaError={metaError}
              popupReturn
              onMetaReturnHandled={() => setMetaChoice(true)}
              onNotice={setNotice}
              onError={setError}
              onClearMetaError={clearMetaAttemptError}
              onFetchPosts={async () => {}}
            />
          </section>
        </main>
      </div>
    );
  }

  return (
    <div className="shell">
      <button type="button" className="menu-toggle primary" onClick={() => setMenuOpen((open) => !open)}>
        Menu
      </button>
      <aside className={menuOpen ? "sidebar is-open" : "sidebar"}>
        <h2 className="app-brand">{APP_NAME}</h2>
        <div className="client-picker">
          <div className="client-picker-row">
            {!clientsLoaded ? (
              <p className="muted">Klanten laden…</p>
            ) : clients.length ? (
              <label className="client-select-label">
                Klant
                <select
                  value={selected ? String(selected.id) : ""}
                  onChange={(event) => chooseClient(Number(event.target.value))}
                >
                  {clients.map((item) => (
                    <option key={item.id} value={String(item.id)}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <p className="muted">Nog geen klanten aangemaakt.</p>
            )}
            {canEdit ? (
              <button
                className="icon-btn add-client-icon"
                type="button"
                title="Nieuwe klant toevoegen"
                aria-label="Nieuwe klant toevoegen"
                onClick={openAddClient}
              >
                +
              </button>
            ) : null}
          </div>
          {selected ? (
            <div className="client-active-row">
              <span className="badge badge-active">Actief</span>
              <span className="client-active-name">{selected.name}</span>
            </div>
          ) : !clientsLoaded ? (
            <p className="hint">Klanten laden…</p>
          ) : (
            <p className="hint">Geen klant geselecteerd. Open Alle klanten.</p>
          )}
          <div className="client-picker-actions">
            {selected && canEdit ? (
              <button
                className="primary"
                type="button"
                style={{ width: "100%" }}
                onClick={() => openClientSetup(selected)}
              >
                Klant inrichten
              </button>
            ) : null}
            <button
              className="secondary clients-overview-btn"
              type="button"
              onClick={openClientsOverview}
            >
              Alle klanten
            </button>
          </div>
        </div>

        {selected && totals && Number(totals.client_id) === Number(selected.id) ? (
          <div className="sidebar-block sync-block">
            <div className="sidebar-title">Berichten in beeld</div>
            <div className="sync-stats">
              <div>
                <span>Instagram</span> <strong>{totals.instagram_posts}</strong>
              </div>
              <div>
                <span>Facebook</span> <strong>{totals.facebook_posts}</strong>
              </div>
              <div>
                <span>Laatst opgehaald</span> <strong>{totals.synced_at}</strong>
              </div>
            </div>
            {lastSyncMessage ? <p className="hint">{lastSyncMessage}</p> : null}
          </div>
        ) : null}

        <hr className="sidebar-rule" />

        <nav className="nav">
          {navPages.map(([id, label]) => {
            const active =
              page === id ||
              (id === "social_posts" && page === "social_posts") ||
              (id === "results" && page === "results");
            return (
              <button
                key={id}
                type="button"
                className={active ? "nav-button is-active" : "nav-button"}
                onClick={() => openPage(id)}
              >
                {label}
              </button>
            );
          })}
        </nav>
        <div className="theme-switch" role="group" aria-label="Thema">
          <button
            type="button"
            className={theme === "light" ? "is-on" : ""}
            onClick={() => setTheme("light")}
          >
            Licht
          </button>
          <button
            type="button"
            className={theme === "dark" ? "is-on" : ""}
            onClick={() => setTheme("dark")}
          >
            Donker
          </button>
        </div>
      </aside>

      <main className="main">
        <section className="panel">
          <h1 className="page-bar">
            <span>{pageTitle}</span>
            {selected && !namedPages[page] ? <span>{selected.name}</span> : null}
          </h1>
          {notice && page !== "social_posts" && page !== "comparison" ? (
            <p className="banner">{notice}</p>
          ) : null}
          {error && page !== "social_posts" && page !== "comparison" ? (
            <p className="banner error">{error}</p>
          ) : null}

          {page === "client_setup" && canEdit ? (
            <ClientSetupPage
              key={setupIsNew ? "setup-new" : selected ? `setup-${selected.id}` : "setup-none"}
              client={setupIsNew ? null : selected}
              isNew={setupIsNew}
              oauthClientId={setupIsNew ? null : clientId}
              chooseClient={(id) => {
                chooseClient(id);
                setSetupIsNew(false);
              }}
              loadClients={loadClients}
              metaChoice={metaChoice}
              metaError={metaError}
              popupReturn={false}
              onMetaReturnHandled={() => setMetaChoice(true)}
              onNotice={setNotice}
              onError={setError}
              onClearMetaError={clearMetaAttemptError}
              onFinished={() => {
                setSetupIsNew(false);
                setNotice("Inrichting afgerond. Je kunt gegevens later via Alle klanten → Bewerken aanpassen.");
                openClientsOverview();
              }}
              onFetchPosts={async () => {
                await syncMeta();                setSocialTab("all_posts");
                openPage("social_posts");
              }}
              onOpenPrompts={() => openPage("client_prompts")}
            />
          ) : null}

          {page === "client_settings" ? (
            <ClientsPage
              clients={clients}
              clientsLoaded={clientsLoaded}
              selectedClientId={selected?.id || null}
              loadClients={loadClients}
              onOpenClient={openClientDashboard}
              onEditClient={openClientSetup}
              onAddClient={openAddClient}
              canDelete={Boolean(session?.can_delete_clients)}
              canEdit={canEdit}
              onDeletedSelected={() => {
                chooseClient(null);
                setPage("client_settings");
              }}
              onNotice={setNotice}
              onError={setError}
            />
          ) : null}

          {!clientsLoaded && page !== "settings" && page !== "tech_admin" && page !== "client_settings" && page !== "client_setup" ? (
            <p className="banner">Klanten laden…</p>
          ) : null}

          {clientsLoaded && !selected && page !== "settings" && page !== "tech_admin" && page !== "client_settings" && page !== "client_setup" ? (
            <div className="stack">
              <p className="banner">
                Er is geen klant geselecteerd. Open <strong>Alle klanten</strong> via het tandwiel
                {canEdit ? " of voeg een nieuwe klant toe" : ""}.
              </p>
              <div className="row-actions">
                <button className="primary" type="button" onClick={openClientsOverview}>
                  Alle klanten
                </button>
                {canEdit ? (
                  <button className="secondary" type="button" onClick={openAddClient}>
                    Nieuwe klant toevoegen
                  </button>
                ) : null}
              </div>
            </div>
          ) : null}

          {page === "strategy" && selected ? (
            <StrategyPage
              key={`strategy-${selected.id}`}
              client={selected}
              initialTab={strategyTab}
            />
          ) : null}
          {page === "reports_analysis" && selected ? (
            <ReportsAnalysisPage
              key={`hub-${selected.id}`}
              client={selected}
              role={role}
              canEdit={canEdit}
              canTechAdmin={canTechAdmin}
              onOpenStrategy={() => openClientSetup(selected)}
              onOpenFigmaPlanning={() => openClientSetup(selected)}
              onOpenSocialPosts={() => {
                setSocialTab("all_posts");
                openPage("social_posts");
              }}
              onOpenSettings={
                canTechAdmin
                  ? (tab = "planning") => {
                      setTechTab(TECH_TABS.has(tab) ? tab : tab === "ai" ? "status" : "planning");
                      openPage("tech_admin");
                    }
                  : undefined
              }
            />
          ) : null}
          {page === "client_prompts" ? (
            <ClientPromptsPanel
              client={selected}
              canEdit={canEdit}
              onNotice={setNotice}
              onError={setError}
            />
          ) : null}
          {page === "start" && selected ? (
            <section className="stack">
              <StartPage
                client={selected}
                onOpenPosts={(drill) => {
                  setPostDrill({ ...drill, q: drill.q || "", token: Date.now() });
                  setSocialTab("all_posts");
                  openPage("social_posts");
                }}
                onMonth={setSocialPeriod}
              />
            </section>
          ) : null}
          {(page === "social_posts" || page === "results") && selected ? (
            <SocialPostsPage
              key={`social-${selected.id}`}
              client={selected}
              role={role}
              canEdit={canEdit}
              hideTopStatus
              initialTab={page === "results" ? "performance" : socialTab}
              focusPostId={focusPostId}
              onClearFocus={() => setFocusPostId(null)}
              onTabChange={(tab) => {
                setSocialTab(tab);
                setPage(tab === "performance" ? "results" : "social_posts");
              }}
              onOpenPost={openSocialPost}
              onOpenConnect={canEdit ? () => openClientSetup(selected) : undefined}
              onOpenCompetitors={canEdit ? () => openPage("comparison") : undefined}
              onChannelStatus={(status) => {
                if (!status) {
                  setPageChannelStatus(null);
                  return;
                }
                setPageChannelStatus({ ...status, client_id: selected.id });
              }}
              onSynced={async () => {
                await loadClients();
                await loadTotals(selected.id);
              }}
              periodSelection={socialPeriod}
              onPeriodChange={setSocialPeriod}
              postDrill={postDrill}
              onDrill={(drill) => {
                setPostDrill({ ...drill, q: drill.q || "", token: Date.now() });
                setSocialTab("all_posts");
                setPage("social_posts");
              }}
            />
          ) : null}
          {page === "comparison" && selected ? (
            <ComparisonPage
              key={`cmp-${selected.id}`}
              client={selected}
              canEdit={canEdit}
              onOpenConnect={canEdit ? () => openClientSetup(selected) : undefined}
            />
          ) : null}
          {page === "planning" && selected ? <PlanningenPanel client={selected} /> : null}
          {page === "settings" ? (
            <SettingsHubPage
              client={selected}
              session={session}
              initialTab={settingsTab}
              onNotice={setNotice}
              onError={setError}
              onTabChange={setSettingsTab}
              onOpenClientSetup={(client) => openClientSetup(client || selected)}
              onOpenClients={openClientsOverview}
              onOpenTechAdmin={() => {
                setTechTab("status");
                openPage("tech_admin");
              }}
            />
          ) : null}
          {page === "tech_admin" ? (
            <TechAdminPage
              client={selected}
              initialTab={techTab}
              onNotice={setNotice}
              onError={setError}
              onTabChange={setTechTab}
              onOpenClientSetup={() => openClientSetup(selected)}
            />
          ) : null}
        </section>
      </main>

    </div>
  );
}
