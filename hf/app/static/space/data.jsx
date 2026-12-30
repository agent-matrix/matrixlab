/* ============================================================
   data.jsx — catalog data + CLI response engine
   Exports to window.
   ============================================================ */

const TOOLS = [
  { id: "retell-ai", initials: "RA", name: "Retell AI", type: "Voice Agent",
    description: "Deploy real-time conversational AI agents for calls, support, and workflow automation.",
    installs: "1.6K", rating: "3.5", updated: "2 days ago", verified: true, kind: "Tool",
    tags: ["voice", "agent", "support", "calls", "automation"] },
  { id: "openai-image", initials: "OA", name: "OpenAI Image", type: "Creative AI",
    description: "Generate, edit, and transform product visuals directly inside agent workflows.",
    installs: "8.9K", rating: "4.8", updated: "Today", verified: true, kind: "Tool",
    tags: ["image", "creative", "generation", "workflow", "visuals"] },
  { id: "microsoft-office", initials: "MS", name: "Microsoft Office", type: "Productivity",
    description: "Connect docs, spreadsheets, email, and team knowledge to AI-powered automations.",
    installs: "12K", rating: "4.6", updated: "1 week ago", verified: true, kind: "MCP Server",
    tags: ["docs", "spreadsheets", "email", "team", "productivity"] },
  { id: "talentlms", initials: "TL", name: "TalentLMS", type: "Learning Ops",
    description: "Automate employee onboarding, learning paths, compliance checks, and reporting.",
    installs: "940", rating: "4.2", updated: "4 days ago", verified: false, kind: "Agent",
    tags: ["learning", "onboarding", "compliance", "training", "ops"] },
];

const SEARCH_RESULTS = [
  { initials: "GW", name: "Github Webhook MCP", kind: "Tool", installs: "1.8K", rating: "3.5",
    status: "Recently updated", verified: false, version: "1.4.0",
    description: "Trigger agents, sync commits, and route webhook events through MCP workflows." },
  { initials: "GI", name: "GitHub Inside Claude Code", kind: "Tool", installs: "1.3K", rating: "3.5",
    status: "Recently updated", verified: false, version: "0.9.1",
    description: "Repository context, pull request review, and coding actions from an agent workspace." },
  { initials: "GS", name: "GitHub Semantic Search", kind: "MCP Server", installs: "3K", rating: "4.1",
    status: "Recently updated", verified: true, version: "2.0.3",
    description: "Ask questions across issues, code, discussions, and repository history." },
  { initials: "GA", name: "GitHub Actions Agent", kind: "Agent", installs: "2.7K", rating: "4.4",
    status: "Verified build", verified: true, version: "1.1.0",
    description: "Debug CI failures, suggest workflow patches, and open remediation pull requests." },
  { initials: "GP", name: "GitHub Pull Request Copilot", kind: "Agent", installs: "2.2K", rating: "4.3",
    status: "Verified build", verified: true, version: "3.2.1",
    description: "Summarize, test, and prepare pull requests for high-signal review." },
  { initials: "GV", name: "GitHub Vulnerability Watch", kind: "Tool", installs: "1.5K", rating: "4.2",
    status: "Verified build", verified: true, version: "0.7.4",
    description: "Scan repo advisories and dependency activity before risky releases ship." },
  { initials: "GD", name: "GitHub Docs Publisher", kind: "MCP Server", installs: "980", rating: "3.9",
    status: "Recently updated", verified: false, version: "1.0.0",
    description: "Publish repository docs into internal knowledge bases and public sites." },
  { initials: "GR", name: "GitHub Release Orchestrator", kind: "Agent", installs: "1.1K", rating: "4.0",
    status: "Verified build", verified: true, version: "2.3.0",
    description: "Cut releases, generate changelogs, and coordinate multi-repo deploy gates." },
];

const CATEGORIES = [
  { icon: "Database", label: "Data", text: "Databases, warehouses, vectors" },
  { icon: "Code", label: "Developer Tools", text: "Git, CI, code intelligence" },
  { icon: "Message", label: "Communication", text: "Slack, email, voice, support" },
  { icon: "FileText", label: "Files", text: "Docs, drives, parsing, OCR" },
  { icon: "Brain", label: "AI & RAG", text: "Embeddings, retrieval, memory" },
  { icon: "Globe", label: "Web & Browsing", text: "Browsing, search, extraction" },
];

const RETELL_FEATURES = [
  { title: "Voice agent operations", icon: "Radio",
    text: "Create, test, and manage phone-call agents from one focused interface." },
  { title: "LLM + voice discovery", icon: "Layers",
    text: "Inspect voices, model layers, latency posture, and handoff readiness." },
  { title: "Secure install path", icon: "Shield",
    text: "Copy commands or launch the Matrix Protocol Helper with clear feedback." },
];

const INSTALL_COMMAND =
  "matrix install tool.io-github-mindstone-mcp-server-retell-ai.5425b3de29@0.2.2 --alias retell-ai";

