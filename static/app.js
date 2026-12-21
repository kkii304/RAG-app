const state = {
  user: null,
  workspaces: [],
  selectedWorkspace: null,
  allKnowledgeBases: [],
  knowledgeBases: [],
  selectedKb: null,
  documents: [],
  documentQuery: "",
  documentStatus: "all",
  topics: [],
  conversations: [],
  notes: [],
  noteSourceMessageId: null,
  mainView: "knowledge",
  mainSection: "knowledge",
  sectionTimer: null,
  conversationId: null,
  collabPages: [],
  collabConnection: null,
  collabPageId: null,
  collabCanEdit: false,
  collabComments: [],
  collabVersions: [],
  collabKnowledge: [],
  collabKnowledgeTimer: null,
  collabSidePanel: "knowledge",
  replyToCommentId: null,
  config: null,
  activeView: "knowledge",
  asking: false,
  pendingJobs: [],
  refreshTimer: null,
  modelStatus: null,
};

const ROLE_LABELS = {
  owner: "所有者",
  admin: "管理员",
  editor: "编辑者",
  viewer: "只读成员",
};

const AUTH_TOKEN_KEY = "zhihui_session_token";

const MODEL_PRESETS = {
  openai: { url: "https://api.openai.com/v1", model: "gpt-4.1-mini" },
  deepseek: { url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
  qwen: {
    url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    model: "qwen-plus",
  },
  moonshot: { url: "https://api.moonshot.cn/v1", model: "moonshot-v1-8k" },
  siliconflow: {
    url: "https://api.siliconflow.cn/v1",
    model: "Qwen/Qwen3-8B",
  },
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

function apiUrl(path) {
  return window.KnowledgeHubConfig?.apiUrl(path) || path;
}

function sessionToken() {
  try {
    return window.localStorage.getItem(AUTH_TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

function setSessionToken(token) {
  try {
    if (token) window.localStorage.setItem(AUTH_TOKEN_KEY, token);
    else window.localStorage.removeItem(AUTH_TOKEN_KEY);
  } catch {
    // Private or restricted browser storage falls back to same-site cookies.
  }
}

function authHeaders() {
  const token = sessionToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function escapeHtml(value = "") {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function formatBytes(bytes = 0) {
  if (!bytes) return "0 MB";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(unit > 1 ? 1 : 0)} ${units[unit]}`;
}

function formatDate(value) {
  if (!value) return "";
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(value));
}

function formatAnswerHtml(text, citations = []) {
  const lines = String(text || "").replaceAll("\r\n", "\n").split("\n");
  const output = [];
  let paragraph = [];
  // V1.3 修复：把正文中的引用标记变成可点击。兼容 [S1]/【S1】/[s1]/【s1】
  // 保留原标记文案，仅补可点击能力；无可用引用时退回纯文本。
  const linkCitations = (escaped) =>
    escaped.replace(/(\[|【)\s*[Ss]\s*(\d+)\s*(\]|】)/g, (match, open, num, close) => {
      if (!citations.length) return match;
      return `<button class="inline-citation" type="button" data-inline-cite="${num}" title="查看原文 S${num}">${escapeHtml(open)}S${num}${escapeHtml(close)}</button>`;
    });
  const flush = () => {
    if (!paragraph.length) return;
    output.push(`<p>${paragraph.join("<br>")}</p>`);
    paragraph = [];
  };
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) {
      flush();
      continue;
    }
    const escaped = escapeHtml(line);
    if (/^[一二三四五六七八九十]+、/.test(line)) {
      flush();
      output.push(`<h3>${linkCitations(escaped)}</h3>`);
      continue;
    }
    if (/^\d+\.\s*/.test(line)) {
      flush();
      output.push(`<h4>${linkCitations(escaped)}</h4>`);
      continue;
    }
    if (/^（\d+）/.test(line)) {
      flush();
      output.push(`<p class="answer-subpoint">${linkCitations(escaped)}</p>`);
      continue;
    }
    paragraph.push(
      linkCitations(
        escaped.replace(/^([^：:]{1,20}[：:])/, "<strong>$1</strong>"),
      ),
    );
  }
  flush();
  return output.join("") || "<p>暂无回答内容。</p>";
}

function formatDateTime(value) {
  if (!value) return "";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

function toast(message, isError = false) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.toggle("is-error", isError);
  element.classList.add("is-visible");
  window.clearTimeout(toast.timeout);
  toast.timeout = window.setTimeout(() => element.classList.remove("is-visible"), 3200);
}

async function api(path, options = {}) {
  const token = sessionToken();
  const response = await fetch(apiUrl(path), {
    credentials: "include",
    ...options,
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(options.headers || {}),
    },
  });
  const contentType = response.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await response.json() : null;
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith("/api/auth/")) {
      setSessionToken("");
      showAuth();
    }
    const message = data?.detail || `请求失败（${response.status}）`;
    throw new Error(message);
  }
  return data;
}

function showAuth() {
  state.user = null;
  $("#app-view").hidden = true;
  $("#auth-view").hidden = false;
  document.body.classList.remove("sidebar-open");
}

function showApp() {
  $("#auth-view").hidden = true;
  $("#app-view").hidden = false;
  const displayIdentity = state.user.email || state.user.phone || "用户";
  $("#user-email").textContent = displayIdentity;
  $("#user-avatar").textContent = displayIdentity.slice(0, 1).toUpperCase();
  const llm = state.config?.llm_configured;
  $("#llm-status").innerHTML = llm
    ? "<b>正在检查工作区模型</b>"
    : "<b>尚未配置模型</b><br>点击下方模型与检索配置";
}

const MAIN_SECTION_IDS = {
  workspaces: "workspaces-view",
  knowledge: "kb-workspace",
  topics: "topics-view",
  notes: "notes-view",
  models: "models-view",
};
const MAIN_SECTION_ORDER = ["workspaces", "knowledge", "topics", "notes", "models"];

function setActiveMainNavigation(section) {
  $$("[data-main-section]").forEach((button) => {
    const active = button.dataset.mainSection === section;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-current", active ? "page" : "false");
  });
}

function showMainSection(section, { animate = true } = {}) {
  const target =
    section === "knowledge" && !state.selectedKb
      ? $("#empty-state")
      : $(`#${MAIN_SECTION_IDS[section]}`);
  if (!target) return;
  const current = $$(".app-section").find(
    (element) => !element.hidden && element !== target,
  );
  const direction =
    MAIN_SECTION_ORDER.indexOf(section) >=
    MAIN_SECTION_ORDER.indexOf(state.mainSection)
      ? "forward"
      : "backward";
  window.clearTimeout(state.sectionTimer);
  $$(".app-section").forEach((element) => {
    if (element !== target && element !== current) element.hidden = true;
    element.classList.remove(
      "section-enter-forward",
      "section-enter-backward",
      "section-exit-forward",
      "section-exit-backward",
    );
  });
  target.hidden = false;
  if (!animate || !current) {
    if (current) current.hidden = true;
    state.mainSection = section;
    setActiveMainNavigation(section);
    return;
  }
  current.classList.add(`section-exit-${direction}`);
  target.classList.add(`section-enter-${direction}`);
  state.sectionTimer = window.setTimeout(() => {
    current.hidden = true;
    current.classList.remove(
      "section-exit-forward",
      "section-exit-backward",
    );
    target.classList.remove(
      "section-enter-forward",
      "section-enter-backward",
    );
  }, 360);
  state.mainSection = section;
  setActiveMainNavigation(section);
  document.body.classList.remove("sidebar-open");
  window.scrollTo({ top: 0, behavior: animate ? "smooth" : "auto" });
}

async function navigateMainSection(section, options = {}) {
  if (!MAIN_SECTION_IDS[section]) return;
  showMainSection(section, options);
  if (section === "knowledge") {
    state.mainView = "knowledge";
    switchView(state.activeView === "collab" ? "collab" : "knowledge");
  } else if (section === "notes") {
    state.mainView = "notes";
    try {
      await loadNotes();
    } catch (error) {
      toast(error.message, true);
    }
  } else if (section === "workspaces") {
    renderWorkspaceDirectory();
    loadInvitations();
    // V1.3 修复：用户查看邀请后消除红点
    window.setTimeout(markInvitationsSeen, 600);
  } else if (section === "topics") {
    renderTopics();
  } else if (section === "models") {
    renderModelPage();
  }
}

function switchAuthTab(tab) {
  $$(".auth-tab").forEach((button) => {
    const active = button.dataset.authTab === tab;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-selected", String(active));
  });
  $$("[data-auth-panel]").forEach((panel) => {
    panel.hidden = panel.dataset.authPanel !== tab;
  });
  $("#auth-heading").textContent =
    tab === "login" ? "开始你的知识工作流" : "创建你的私有知识空间";
  $("#auth-error").hidden = true;
}

async function loadInitialData() {
  state.config = await api("/api/config");
  if (state.config?.max_upload_mb) {
    $("#upload-limit-note").textContent =
      `支持 PDF、Word、PPT、Excel、CSV、TXT、Markdown、图片、ZIP/7Z/RAR · 单文件最大 ${state.config.max_upload_mb} MB`;
  }
  try {
    const me = await api("/api/auth/me");
    state.user = me.user;
    showApp();
    await loadWorkspacesAndKbs();
    await acceptInviteFromUrl();
    // V1.3 修复：登录后即检查邀请红点（后台，不阻塞主界面）
    loadInvitations();
  } catch {
    showAuth();
  }
}

async function acceptInviteFromUrl() {
  const url = new URL(window.location.href);
  const token = url.searchParams.get("invite_token");
  if (!token) return;
  try {
    const result = await api("/api/invitations/accept", {
      method: "POST",
      body: JSON.stringify({ token }),
    });
    url.searchParams.delete("invite_token");
    window.history.replaceState({}, "", url);
    toast("已接受团队邀请");
    await loadWorkspacesAndKbs();
    const invitedWorkspace = state.workspaces.find(
      (workspace) => workspace.id === result.workspace_id,
    );
    if (invitedWorkspace) {
      state.selectedWorkspace = invitedWorkspace;
      await loadWorkspacesAndKbs();
    }
  } catch (error) {
    toast(error.message, true);
  }
}

async function loadWorkspacesAndKbs() {
  const [workspaces, knowledgeBases] = await Promise.all([
    api("/api/workspaces"),
    api("/api/knowledge-bases"),
  ]);
  state.workspaces = workspaces.items;
  state.allKnowledgeBases = knowledgeBases.items;
  if (
    !state.selectedWorkspace ||
    !state.workspaces.some((workspace) => workspace.id === state.selectedWorkspace.id)
  ) {
    state.selectedWorkspace = state.workspaces[0] || null;
  }
  state.knowledgeBases = state.allKnowledgeBases.filter(
    (kb) => kb.workspace_id === state.selectedWorkspace?.id,
  );
  if (!state.selectedKb || !state.knowledgeBases.some((kb) => kb.id === state.selectedKb.id)) {
    state.selectedKb = state.knowledgeBases[0] || null;
  }
  renderWorkspaceSwitcher();
  renderSidebar();
  renderWorkspaceDirectory();
  await refreshWorkspaceModelStatus();
  if (state.selectedKb) {
    await selectKnowledgeBase(state.selectedKb.id, false);
  } else {
    showMainSection("knowledge", { animate: false });
  }
}

async function refreshWorkspaceModelStatus() {
  const workspace = state.selectedWorkspace;
  const banner = $("#model-config-banner");
  const settingsButton = $("#model-settings-button");
  if (!workspace) {
    banner.hidden = true;
    settingsButton.classList.add("is-disabled");
    state.modelStatus = null;
    renderModelPage();
    return;
  }
  const canConfigure = ["owner", "admin"].includes(workspace.role);
  settingsButton.classList.remove("needs-setup");
  settingsButton.classList.toggle("is-disabled", !canConfigure);
  if (!canConfigure) {
    banner.hidden = true;
    state.modelStatus = null;
    $("#llm-status").innerHTML =
      "<b>团队模型由管理员配置</b><br>当前知识库使用团队统一模型设置";
    renderModelPage();
    return;
  }
  try {
    const models = await api(`/api/workspaces/${workspace.id}/admin/models`);
    state.modelStatus = models;
    const configured = Boolean(models.llm_configured || models.platform_llm_available);
    let modelLabel = models.llm_model || "OpenAI-compatible";
    if (models.using_platform_llm) modelLabel = models.platform_llm_label || "平台模型";
    $("#llm-status").innerHTML = configured
      ? `<b>${models.using_platform_llm ? "平台模型已就绪" : "模型已配置"}</b><br>${escapeHtml(modelLabel)}`
      : "<b>尚未配置模型</b><br>当前仅使用本地检索摘录";
    $("#answer-mode").textContent = configured ? "回答" : "本地检索";
    settingsButton.classList.toggle("needs-setup", !configured);
    banner.hidden = configured;
    renderModelPage();
  } catch {
    $("#llm-status").innerHTML = "<b>模型状态读取失败</b>";
    banner.hidden = false;
    state.modelStatus = null;
    renderModelPage();
  }
}

function renderWorkspaceSwitcher() {
  const select = $("#workspace-select");
  select.innerHTML = state.workspaces
    .map(
      (workspace) =>
        `<option value="${escapeHtml(workspace.id)}">${escapeHtml(workspace.name)}</option>`,
    )
    .join("");
  if (state.selectedWorkspace) {
    select.value = state.selectedWorkspace.id;
    const roleText = {
      owner: "所有者",
      admin: "管理员",
      editor: "编辑者",
      viewer: "只读成员",
    }[state.selectedWorkspace.role];
    $("#workspace-role").textContent = state.selectedWorkspace.is_personal
      ? "个人空间"
      : roleText || "团队成员";
    const isPersonal = Boolean(state.selectedWorkspace.is_personal);
    $("#members-button").hidden = isPersonal;
    // 协作（知识卡）仅团队工作区可用：个人工作区隐藏协作 tab。
    $$(".workspace-tab").forEach((tab) => {
      if (tab.dataset.view === "collab") tab.hidden = isPersonal;
    });
    if (isPersonal && state.activeView === "collab") {
      state.activeView = "knowledge";
    }
    const canEdit = ["owner", "admin", "editor"].includes(state.selectedWorkspace.role);
    $("#new-kb-button").disabled = !canEdit;
    $("#upload-trigger").disabled = !canEdit;
    $("#new-collab-page").disabled = !canEdit;
    $("#kb-access-button").hidden = !(
      !state.selectedWorkspace.is_personal &&
      ["owner", "admin"].includes(state.selectedWorkspace.role)
    );
    $("#admin-button").hidden = !(
      !state.selectedWorkspace.is_personal &&
      ["owner", "admin"].includes(state.selectedWorkspace.role)
    );
  }
  const personal = state.workspaces.filter((workspace) => workspace.is_personal);
  const team = state.workspaces.filter((workspace) => !workspace.is_personal);
  $("#workspace-nav-summary").textContent = `${personal.length} 个人 · ${team.length} 团队`;
}

function workspaceRoleLabel(workspace) {
  return {
    owner: "所有者",
    admin: "管理员",
    editor: "编辑者",
    viewer: "只读成员",
  }[workspace?.role] || "成员";
}

function renderWorkspaceDirectory() {
  const workspaceCards = (workspaces) =>
    workspaces.length
      ? workspaces
          .map((workspace) => {
            const kbCount = state.allKnowledgeBases.filter(
              (kb) => kb.workspace_id === workspace.id,
            ).length;
            return `
              <article class="workspace-card ${state.selectedWorkspace?.id === workspace.id ? "is-active" : ""}" data-workspace-id="${escapeHtml(workspace.id)}">
                <span class="workspace-card-icon">${workspace.is_personal ? "P" : "T"}</span>
                <div class="workspace-card-copy">
                  <strong>${escapeHtml(workspace.name)}</strong>
                  <small>${workspaceRoleLabel(workspace)} · ${kbCount} 个知识库</small>
                </div>
                <span class="workspace-card-arrow">→</span>
              </article>`;
          })
          .join("")
      : '<div class="list-empty workspace-empty"><strong>暂无工作区</strong>创建后即可开始整理知识。</div>';
  $("#personal-workspace-list").innerHTML = workspaceCards(
    state.workspaces.filter((workspace) => workspace.is_personal),
  );
  $("#team-workspace-list").innerHTML = workspaceCards(
    state.workspaces.filter((workspace) => !workspace.is_personal),
  );
}

function invitationSeenKey() {
  return `knowledgehub.invite_seen_at.${state.user?.id || "anon"}`;
}

function getInviteSeenAt() {
  try {
    return Number(window.localStorage.getItem(invitationSeenKey()) || 0);
  } catch {
    return 0;
  }
}

function markInvitationsSeen() {
  try {
    window.localStorage.setItem(invitationSeenKey(), String(Date.now()));
  } catch {
    // 隐私模式下存储不可用时，本次会话内仍清除红点
  }
  const badge = $("#invite-badge");
  if (badge) badge.hidden = true;
}

function updateInviteBadge(incomingItems, sentItems) {
  const seenAt = getInviteSeenAt();
  const toMs = (value) => {
    const t = Date.parse(value || "");
    return Number.isFinite(t) ? t : 0;
  };
  // 新收到的邀请（created_at 晚于上次查看时间）
  const hasNewIncoming = (incomingItems || []).some(
    (item) => toMs(item.created_at) > seenAt,
  );
  // 已接受、且接受时间晚于上次查看时间（对方接受了你发出的邀请）
  const hasNewAccepted = (sentItems || []).some(
    (item) => item.status === "accepted" && toMs(item.accepted_at) > seenAt,
  );
  const badge = $("#invite-badge");
  if (badge) badge.hidden = !(hasNewIncoming || hasNewAccepted);
}

async function loadInvitations() {
  try {
    const [incoming, sent] = await Promise.all([
      api("/api/invitations/inbox"),
      api("/api/invitations/sent"),
    ]);
    const incomingItems = incoming.items || [];
    const sentItems = sent.items || [];
    renderIncomingInvitations(incomingItems);
    renderSentInvitations(sentItems);
    updateInviteBadge(incomingItems, sentItems);
  } catch (err) {
    // 邀请信息加载失败不应阻断工作区页面。
    console.warn("加载邀请信息失败", err);
  }
}

function renderIncomingInvitations(items) {
  $("#incoming-invite-count").textContent = String(items.length);
  $("#incoming-invite-list").innerHTML = items.length
    ? items
        .map(
          (item) => `
            <div class="invite-row">
              <span class="invite-badge">${escapeHtml((item.workspace_name || "团队").slice(0, 1))}</span>
              <div class="invite-main">
                <strong>${escapeHtml(item.workspace_name || "团队工作区")}</strong>
                <small>${escapeHtml(item.invited_by_email || "团队管理员")} 邀请你 · ${escapeHtml(ROLE_LABELS[item.role] || item.role)}</small>
              </div>
              <div class="invite-actions">
                <button class="button button-primary" type="button" data-accept-invite="${escapeHtml(item.id)}">接受</button>
                <button class="button button-secondary" type="button" data-decline-invite="${escapeHtml(item.id)}">拒绝</button>
              </div>
            </div>`,
        )
        .join("")
    : '<div class="list-empty invite-empty"><strong>暂无邀请</strong>收到团队邀请后会显示在这里。</div>';
}

function renderSentInvitations(items) {
  $("#sent-invite-count").textContent = String(items.length);
  const statusText = {
    pending: "待接受",
    accepted: "已接受",
    revoked: "已撤销",
    expired: "已过期",
  };
  $("#sent-invite-list").innerHTML = items.length
    ? items
        .map(
          (item) => `
            <div class="invite-row">
              <span class="invite-badge">${escapeHtml(item.email.slice(0, 1).toUpperCase())}</span>
              <div class="invite-main">
                <strong>${escapeHtml(item.email)}</strong>
                <small>${escapeHtml(item.workspace_name || "团队")} · ${escapeHtml(ROLE_LABELS[item.role] || item.role)}</small>
              </div>
              <div class="invite-actions">
                <span class="status-badge ${item.status === "accepted" ? "ready" : ""}">${statusText[item.status] || escapeHtml(item.status)}</span>
                ${
                  item.status === "pending"
                    ? `<button class="member-remove" type="button" data-revoke-sent="${escapeHtml(item.id)}" aria-label="撤销邀请">×</button>`
                    : ""
                }
              </div>
            </div>`,
        )
        .join("")
    : '<div class="list-empty invite-empty"><strong>还没有发出邀请</strong>在团队成员里邀请的成员会显示在这里。</div>';
}

async function respondInvitation(invitationId, accept) {
  try {
    if (accept) {
      const result = await api(`/api/invitations/${encodeURIComponent(invitationId)}/accept`, {
        method: "POST",
      });
      toast("已加入团队工作区");
      await loadWorkspacesAndKbs();
      const workspace = state.workspaces.find((item) => item.id === result.workspace_id);
      if (workspace) {
        state.selectedWorkspace = workspace;
        state.knowledgeBases = state.allKnowledgeBases.filter(
          (kb) => kb.workspace_id === workspace.id,
        );
        renderWorkspaceSwitcher();
      }
    } else {
      await api(`/api/invitations/${encodeURIComponent(invitationId)}/decline`, {
        method: "POST",
      });
      toast("已拒绝邀请");
    }
    await loadInvitations();
    renderWorkspaceDirectory();
  } catch (err) {
    toast(err.message, true);
  }
}

function renderModelPage() {
  const workspace = state.selectedWorkspace;
  const status = state.modelStatus;
  const canConfigure = ["owner", "admin"].includes(workspace?.role);
  $("#model-page-workspace").textContent = workspace?.name || "尚未选择工作区";
  $("#open-model-settings-page").disabled = !workspace || !canConfigure;
  if (!workspace) {
    $("#model-page-status").innerHTML =
      '<div class="model-status-line"><span>模型状态</span><strong>未选择工作区</strong></div>';
    return;
  }
  $("#model-page-status").innerHTML = `
    <div class="model-status-line"><span>工作区类型</span><strong>${workspace.is_personal ? "个人工作区" : "团队工作区"}</strong></div>
    <div class="model-status-line"><span>当前角色</span><strong>${workspaceRoleLabel(workspace)}</strong></div>
    <div class="model-status-line"><span>回答模型</span><strong>${status?.llm_configured ? escapeHtml(status.llm_model || "已配置") : "本地检索模式"}</strong></div>
    <div class="model-status-line"><span>Embedding</span><strong>${status?.embedding_configured ? escapeHtml(status.embedding_model || "已配置") : "本地哈希向量"}</strong></div>
    <div class="model-status-line"><span>OCR</span><strong>${status?.ocr_enabled ? "可用" : "未启用"}</strong></div>`;
}

function renderSidebar() {
  const workspaceById = new Map(
    state.workspaces.map((workspace) => [workspace.id, workspace]),
  );
  const groups = {
    personal: state.allKnowledgeBases.filter(
      (kb) => workspaceById.get(kb.workspace_id)?.is_personal,
    ),
    team: state.allKnowledgeBases.filter(
      (kb) => workspaceById.get(kb.workspace_id) && !workspaceById.get(kb.workspace_id).is_personal,
    ),
  };
  const renderKb = (kb) => `
    <button class="kb-item ${state.selectedKb?.id === kb.id ? "is-active" : ""}" type="button" data-kb-id="${escapeHtml(kb.id)}">
      <span class="kb-icon">◇</span>
      <span>${escapeHtml(kb.name)}</span>
      <small>${kb.document_count || 0}</small>
    </button>`;
  const list = $("#kb-list");
  list.innerHTML = `
    <div class="kb-group">
      <span class="kb-group-title">我的知识库</span>
      ${groups.personal.length ? groups.personal.map(renderKb).join("") : '<span class="kb-group-empty">暂无知识库</span>'}
    </div>
    <div class="kb-group">
      <span class="kb-group-title">团队知识库</span>
      ${groups.team.length ? groups.team.map(renderKb).join("") : '<span class="kb-group-empty">暂无团队知识库</span>'}
    </div>`;
}

async function selectKnowledgeBase(kbId, rerender = true) {
  let kb = state.knowledgeBases.find((item) => item.id === kbId);
  if (!kb) {
    kb = state.allKnowledgeBases.find((item) => item.id === kbId);
    if (kb) {
      state.selectedWorkspace =
        state.workspaces.find((item) => item.id === kb.workspace_id) ||
        state.selectedWorkspace;
      state.knowledgeBases = state.allKnowledgeBases.filter(
        (item) => item.workspace_id === kb.workspace_id,
      );
      renderWorkspaceSwitcher();
      renderWorkspaceDirectory();
    }
  }
  if (!kb) return;
  const kbChanged = state.selectedKb?.id !== kb.id;
  state.selectedKb = kb;
  if (rerender) renderSidebar();
  document.body.classList.remove("sidebar-open");
  state.mainView = "knowledge";
  $("#kb-title").textContent = kb.name;
  $("#kb-title").hidden = false;
  $("#kb-title-input").hidden = true;
  $("#kb-owner").textContent = kb.name;
  $("#kb-description").textContent = kb.description || "上传资料后即可检索和提问";
  // 切换知识库时清空上一个库的问答记录与会话选中态，避免串库显示。
  if (kbChanged) {
    state.conversationId = null;
    $("#chat-messages").innerHTML = emptyChatMarkup();
  }
  await loadDocuments();
  await loadConversations();
  await loadCollaboration();
  await navigateMainSection("knowledge");
}

async function saveKbRename() {
  const input = $("#kb-title-input");
  const title = $("#kb-title");
  const kb = state.selectedKb;
  if (!kb || input.hidden) return;
  const name = input.value.trim();
  input.hidden = true;
  title.hidden = false;
  if (!name || name === kb.name) {
    title.textContent = kb.name;
    return;
  }
  try {
    const result = await api(
      `/api/knowledge-bases/${encodeURIComponent(kb.id)}/rename`,
      { method: "PATCH", body: JSON.stringify({ name }) },
    );
    kb.name = result.name || name;
    title.textContent = kb.name;
    // 同步侧栏与各处展示
    const inList = state.allKnowledgeBases?.find((item) => item.id === kb.id);
    if (inList) inList.name = kb.name;
    $("#kb-owner").textContent = kb.name;
    renderSidebar();
    toast("知识库已重命名");
  } catch (error) {
    title.textContent = kb.name;
    toast(error.message || "重命名失败", true);
  }
}

function startKbRename() {
  const kb = state.selectedKb;
  if (!kb) return;
  const title = $("#kb-title");
  const input = $("#kb-title-input");
  title.hidden = true;
  input.hidden = false;
  input.value = kb.name;
  input.focus();
  input.select();
}

async function loadCollaboration() {
  if (!state.selectedKb) return;
  const data = await api(`/api/knowledge-bases/${state.selectedKb.id}/collab-pages`);
  state.collabPages = data.items || [];
  if (
    state.collabPageId &&
    !state.collabPages.some((page) => page.id === state.collabPageId)
  ) {
    state.collabPageId = null;
  }
  if (!state.collabPageId && state.collabPages.length) {
    state.collabPageId = state.collabPages[0].id;
  }
  renderCollabPageList();
  if (state.collabPageId) {
    await connectCollabPage(state.collabPageId);
  } else {
    disconnectCollab();
  }
}

function renderCollabPageList() {
  $("#collab-page-list").innerHTML = state.collabPages.length
    ? state.collabPages
        .map(
          (page) => `
            <button class="collab-page-item ${page.id === state.collabPageId ? "is-active" : ""}" type="button" data-collab-page="${escapeHtml(page.id)}">
              <strong>${escapeHtml(page.title)}</strong>
              <small>${escapeHtml(page.creator_email || "")}</small>
            </button>`,
        )
        .join("")
    : `<div class="list-empty"><strong>还没有知识卡</strong>点击右上角开始协作。</div>`;
}

function disconnectCollab() {
  state.collabConnection?.destroy();
  state.collabConnection = null;
  state.collabPageId = null;
  state.collabCanEdit = false;
  window.clearInterval(state.collabKnowledgeTimer);
  state.collabKnowledgeTimer = null;
  state.collabComments = [];
  state.collabVersions = [];
  state.collabKnowledge = [];
  state.replyToCommentId = null;
  $("#collab-page-title").textContent = "选择或新建知识卡";
  $("#collab-status").textContent = "未连接";
  $("#collab-presence").textContent = "0 人在线";
  $("#collab-mode").textContent = "";
  $("#collab-editor").value = "";
  $("#collab-editor").disabled = true;
  renderCollabComments();
  renderCollabVersions();
  renderCollabKnowledge();
  $("#collab-reply-context").hidden = true;
}

async function connectCollabPage(pageId) {
  const page = state.collabPages.find((item) => item.id === pageId);
  if (!page) return;
  disconnectCollab();
  state.collabPageId = page.id;
  renderCollabPageList();
  $("#collab-page-title").textContent = page.title;
  $("#collab-status").textContent = "正在连接";
  $("#collab-editor").disabled = true;
  try {
    const access = await api(`/api/collab-pages/${page.id}/token`);
    state.collabCanEdit = access.can_edit;
    $("#collab-mode").textContent = access.can_edit ? "可编辑" : "只读";
    if (!window.ZhihuiCollab) throw new Error("协同编辑组件未加载");
    const connection = window.ZhihuiCollab.createConnection({
      url: access.ws_url,
      pageId: page.id,
      token: access.token,
      transport: access.transport,
      canEdit: access.can_edit,
      userName: state.user.email,
      onSynced: () => {
        $("#collab-status").textContent = "已同步";
        $("#collab-editor").disabled = false;
        $("#collab-editor").readOnly = !state.collabCanEdit;
        bindCollabText(connection);
      },
      onStatus: (status) => {
        const labels = {
          connecting: "正在连接",
          connected: "已连接",
          disconnected: "连接断开",
          unauthorized: "无访问权限",
        };
        $("#collab-status").textContent = labels[status] || status;
      },
      onAwareness: (users) => {
        $("#collab-presence").textContent = `${users.length} 人在线`;
      },
    });
    state.collabConnection = connection;
    await Promise.all([
      loadCollabComments(page.id),
      loadCollabVersions(page.id),
      loadCollabKnowledge(page.id),
    ]);
    window.clearInterval(state.collabKnowledgeTimer);
    state.collabKnowledgeTimer = window.setInterval(
      () => loadCollabKnowledge(page.id).catch(() => {}),
      3000,
    );
  } catch (error) {
    $("#collab-status").textContent = "连接失败";
    toast(error.message, true);
  }
}

function bindCollabText(connection) {
  const editor = $("#collab-editor");
  const ytext = connection.text;
  let applyingRemote = false;
  const applyYText = () => {
    const value = ytext.toString();
    if (editor.value === value) return;
    applyingRemote = true;
    const start = editor.selectionStart;
    const end = editor.selectionEnd;
    editor.value = value;
    editor.selectionStart = Math.min(start, value.length);
    editor.selectionEnd = Math.min(end, value.length);
    applyingRemote = false;
  };
  ytext.observe(applyYText);
  applyYText();
  editor.oninput = () => {
    if (applyingRemote || !state.collabCanEdit) return;
    const current = ytext.toString();
    const next = editor.value;
    let start = 0;
    while (start < current.length && start < next.length && current[start] === next[start]) {
      start += 1;
    }
    let currentEnd = current.length;
    let nextEnd = next.length;
    while (
      currentEnd > start &&
      nextEnd > start &&
      current[currentEnd - 1] === next[nextEnd - 1]
    ) {
      currentEnd -= 1;
      nextEnd -= 1;
    }
    connection.document.transact(() => {
      if (currentEnd > start) ytext.delete(start, currentEnd - start);
      if (nextEnd > start) ytext.insert(start, next.slice(start, nextEnd));
    }, "local-editor");
  };
}

function switchCollabPanel(panel) {
  state.collabSidePanel = panel;
  $$("[data-collab-panel]").forEach((button) => {
    button.classList.toggle("is-active", button.dataset.collabPanel === panel);
  });
  $("#collab-comments-panel").hidden = panel !== "comments";
  $("#collab-versions-panel").hidden = panel !== "versions";
  $("#collab-knowledge-panel").hidden = panel !== "knowledge";
}

async function loadCollabComments(pageId = state.collabPageId) {
  if (!pageId) {
    state.collabComments = [];
    renderCollabComments();
    return;
  }
  const data = await api(`/api/collab-pages/${pageId}/comments`);
  if (state.collabPageId !== pageId) return;
  state.collabComments = data.items || [];
  renderCollabComments();
}

function renderCollabComments() {
  const list = $("#collab-comment-list");
  if (!state.collabComments.length) {
    list.innerHTML =
      '<div class="list-empty"><strong>还没有评论</strong>用评论记录讨论和修改意见。</div>';
    return;
  }
  const canModerate = ["owner", "admin"].includes(state.selectedWorkspace?.role);
  const replies = new Map();
  for (const comment of state.collabComments.filter((item) => item.parent_id)) {
    if (!replies.has(comment.parent_id)) replies.set(comment.parent_id, []);
    replies.get(comment.parent_id).push(comment);
  }
  list.innerHTML = state.collabComments
    .filter((comment) => !comment.parent_id)
    .map((comment) => {
      const canDelete = canModerate || comment.user_id === state.user?.id;
      const commentReplies = replies.get(comment.id) || [];
      return `
        <article class="collab-comment ${comment.resolved_at ? "is-resolved" : ""}">
          <div class="collab-comment-head">
            <strong>${escapeHtml(comment.author_email)}</strong>
            <small>${escapeHtml(formatDateTime(comment.created_at))}</small>
          </div>
          <p>${escapeHtml(comment.body)}</p>
          <div class="collab-comment-actions">
            <button type="button" data-reply-comment="${escapeHtml(
              comment.id,
            )}">回复</button>
            ${
              state.collabCanEdit
                ? `<button type="button" data-resolve-comment="${escapeHtml(comment.id)}">${
                    comment.resolved_at ? "重新打开" : "标记解决"
                  }</button>`
                : ""
            }
            ${
              canDelete
                ? `<button class="danger-link" type="button" data-delete-comment="${escapeHtml(comment.id)}">删除</button>`
                : ""
            }
          </div>
          ${
            commentReplies.length
              ? `<div class="collab-replies">${commentReplies
                  .map(
                    (reply) => `
                      <article class="collab-reply">
                        <div class="collab-comment-head">
                          <strong>${escapeHtml(reply.author_email)}</strong>
                          <small>${escapeHtml(formatDateTime(reply.created_at))}</small>
                        </div>
                        <p>${escapeHtml(reply.body)}</p>
                        ${
                          canModerate || reply.user_id === state.user?.id
                            ? `<button type="button" class="danger-link" data-delete-comment="${escapeHtml(
                                reply.id,
                              )}">删除回复</button>`
                            : ""
                        }
                      </article>`,
                  )
                  .join("")}</div>`
              : ""
          }
        </article>`;
    })
    .join("");
}

async function submitCollabComment(event) {
  event.preventDefault();
  if (!state.collabPageId) return;
  const input = $("#collab-comment-input");
  const body = input.value.trim();
  if (!body) return;
  try {
    await api(`/api/collab-pages/${state.collabPageId}/comments`, {
      method: "POST",
      body: JSON.stringify({ body, parent_id: state.replyToCommentId }),
    });
    input.value = "";
    state.replyToCommentId = null;
    $("#collab-reply-context").hidden = true;
    await loadCollabComments();
    toast("评论已发布");
  } catch (error) {
    toast(error.message, true);
  }
}

function startCollabReply(commentId) {
  const comment = state.collabComments.find((item) => item.id === commentId);
  if (!comment) return;
  state.replyToCommentId = commentId;
  const context = $("#collab-reply-context");
  $("span", context).textContent = `正在回复 ${comment.author_email}`;
  context.hidden = false;
  $("#collab-comment-input").focus();
}

function cancelCollabReply() {
  state.replyToCommentId = null;
  $("#collab-reply-context").hidden = true;
}

async function resolveCollabComment(commentId, resolved) {
  try {
    await api(`/api/collab-pages/${state.collabPageId}/comments/${commentId}`, {
      method: "PATCH",
      body: JSON.stringify({ resolved }),
    });
    await loadCollabComments();
  } catch (error) {
    toast(error.message, true);
  }
}

async function deleteCollabComment(commentId) {
  if (!window.confirm("确定删除这条评论吗？")) return;
  try {
    await api(`/api/collab-pages/${state.collabPageId}/comments/${commentId}`, {
      method: "DELETE",
    });
    await loadCollabComments();
    toast("评论已删除");
  } catch (error) {
    toast(error.message, true);
  }
}

async function loadCollabVersions(pageId = state.collabPageId) {
  if (!pageId) {
    state.collabVersions = [];
    renderCollabVersions();
    return;
  }
  const data = await api(`/api/collab-pages/${pageId}/versions`);
  if (state.collabPageId !== pageId) return;
  state.collabVersions = data.items || [];
  renderCollabVersions();
}

function renderCollabVersions() {
  const list = $("#collab-version-list");
  if (!state.collabVersions.length) {
    list.innerHTML =
      '<div class="list-empty"><strong>还没有命名版本</strong>完成重要编辑后保存一个版本。</div>';
    return;
  }
  list.innerHTML = state.collabVersions
    .map(
      (version) => `
        <article class="collab-version">
          <strong>${escapeHtml(version.name)}</strong>
          <small>${escapeHtml(version.author_email)} · ${escapeHtml(
            formatDateTime(version.created_at),
          )}</small>
          ${
            state.collabCanEdit
              ? `<button type="button" data-restore-version="${escapeHtml(version.id)}">恢复此版本</button>`
              : ""
          }
        </article>`,
    )
    .join("");
}

async function saveCollabVersion() {
  if (!state.collabPageId || !state.collabConnection) return;
  const name = window.prompt(
    "给当前版本命名，例如“讨论定稿”：",
    `版本 ${new Date().toLocaleString("zh-CN")}`,
  );
  if (!name?.trim()) return;
  try {
    await api(`/api/collab-pages/${state.collabPageId}/versions`, {
      method: "POST",
      body: JSON.stringify({
        name: name.trim(),
        content: state.collabConnection.text.toString(),
      }),
    });
    await loadCollabVersions();
    toast("当前版本已保存");
  } catch (error) {
    toast(error.message, true);
  }
}

async function restoreCollabVersion(versionId) {
  if (!state.collabPageId || !state.collabConnection || !state.collabCanEdit) return;
  if (!window.confirm("恢复会覆盖当前知识卡内容并同步给所有协作者，确定继续吗？")) {
    return;
  }
  try {
    const version = await api(
      `/api/collab-pages/${state.collabPageId}/versions/${versionId}`,
    );
    state.collabConnection.replaceText(version.content);
    toast(`已恢复版本：${version.name}`);
  } catch (error) {
    toast(error.message, true);
  }
}

async function loadCollabKnowledge(pageId = state.collabPageId) {
  if (!pageId) {
    state.collabKnowledge = [];
    renderCollabKnowledge();
    return;
  }
  const data = await api(`/api/collab-pages/${pageId}/knowledge`);
  if (state.collabPageId !== pageId) return;
  state.collabKnowledge = data.items || [];
  renderCollabKnowledge();
}

function renderCollabKnowledge() {
  const list = $("#collab-knowledge-list");
  if (!state.collabKnowledge.length) {
    list.innerHTML =
      '<div class="list-empty"><strong>还没有带入资料</strong>拖动资料或主题卡到编辑器。</div>';
    return;
  }
  list.innerHTML = state.collabKnowledge
    .map(
      (item) => `
        <article class="collab-version">
          <strong>${escapeHtml(item.title)}</strong>
          <small>${escapeHtml(
            item.metadata?.source_kb_name || "知识库",
          )} · ${item.source_type === "topic" ? "主题卡" : "资料"}</small>
          <button type="button" data-open-collab-knowledge="${escapeHtml(
            item.id,
          )}">查看共享资料</button>
          ${
            state.collabCanEdit
              ? `<button class="danger-link" type="button" data-remove-collab-knowledge="${escapeHtml(
                  item.id,
                )}">移除</button>`
              : ""
          }
        </article>`,
    )
    .join("");
}

function renderCollabKnowledgeSources() {
  const list = $("#collab-knowledge-sources");
  const sources = [
    ...state.topics.map((topic) => ({
      type: "topic",
      id: topic.id,
      title: topic.title,
      label: "主题知识卡",
    })),
    ...state.documents
      .filter((document) => document.status === "ready")
      .map((document) => ({
        type: "document",
        id: document.id,
        title: document.name,
        label: "资料",
      })),
  ];
  list.innerHTML = sources.length
    ? sources
        .map(
          (source) => `
            <div class="collab-source-item" draggable="true"
              data-source-type="${escapeHtml(source.type)}"
              data-source-id="${escapeHtml(source.id)}"
              data-source-title="${escapeHtml(source.title)}">
              <div><strong>${escapeHtml(source.title)}</strong><small>${escapeHtml(
                source.label,
              )}</small></div>
              <button type="button" data-attach-source="${escapeHtml(
                source.type,
              )}:${escapeHtml(source.id)}">带入</button>
            </div>`,
        )
        .join("")
    : '<div class="list-empty"><strong>当前知识库没有可带入资料</strong></div>';
}

function openCollabKnowledge(itemId) {
  const item = state.collabKnowledge.find((entry) => entry.id === itemId);
  if (!item) return;
  $("#collab-knowledge-title").textContent = item.title;
  $("#collab-knowledge-meta").textContent = `来源：${
    item.metadata?.source_kb_name || "知识库"
  } · 由 ${item.metadata?.added_by_email || "协作者"} 提供`;
  $("#collab-knowledge-content").textContent = item.content;
  $("#collab-knowledge-dialog").showModal();
}

async function removeCollabKnowledge(itemId) {
  if (!state.collabPageId || !window.confirm("从协作页移除此资料快照吗？")) return;
  try {
    await api(`/api/collab-pages/${state.collabPageId}/knowledge/${itemId}`, {
      method: "DELETE",
    });
    await loadCollabKnowledge();
  } catch (error) {
    toast(error.message, true);
  }
}

async function attachKnowledgeToCollab(source, append = true) {
  if (!state.collabPageId || !state.collabConnection) {
    toast("请先打开一张协作知识卡", true);
    return;
  }
  if (!state.collabCanEdit) {
    toast("当前知识卡为只读", true);
    return;
  }
  try {
    const item = await api(`/api/collab-pages/${state.collabPageId}/knowledge`, {
      method: "POST",
      body: JSON.stringify({
        source_kb_id: source.kb_id,
        source_type: source.type,
        source_id: source.id,
      }),
    });
    await loadCollabKnowledge();
    if (append) {
      const text = state.collabConnection.text;
      const prefix = text.length ? "\n\n" : "";
      text.insert(
        text.length,
        `${prefix}【共享资料：${item.title}】\n${item.content}`,
      );
    }
    switchCollabPanel("knowledge");
    toast("资料已带入共同编辑");
  } catch (error) {
    toast(error.message, true);
  }
}

async function createCollabPage(event) {
  event.preventDefault();
  const error = $("#collab-page-error");
  error.hidden = true;
  const title = $("#collab-page-name").value.trim();
  if (!title) return;
  try {
    const page = await api(`/api/knowledge-bases/${state.selectedKb.id}/collab-pages`, {
      method: "POST",
      body: JSON.stringify({ title }),
    });
    $("#collab-page-dialog").close();
    $("#collab-page-form").reset();
    state.collabPages.unshift(page);
    state.collabPageId = page.id;
    renderCollabPageList();
    await connectCollabPage(page.id);
    toast("协作知识卡已创建");
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
}

async function loadConversations() {
  const data = await api("/api/conversations/recent");
  // 只保留当前知识库的会话：切换知识库后，最近会话应为该库自己的记录，
  // 不再串显上一个知识库的会话。
  state.conversations = (data.items || []).filter(
    (item) => item.kb_id === state.selectedKb?.id,
  );
  if (
    state.conversationId &&
    !state.conversations.some((item) => item.id === state.conversationId)
  ) {
    state.conversationId = null;
  }
  renderConversations();
  if (state.conversationId && state.mainView === "knowledge") {
    await loadConversationMessages(state.conversationId);
  } else if (!state.conversationId) {
    resetChatView();
  }
}

function renderConversations() {
  $("#conversation-list").innerHTML = state.conversations
    .map(
      (item) => `
        <button class="conversation-item ${item.id === state.conversationId ? "is-active" : ""}" type="button" data-conversation-id="${escapeHtml(item.id)}">
          <strong>${escapeHtml(item.title)}</strong>
          <small>${escapeHtml(item.kb_name || "")} · ${item.question_count || 0} 个问题</small>
        </button>`,
    )
    .join("");
}

async function openConversation(conversationId) {
  const conversation = state.conversations.find(
    (item) => item.id === conversationId,
  );
  if (!conversation) return;
  if (state.selectedKb?.id !== conversation.kb_id) {
    const workspace = state.workspaces.find(
      (item) => item.id === conversation.workspace_id,
    );
    if (workspace) {
      state.selectedWorkspace = workspace;
      state.knowledgeBases = state.allKnowledgeBases.filter(
        (item) => item.workspace_id === workspace.id,
      );
      renderWorkspaceSwitcher();
      renderSidebar();
    }
    await selectKnowledgeBase(conversation.kb_id, false);
  }
  state.mainView = "knowledge";
  state.conversationId = conversationId;
  state.activeView = "knowledge";
  await navigateMainSection("knowledge");
  renderConversations();
  await loadConversationMessages(conversationId);
}

function noteButtonMarkup(messageId) {
  if (!messageId) return "";
  return `<button class="save-note-button" type="button" data-note-message-id="${escapeHtml(
    messageId,
  )}">保存到我的笔记</button>`;
}