function scoreTool(tool, query) {
  const normalized = query.trim().toLowerCase();
  if (!normalized) return 100 + (tool.verified ? 10 : 0) + Number(tool.rating);
  const tokens = normalized.split(" ").filter(Boolean);
  const haystack = `${tool.name} ${tool.type} ${tool.description} ${tool.tags.join(" ")}`.toLowerCase();
  return (
    tokens.reduce((score, token) => {
      if (tool.name.toLowerCase().includes(token)) return score + 30;
      if (tool.type.toLowerCase().includes(token)) return score + 20;
      if (tool.tags.some((tag) => tag.includes(token))) return score + 15;
      if (haystack.includes(token)) return score + 8;
      return score;
    }, 0) + (tool.verified ? 10 : 0) + Number(tool.rating)
  );
}

const CLI_COMMANDS = ["version", "install", "run", "do", "mcp", "ps", "logs", "stop", "uninstall",
  "connection", "show", "doctor"];
const HUB_BASE = "https://api.matrixhub.io";

// Real CLI/SDK versions, injected by the console after GET /api/version (deps
// are unpinned -> always the latest installed). Until that resolves we show a
// neutral "latest" placeholder rather than a hard-coded version number.
const MX_FALLBACK = { cli: "latest", sdk: "latest", py: "3.11+" };
function mxVersions() {
  try {
    const v = (typeof window !== "undefined" && window.__MATRIX_VERSIONS__) || {};
    return {
      cli: v.matrix_cli || MX_FALLBACK.cli,
      sdk: v.matrix_sdk || MX_FALLBACK.sdk,
      py: v.python || MX_FALLBACK.py,
    };
  } catch (e) {
    return { cli: MX_FALLBACK.cli, sdk: MX_FALLBACK.sdk, py: MX_FALLBACK.py };
  }
}

function kindSlug(kind) { return (kind || "tool").toLowerCase().replace(/\s+/g, "_"); }
function rnd(min, max) { return Math.floor(min + Math.random() * (max - min)); }

/* ---- Real Hub catalog access (browser fetch; mirrors `matrix search`) -------------
   The console talks to the live Hub so results are REAL, never canned. The Hub
   serves `access-control-allow-origin: *`, so a cross-origin fetch from the HF
   Space works. `catalogSearch` returns the raw items; `renderSearch` formats them
   into terminal lines the same way the real CLI does (full id + summary, a result
   count, and an install tip seeded with the first real id). */