function toggleChatExpanded(expand) {
  const body = document.body;
  const shouldExpand = expand ?? !body.classList.contains("chat-expanded");
  if (shouldExpand) {
    body.classList.remove("chat-collapsing");
    body.classList.add("chat-expanded");
    $("#toggle-chat-expand")?.setAttribute("aria-pressed", "true");
    window.setTimeout(() => {
      const msgs = $("#chat-messages");
      if (msgs) msgs.scrollTop = msgs.scrollHeight;
    }, 340);
  } else {
    body.classList.add("chat-collapsing");
    body.classList.remove("chat-expanded");
    $("#toggle-chat-expand")?.setAttribute("aria-pressed", "false");
    window.setTimeout(() => body.classList.remove("chat-collapsing"), 280);
  }
}

function evidenceStrengthMarkup(citationCount, options = {}) {
  const { weak = false, truncated = false, messageId = "" } = options;
  const parts = [];
  if (weak) {
    parts.push(`<span class="evidence-tag evidence-weak">引用依据较弱，建议核对原文</span>`);
  } else if (citationCount > 0) {
    parts.push(`<span class="evidence-tag">基于 ${citationCount} 处原文</span>`);
  }
  if (truncated) {
    parts.push(
      `<span class="evidence-tag evidence-weak">回答可能被截断${messageId ? `，<button class="regenerate-btn" type="button" data-regenerate-message="${escapeHtml(messageId)}">重新生成</button>` : ""}</span>`,
    );
  }
  if (!parts.length) return "";
  return `<div class="evidence-strength">${parts.join("")}</div>`;
}