async function catalogSearch(query, opts) {
  opts = opts || {};
  const params = new URLSearchParams();
  if (query) params.set("q", query);
  if (opts.type) params.set("type", String(opts.type));
  params.set("limit", String(opts.limit || 8));
  const url = `${HUB_BASE}/catalog?${params.toString()}`;
  const r = await fetch(url, { headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error(`hub ${r.status}`);
  const d = await r.json();
  const items = Array.isArray(d.items) ? d.items : (Array.isArray(d.results) ? d.results : []);
  const total = Number(d.total != null ? d.total : items.length);
  return { items, total };
}

function renderSearch(query, type, items, total) {
  if (!items.length) {
    return { tone: "warn", lines: [
      `no results for "${query}"${type ? " --type " + type : ""}.`,
      "try a broader query, e.g. matrix search github",
    ] };
  }
  const lines = items.map((it) => {
    const id = String(it.id || "?");
    const label = String(it.summary || it.name || it.type || "").replace(/\s+/g, " ").trim();
    return label ? `${id}  ${label.slice(0, 80)}` : id;
  });
  lines.push(`» ${total} result${total === 1 ? "" : "s"}.`);
  lines.push(`! Tip: on your own computer: matrix install ${items[0].id}`);
  return { tone: "ok", lines };
}

function parseCmd(raw) {
  let toks = (raw.trim().replace(/^\//, "").match(/"[^"]*"|'[^']*'|\S+/g) || [])
    .map((t) => t.replace(/^["']|["']$/g, ""));
  if (toks[0] === "matrix") toks.shift();
  const flags = {}, pos = [];
  for (let i = 0; i < toks.length; i++) {
    const t = toks[i];
    if (t.startsWith("--")) {
      const k = t.slice(2), next = toks[i + 1];
      if (next && !next.startsWith("-")) { flags[k] = next; i++; } else flags[k] = true;
    } else if (t.startsWith("-")) { flags[t.slice(1)] = true; }
    else pos.push(t);
  }
  return { cmd: (pos[0] || "").toLowerCase(), pos, flags };
}

function chatReply(q) {
  const lower = q.toLowerCase();
  const lines = ["matrix · assistant"];
  if (/(hi|hello|hey|yo)\b/.test(lower) && q.length < 16) {
    lines.push("Hey — I'm your guide to the MatrixHub catalog. Ask about agents, tools, or MCP servers,");
    lines.push("or describe what you want to build and I'll point you to the right systems + commands.");
  } else if (/voice|call|phone|support/.test(lower)) {
    lines.push("Let's see what the catalog has for voice:");
    lines.push("  matrix search voice");
  } else if (/image|visual|picture|photo|design/.test(lower)) {
    lines.push("Let's see what the catalog has for images:");
    lines.push("  matrix search image");
  } else if (/doc|office|spreadsheet|email|excel|word/.test(lower)) {
    lines.push("Let's see what the catalog has for documents and email:");
    lines.push("  matrix search office --type mcp_server");
  } else if (/install|deploy|set ?up|run|start/.test(lower)) {
    lines.push("The core loop is discover → install → run:");
    lines.push('  matrix install "Microsoft Learn MCP" --alias learn');
    lines.push('  matrix run learn   ·   matrix do learn "What is Azure Functions?"');
  } else if (/mcp|protocol|server|sse/.test(lower)) {
    lines.push("MCP servers give AI assistants tools. MatrixHub is the registry — the pip of agents & MCP servers.");
    lines.push("  matrix search <topic> --type mcp_server   ·   matrix mcp test");
  } else if (/what|how|explain|who|why|matrix|hub|use|do you/.test(lower)) {
    lines.push("MatrixHub is a marketplace for AI agents, tools, and MCP servers — discover, install,");
    lines.push("and run them in seconds. Tell me your goal, or run: matrix search <topic>.");
  } else {
    lines.push("I can help you discover and run AI infrastructure. Describe the goal, or search the catalog:");
    lines.push("  matrix search \"" + q.slice(0, 32) + "\"");
  }
  lines.push("(plain text chats with the Matrix · type matrix help for commands)");
  return { tone: "ok", lines };
}

function responseFor(raw) {
  const input = raw.trim();
  if (!input) return null;
  const p = parseCmd(input);
  const cmd = p.cmd;

  if (["help", "--help", "-h", "?"].includes(cmd) || input === "/help") {
    return { tone: "sys", lines: [
      "MATRIX CLI — these commands really run",
      "  matrix search <query> [--type agent|tool|mcp_server]   discover the catalog",
      '  matrix install "Microsoft Learn MCP" --alias learn     add an approved server',
      "  matrix run learn                                       connect it",
      '  matrix do learn "What is Azure Functions?"             ask it a question',
      "  matrix mcp probe --alias learn                         list its tools",
      "  matrix mcp call <tool> --alias learn --args '{…}'      call a tool",
      "  matrix mcp test [name]                                 start a reference server",
      "  matrix ps   ·   matrix logs learn   ·   matrix stop learn   ·   matrix uninstall learn",
      "  matrix show <id>   ·   matrix connection   ·   matrix version   ·   clear",
      "For safety, only approved servers can be installed here. On your own computer you",
      'can install any of them: pipx install "matrix-cli[mcp]"',
      "Your session is private and is deleted after 10 minutes.",
    ] };
  }

  if (cmd === "game" || cmd === "play") {
    return { tone: "ok", action: "game", lines: [
      "decrypting hidden module … white_rabbit.sys",
      "access granted — follow the white rabbit ↴",
    ] };
  }

  if (cmd === "search") {
    const type = typeof p.flags.type === "string" ? p.flags.type.toLowerCase() : null;
    const limit = p.flags.limit ? Number(p.flags.limit) : 8;
    const query = p.pos.slice(1).join(" ");
    // Real catalog search — resolved asynchronously by the console against the
    // live Hub API (window.catalogSearch / window.renderSearch). No mock data.
    return { action: "search", query, type, limit };
  }

  if (cmd === "sandbox" || (cmd === "mcp" && (p.pos[1] || "").toLowerCase() === "test")) {
    // Trial an MCP server in the hosted MatrixLab sandbox. The console
    // turns this marker into a REAL /mcp/* session when sandbox mode is on.
    const entity = cmd === "sandbox" ? p.pos[1] : p.pos[2];
    return {
      tone: "matrix",
      action: "sandbox",
      entity: entity || null,
      lines: [`requesting hosted sandbox for ${entity || "the reference MCP server"} …`],
    };
  }

  // Everything else runs in the real CLI on the server (app/cli_session.py),
  // which decides what is allowed and answers with the CLI's own output.
  if (CLI_COMMANDS.includes(cmd) || p.flags.version) return { action: "cli", line: input.replace(/^\//, "") };

  const isCmdAttempt = /^\s*(matrix\b|\/)/i.test(input);
  if (isCmdAttempt) {
    return { tone: "warn", lines: [
      `unknown command: ${p.cmd || input}`,
      "type matrix help for the command reference,",
      "or just ask in plain English — e.g. “which server is best for voice?”",
    ] };
  }
  return chatReply(input);
}

Object.assign(window, {
  TOOLS, SEARCH_RESULTS, CATEGORIES, RETELL_FEATURES, INSTALL_COMMAND,
  scoreTool, responseFor, catalogSearch, renderSearch, mxVersions,
});