const FEEDBACK_REASONS = [
  "答非所问",
  "漏要点",
  "误拒答",
  "无据臆测",
  "引用错",
  "其他",
];

function feedbackMarkup(messageId) {
  if (!messageId) return "";
  return `<div class="feedback-bar" data-feedback-for="${escapeHtml(messageId)}">
    <button class="feedback-btn" type="button" data-feedback-rating="up" data-feedback-message="${escapeHtml(messageId)}" title="有帮助">👍 有帮助</button>
    <button class="feedback-btn" type="button" data-feedback-rating="down" data-feedback-message="${escapeHtml(messageId)}" title="有问题">👎 有问题</button>
  </div>`;
}

function ensureFeedbackDialog() {
  let dialog = $("#feedback-dialog");
  if (dialog) return dialog;
  dialog = document.createElement("dialog");
  dialog.id = "feedback-dialog";
  dialog.className = "modal";
  dialog.innerHTML = `
    <form method="dialog" class="dialog-card">
      <h2>这个问题哪里没答好？</h2>
      <p class="dialog-hint">你的反馈会进入质量归因，帮助持续改进（可多选）</p>
      <div class="feedback-reasons">
        ${FEEDBACK_REASONS.map(
          (r) => `<label><input type="checkbox" value="${r}"> ${r}</label>`,
        ).join("")}
      </div>
      <label class="feedback-comment-label">补充说明（可选）<input id="feedback-comment" type="text" maxlength="500"></label>
      <div class="dialog-actions">
        <button value="cancel" class="btn-secondary">取消</button>
        <button value="submit" class="btn-primary" id="feedback-submit">提交反馈</button>
      </div>
    </form>`;
  document.body.appendChild(dialog);
  return dialog;
}

async function openFeedbackDialog(messageId) {
  const dialog = ensureFeedbackDialog();
  const comment = $("#feedback-comment", dialog);
  comment.value = "";
  dialog.querySelectorAll('input[type="checkbox"]').forEach((c) => (c.checked = false));
  dialog.showModal();
  return new Promise((resolve) => {
    const submit = $("#feedback-submit", dialog);
    submit.onclick = async (event) => {
      event.preventDefault();
      const reasons = Array.from(dialog.querySelectorAll('input[type="checkbox"]:checked'))
        .map((c) => c.value);
      dialog.close();
      try {
        await api(`/api/messages/${encodeURIComponent(messageId)}/feedback`, {
          method: "POST",
          body: JSON.stringify({ rating: "down", reasons, comment: comment.value.trim() }),
        });
        toast("感谢反馈，已记录");
      } catch (error) {
        toast(error.message, true);
      }
      resolve();
    };
    dialog.addEventListener("close", () => resolve(), { once: true });
  });
}

async function submitUpFeedback(messageId) {
  try {
    await api(`/api/messages/${encodeURIComponent(messageId)}/feedback`, {
      method: "POST",
      body: JSON.stringify({ rating: "up", reasons: [], comment: "" }),
    });
    toast("感谢反馈");
  } catch (error) {
    toast(error.message, true);
  }
}

function recordQaEvent(messageId, eventType, payload = {}) {
  if (!messageId) return;
  api(`/api/messages/${encodeURIComponent(messageId)}/qa-events`, {
    method: "POST",
    body: JSON.stringify({ event_type: eventType, payload }),
  }).catch(() => {});
}

async function loadNotes() {
  const data = await api("/api/notes");
  state.notes = data.items || [];
  renderNotes();
}

function renderNotes() {
  const list = $("#notes-list");
  if (!state.notes.length) {
    list.innerHTML =
      '<div class="list-empty"><strong>还没有笔记</strong>在模型回答下方点击“保存到我的笔记”。</div>';
    return;
  }
  list.innerHTML = state.notes
    .map(
      (note) => `
        <article class="note-card">
          <div class="note-card-head">
            <div>
              <h2>${escapeHtml(note.title)}</h2>
              <time>${escapeHtml(formatDateTime(note.created_at))}</time>
            </div>
          </div>
          <div class="note-card-content">${formatAnswerHtml(note.content)}</div>
          <button class="note-delete" type="button" data-delete-note="${escapeHtml(
            note.id,
          )}">删除笔记</button>
        </article>`,
    )
    .join("");
}

async function openNotes() {
  state.mainView = "notes";
  await navigateMainSection("notes");
}

function closeNotes() {
  state.mainView = "knowledge";
  navigateMainSection("knowledge");
}

function openNoteDialog(messageId) {
  state.noteSourceMessageId = messageId;
  $("#note-title").value = "";
  $("#note-error").hidden = true;
  $("#note-dialog").showModal();
  window.setTimeout(() => $("#note-title").focus(), 0);
}

async function saveNote(event) {
  event.preventDefault();
  const error = $("#note-error");
  error.hidden = true;
  try {
    await api("/api/notes/from-message", {
      method: "POST",
      body: JSON.stringify({
        message_id: state.noteSourceMessageId,
        title: $("#note-title").value.trim(),
      }),
    });
    $("#note-dialog").close();
    recordQaEvent(state.noteSourceMessageId, "save_note");
    toast("回答已保存到我的笔记");
    if (state.mainView === "notes") await loadNotes();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
}

async function deleteNote(noteId) {
  if (!window.confirm("确定删除这条笔记吗？")) return;
  try {
    await api(`/api/notes/${noteId}`, { method: "DELETE" });
    await loadNotes();
  } catch (error) {
    toast(error.message, true);
  }
}

async function loadConversationMessages(conversationId) {
  const data = await api(`/api/conversations/${conversationId}`);
  const messages = data.messages || [];
  if (!messages.length) {
    resetChatView();
    return;
  }
  $("#chat-messages").innerHTML = messages.map(renderHistoryMessage).join("");
  $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;
}

function renderHistoryMessage(message) {
  if (message.role === "user") {
    return `<div class="message user"><div>${escapeHtml(message.content).replaceAll("\n", "<br>")}</div></div>`;
  }
  const isLlm = message.generated_by === "llm";
  return `<div class="message assistant">
    <div class="message-label">${isLlm ? `回答 · ${escapeHtml(message.model || "")}` : "本地检索摘录"}</div>
    ${isLlm ? "" : retrievalMarkup(message.citations || [])}
    ${isLlm ? "" : '<div class="answer-layer-title">检索摘录</div>'}
    <div class="answer-body formatted-answer">${formatAnswerHtml(message.content, message.citations || [])}</div>
    ${message.warning ? `<div class="answer-warning">${escapeHtml(message.warning)}</div>` : ""}
    ${citationMarkup(message.citations || [])}
    ${evidenceStrengthMarkup((message.citations || []).length)}
    ${noteButtonMarkup(message.id)}
    ${feedbackMarkup(message.id)}
  </div>`;
}

function retrievalMarkup(results) {
  if (!results?.length) return "";
  return `<div class="retrieval-results">
    <div class="retrieval-results-title">检索到的原文</div>
    ${results
      .map(
        (item, index) => `
          <article class="retrieval-item">
            <header>
              <strong>[${escapeHtml(item.id || `S${index + 1}`)}] ${escapeHtml(
                item.document_name,
              )}</strong>
              <span>${escapeHtml(item.location || "")}</span>
            </header>
            <pre>${escapeHtml(item.text || "")}</pre>
          </article>`,
      )
      .join("")}
  </div>`;
}

function emptyChatMarkup() {
  return `<div class="chat-empty">
    <span class="ask-glyph">⌕</span>
    <h2>从你的资料里找答案</h2>
    <p>问题会先检索当前知识库，再基于命中片段回答。</p>
    <div class="prompt-suggestions">
      <button type="button" data-question="帮我总结一下知识库里最重要的内容">总结核心内容</button>
      <button type="button" data-question="知识库里有哪些关键结论？">提取关键结论</button>
      <button type="button" data-question="不同资料之间有没有不一致的地方？">检查内容冲突</button>
    </div>
  </div>`;
}

function resetChatView() {
  state.conversationId = null;
  $("#chat-messages").innerHTML = emptyChatMarkup();
  renderConversations();
}

async function loadDocuments() {
  if (!state.selectedKb) return;
  // 文档列表是主数据，topics/协作来源是旁路：任一旁路失败不应连累文档显示。
  const [docsResult, topicsResult] = await Promise.allSettled([
    api(`/api/knowledge-bases/${state.selectedKb.id}/documents`),
    api(`/api/knowledge-bases/${state.selectedKb.id}/topics`),
  ]);
  if (docsResult.status === "fulfilled") {
    state.documents = docsResult.value.items;
  } else {
    console.warn("文档列表加载失败", docsResult.reason);
    toast(docsResult.reason?.message || "文档列表加载失败", true);
  }
  state.topics = topicsResult.status === "fulfilled" ? topicsResult.value.items : state.topics || [];
  renderDocuments();
  renderTopics();
  renderCollabKnowledgeSources();
  scheduleBackgroundRefresh();
}

function renderTopics() {
  $("#topics-section").hidden = !state.topics.length;
  $("#topics-empty-state").hidden = Boolean(state.topics.length);
  $("#topic-page-kb-name").textContent = state.selectedKb
    ? `${state.selectedKb.name} · 同名不同格式会自动归组`
    : "同名不同格式会自动归组";
  const canEdit = ["owner", "admin", "editor"].includes(state.selectedWorkspace?.role);
  $("#topic-list").innerHTML = state.topics
    .map((topic) => {
      const conflicts = topic.conflicts || [];
      return `
        <article class="topic-card" draggable="true" data-drag-type="topic" data-drag-id="${escapeHtml(
          topic.id,
        )}" data-drag-title="${escapeHtml(topic.title)}" data-open-topic="${escapeHtml(
          topic.id,
        )}" title="打开主题知识卡，或拖到协作编辑器">
          <div class="topic-card-top">
            <h3 title="${escapeHtml(topic.title)}">${escapeHtml(topic.title)}</h3>
            <div class="topic-card-actions">
              <small>${topic.document_count} 份资料${conflicts.length ? ` · ${conflicts.length} 处冲突` : ""}</small>
              ${canEdit ? `<button type="button" data-delete-topic="${escapeHtml(topic.id)}" aria-label="删除主题知识卡">×</button>` : ""}
            </div>
          </div>
          <p>${escapeHtml(topic.summary || "等待更多内容形成摘要")}</p>
          ${conflicts.length ? `<div class="topic-conflict">存在口径差异：${escapeHtml(conflicts[0].left_document)} 与 ${escapeHtml(conflicts[0].right_document)}</div>` : ""}
          <div class="doc-tags">
            <span class="doc-tag category">${escapeHtml(topic.category)}</span>
            ${(topic.tags || []).slice(0, 3).map((tag) => `<span class="doc-tag">${escapeHtml(tag)}</span>`).join("")}
          </div>
        </article>`;
    })
    .join("");
}

async function openTopic(topicId) {
  if (!state.selectedKb) return;
  try {
    const topic = await api(
      `/api/knowledge-bases/${state.selectedKb.id}/topics/${topicId}`,
    );
    $("#topic-dialog-title").textContent = topic.title;
    $("#topic-dialog-summary").textContent =
      topic.summary || "当前主题还没有生成摘要。";
    $("#topic-dialog-tags").innerHTML = (topic.tags || [])
      .map((tag) => `<span class="doc-tag">${escapeHtml(tag)}</span>`)
      .join("");
    $("#topic-dialog-documents").innerHTML = topic.documents.length
      ? topic.documents
          .map(
            (document) => `
              <article class="topic-document-row">
                <div>
                  <strong>${escapeHtml(document.name)}</strong>
                  <small>${escapeHtml(document.category || "未分类")} · ${formatBytes(
                    document.size_bytes,
                  )}</small>
                </div>
                <a class="button button-secondary document-open-link" href="#" data-document-id="${escapeHtml(
                  document.id,
                )}">查看原文</a>
              </article>`,
          )
          .join("")
      : '<div class="list-empty"><strong>主题下已没有资料</strong></div>';
    $("#topic-dialog-conflicts").innerHTML = (topic.conflicts || []).length
      ? topic.conflicts
          .map(
            (conflict) =>
              `<div class="topic-conflict">${escapeHtml(
                conflict.left_document,
              )} 与 ${escapeHtml(conflict.right_document)}：${escapeHtml(
                conflict.reason,
              )}</div>`,
          )
          .join("")
      : "";
    $("#topic-dialog").showModal();
  } catch (error) {
    toast(error.message, true);
  }
}

async function deleteTopic(topicId) {
  if (!state.selectedKb || !window.confirm("删除主题知识卡不会删除原始资料，确定继续吗？")) {
    return;
  }
  try {
    await api(
      `/api/knowledge-bases/${state.selectedKb.id}/topics/${topicId}`,
      { method: "DELETE" },
    );
    toast("主题知识卡已删除");
    await loadDocuments();
  } catch (error) {
    toast(error.message, true);
  }
}

function renderDocuments() {
  const list = $("#document-list");
  const totalSize = state.documents.reduce((sum, doc) => sum + doc.size_bytes, 0);
  $("#doc-count").textContent = state.documents.length;
  $("#storage-size").textContent = formatBytes(totalSize);
  const query = state.documentQuery.trim().toLowerCase();
  const documents = state.documents.filter((doc) => {
    const matchesQuery =
      !query ||
      [doc.name, doc.category, doc.summary, ...(doc.tags || [])]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(query));
    const matchesStatus =
      state.documentStatus === "all" ||
      (state.documentStatus === "processing"
        ? ["queued", "processing"].includes(doc.status)
        : doc.status === state.documentStatus);
    return matchesQuery && matchesStatus;
  });
  $("#document-list-summary").textContent = state.documents.length
    ? query || state.documentStatus !== "all"
      ? `显示 ${documents.length} / ${state.documents.length} 份资料`
      : `${state.documents.length} 份资料，按最新上传排序`
    : "还没有资料";

  if (!state.documents.length) {
    list.innerHTML = `<div class="list-empty"><strong>知识库还是空的</strong>上传第一份资料后，就可以在这里提问。</div>`;
    return;
  }
  if (!documents.length) {
    list.innerHTML =
      '<div class="list-empty"><strong>没有匹配的资料</strong>尝试更换关键词或处理状态。</div>';
    return;
  }
  const statusText = {
    ready: "可检索",
    queued: "排队中",
    processing: "处理中",
    failed: "处理失败",
  };
  const canEdit = ["owner", "admin", "editor"].includes(state.selectedWorkspace?.role);
  list.innerHTML = documents
    .map((doc) => {
      const ext = escapeHtml((doc.ext || "").replace(".", "").toUpperCase());
      return `
        <article class="document-row" draggable="true" data-drag-type="document" data-drag-id="${escapeHtml(
          doc.id,
        )}" data-drag-title="${escapeHtml(doc.name)}">
          <span class="file-icon">${ext || "FILE"}</span>
          <div class="document-main">
            <strong title="${escapeHtml(doc.name)}">${escapeHtml(doc.name)}</strong>
            <small>v${doc.version_number || 1} ${doc.is_current ? "当前版本" : "历史版本"} · ${formatBytes(doc.size_bytes)} · ${formatDate(doc.created_at)} · ${doc.chunk_count || 0} 个片段${doc.error ? ` · ${escapeHtml(doc.error)}` : ""}</small>
            <div class="doc-tags">
              <span class="doc-tag category">${escapeHtml(doc.category || "未分类")}</span>
              ${(doc.tags || []).slice(0, 3).filter((tag) => tag !== doc.category).map((tag) => `<span class="doc-tag">${escapeHtml(tag)}</span>`).join("")}
            </div>
          </div>
          <span class="status-badge ${escapeHtml(doc.status)}">${statusText[doc.status] || escapeHtml(doc.status)}</span>
          <div class="row-actions">
            ${canEdit && (doc.status === "failed" || doc.status === "partially_ready") ? `<button class="text-action" type="button" data-retry-document="${escapeHtml(doc.id)}">重试</button>` : ""}
            ${canEdit ? `<button class="row-action" type="button" data-delete-document="${escapeHtml(doc.id)}" title="删除资料" aria-label="删除资料">×</button>` : ""}
          </div>
        </article>`;
    })
    .join("");
}

function scheduleBackgroundRefresh(delay = 1500) {
  window.clearTimeout(state.refreshTimer);
  const hasPendingDocuments = state.documents.some((doc) =>
    ["queued", "processing"].includes(doc.status),
  );
  if (!hasPendingDocuments && !state.pendingJobs.length) return;
  state.refreshTimer = window.setTimeout(refreshBackgroundWork, delay);
}

async function refreshBackgroundWork() {
  const pending = [...state.pendingJobs];
  for (const jobId of pending) {
    try {
      const job = await api(`/api/jobs/${jobId}`);
      if (job.status === "failed") {
        toast(`后台处理失败：${job.error || "未知原因"}`, true);
        state.pendingJobs = state.pendingJobs.filter((id) => id !== jobId);
      } else if (job.status === "succeeded") {
        toast("压缩包已完成解压和入库");
        state.pendingJobs = state.pendingJobs.filter((id) => id !== jobId);
      }
    } catch (error) {
      toast(error.message, true);
      state.pendingJobs = state.pendingJobs.filter((id) => id !== jobId);
    }
  }
  if (state.selectedKb) {
    await loadDocuments();
  }
}

async function uploadFiles(files) {
  if (!state.selectedKb || !files.length) return;
  const progress = $("#upload-progress");
  progress.hidden = false;
  for (const file of files) {
    $("#progress-name").textContent = file.name;
    $("#progress-percent").textContent = "0%";
    $("#progress-bar").style.width = "0%";
    try {
      const result = await uploadOne(file);
      if (result.archive) {
        if (result.archive.job_id) state.pendingJobs.push(result.archive.job_id);
        toast("压缩包已进入后台处理，可继续使用其他功能");
      } else if (result.duplicate) {
        toast("知识库中已存在相同文件，未重复存储");
      } else if (result.status === "failed") {
        toast(`文件已保存但处理失败：${result.error || "未知原因"}`, true);
      } else {
        toast(`${file.name} 已提交后台处理`);
      }
    } catch (error) {
      toast(error.message, true);
    }
  }
  progress.hidden = true;
  $("#file-input").value = "";
  await loadWorkspacesAndKbs();
  scheduleBackgroundRefresh(500);
}

function uploadOne(file) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const form = new FormData();
    form.append("file", file);
    xhr.open(
      "POST",
      apiUrl(`/api/knowledge-bases/${state.selectedKb.id}/documents`),
    );
    xhr.withCredentials = true;
    const token = sessionToken();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.addEventListener("progress", (event) => {
      if (!event.lengthComputable) return;
      const percent = Math.round((event.loaded / event.total) * 100);
      $("#progress-percent").textContent = `${percent}%`;
      $("#progress-bar").style.width = `${percent}%`;
    });
    xhr.addEventListener("load", () => {
      let data = {};
      try {
        data = JSON.parse(xhr.responseText || "{}");
      } catch {
        reject(new Error("服务器返回了无法解析的结果"));
        return;
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new Error(data.detail || `上传失败（${xhr.status}）`));
    });
    xhr.addEventListener("error", () => reject(new Error("网络连接失败")));
    xhr.send(form);
  });
}

function switchView(view) {
  state.activeView = view;
  const knowledgeVisible = ["knowledge", "documents", "ask"].includes(view);
  $$(".workspace-tab").forEach((button) => {
    const active = button.dataset.view === view;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-selected", String(active));
  });
  $("#documents-view").hidden = !knowledgeVisible;
  $("#ask-view").hidden = !knowledgeVisible;
  $("#collab-view").hidden = view !== "collab";
}

function addUserMessage(text) {
  const empty = $(".chat-empty");
  if (empty) empty.remove();
  const messages = $("#chat-messages");
  messages.insertAdjacentHTML(
    "beforeend",
    `<div class="message user is-new"><div>${escapeHtml(text).replaceAll("\n", "<br>")}</div></div>`,
  );
  messages.scrollTop = messages.scrollHeight;
}

function citationMarkup(citations) {
  if (!citations?.length) return "";
  return `<div class="citation-list">${citations
    .map(
      (citation) => `
        <button class="citation-button" type="button"
          data-citation-document="${escapeHtml(citation.document_id)}"
          data-citation-title="${escapeHtml(citation.document_name)}"
          data-citation-location="${escapeHtml(citation.location)}"
          data-citation-text="${escapeHtml(citation.text)}">
          <span class="citation-index">${escapeHtml(citation.id)}</span>
          <span><strong>${escapeHtml(citation.document_name)}</strong><small>${escapeHtml(citation.location)}</small></span>
          <span>↗</span>
        </button>`,
    )
    .join("")}</div>`;
}

function addStreamingMessage() {
  const messages = $("#chat-messages");
  messages.insertAdjacentHTML(
    "beforeend",
    `<div class="message assistant is-new" id="streaming-message">
      <div class="message-label">知汇正在检索</div>
      <div class="retrieval-results"></div>
      <div class="answer-layer-title" hidden>模型补充回答</div>
      <div class="answer-body stream-cursor"></div>
      <div class="stream-meta"></div>
    </div>`,
  );
  messages.scrollTop = messages.scrollHeight;
}

function modeLabel(result) {
  if (result.generated_by === "llm") return `模型回答 · ${escapeHtml(result.model || "")}`;
  if (result.generated_by === "none") return "未找到依据";
  return "本地检索摘录";
}

async function parseSseResponse(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      let eventName = "message";
      const dataLines = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (dataLines.length) {
        let data = {};
        try {
          data = JSON.parse(dataLines.join("\n"));
        } catch {
          data = { text: dataLines.join("\n") };
        }
        onEvent(eventName, data);
      }
      boundary = buffer.indexOf("\n\n");
    }
  }
}

async function ensureConversation(question) {
  if (state.conversationId) return;
  const conversation = await api(
    `/api/knowledge-bases/${state.selectedKb.id}/conversations`,
    {
      method: "POST",
      body: JSON.stringify({
        title: question.trim().slice(0, 40) || "新对话",
      }),
    },
  );
  state.conversationId = conversation.id;
  state.conversations.unshift({
    ...conversation,
    question_count: 0,
  });
  renderConversations();
}

async function askQuestion(question) {
  if (state.asking || !question.trim()) return;
  if (!state.documents.some((doc) => doc.status === "ready")) {
    toast("请先上传并成功解析至少一份资料", true);
    return;
  }
  state.asking = true;
  state.lastQuestion = question.trim();
  $("#ask-button").disabled = true;
  $("#question-input").value = "";
  try {
    await ensureConversation(question);
    addUserMessage(question.trim());
    addStreamingMessage();
    const response = await fetch(
      apiUrl(`/api/conversations/${state.conversationId}/messages/stream`),
      {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          ...authHeaders(),
        },
        body: JSON.stringify({ question: question.trim(), top_k: 8 }),
      },
    );
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || `回答失败（${response.status}）`);
    }
    const streaming = $("#streaming-message");
    const body = $(".answer-body", streaming);
    const meta = $(".stream-meta", streaming);
    let accumulated = "";
    let startedData = null;
    await parseSseResponse(response, (event, data) => {
      if (event === "started") {
        startedData = data;
        const retrievalResults = data.retrieval_results || data.citations || [];
        // V1.3：先不展示检索原文，等 completed 时按是否有模型决定
        $(".retrieval-results", streaming).innerHTML = "";
        $(".answer-layer-title", streaming).hidden = true;
        $(".message-label", streaming).textContent = "正在检索并生成回答…";
      } else if (event === "delta") {
        accumulated += data.text;
        body.textContent = accumulated;
      } else if (event === "answer.replace") {
        accumulated = data.text;
        body.textContent = accumulated;
      } else if (event === "completed") {
        const isLlm = data.generated_by === "llm";
        $(".message-label", streaming).textContent = isLlm
          ? `回答 · ${data.model || "模型"}`
          : modeLabel(data);
        // V1.3：有模型时不展示检索原文区，只展示模型回答
        if (!isLlm) {
          const retrievalResults = (startedData?.retrieval_results || data.retrieval_results || data.citations || []);
          $(".retrieval-results", streaming).innerHTML = retrievalMarkup(retrievalResults);
          $(".answer-layer-title", streaming).hidden = !retrievalResults.length;
          $(".answer-layer-title", streaming).textContent = "检索摘录";
        }
        body.innerHTML = formatAnswerHtml(
          data.expanded_answer || data.answer,
          data.citations || [],
        );
        body.classList.remove("stream-cursor");
        const citationInfo = data.citation_info || {};
        meta.innerHTML =
          (data.warning
            ? `<div class="answer-warning">${escapeHtml(data.warning)}</div>`
            : "") +
          citationMarkup(data.citations || []) +
          evidenceStrengthMarkup((data.citations || []).length, {
            weak: Boolean(citationInfo.fallback_applied),
            truncated: data.finish_reason === "length",
            messageId: data.message_id,
          }) +
          noteButtonMarkup(data.message_id) +
          feedbackMarkup(data.message_id);
        streaming.removeAttribute("id");
        if (data.message_id) {
          streaming.dataset.messageId = data.message_id;
        }
        if (data.message_id && data.query_id) {
          state.lastQueryId = data.query_id;
        }
      } else if (event === "error") {
        throw new Error(data.message || "回答生成失败");
      }
      $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;
    });
    await loadConversations();
  } catch (error) {
    const streaming = $("#streaming-message");
    if (streaming) streaming.remove();
    toast(error.message, true);
  } finally {
    state.asking = false;
    $("#ask-button").disabled = false;
  }
}

async function openDocument(documentId, download = false) {
  const tab = download ? null : window.open("about:blank", "_blank");
  try {
    const response = await fetch(
      apiUrl(
        `/api/documents/${encodeURIComponent(documentId)}/content${
          download ? "?download=true" : ""
        }`,
      ),
      { credentials: "include", headers: authHeaders() },
    );
    if (!response.ok) throw new Error(`打开文件失败（${response.status}）`);
    const blob = await response.blob();
    const objectUrl = URL.createObjectURL(blob);
    if (download) {
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = "document";
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
    } else if (tab) {
      tab.location.href = objectUrl;
    } else {
      window.open(objectUrl, "_blank", "noopener");
    }
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
  } catch (error) {
    if (tab) tab.close();
    toast(error.message, true);
  }
}

function openCitation(button) {
  $("#citation-title").textContent = button.dataset.citationTitle;
  $("#citation-location").textContent = button.dataset.citationLocation;
  $("#citation-text").textContent = button.dataset.citationText;
  const documentId = button.dataset.citationDocument;
  $("#open-source-link").dataset.documentId = documentId;
  $("#download-source-link").dataset.documentId = documentId;
  $("#citation-dialog").showModal();
  const container = button.closest(".message");
  recordQaEvent(container?.dataset.messageId, "citation_open", {
    citation_id: button.querySelector(".citation-index")?.textContent || "",
    document_id: documentId,
  });
}

async function createKnowledgeBase(event) {
  event.preventDefault();
  const error = $("#kb-error");
  error.hidden = true;
  const name = $("#kb-name").value.trim();
  if (!name || !state.selectedWorkspace) return;
  try {
    await api("/api/knowledge-bases", {
      method: "POST",
      body: JSON.stringify({
        workspace_id: state.selectedWorkspace.id,
        name,
        description: $("#kb-form-description").value.trim(),
      }),
    });
    $("#kb-dialog").close();
    $("#kb-form").reset();
    toast("知识库已创建");
    await loadWorkspacesAndKbs();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
}

async function switchWorkspace(workspaceId) {
  const workspace = state.workspaces.find((item) => item.id === workspaceId);
  if (!workspace) return;
  state.selectedWorkspace = workspace;
  state.selectedKb = null;
  await loadWorkspacesAndKbs();
}

async function createWorkspace(event) {
  event.preventDefault();
  const error = $("#workspace-error");
  error.hidden = true;
  const name = $("#workspace-name").value.trim();
  if (!name) return;
  const button = $("#workspace-form button[type=submit]");
  button.disabled = true;
  try {
    const created = await api("/api/workspaces", {
      method: "POST",
      body: JSON.stringify({ name }),
    });
    $("#workspace-dialog").close();
    $("#workspace-form").reset();
    state.selectedWorkspace = created;
    toast("团队工作区已创建");
    await loadWorkspacesAndKbs();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  } finally {
    button.disabled = false;
  }
}

async function openMembers() {
  if (!state.selectedWorkspace || state.selectedWorkspace.is_personal) return;
  const error = $("#members-error");
  error.hidden = true;
  try {
    const data = await api(`/api/workspaces/${state.selectedWorkspace.id}/members`);
    renderMembers(data.items, data.current_role);
    renderPendingInvitations(data.invitations || [], data.current_role);
    if (!$("#members-dialog").open) $("#members-dialog").showModal();
  } catch (err) {
    toast(err.message, true);
  }
}

function renderMembers(members, currentRole) {
  const canManage = ["owner", "admin"].includes(currentRole);
  $("#invite-form").hidden = !canManage;
  const roleNames = { owner: "所有者", admin: "管理员", editor: "编辑者", viewer: "只读成员" };
  $("#member-list").innerHTML = members
    .map((member) => {
      const isOwner = member.role === "owner";
      return `
        <div class="member-row">
          <span class="member-avatar">${escapeHtml(member.email.slice(0, 1).toUpperCase())}</span>
          <div class="member-main">
            <strong>${escapeHtml(member.email)}</strong>
            <small>${formatDate(member.created_at)} 加入</small>
          </div>
          ${
            canManage && !isOwner
              ? `<select data-member-role="${escapeHtml(member.user_id)}" aria-label="调整成员角色">
                  ${["admin", "editor", "viewer"]
                    .map(
                      (role) =>
                        `<option value="${role}" ${member.role === role ? "selected" : ""}>${roleNames[role]}</option>`,
                    )
                    .join("")}
                </select>`
              : `<span class="status-badge">${roleNames[member.role] || escapeHtml(member.role)}</span>`
          }
          ${
            canManage && !isOwner
              ? `<button class="member-remove" type="button" data-remove-member="${escapeHtml(member.user_id)}" aria-label="移除成员">×</button>`
              : "<span></span>"
          }
        </div>`;
    })
    .join("");
}

function renderPendingInvitations(invitations, currentRole) {
  const section = $("#pending-invites-section");
  const list = $("#pending-invite-list");
  const canManage = ["owner", "admin"].includes(currentRole);
  section.hidden = !canManage || !invitations.length;
  if (section.hidden) {
    list.innerHTML = "";
    return;
  }
  const roleNames = { admin: "管理员", editor: "编辑者", viewer: "只读成员" };
  list.innerHTML = invitations
    .map(
      (invitation) => `
        <div class="member-row">
          <span class="member-avatar">@</span>
          <div class="member-main">
            <strong>${escapeHtml(invitation.email)}</strong>
            <small>${escapeHtml(roleNames[invitation.role] || invitation.role)} · ${escapeHtml(
              formatDateTime(invitation.expires_at),
            )} 前有效</small>
          </div>
          <span class="status-badge">待接受</span>
          <button class="member-remove" type="button" data-revoke-invite="${escapeHtml(
            invitation.id,
          )}" aria-label="撤销邀请">×</button>
        </div>`,
    )
    .join("");
}

async function inviteMember(event) {
  event.preventDefault();
  const error = $("#members-error");
  error.hidden = true;
  try {
    const result = await api(`/api/workspaces/${state.selectedWorkspace.id}/members`, {
      method: "POST",
      body: JSON.stringify({
        email: $("#invite-email").value.trim(),
        role: $("#invite-role").value,
      }),
    });
    $("#invite-email").value = "";
    toast("邀请已发出，对方接受后才会加入工作区");
    await openMembers();
    await loadWorkspacesAndKbs();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
}

async function openKnowledgeBaseAccess() {
  if (!state.selectedKb) return;
  const error = $("#kb-access-error");
  error.hidden = true;
  try {
    const data = await api(`/api/knowledge-bases/${state.selectedKb.id}/access`);
    $("#kb-access-mode").value = data.access_mode;
    $("#kb-access-list").innerHTML = data.members
      .map((member) => {
        const alwaysAllowed = ["owner", "admin"].includes(member.role);
        return `
          <div class="member-row">
            <span class="member-avatar">${escapeHtml(member.email.slice(0, 1).toUpperCase())}</span>
            <div class="member-main">
              <strong>${escapeHtml(member.email)}</strong>
              <small>团队角色：${escapeHtml(member.role)}</small>
            </div>
            ${
              alwaysAllowed
                ? `<span class="member-role-static">始终可访问</span><span></span>`
                : `<select data-kb-access-member="${escapeHtml(member.user_id)}" aria-label="知识库权限">
                    <option value="none" ${!member.access_role ? "selected" : ""}>不授权</option>
                    <option value="viewer" ${member.access_role === "viewer" ? "selected" : ""}>只读</option>
                    <option value="editor" ${member.access_role === "editor" ? "selected" : ""}>可编辑</option>
                  </select><span></span>`
            }
          </div>`;
      })
      .join("");
    if (!$("#kb-access-dialog").open) $("#kb-access-dialog").showModal();
  } catch (err) {
    toast(err.message, true);
  }
}

async function saveKnowledgeBaseAccess() {
  const error = $("#kb-access-error");
  error.hidden = true;
  const members = $$("[data-kb-access-member]")
    .filter((select) => select.value !== "none")
    .map((select) => ({
      user_id: select.dataset.kbAccessMember,
      role: select.value,
    }));
  try {
    await api(`/api/knowledge-bases/${state.selectedKb.id}/access`, {
      method: "PUT",
      body: JSON.stringify({
        access_mode: $("#kb-access-mode").value,
        members,
      }),
    });
    $("#kb-access-dialog").close();
    toast("知识库权限已保存");
    await loadWorkspacesAndKbs();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
}

async function openAdminCenter() {
  if (!state.selectedWorkspace || state.selectedWorkspace.is_personal) return;
  try {
    const [overview, models, quota, audit] = await Promise.all([
      api(`/api/workspaces/${state.selectedWorkspace.id}/admin/overview`),
      api(`/api/workspaces/${state.selectedWorkspace.id}/admin/models`),
      api(`/api/workspaces/${state.selectedWorkspace.id}/admin/quota`),
      api(`/api/workspaces/${state.selectedWorkspace.id}/admin/audit?limit=80`),
    ]);
    $("#admin-stats").innerHTML = `
      <div class="admin-stat"><span>团队成员</span><strong>${overview.members}</strong></div>
      <div class="admin-stat"><span>知识库</span><strong>${overview.knowledge_bases}</strong></div>
      <div class="admin-stat"><span>当前资料</span><strong>${overview.documents}</strong></div>
      <div class="admin-stat"><span>存储占用</span><strong>${formatBytes(overview.storage_bytes)}</strong></div>
      <div class="admin-stat"><span>累计提问</span><strong>${overview.questions}</strong></div>
      <div class="admin-stat"><span>失败任务</span><strong>${overview.failed_jobs}</strong></div>`;
    $("#admin-models").innerHTML = `
      <div class="model-status-grid">
        <div class="model-status-item">回答模型<strong>${models.llm_configured ? escapeHtml(models.llm_model || "已配置") : "本地检索模式"}</strong></div>
        <div class="model-status-item">向量模型<strong>${escapeHtml(models.embedding_model)}</strong></div>
        <div class="model-status-item">OCR<strong>${models.ocr_enabled ? "可用" : "未启用"}</strong></div>
        <div class="model-status-item">向量服务<strong>${models.embedding_configured ? "外部 Embedding" : "本地哈希降级"}</strong></div>
      </div>`;
    $("#model-llm-base-url").value = models.llm_base_url || "";
    $("#model-llm-name").value = models.llm_model || "";
    $("#model-llm-key").value = "";
    $("#model-llm-key").placeholder = models.has_llm_api_key
      ? "已保存，留空表示保留"
      : models.platform_llm_available
        ? "留空使用平台模型"
        : "输入 API Key";
    $("#clear-llm-key").checked = false;
    $("#quota-questions").value = quota.monthly_questions || 0;
    $("#quota-storage-mb").value = quota.storage_bytes
      ? Math.round(quota.storage_bytes / (1024 * 1024))
      : 0;
    $("#admin-quota-usage").innerHTML = `
      <div class="model-status-item">本月提问<strong>${quota.questions_used} / ${
        quota.monthly_questions || "不限"
      }</strong></div>
      <div class="model-status-item">存储占用<strong>${formatBytes(
        quota.storage_used_bytes,
      )} / ${quota.storage_bytes ? formatBytes(quota.storage_bytes) : "不限"}</strong></div>`;
    $("#admin-audit").innerHTML = audit.items.length
      ? audit.items
          .map(
            (item) => `
              <div class="audit-item">
                <span>${formatDate(item.created_at)}</span>
                <div><strong>${escapeHtml(item.action)}</strong><br>${escapeHtml(item.actor_email || "系统")} · ${escapeHtml(item.resource_type)}</div>
                <span>${escapeHtml(item.resource_id.slice(0, 8))}</span>
              </div>`,
          )
          .join("")
      : `<div class="list-empty">暂无审计记录</div>`;
    if (!$("#admin-dialog").open) $("#admin-dialog").showModal();
  } catch (error) {
    toast(error.message, true);
  }
}

async function saveWorkspaceQuota(event) {
  event.preventDefault();
  if (!state.selectedWorkspace || state.selectedWorkspace.is_personal) return;
  const button = $("#quota-form button[type='submit']");
  button.disabled = true;
  try {
    const storageMb = Number($("#quota-storage-mb").value || 0);
    await api(`/api/workspaces/${state.selectedWorkspace.id}/admin/quota`, {
      method: "PUT",
      body: JSON.stringify({
        monthly_questions: Number($("#quota-questions").value || 0),
        storage_bytes: Math.max(0, Math.round(storageMb * 1024 * 1024)),
      }),
    });
    toast("团队额度已保存");
    await openAdminCenter();
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function saveModelConfig(event) {
  event.preventDefault();
  const error = $("#model-config-error");
  error.hidden = true;
  try {
    await api(`/api/workspaces/${state.selectedWorkspace.id}/admin/models`, {
      method: "PUT",
      body: JSON.stringify({
        llm_base_url: $("#model-llm-base-url").value.trim(),
        llm_model: $("#model-llm-name").value.trim(),
        llm_api_key: $("#model-llm-key").value || null,
        clear_llm_api_key: $("#clear-llm-key").checked,
        embedding_base_url: "",
        embedding_model: "",
        embedding_api_key: null,
        clear_embedding_api_key: false,
      }),
    });
    toast("模型配置已保存");
    await refreshWorkspaceModelStatus();
    await openAdminCenter();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
}

async function openModelSettings() {
  if (!state.selectedWorkspace) return;
  const error = $("#model-settings-error");
  error.hidden = true;
  try {
    const models = await api(
      `/api/workspaces/${state.selectedWorkspace.id}/admin/models`,
    );
    // 平台模型提示（只根据布尔标志，Key 永不下发）
    const notice = $("#platform-model-notice");
    if (notice) {
      notice.hidden = !models.platform_llm_available;
      if (models.platform_llm_label) {
        $("#platform-model-label").textContent =
          `${models.platform_llm_label}${models.using_platform_llm ? " · 当前使用中" : ""}`;
      }
    }
    const hint = $("#model-settings-hint");
    if (hint) {
      hint.textContent = models.platform_llm_available
        ? "选择服务商后填入 API Key 即可切换到你自己的模型；留空则使用平台默认模型。"
        : "请填入你自己的 API Key 后使用模型。配置会加密保存在当前工作区。";
    }
    // 根据当前模型名反推服务商预设
    const currentModel = (models.llm_model || "").toLowerCase();
    let provider = "deepseek";
    if (currentModel.includes("gpt")) provider = "openai";
    else if (currentModel.includes("qwen")) provider = "qwen";
    else if (currentModel.includes("moonshot")) provider = "moonshot";
    else if (currentModel.includes("deepseek")) provider = "deepseek";
    $("#model-provider").value = provider;
    applyModelPreset();
    if (models.llm_model && !MODEL_PRESETS[provider]) {
      $("#model-settings-llm-name").value = models.llm_model;
    }
    $("#model-settings-llm-key").value = "";
    $("#model-settings-llm-key").placeholder = models.has_llm_api_key
      ? "已保存自定义 Key，留空表示保留"
      : models.platform_llm_available
        ? "留空使用平台模型；填写则使用你自己的 Key"
        : "输入 API Key";
    $("#model-settings-clear-llm").checked = false;
    $("#model-settings-dialog").showModal();
  } catch (err) {
    toast(err.message, true);
  }
}

function applyModelPreset() {
  const preset = MODEL_PRESETS[$("#model-provider").value];
  if (!preset) return;
  $("#model-settings-llm-url").value = preset.url;
  $("#model-settings-llm-name").value = preset.model;
}

async function saveModelSettings(event) {
  event.preventDefault();
  const error = $("#model-settings-error");
  error.hidden = true;
  try {
    await api(`/api/workspaces/${state.selectedWorkspace.id}/admin/models`, {
      method: "PUT",
      body: JSON.stringify({
        llm_base_url: $("#model-settings-llm-url").value.trim(),
        llm_model: $("#model-settings-llm-name").value.trim(),
        llm_api_key: $("#model-settings-llm-key").value || null,
        clear_llm_api_key: $("#model-settings-clear-llm").checked,
        embedding_base_url: "",
        embedding_model: "",
        embedding_api_key: null,
        clear_embedding_api_key: false,
      }),
    });
    await refreshWorkspaceModelStatus();
    toast("模型配置已保存");
    $("#model-settings-dialog").close();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
}

async function testModelSettings() {
  const button = $("#test-model-settings");
  const error = $("#model-settings-error");
  error.hidden = true;
  button.disabled = true;
  try {
    const result = await api(
      `/api/workspaces/${state.selectedWorkspace.id}/admin/models/test`,
      { method: "POST" },
    );
    toast(`模型连接成功：${result.model}`);
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  } finally {
    button.disabled = false;
  }
}

async function login(event, mode) {
  event.preventDefault();
  const error = $("#auth-error");
  error.hidden = true;
  const email = $(`#${mode}-email`).value.trim();
  const password = $(`#${mode}-password`).value;
  const button = $(`#${mode}-form button[type="submit"]`);
  button.disabled = true;
  try {
    const result = await api(`/api/auth/${mode}`, {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    if (mode === "register" && result.verification_required) {
      error.textContent = "账号已创建，请打开邮箱完成验证后登录。";
      error.hidden = false;
      switchAuthTab("login");
      error.textContent = "账号已创建，请打开邮箱完成验证后登录。";
      error.hidden = false;
      return;
    }
    setSessionToken(result.session_token);
    await loadInitialData();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  } finally {
    button.disabled = false;
  }
}

function bindEvents() {
  $("#experience-button").addEventListener("click", (event) => {
    event.preventDefault();
    const behavior = window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ? "auto"
      : "smooth";
    $("#auth-panel").scrollIntoView({ behavior, block: "start" });
    window.history.replaceState(null, "", "#auth-panel");
  });
  $$(".auth-tab").forEach((button) => {
    button.addEventListener("click", () => switchAuthTab(button.dataset.authTab));
  });
  $("#login-form").addEventListener("submit", (event) => login(event, "login"));
  $("#register-form").addEventListener("submit", (event) => login(event, "register"));
  $("#forgot-password-button").addEventListener("click", async () => {
    const email = window.prompt("输入注册邮箱，我们会发送密码重置链接", $("#login-email").value);
    if (!email) return;
    try {
      await api("/api/auth/password/reset/request", {
        method: "POST",
        body: JSON.stringify({ email }),
      });
      toast("如果邮箱已注册，重置邮件将很快发送");
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#logout-button").addEventListener("click", async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } finally {
      setSessionToken("");
      showAuth();
    }
  });
  $("#delete-account-button").addEventListener("click", async () => {
    const confirmation = window.prompt(
      "注销会永久删除个人工作区、资料和问答记录。共享团队资产不会被删除。\n请输入 DELETE 确认：",
    );
    if (confirmation !== "DELETE") return;
    try {
      await api("/api/account", {
        method: "DELETE",
        body: JSON.stringify({ confirmation }),
      });
      setSessionToken("");
      state.user = null;
      state.workspaces = [];
      state.selectedWorkspace = null;
      showAuth();
      toast("账号与个人数据已删除");
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#new-kb-button").addEventListener("click", () => {
    $("#kb-dialog").showModal();
    $("#kb-error").hidden = true;
  });
  $("#workspace-select").addEventListener("change", (event) => switchWorkspace(event.target.value));
  $("#create-workspace-button").addEventListener("click", () => {
    $("#workspace-dialog").showModal();
    $("#workspace-error").hidden = true;
  });
  $("#workspace-form").addEventListener("submit", createWorkspace);
  $("#workspaces-view").addEventListener("click", (event) => {
    const card = event.target.closest("[data-workspace-id]");
    if (card) switchWorkspace(card.dataset.workspaceId);
  });
  $("[data-open-kb]").addEventListener("click", () => $("#kb-dialog").showModal());
  $("#kb-form").addEventListener("submit", createKnowledgeBase);
  $("#kb-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-kb-id]");
    if (button) selectKnowledgeBase(button.dataset.kbId);
  });
  $$(".workspace-tab").forEach((button) => {
    button.addEventListener("click", () => switchView(button.dataset.view));
  });
  $("#upload-trigger").addEventListener("click", () => $("#file-input").click());
  $("#file-input").addEventListener("change", (event) => uploadFiles([...event.target.files]));
  $("#document-search").addEventListener("input", (event) => {
    state.documentQuery = event.target.value;
    renderDocuments();
  });
  $("#document-status-filter").addEventListener("change", (event) => {
    state.documentStatus = event.target.value;
    renderDocuments();
  });
  $("#topic-list").addEventListener("click", (event) => {
    const deleteButton = event.target.closest("[data-delete-topic]");
    if (deleteButton) {
      event.stopPropagation();
      deleteTopic(deleteButton.dataset.deleteTopic);
      return;
    }
    const card = event.target.closest("[data-open-topic]");
    if (card) openTopic(card.dataset.openTopic);
  });
  $("#document-list").addEventListener("dragstart", (event) => {
    const row = event.target.closest("[data-drag-type]");
    if (!row || !state.selectedKb) return;
    const payload = JSON.stringify({
      type: row.dataset.dragType,
      id: row.dataset.dragId,
      title: row.dataset.dragTitle,
      kb_id: state.selectedKb.id,
    });
    event.dataTransfer.setData("application/x-zhihui-knowledge", payload);
    event.dataTransfer.setData("text/plain", payload);
    event.dataTransfer.effectAllowed = "copy";
  });
  $("#topic-list").addEventListener("dragstart", (event) => {
    const card = event.target.closest("[data-drag-type]");
    if (!card || !state.selectedKb) return;
    const payload = JSON.stringify({
      type: card.dataset.dragType,
      id: card.dataset.dragId,
      title: card.dataset.dragTitle,
      kb_id: state.selectedKb.id,
    });
    event.dataTransfer.setData("application/x-zhihui-knowledge", payload);
    event.dataTransfer.setData("text/plain", payload);
    event.dataTransfer.effectAllowed = "copy";
  });
  const dropZone = $("#drop-zone");
  ["dragenter", "dragover"].forEach((type) => {
    dropZone.addEventListener(type, (event) => {
      event.preventDefault();
      dropZone.classList.add("is-dragging");
    });
  });
  ["dragleave", "drop"].forEach((type) => {
    dropZone.addEventListener(type, (event) => {
      event.preventDefault();
      dropZone.classList.remove("is-dragging");
    });
  });
  dropZone.addEventListener("drop", (event) => uploadFiles([...event.dataTransfer.files]));
  $("#document-list").addEventListener("click", async (event) => {
    const retry = event.target.closest("[data-retry-document]");
    if (retry) {
      retry.disabled = true;
      try {
        const updated = await api(
          `/api/knowledge-bases/${state.selectedKb.id}/documents/${retry.dataset.retryDocument}/retry`,
          { method: "POST" },
        );
        if (updated.status === "ready") toast("文件已重新处理成功");
        else toast(`重试失败：${updated.error || "未知原因"}`, true);
        await loadWorkspacesAndKbs();
      } catch (error) {
        toast(error.message, true);
        retry.disabled = false;
      }
      return;
    }
    const button = event.target.closest("[data-delete-document]");
    if (!button) return;
    if (!window.confirm("删除后该资料将不再参与检索，确定删除吗？")) return;
    try {
      await api(
        `/api/knowledge-bases/${state.selectedKb.id}/documents/${button.dataset.deleteDocument}`,
        { method: "DELETE" },
      );
      toast("资料已删除");
      await loadWorkspacesAndKbs();
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#ask-form").addEventListener("submit", (event) => {
    event.preventDefault();
    askQuestion($("#question-input").value);
  });
  $("#question-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      askQuestion(event.currentTarget.value);
    }
  });
  $("#members-button").addEventListener("click", openMembers);
  // V1.3 修复：双击知识库名称重命名
  $("#kb-title").addEventListener("dblclick", startKbRename);
  $("#kb-title-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      saveKbRename();
    } else if (event.key === "Escape") {
      event.preventDefault();
      const input = event.currentTarget;
      input.value = state.selectedKb?.name || "";
      input.hidden = true;
      $("#kb-title").hidden = false;
    }
  });
  $("#kb-title-input").addEventListener("blur", () => saveKbRename());
  $("#incoming-invite-list").addEventListener("click", (event) => {
    const acceptBtn = event.target.closest("[data-accept-invite]");
    if (acceptBtn) {
      respondInvitation(acceptBtn.dataset.acceptInvite, true);
      return;
    }
    const declineBtn = event.target.closest("[data-decline-invite]");
    if (declineBtn) respondInvitation(declineBtn.dataset.declineInvite, false);
  });
  $("#sent-invite-list").addEventListener("click", (event) => {
    const revokeBtn = event.target.closest("[data-revoke-sent]");
    if (!revokeBtn) return;
    api(
      `/api/invitations/${encodeURIComponent(revokeBtn.dataset.revokeSent)}`,
      { method: "DELETE" },
    )
      .then(() => {
        toast("已撤销邀请");
        return loadInvitations();
      })
      .catch((err) => toast(err.message, true));
  });
  $("#admin-button").addEventListener("click", openAdminCenter);
  $$("[data-main-section]").forEach((button) => {
    button.addEventListener("click", () =>
      navigateMainSection(button.dataset.mainSection),
    );
  });
  $("#open-model-settings-page").addEventListener("click", openModelSettings);
  $("#open-model-settings-banner").addEventListener("click", openModelSettings);
  $("#model-settings-form").addEventListener("submit", saveModelSettings);
  $("#model-provider").addEventListener("change", applyModelPreset);
  $("#test-model-settings").addEventListener("click", testModelSettings);
  $("#model-config-form").addEventListener("submit", saveModelConfig);
  $("#quota-form").addEventListener("submit", saveWorkspaceQuota);
  $("#kb-access-button").addEventListener("click", openKnowledgeBaseAccess);
  $("#save-kb-access").addEventListener("click", saveKnowledgeBaseAccess);
  $("#new-conversation-button").addEventListener("click", () => {
    closeNotes();
    state.conversationId = null;
    resetChatView();
  });
  $("#conversation-list").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-conversation-id]");
    if (!button) return;
    await openConversation(button.dataset.conversationId);
  });
  $("#notes-back-button").addEventListener("click", closeNotes);
  $("#note-form").addEventListener("submit", saveNote);
  $("#notes-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-delete-note]");
    if (button) deleteNote(button.dataset.deleteNote);
  });
  $("#new-collab-page").addEventListener("click", () => {
    $("#collab-page-dialog").showModal();
    $("#collab-page-error").hidden = true;
  });
  $("#collab-page-form").addEventListener("submit", createCollabPage);
  $("#collab-page-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-collab-page]");
    if (button) connectCollabPage(button.dataset.collabPage);
  });
  $$("[data-collab-panel]").forEach((button) => {
    button.addEventListener("click", () => switchCollabPanel(button.dataset.collabPanel));
  });
  $("#collab-comment-form").addEventListener("submit", submitCollabComment);
  $("#collab-comment-list").addEventListener("click", (event) => {
    const replyButton = event.target.closest("[data-reply-comment]");
    if (replyButton) {
      startCollabReply(replyButton.dataset.replyComment);
      return;
    }
    const resolveButton = event.target.closest("[data-resolve-comment]");
    if (resolveButton) {
      const comment = state.collabComments.find(
        (item) => item.id === resolveButton.dataset.resolveComment,
      );
      resolveCollabComment(comment.id, !comment.resolved_at);
      return;
    }
    const deleteButton = event.target.closest("[data-delete-comment]");
    if (deleteButton) deleteCollabComment(deleteButton.dataset.deleteComment);
  });
  $("#cancel-collab-reply").addEventListener("click", cancelCollabReply);
  $("#save-collab-version").addEventListener("click", saveCollabVersion);
  $("#collab-version-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-restore-version]");
    if (button) restoreCollabVersion(button.dataset.restoreVersion);
  });
  $("#collab-knowledge-list").addEventListener("click", (event) => {
    const remove = event.target.closest("[data-remove-collab-knowledge]");
    if (remove) {
      removeCollabKnowledge(remove.dataset.removeCollabKnowledge);
      return;
    }
    const open = event.target.closest("[data-open-collab-knowledge]");
    if (open) openCollabKnowledge(open.dataset.openCollabKnowledge);
  });
  $("#collab-knowledge-sources").addEventListener("click", (event) => {
    const button = event.target.closest("[data-attach-source]");
    if (!button || !state.selectedKb) return;
    const [type, id] = button.dataset.attachSource.split(":", 2);
    attachKnowledgeToCollab({
      type,
      id,
      title: "",
      kb_id: state.selectedKb.id,
    });
  });
  $("#collab-knowledge-sources").addEventListener("dragstart", (event) => {
    const source = event.target.closest("[data-source-type]");
    if (!source || !state.selectedKb) return;
    const payload = JSON.stringify({
      type: source.dataset.sourceType,
      id: source.dataset.sourceId,
      title: source.dataset.sourceTitle,
      kb_id: state.selectedKb.id,
    });
    event.dataTransfer.setData("application/x-zhihui-knowledge", payload);
    event.dataTransfer.setData("text/plain", payload);
    event.dataTransfer.effectAllowed = "copy";
  });
  const collabEditorCard = $("#collab-editor-card");
  collabEditorCard.addEventListener("dragover", (event) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    collabEditorCard.classList.add("is-drop-target");
  });
  collabEditorCard.addEventListener("dragleave", () => {
    collabEditorCard.classList.remove("is-drop-target");
  });
  collabEditorCard.addEventListener("drop", (event) => {
    collabEditorCard.classList.remove("is-drop-target");
    const raw =
      event.dataTransfer.getData("application/x-zhihui-knowledge") ||
      event.dataTransfer.getData("text/plain");
    if (!raw) return;
    event.preventDefault();
    try {
      attachKnowledgeToCollab(JSON.parse(raw));
    } catch {
      toast("无法识别拖入的知识资料", true);
    }
  });
  $("#invite-form").addEventListener("submit", inviteMember);
  $("#member-list").addEventListener("change", async (event) => {
    const select = event.target.closest("[data-member-role]");
    if (!select) return;
    try {
      await api(
        `/api/workspaces/${state.selectedWorkspace.id}/members/${select.dataset.memberRole}`,
        {
          method: "PATCH",
          body: JSON.stringify({ role: select.value }),
        },
      );
      toast("成员角色已更新");
      await openMembers();
    } catch (error) {
      toast(error.message, true);
      await openMembers();
    }
  });
  $("#member-list").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-remove-member]");
    if (!button || !window.confirm("确定将该成员移出团队工作区吗？")) return;
    try {
      await api(
        `/api/workspaces/${state.selectedWorkspace.id}/members/${button.dataset.removeMember}`,
        { method: "DELETE" },
      );
      toast("成员已移除");
      await openMembers();
      await loadWorkspacesAndKbs();
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#pending-invite-list").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-revoke-invite]");
    if (!button || !window.confirm("确定撤销这条团队邀请吗？")) return;
    try {
      await api(
        `/api/workspaces/${state.selectedWorkspace.id}/invitations/${button.dataset.revokeInvite}`,
        { method: "DELETE" },
      );
      toast("邀请已撤销");
      await openMembers();
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#toggle-chat-expand")?.addEventListener("click", () => toggleChatExpanded(true));
  $("#qa-float-collapse")?.addEventListener("click", () => toggleChatExpanded(false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && document.body.classList.contains("chat-expanded")) {
      toggleChatExpanded(false);
    }
  });
  $("#chat-messages").addEventListener("click", (event) => {
    const prompt = event.target.closest(".prompt-suggestions button");
    if (prompt) {
      askQuestion(prompt.dataset.question);
      return;
    }
    const button = event.target.closest(".citation-button");
    if (button) {
      openCitation(button);
      return;
    }
    // V1.3 修复：回答正文中的引用标记可点击，跳到对应引用原文
    const inlineCite = event.target.closest("[data-inline-cite]");
    if (inlineCite) {
      const num = Number(inlineCite.dataset.inlineCite);
      const container = inlineCite.closest(".message");
      const citeButtons = container ? $$(".citation-button", container) : [];
      // 优先按引用 id（S{n}）精确匹配；兼容底部编号带/不带 S 前缀
      let target = citeButtons.find(
        (b) => b.querySelector(".citation-index")?.textContent.trim().replace(/^S/i, "") === String(num),
      );
      // 兜底：按正文标记在同类标记中的序号，对应底部引用顺序
      if (!target && citeButtons.length) {
        const allMarks = container
          ? $$("[data-inline-cite]", container)
          : [];
        const pos = allMarks.indexOf(inlineCite);
        if (pos >= 0 && pos < citeButtons.length) target = citeButtons[pos];
      }
      if (target) {
        openCitation(target);
      } else {
        toast("未找到对应的引用原文", true);
      }
      return;
    }
    const noteButton = event.target.closest("[data-note-message-id]");
    if (noteButton) openNoteDialog(noteButton.dataset.noteMessageId);
    const feedbackBtn = event.target.closest("[data-feedback-message]");
    if (feedbackBtn) {
      const messageId = feedbackBtn.dataset.feedbackMessage;
      if (feedbackBtn.dataset.feedbackRating === "down") {
        openFeedbackDialog(messageId);
      } else {
        submitUpFeedback(messageId);
      }
      feedbackBtn.closest(".feedback-bar")?.querySelectorAll(".feedback-btn").forEach((b) => b.classList.add("voted"));
      return;
    }
    const regenBtn = event.target.closest("[data-regenerate-message]");
    if (regenBtn) {
      recordQaEvent(regenBtn.dataset.regenerateMessage, "regenerate");
      const question = state.lastQuestion || $("#question-input").value.trim();
      if (question) askQuestion(question);
    }
  });
  $("#open-source-link").addEventListener("click", (event) => {
    event.preventDefault();
    openDocument(event.currentTarget.dataset.documentId);
  });
  $("#download-source-link").addEventListener("click", (event) => {
    event.preventDefault();
    openDocument(event.currentTarget.dataset.documentId, true);
  });
  $("#topic-dialog-documents").addEventListener("click", (event) => {
    const link = event.target.closest(".document-open-link");
    if (!link) return;
    event.preventDefault();
    openDocument(link.dataset.documentId);
  });
  $$("[data-close-dialog]").forEach((button) => {
    button.addEventListener("click", () => $(`#${button.dataset.closeDialog}`).close());
  });
  $$(".modal").forEach((dialog) => {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  });
  $("#sidebar-toggle").addEventListener("click", () => document.body.classList.toggle("sidebar-open"));
}

bindEvents();
loadInitialData().catch((error) => toast(error.message, true));
