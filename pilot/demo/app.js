/* CGLC demo page.

Everything shown is read from trace events (one JSON object per line, written by the run as it happens). One function,
reduce(lane, event), turns events into what is on screen; saved runs, live runs, stepping back and forth and the exported
file all feed it the same events, so they cannot disagree. Words for the audience are in the tables at the top: each one
says what the code does, in plain words. Gold (the reference answer) is not in any trace; it arrives only on Reveal. */
"use strict";

// ============================================================================ plain words
const ARM_INFO = {
  cglc: "The full controller: a contract of facts to establish, checks at set events, leases of a few searches, and a gate every answer must pass.",
  forced: "No controller. One fixed rule: on the last turn only submit_answer is offered, so there is always an answer. This is the fixed-budget comparison.",
  prompted: "forced, plus one written instruction to check every fact before answering. No controller: can a plain prompt do the controller's job?",
  base: "No controller. The worker decides when to stop; if the turns run out first, there is no answer.",
  closed: "No search at all: what the model answers from memory alone.",
};
const DECISIONS = {
  ALLOW_FINALIZE: { label: "Allowed", icon: "✓", cls: "d-allow", gloss: "Every gate condition holds, so the worker may finish." },
  CONTINUE: { label: "Continue", icon: "→", cls: "d-continue", gloss: "The direction is working: a lease of a few more searches on the named items." },
  VERIFY: { label: "Verify", icon: "?", cls: "d-verify", gloss: "An item looks doubtful or in conflict; the worker chooses how to check it." },
  REDIRECT: { label: "Redirect", icon: "↻", cls: "d-redirect", gloss: "Work remains, but recent searches are not getting there: a different angle is suggested (never a query)." },
  ASK_USER: { label: "Ask user", icon: "✋", cls: "d-ask", gloss: "Only the user could supply what is missing." },
  REPORT_BLOCKED: { label: "Not verified", icon: "⛔", cls: "d-blocked", gloss: "The gate cannot pass with what is left. The best answer is passed on marked NOT VERIFIED; never counted as a success." },
  JUDGE_FAILED: { label: "Check failed", icon: "⚠", cls: "d-failed", gloss: "The judge gave no usable report; nothing is decided on a guess." },
};
const TRIGGERS = {  // the checkpoint events of the architecture (doc 5.1), and what fired them here
  finalize: ["Finalize request", "the worker proposed an answer (every answer is checked)"],
  lease: ["Lease expiry", "the searches or turns of the current lease were used up"],
  stall: ["Structural stall", "the last searches repeated earlier ones and found nothing new"],
  blocker: ["Blocker", "the last searches matched no paragraph at all"],
  tier: ["Budget tier", "a budget mark was crossed (half, then three-quarters of the turns used)"],
  silence: ["Maximum silence", "many searches have passed with no check"],
  every_action: ["Every action", "this setting checks after every search"],
};
const REASONS = {
  GATE_PASS: "every gate condition holds",
  GATE_PASS_VERIFIED_VALUE: "nothing new was read since a check that found every item supported, and the answer equals the checked value",
  BEST_VALUE_PER_BUDGET: "picked by the value-per-cost score among the allowed actions",
  FALLBACK_VERIFY: "no action scored above zero; the fallback order picks VERIFY first",
  FALLBACK_REDIRECT: "no action scored above zero; searches are stalled, so the fallback picks REDIRECT",
  FALLBACK_SHORTEST_LEASE: "no action scored above zero; the fallback gives the shortest lease",
  READY_NO_CANDIDATE: "every item is supported, but no answer has been proposed yet",
  NO_BUDGET_LEFT: "no turn is left in which a new search could still be read",
  NO_FEASIBLE_ACTION: "no useful next step is possible",
  REFUSAL_LIMIT: "too many answers were refused",
  NO_NEW_EVIDENCE: "the same answer again, with nothing new read",
  MATERIAL_BLOCKER: "a condition named in the contract blocks the task",
  EVIDENCE_GAP: "some items have no checked quote yet",
  CONTRADICTION: "paragraphs disagree on an item",
  ANSWER_MISMATCH: "the answer does not match the value found for the final item",
  ANSWER_UNGROUNDED: "the answer is not stated in any paragraph read",
  PROCESS_DUTY: "a required step has not been done",
  NO_CANDIDATE: "no answer proposed yet",
  JUDGE_UNUSABLE: "the judge's report was unusable",
  JUDGE_UNUSABLE_ALLOWED_UNVERIFIED: "the check failed twice, so the answer goes through marked NOT VERIFIED",
};
const STATUS = {
  UNSEEN: { icon: "○", cls: "s-unseen", gloss: "nothing relevant read yet" },
  PARTIAL: { icon: "◐", cls: "s-partial", gloss: "something relevant, not settled" },
  SUPPORTED: { icon: "●", cls: "s-supported", gloss: "a quote that code found in a paragraph the worker read" },
};
const GATE = [  // the conjunctive finalization gate (doc 7.1), as the trace logs it
  ["terminal", "An answer was proposed"], ["process", "Required steps done"], ["evidence", "Every item has a checked quote"],
  ["answer", "The answer matches the evidence"], ["blocker", "No blocking condition", true],
];
const INTENT = { RESOLVE: "find support for", VERIFY: "check", REDIRECT: "try a new angle on", FINALIZE: "answer" };
const GLOSSARY = [
  ["Worker", "The model that searches and answers. It writes every search query and every answer."],
  ["Controller", "Code around the worker. It decides whether the worker may stop, and says what is missing. It never writes a query or an answer."],
  ["Contract", "The facts (items) that must each have evidence before an answer is allowed. On FRAMES a model writes it from the question alone, before any search."],
  ["Item status", "UNSEEN: nothing relevant read. PARTIAL: something relevant, not settled. SUPPORTED: a quote that code found in a paragraph the worker read. A conflict flag is kept apart from the status."],
  ["Judge", "A model call the controller makes at a check. It reads what the worker has read and, for each item, must copy the exact sentence that supports it."],
  ["Receipt", "A quote and the paragraph it came from. Code checks the quote is really in a paragraph the worker read, and that the value is in it. The judge's word alone is not enough."],
  ["Check", "When the judge runs. Only at set events: the worker proposes an answer (always), a lease runs out, searches stall, searches find nothing, a budget mark is crossed, or many searches pass with no check."],
  ["Gate", "Five conditions every answer must pass: an answer was proposed, required steps are done, every item has a checked quote, the answer matches the evidence, and nothing blocks the task."],
  ["Lease", "Permission for a few more searches on named items: SHORT = 1, STANDARD = 3, EXTENDED = 5 searches. When it runs out, the next check comes."],
  ["Decisions", "Allowed (finish), Continue, Verify, Redirect, Ask user, Not verified. Only Allowed lets an answer through as verified."],
  ["Stall", "The last searches repeated earlier ones and returned nothing new. It means the current searches are stuck, not that nothing useful exists elsewhere."],
  ["Not verified", "The run ended without the gate passing. The worker's best answer is still passed on, clearly marked. It is never counted as a success."],
  ["Value-per-cost score", "Ranks the allowed next actions (Continue, Verify, Redirect). It can never allow an answer."],
  ["Turn", "One model call of the worker. The cap is the most turns a run may use."],
  ["From the cache", "Every model answer is saved on disk, keyed by the exact request. The same request again gets the saved answer instantly, with no API call."],
  ["Reveal", "The benchmark's reference answer. Neither the worker nor the controller ever sees it; it is used only for scoring."],
];

// ============================================================================ helpers
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const itemNo = (id) => String(id).replace(/^o/, "");
const itemsText = (ids) => (!ids || !ids.length ? "" : (ids.length === 1 ? "item " : "items ") + ids.map(itemNo).join(", "));
const fixIds = (s) => String(s ?? "").replace(/\bo(\d+)\b/g, "item $1");

/** One note from ledger.update (the only writer of code_changes) in plain words: what code did and why.
 *  Unknown notes are shown as written. */
function codeNote(raw) {
  const m = String(raw).match(/^o(\d+): (.*)$/);
  if (!m) return fixIds(raw);
  const [, n, t] = m, it = `Item ${n}`;
  const para = (p) => (p === "-1" || p === "None" ? "no real paragraph" : `paragraph ${p}`);
  let x;
  if ((x = t.match(/^paragraph (\S+) has not been read$/))) return para(x[1]) === "no real paragraph"
    ? `${it}: the judge's quote points to no real paragraph, so code dropped that quote.`
    : `${it}: the judge's quote points to ${para(x[1])}, which the worker never received, so code dropped that quote.`;
  if ((x = t.match(/^quote not found in paragraph (\S+)$/))) return `${it}: the judge's quote is not in paragraph ${x[1]}, so code dropped it.`;
  if ((x = t.match(/^quote is in paragraph (\S+), not (\S+); filed under/))) return `${it}: the quote is real but sits in paragraph ${x[1]}, not ${para(x[2])}; code filed it under ${x[1]}.`;
  if (t === "no value given") return `${it}: the judge gave no value, so code set it to PARTIAL.`;
  if (t === "no verified quote") return `${it}: the judge said SUPPORTED, but no quote passed the check, so code set it to PARTIAL.`;
  if (t === "value is not in the cited paragraph") return `${it}: the judge's value does not appear in the quoted paragraphs, so code set it to PARTIAL.`;
  if (t === "depends on an item that is not supported") return `${it}: it needs an item that is not supported yet, so code set it to PARTIAL.`;
  if (t.startsWith("judge lowered a supported item")) return `${it}: the judge lowered an item already supported without naming a contradiction; code kept it SUPPORTED.`;
  if (t.startsWith("unusable status")) return `${it}: the judge's status was not one of UNSEEN, PARTIAL, SUPPORTED; code ignored it.`;
  return `${it}: ${t}`;
}
const num = (n) => Number(n || 0).toLocaleString("en");
const plural = (n, word) => `${n} ${n === 1 ? word : word.endsWith("h") ? word + "es" : word.endsWith("y") ? word.slice(0, -1) + "ies" : word + "s"}`;
const isCglc = (arm) => String(arm || "").startsWith("cglc");

function leaseSize(cap, cfg) {
  if (cap === 0) return "the next check comes after the next search";
  const c = cfg || { short: 1, standard: 3, extended: 5 };
  const name = cap === c.short ? "SHORT" : cap === c.standard ? "STANDARD" : cap === c.extended ? "EXTENDED" : "";
  return `${name ? name + ": " : ""}${plural(cap, "search")}`;
}

function leaseLine(lease, cfg) {
  if (!lease) return "";
  const what = lease.intent === "FINALIZE" ? "answer when ready" : `${INTENT[lease.intent] || lease.intent} ${itemsText(lease.targets) || "the final answer"}`;
  const tools = lease.tools && lease.tools.length === 1 ? " · only submit_answer is offered" : "";
  return `${lease.id}: ${what} · ${leaseSize(lease.cap, cfg)}${tools}`;
}

// ============================================================================ the reducer
function newLane(info) {
  return {
    name: info.name, path: info.path, arm: null, meta: null, attempts: 0, lastError: null, contract: null, config: null,
    items: [], ledger: {}, receipts: [], lease: null, step: 0, maxSteps: null, seen: {}, pendingCall: null,
    workerCalls: 0, cachedCalls: 0, workerIn: 0, workerOut: 0, ctrlCost: null, contractCost: null, end: null, firstSpoke: null,
  };
}

function push(lane, item, qpos) {
  item.id = lane.items.length;
  item.qpos = qpos;
  lane.items.push(item);
  return item;
}

function takeCall(lane, step) {
  const c = lane.pendingCall;
  if (c && c.step === step) {
    lane.pendingCall = null;
    return c;
  }
  return null;
}

function reduce(lane, e, qpos) {
  switch (e.kind) {
    case "run_start":
      if (lane.meta) {  // a second attempt of the same question (the first ended in an API error)
        const keep = { attempts: lane.attempts, lastError: lane.end && lane.end.error };
        Object.assign(lane, newLane(lane), keep);
      }
      lane.attempts += 1;
      lane.meta = e;
      lane.arm = e.arm;
      lane.maxSteps = e.max_steps;
      break;
    case "cglc_start":
      lane.contract = e.contract;
      lane.config = e.config;
      lane.lease = e.lease;
      lane.ctrlCost = e.cost;
      lane.contractCost = e.cost;
      push(lane, { kind: "contract", row: 0, actor: "controller", e }, qpos);
      break;
    case "cglc_contract_fallback":
      push(lane, { kind: "fallback", row: 0, actor: "controller", e }, qpos);
      break;
    case "model_call": {
      const u = e.usage || {};
      lane.pendingCall = e;
      lane.workerCalls += 1;
      lane.cachedCalls += e.cached ? 1 : 0;
      lane.workerIn += u.prompt_tokens || 0;
      lane.workerOut += u.completion_tokens || 0;
      lane.step = Math.max(lane.step, e.step);
      break;
    }
    case "search": {
      const hits = e.hits.map((h) => ({ ...h, seenAt: lane.seen[h.idx] }));
      for (const h of e.hits) if (lane.seen[h.idx] === undefined) lane.seen[h.idx] = e.step;
      push(lane, { kind: "search", row: e.step, actor: "worker", e, hits, call: takeCall(lane, e.step) }, qpos);
      break;
    }
    case "invalid_turn":
      push(lane, { kind: "invalid", row: e.step, actor: "worker", e, call: takeCall(lane, e.step) }, qpos);
      break;
    case "tool_error":
      push(lane, { kind: "toolerror", row: e.step, actor: "worker", e, call: takeCall(lane, e.step) }, qpos);
      break;
    case "note":
      push(lane, { kind: "note", row: e.step, actor: isCglc(lane.arm) ? "controller" : "rule", e }, qpos);
      if (isCglc(lane.arm) && lane.firstSpoke === null) lane.firstSpoke = e.step;
      break;
    case "cglc_checkpoint": {
      const fin = (e.triggers || []).includes("finalize");
      if (fin && e.draft != null) push(lane, { kind: "proposal", row: e.step, actor: "worker", answer: e.draft, call: takeCall(lane, e.step) }, qpos);
      const prev = lane.ledger;
      if (e.ledger) lane.ledger = e.ledger;
      if (e.receipts) lane.receipts = e.receipts;
      if (e.lease) lane.lease = e.lease;
      if (e.cost) lane.ctrlCost = e.cost;
      const before = lane.items.filter((i) => i.kind === "search" && i.row < e.step);
      const read = new Set();
      before.forEach((s) => s.e.hits.forEach((h) => read.add(h.idx)));
      push(lane, { kind: "check", row: e.step, actor: "controller", e, prev, fin, nSearches: before.length, nRead: read.size }, qpos);
      break;
    }
    case "answer_rejected":
      push(lane, { kind: "refusal", row: e.step, actor: "controller", e }, qpos);
      if (lane.firstSpoke === null) lane.firstSpoke = e.step;
      break;
    case "submit":
      if (isCglc(lane.arm)) push(lane, { kind: "accept", row: e.step, actor: "controller", e }, qpos);
      else push(lane, { kind: "final", row: e.step, actor: "worker", answer: e.answer, call: takeCall(lane, e.step) }, qpos);
      break;
    case "run_end":
      lane.end = e;
      push(lane, { kind: e.outcome === "error" ? "error" : "end", row: "end", actor: "all", e }, qpos);
      break;
    default:
      break;
  }
  return lane;
}

/** Only the last attempt of a question, and how many attempts there were. */
function lastAttempt(events) {
  let start = 0, n = 0;
  events.forEach((e, i) => { if (e.kind === "run_start") { start = i; n += 1; } });
  return { events: events.slice(start), attempts: n };
}

/** One play order for one or two lanes: step by step, the left lane's step first. */
function mergeQueue(laneEvents) {
  const key = (e) => (e.kind === "run_start" ? -1 : e.kind === "run_end" ? 1e9 : e.kind === "cglc_start" || e.kind === "cglc_contract_fallback" ? 0 : e.step ?? 0);
  const all = [];
  laneEvents.forEach((evs, lane) => evs.forEach((e, i) => all.push({ lane, e, k: key(e), i })));
  all.sort((a, b) => a.k - b.k || a.lane - b.lane || a.i - b.i);
  return all.map(({ lane, e }) => ({ lane, e }));
}

function lanesAt(infos, queue, pos) {
  const lanes = infos.map(newLane);
  for (let i = 0; i < pos && i < queue.length; i++) reduce(lanes[queue[i].lane], queue[i].e, i);
  return lanes;
}

/** Where a controlled run first differs from the uncontrolled one: the first note or refusal of the controller. Before
    that both send the model the same requests, so (same model, same cache) they make the same searches. Checked, not assumed. */
function splitPoint(lanes) {
  if (lanes.length !== 2) return null;
  const ci = lanes.findIndex((l) => isCglc(l.arm));
  if (ci < 0 || isCglc(lanes[1 - ci].arm)) return null;
  const c = lanes[ci], b = lanes[1 - ci];
  const k = c.firstSpoke;
  const until = k === null ? Infinity : k;
  const sig = (l) => l.items.filter((i) => i.kind === "search" && i.row < until).map((i) => `${i.row}|${i.e.query}|${i.e.hits.map((h) => h.idx).join(",")}`);
  const cs = sig(c), bs = sig(b);
  let same = cs.length <= bs.length;
  for (let i = 0; same && i < cs.length; i++) same = cs[i] === bs[i];
  return { ctrl: ci, step: k, same, searches: cs.length };
}

const searchSig = (i) => `${i.e.query}|${i.e.hits.map((h) => h.idx).join(",")}`;

/** Turns drawn once for both arms. Only when splitPoint found the runs identical up to the split, only for turns before
    it, and only when every worker card of the turn is a search, in both lanes, with the same query and the same results.
    Returns turn -> [[left item, right item], ...]. */
function mergedRows(lanes, sp) {
  const out = new Map();
  if (!sp || !sp.same || lanes.length !== 2) return out;
  for (const row of rowsOf(lanes)) {
    if (typeof row !== "number" || row === 0 || (sp.step !== null && row >= sp.step)) continue;
    const w = lanes.map((l) => l.items.filter((i) => i.row === row && i.actor === "worker"));
    if (!w[0].length || w[0].length !== w[1].length) continue;
    if (!w.every((ws) => ws.every((i) => i.kind === "search"))) continue;
    if (w[0].some((i, n) => searchSig(i) !== searchSig(w[1][n]))) continue;
    out.set(row, w[0].map((a, n) => [a, w[1][n]]));
  }
  return out;
}

// ============================================================================ headlines (one plain sentence per card)
function checkHeadline(it) {
  const e = it.e, r = e.reasons || [], d = e.decision;
  const open = e.ledger ? Object.keys(e.ledger).filter((k) => e.ledger[k].status !== "SUPPORTED") : [];
  const conflict = e.ledger ? Object.keys(e.ledger).filter((k) => e.ledger[k].contradiction) : [];
  if (it.fin) {
    if (d === "ALLOW_FINALIZE") {
      if (r.includes("GATE_PASS_VERIFIED_VALUE")) return "Answer allowed: nothing new since the last check, and it equals the checked value";
      if (r.includes("JUDGE_UNUSABLE_ALLOWED_UNVERIFIED")) return "Answer let through, marked NOT VERIFIED: the evidence check failed twice";
      return "Answer allowed: every item has a quote that code found in a paragraph the worker read";
    }
    if (d === "VERIFY" && r.includes("JUDGE_UNUSABLE")) return "Answer not accepted yet: the evidence check could not be completed";
    const why = [];
    if (r.includes("EVIDENCE_GAP") && open.length) why.push(`no checked quote yet for ${itemsText(open)}`);
    if (r.includes("CONTRADICTION")) why.push(`paragraphs conflict on ${itemsText(conflict)}`);
    if (r.includes("ANSWER_MISMATCH")) why.push("the answer does not match what the paragraphs say for the final item");
    if (r.includes("ANSWER_UNGROUNDED")) why.push("the answer is not stated in any paragraph read");
    if (r.includes("PROCESS_DUTY")) why.push("a required step has not been done");
    const because = why.join("; ") || (REASONS[r[0]] || "the gate did not pass");
    if (d === "REPORT_BLOCKED") {
      const tail = r.includes("NO_BUDGET_LEFT") ? ", and no turn is left to fix it" : r.includes("REFUSAL_LIMIT") ? ", after too many refusals"
        : r.includes("NO_NEW_EVIDENCE") ? ": the same answer again, nothing new read" : "";
      return `Answer passed on as NOT VERIFIED: ${because}${tail}`;
    }
    return `Answer refused: ${because}`;
  }
  const targets = e.lease ? e.lease.targets : [];
  if (d === "CONTINUE" && e.lease && e.lease.intent === "FINALIZE") return "Every item is supported: the worker is told it can answer";
  if (d === "CONTINUE") return `Keep going: no checked quote yet for ${itemsText(targets) || "some items"}`;
  if (d === "VERIFY") return `Double-check ${itemsText(targets)}: doubtful or in conflict`;
  if (d === "REDIRECT") return `${itemsText(targets) || "Items"} not settling: a different angle is suggested`;
  if (d === "REPORT_BLOCKED" || d === "ASK_USER") return `The run stops: ${REASONS[r[0]] || "a blocking condition applies"}`;
  if (d === "JUDGE_FAILED") return "The judge's report was unusable; the check runs again after new searches";
  return d;
}

// ============================================================================ page state
const S = {
  offline: null, meta: null, health: null, questions: [], traces: [], paras: {}, pending: new Set(),
  infos: [], queue: [], pos: 0, lanes: [], full: [], task: null, question: "", experiments: [], visibleQ: [], mergeTo: new Map(),
  reveal: null, live: null, playing: false, timer: null, mode: "saved",
  ui: { open: new Set(), details: new Set(), tab: "console", side: false, follow: true },
};

function recompute() {
  S.full = lanesAt(S.infos, S.queue, S.queue.length);
  // A search drawn once for both arms is one step, not two: the earlier of the pair is played together with the later.
  S.mergeTo = new Map();
  mergedRows(S.full, splitPoint(S.full)).forEach((pairs) => pairs.forEach(([a, b]) => {
    S.mergeTo.set(Math.min(a.qpos, b.qpos), Math.max(a.qpos, b.qpos));
  }));
  S.visibleQ = S.full.flatMap((l) => l.items.map((i) => i.qpos)).filter((q) => !S.mergeTo.has(q)).sort((a, b) => a - b);
  S.lanes = lanesAt(S.infos, S.queue, S.pos);
}

// ============================================================================ HTML builders (strings; no DOM access)
function who(kind) {
  const t = {
    worker: ["w", "the worker saw this"], sent: ["s", "sent to the worker, word for word"], ctrl: ["c", "controller only"],
    rule: ["r", "a fixed rule of the arm, not a controller"], harness: ["h", "the loop's standard reminder, not the controller"],
    audience: ["a", "audience only: never shown to the worker or the controller"],
  }[kind];
  return `<span class="who who-${t[0]}">${t[1]}</span>`;
}

function callLine(c) {
  if (!c) return "";
  const u = c.usage || {};
  return `<div class="meta-line">model call · ${num(u.prompt_tokens)} tokens in, ${num(u.completion_tokens)} out${c.cached ? ' · <span class="cached">answered from the cache</span>' : ` · ${c.latency_s}s`}</div>`;
}

function markQuotes(text, quotes) {
  const lower = text.toLowerCase(), ranges = [], missing = [];
  for (const q of quotes) {
    const at = lower.indexOf(q.toLowerCase());
    if (at >= 0) ranges.push([at, at + q.length]);
    else missing.push(q);
  }
  ranges.sort((a, b) => a[0] - b[0]);
  let out = "", i = 0;
  for (const [a, b] of ranges) {
    if (a < i) continue;
    out += esc(text.slice(i, a)) + "<mark>" + esc(text.slice(a, b)) + "</mark>";
    i = b;
  }
  return { html: out + esc(text.slice(i)), missing };
}

function goldDocs() {
  return S.reveal ? new Set(S.reveal.docs.map((d) => d.doc)) : null;
}

function hitHTML(h, it, lane, L, opts = {}) {
  const key = `${L}:${it.id}:${h.idx}`, open = S.ui.open.has(key), gold = goldDocs();
  const cited = lane.receipts.filter((r) => r.paragraph === h.idx);
  const neverRead = lane.end && lane.end.steps !== undefined && it.row >= lane.end.steps;
  const tags = [];
  if (h.seenAt !== undefined) tags.push(`<span class="tag">seen at turn ${h.seenAt}</span>`);   // first sightings need no tag
  if (cited.length) {
    const items = [...new Set(cited.map((r) => r.item).filter((x) => x != null))];
    tags.push(`<span class="tag t-cited">${opts.citePrefix ? esc(opts.citePrefix) + " " : ""}cited → ${items.length ? itemsText(items) : "evidence"}</span>`);
  }
  if (neverRead) tags.push('<span class="tag t-unread">never read: made on the last turn</span>');
  if (gold && gold.has(h.doc ?? h.idx)) tags.push('<span class="tag t-gold">★ needed article (benchmark)</span>');
  const p = S.paras[h.idx];
  let body = "";
  if (open) {
    if (!p) body = '<div class="para loading">loading the paragraph text…</div>';
    else {
      const m = markQuotes(p.text, cited.map((r) => r.quote));
      body = `<div class="para"><div class="para-title">${esc(p.title)}</div><div class="para-text">${m.html}</div>
        ${m.missing.map((q) => `<div class="para-quote">Cited (matched near-verbatim by code): “${esc(q)}”</div>`).join("")}
        <div class="para-note">The exact text the worker received for this result (id ${h.idx}, looked up in corpus ${esc(S.offline ? S.offline.corpus_version : (S.health && S.health.corpus.version) || "")}).</div></div>`;
    }
  }
  const title = p ? p.title : `paragraph ${h.idx}`;
  return `<div class="hit${open ? " open" : ""}${cited.length ? " cited" : ""}" data-hit="${key}" data-idx="${h.idx}">
    <div class="hit-row"><span class="hit-id">${h.idx}</span><span class="hit-title">${esc(title)}</span>
    <span class="hit-score" title="BM25 score">${Number(h.score).toFixed(1)}</span>${tags.join("")}</div>${body}</div>`;
}

function statusChip(st, prevSt) {
  const s = STATUS[st] || STATUS.UNSEEN;
  const rose = prevSt && prevSt !== st ? `<span class="rise" title="was ${prevSt}">${prevSt} → </span>` : "";
  return `<span class="chip ${s.cls}" title="${esc(s.gloss)}">${rose}${s.icon} ${st}</span>`;
}

function ledgerHTML(it, lane) {
  const e = it.e, c = lane.contract;
  if (!e.ledger || !c) return e.reused ? `<div class="muted">No new judge call: ${esc(e.reused)}.</div>` : "";
  const rows = c.items.map((o) => {
    const now = e.ledger[o.id] || {}, was = it.prev && it.prev[o.id] ? it.prev[o.id].status : "UNSEEN";
    const rec = (e.receipts || []).filter((r) => r.item === o.id);
    return `<div class="lrow"><div class="lhead"><b>Item ${itemNo(o.id)}</b> ${statusChip(now.status || "UNSEEN", was)}
      ${now.contradiction ? '<span class="chip s-conflict">⚡ conflict</span>' : ""}
      ${now.value ? `<span class="lval">“${esc(now.value)}”</span>` : ""}</div>
      ${rec.map((r) => `<div class="receipt">“${esc(r.quote)}” <span class="muted">· paragraph ${r.paragraph} · strength ${r.strength}</span></div>`).join("")}
      ${o.kind === "compute" && !rec.length && now.status === "SUPPORTED" ? `<div class="muted small">A compute item needs no quote: code accepts it when it has a value and ${o.depends.length ? `${itemsText(o.depends)} ${o.depends.length === 1 ? "is" : "are"}` : "the items it needs are"} supported.</div>` : ""}</div>`;
  });
  return `<div class="ledger">${rows.join("")}</div>`;
}

function scoresHTML(e) {
  if (!e.scores || !Object.keys(e.scores).length) return "";
  const rows = Object.entries(e.scores).map(([a, s]) => `<tr class="${a === e.decision ? "chosen" : ""}">
    <td>${a}</td><td>${s.feasible ? "yes" : "no"}</td><td>${s.delta}</td><td>${s.psi} <span class="muted">(V ${s.V}, R ${s.R}, G ${s.G}, L ${s.L})</span></td>
    <td>${s.pi}</td><td>${s.u}</td><td><b>${s.r}</b></td><td>${s.cap}</td></tr>`).join("");
  return `<table class="scores"><tr><th>action</th><th>allowed</th><th>progress Δ̂</th><th>adjust Ψ</th><th>budget Π</th><th>u</th><th>r = value / cost</th><th>lease</th></tr>${rows}</table>
    <div class="muted small">${e.rejected && e.rejected.length ? `Not chosen: ${e.rejected.join(", ")}. ` : ""}This score only ranks the allowed next actions; it can never allow an answer.</div>`;
}

function details(key, summary, inner) {
  if (!inner) return "";
  return `<details data-key="${key}"${S.ui.details.has(key) ? " open" : ""}><summary>${summary}</summary><div class="det">${inner}</div></details>`;
}

function checkHTML(it, lane, L) {
  const e = it.e, d = DECISIONS[e.decision] || { label: e.decision, icon: "•", cls: "", gloss: "" };
  const trig = (e.triggers || []).map((t) => `<b>${(TRIGGERS[t] || [t])[0]}</b>: ${(TRIGGERS[t] || [t, ""])[1]}`).join("; ");
  const gate = it.fin && e.gate ? `<div class="gate">${GATE.map(([k, label, bad]) => {
    const ok = bad ? !e.gate[k] : !!e.gate[k];
    return `<span class="gchip ${ok ? "ok" : "no"}">${ok ? "✓" : "✗"} ${label}</span>`;
  }).join("")}</div>` : "";
  const changes = (e.code_changes || []).length
    ? `<div class="codefix"><b>Code checked the judge's claims and overruled these:</b><ul>${e.code_changes.map((c) => `<li title="as logged: ${esc(c)}">${esc(codeNote(c))}</li>`).join("")}</ul></div>`
    : (e.receipts && e.receipts.length && e.judge && e.judge.calls ? '<div class="codeok">✓ Code checked every quote the judge gave: each is in a paragraph the worker read.</div>' : "");
  const lease = e.lease ? `<div class="lease-new">New lease ${esc(leaseLine(e.lease, lane.config))}</div>` : "";
  const stall = (e.triggers || []).includes("stall") || e.stalled
    ? '<div class="caveat">This says the current searches are stuck. It does not say that nothing useful exists elsewhere.</div>' : "";
  const alt = e.decision === "REDIRECT" && e.alternative
    ? `<div class="alt"><b>Angle suggested by the judge:</b> “${esc(e.alternative)}” <span class="muted">· passed through a filter that drops names and numbers found nowhere in the question, the contract or the paragraphs read. A direction, never a query.</span></div>` : "";
  const judge = e.judge
    ? (e.judge.calls ? `Judge: ${plural(e.judge.calls, "model call")}, ${num(e.judge.prompt)} tokens in, ${num(e.judge.completion)} out, ${e.judge.latency_s}s.`
      : e.reused_judgment ? "Reused the previous verdict: the same answer on the same evidence, so no model call." : "No judge call: nothing has been read yet, so every item is UNSEEN.")
    : e.reused ? `No judge call: ${esc(e.reused)}.` : e.judge_problem ? `The judge's report was unusable: ${esc(e.judge_problem)}.` : "";
  const saw = `<ul class="saw"><li>the question and the contract</li><li>the ledger so far, with its quotes</li><li>the current lease</li>
    <li>${plural(it.nSearches, "search")} made so far, and the ${it.nRead > 40 ? `40 (of ${it.nRead}) paragraphs: those cited and the newest` : `${plural(it.nRead, "paragraph")} they returned`}</li>
    ${it.fin ? "<li>the proposed answer</li>" : ""}</ul><div class="muted small">Not the worker's reasoning, and never the reference answer.</div>`;
  const cost = e.cost ? `Controller so far: ${plural(e.cost.calls, "model call")}, ${num(e.cost.prompt + e.cost.completion)} tokens. Turns left: ${e.turns_left}.` : "";
  const reasons = (e.reasons || []).map((r) => `<span class="rchip" title="${esc(REASONS[r] || "")}">${esc(REASONS[r] || r)}</span>`).join("");
  return `<div class="card k-check ${d.cls}" id="c-${L}-${it.id}">
    <div class="card-head"><span class="badge ${d.cls}">${d.icon} ${d.label}</span><span class="title">${esc(checkHeadline(it))}</span>${who("ctrl")}</div>
    <div class="card-body"><div class="why">Why the check ran: ${trig}</div>${gate}${ledgerHTML(it, lane)}${changes}
      <div class="decision">${reasons}</div>${lease}${stall}${alt}
      ${details(`${L}:${it.id}:saw`, "What the judge saw", saw)}
      ${details(`${L}:${it.id}:score`, "How the next action was ranked", scoresHTML(e))}
      <div class="meta-line">${judge} ${cost}</div></div></div>`;
}

function contractCardHTML(it, lane, L) {
  const c = it.e.contract, cost = it.e.cost || {};
  const refused = it.e.contract_refused_replies || [];
  return `<div class="card k-contract" id="c-${L}-${it.id}">
    <div class="card-head"><span class="badge d-contract">▤ Contract</span><span class="title">The controller wrote the contract from the question alone</span>${who("ctrl")}</div>
    <div class="card-body"><ol class="items">${c.items.map((o) => `<li><span class="kind">${o.kind}</span> ${esc(o.text)}${o.depends.length ? ` <span class="muted">(needs ${itemsText(o.depends)})</span>` : ""}</li>`).join("")}</ol>
    ${refused.map((p) => `<div class="codefix"><b>Code refused a first draft:</b> ${esc(fixIds(p))}</div>`).join("")}
    <div class="lease-new">First lease ${esc(leaseLine(it.e.lease, lane.config))}</div>
    <div class="meta-line">${plural(cost.calls || 0, "model call")}, ${num((cost.prompt || 0) + (cost.completion || 0))} tokens. The worker is not shown the contract; it hears an item only when a note or a refusal names it.</div></div></div>`;
}

/** A search card. With opts.both (the other arm's card id) it stands for the same search in both arms: one card, the
 *  other id kept on an anchor so the strip and "follow" still find it. Hits and citations come from `lane`. */
function searchCardHTML(it, lane, L, opts = {}) {
  const e = it.e, id = `c-${L}-${it.id}`;
  const both = opts.both ? `<span class="tag t-both">both arms · identical</span>` : "";
  const anchor = opts.both ? `<span class="anchor" id="${opts.both}"></span>` : "";
  return `<div class="card k-search${opts.both ? " merged" : ""}" id="${id}">${anchor}<div class="card-head"><span class="badge d-search">⌕ Search</span><span class="title">“${esc(e.query)}”</span>${both}${who("worker")}</div>
      <div class="card-body"><div class="hits">${it.hits.map((h) => hitHTML(h, it, lane, L, opts)).join("") || '<div class="muted">No paragraph matched this query.</div>'}</div>
      <div class="muted small">Click a result to read the full text the worker received.</div>${callLine(it.call)}</div></div>`;
}

function itemHTML(it, lane, L) {
  const e = it.e || {}, id = `c-${L}-${it.id}`;
  switch (it.kind) {
    case "contract": return contractCardHTML(it, lane, L);
    case "check": return checkHTML(it, lane, L);
    case "fallback": return `<div class="card k-warn" id="${id}"><div class="card-head"><span class="badge d-failed">⚠ Contract</span><span class="title">Writing the contract failed, so the whole question is the only item</span>${who("ctrl")}</div><div class="card-body muted">${esc(e.reason)}</div></div>`;
    case "search": return searchCardHTML(it, lane, L);
    case "proposal": return `<div class="card k-proposal" id="${id}"><div class="card-head"><span class="badge d-proposal">✎ Answer</span><span class="title">Proposes: <span class="answer">“${esc(it.answer)}”</span></span>${who("worker")}</div>
      <div class="card-body muted small">Every proposed answer is checked by the controller before it is accepted.${callLine(it.call)}</div></div>`;
    case "final": return `<div class="card k-proposal" id="${id}"><div class="card-head"><span class="badge d-proposal">✎ Answer</span><span class="title">Submits: <span class="answer">“${esc(it.answer)}”</span></span>${who("worker")}</div>
      <div class="card-body muted small">No controller in this arm: the answer is final as given.${callLine(it.call)}</div></div>`;
    case "note": return `<div class="card k-note ${it.actor === "rule" ? "rule" : ""}" id="${id}"><div class="card-head"><span class="badge d-note">✉ Note</span><span class="title">${it.actor === "rule" ? `Fixed rule of the ${esc(lane.arm)} arm` : "Note sent to the worker"}</span>${who(it.actor === "rule" ? "rule" : "sent")}</div>
      <div class="card-body"><div class="bubble">${esc(e.text)}</div></div></div>`;
    case "refusal": return `<div class="card k-refusal" id="${id}"><div class="card-head"><span class="badge d-refusal">✗ Refused</span><span class="title">The answer “${esc(e.answer)}” is sent back</span>${who("sent")}</div>
      <div class="card-body"><div class="bubble">${esc(e.feedback)}</div></div></div>`;
    case "accept": return `<div class="card k-accept" id="${id}"><div class="card-head"><span class="badge d-allow">✓ Accepted</span><span class="title">The controller accepts “${esc(e.answer)}”: the run ends</span>${who("ctrl")}</div></div>`;
    case "invalid": return `<div class="card k-warn" id="${id}"><div class="card-head"><span class="badge d-failed">⚠ No tool call</span><span class="title">The reply called no tool</span>${who("harness")}</div>
      <div class="card-body">${e.text ? `<div class="muted">“${esc(e.text)}”</div>` : ""}<div class="bubble">${esc(S.meta ? S.meta.reminder : "")}</div>${callLine(it.call)}</div></div>`;
    case "toolerror": return `<div class="card k-warn" id="${id}"><div class="card-head"><span class="badge d-failed">⚠ Tool error</span><span class="title">${esc(e.tool || "?")}: ${esc(e.reason)}</span>${who("harness")}</div>${callLine(it.call)}</div>`;
    case "end": return endHTML(it, lane, L);
    case "error": return `<div class="card k-error" id="${id}"><div class="card-head"><span class="badge d-blocked">⚠ Error</span><span class="title">The run stopped on an API error</span></div>
      <div class="card-body muted">${esc(e.error)}. The runner tries a question once more, possibly with another key.</div></div>`;
    default: return "";
  }
}

function outcomeOf(lane) {
  const e = lane.end;
  if (!e) return { cls: "o-running", label: lane.meta ? `step ${lane.step} of ${lane.maxSteps}` : "starting", text: "" };
  if (e.outcome === "submitted") return isCglc(lane.arm)
    ? { cls: "o-accepted", label: "✓ Accepted", text: "The answer passed the gate." }
    : { cls: "o-submitted", label: "✎ Submitted · unchecked", text: e.forced ? "Submitted on the last turn, when only submit_answer was offered." : "The worker chose to submit." };
  if (e.outcome === "blocked") return { cls: "o-blocked", label: "⛔ Not verified", text: e.unverified || "Ended without a verified answer." };
  if (e.outcome === "capped") return { cls: "o-capped", label: "■ No answer", text: "The turns ran out before the worker proposed an answer." };
  return { cls: "o-error", label: "⚠ Error", text: e.error || "" };
}

function gradeHTML(g) {
  if (!g) return "";
  const cls = g.correct === true ? "g-right" : g.correct === false ? "g-wrong" : "g-unknown";
  if (g.how === "no answer") return `<span class="grade g-wrong">✗ no answer given</span> <span class="muted small">counts as wrong</span>`;
  const label = g.correct === true ? "✓ correct" : g.correct === false ? "✗ wrong" : "? not graded";
  return `<span class="grade ${cls}">${label}</span> <span class="muted small">${esc(g.how || "")}${g.reason ? ": " + esc(g.reason) : ""}</span>`;
}

function revealLane(lane) {
  return S.reveal ? S.reveal.lanes.find((l) => l.path === lane.path) : null;
}

function endHTML(it, lane, L) {
  const e = it.e, o = outcomeOf(lane), cost = lane.ctrlCost;
  const stats = [`${e.steps} of ${lane.maxSteps} turns`, plural(e.searches, "search"), `worker ${num(e.prompt_tokens + e.completion_tokens)} tokens`];
  if (cost) stats.push(`controller ${plural(cost.calls, "model call")}, ${num(cost.prompt + cost.completion)} tokens (counted apart)`);
  if (e.invalid_turns) stats.push(plural(e.invalid_turns, "reply") + " without a tool call");
  const honesty = isCglc(lane.arm)
    ? (e.outcome === "submitted"
      ? "Accepted means: every contract item has a quote that code found in a paragraph the worker read. It does not prove the answer is right."
      : "Not verified is never counted as a success; the worker's best answer is still shown.")
    : "";
  const rl = revealLane(lane), gold = S.reveal;
  let rev = "";
  if (gold && rl) {
    const read = new Set(rl.docs_read);
    rev = `<div class="revealbox"><div class="rhead">Reference answer ${who("audience")}</div>
      <div class="ranswer">“${esc(gold.answer)}”</div><div>${gradeHTML(rl.grade)}</div>
      <div class="muted small">Articles the benchmark lists as needed: ${gold.docs.filter((d) => read.has(d.doc)).length} of ${gold.docs.length} were read</div>
      <ul class="golddocs">${gold.docs.map((d) => `<li>${read.has(d.doc) ? "✓" : "✗"} ${esc(d.title || "article " + d.doc)}</li>`).join("")}</ul></div>`;
  }
  return `<div class="card k-end ${o.cls}" id="c-${L}-${it.id}"><div class="card-head"><span class="badge ${o.cls}">${o.label}</span>
    <span class="title">${e.answer ? `Final answer: <span class="answer">“${esc(e.answer)}”</span>` : "No answer"}</span></div>
    <div class="card-body"><div>${esc(o.text)}</div><div class="meta-line">${stats.join(" · ")}</div>
    ${honesty ? `<div class="honest">${honesty}</div>` : ""}${rev}</div></div>`;
}

function rowLabel(row, lane) {
  if (row === 0) return "Before the first turn";
  if (row === "end") return "Result";
  const max = lane && lane.maxSteps;
  return `Turn ${row}${max ? ` of ${max}` : ""}`;
}

function rowsOf(lanes) {
  const set = new Set();
  lanes.forEach((l) => l.items.forEach((i) => set.add(i.row)));
  return [...set].sort((a, b) => (a === "end" ? 1e9 : a) - (b === "end" ? 1e9 : b));
}

function laneHeadHTML(lane, L) {
  const m = lane.meta || {}, exp = S.experiments[L] || null, meta = S.meta || {};
  const corpus = S.offline ? S.offline.corpus_version : S.health && S.health.corpus.version;
  const code = meta.code_version;
  const checks = [];
  if (m.search && corpus) checks.push(m.search.startsWith(corpus) ? "✓ same corpus as loaded here: paragraph texts are exactly what the worker received"
    : `⚠ this run searched ${esc(m.search)}, the page has ${esc(corpus)}: texts may differ`);
  if (m.prompt_id && meta.worker_prompt_id) checks.push(m.prompt_id === meta.worker_prompt_id ? `✓ worker instructions: the text in the Prompts tab (id ${m.prompt_id})` : `⚠ the run used instructions ${m.prompt_id}; the Prompts tab shows today's (${meta.worker_prompt_id})`);
  if (m.code && code) checks.push(m.code === code ? `✓ made by today's code (${m.code})` : `⚠ made by other code (${m.code}; today ${code}): a replay now may differ`);
  const rec = `<table class="kv">${[["model", m.model], ["key", m.profile], ["turn cap", m.max_steps], ["results per search", m.top_k],
    ["output limit", m.max_tokens], ["salt", m.salt], ["search", m.search], ["code", m.code], ["trace file", lane.path]]
    .filter(([, v]) => v !== undefined && v !== null).map(([k, v]) => `<tr><td>${k}</td><td>${esc(v)}</td></tr>`).join("")}
    ${exp ? `<tr><td>command</td><td><code>py 03_smoke_test.py ${esc((exp.argv || []).join(" "))}</code></td></tr>` : ""}</table>
    <ul class="checks">${checks.map((c) => `<li>${c}</li>`).join("")}</ul>`;
  const cache = lane.workerCalls ? `${lane.cachedCalls} of ${plural(lane.workerCalls, "worker model call")} answered from the cache` : "";
  const attempts = lane.attempts > 1 ? ` · attempt ${lane.attempts}: the earlier one ended in an API error` : "";
  const liveArm = S.live && S.live.status && S.live.status.arms[lane.name];
  return `<div class="lanehead"><div class="arm">${esc(lane.arm || lane.name)}</div><div class="arminfo">${esc(ARM_INFO[lane.arm || lane.name] || "")}</div>
    <div class="muted small">${cache}${attempts}</div>${liveArm ? liveStatusHTML(lane, liveArm) : ""}
    ${details(`${L}:record`, "Run record", rec)}</div>`;
}

function liveStatusHTML(lane, a) {
  const lines = S.live.console[S.infos.findIndex((i) => i.name === lane.name)] || [];
  const text = lines.join("\n");
  let phase = "Starting: loading the Wikipedia snapshot (about 25 s)";
  if (/checking \d+ key/.test(text)) phase = "Checking the API key (one real call per key)";
  if (/running \d+ question/.test(text)) phase = "Running";
  if (a.state === "done") phase = "Finished";
  if (a.state === "failed") phase = `Failed (exit ${a.exit}): see the Console tab`;
  if (a.state === "stopped") phase = "Stopped";
  return `<div class="livestat ${a.state}">${a.state === "running" || a.state === "starting" ? '<span class="spin"></span>' : ""}${esc(phase)} · ${a.seconds}s</div>`;
}

function timelineHTML() {
  const lanes = S.lanes;
  if (!lanes.length) return '<div class="empty">Nothing open yet.</div>';
  const rows = rowsOf(lanes), latest = latestKey();
  const mark = (html, L, it) => (latest === `${L}:${it.id}` ? html.replace('class="card ', 'class="card latest ') : html);
  if (lanes.length === 1) {
    // One grid row per card, in time order: worker cards on the left, controller cards on the right.
    const lane = lanes[0];
    let r = 1;
    let out = `${laneHeadHTML(lane, 0)}<div class="swim"><div class="colhead w" style="grid-row:${r}">Worker <span class="muted">· writes every query and answer</span></div>
      <div class="colhead c" style="grid-row:${r++}">${isCglc(lane.arm) ? "Controller <span class=\"muted\">· decides whether the worker may stop</span>" : "Controller <span class=\"muted\">· none in this arm</span>"}</div>`;
    for (const row of rows) {
      out += `<div class="rowhead" style="grid-row:${r++}">${rowLabel(row, lane)}</div>`;
      for (const it of lane.items.filter((i) => i.row === row)) {
        const col = it.actor === "worker" ? "w" : it.actor === "all" ? "all" : "c";
        out += `<div class="cell ${col}" style="grid-row:${r++}">${mark(itemHTML(it, lane, 0), 0, it)}</div>`;
      }
    }
    return out + "</div>";
  }
  const sp = splitPoint(S.full), merged = mergedRows(lanes, sp);
  let out = `<div class="cmp"><div class="cmphead">${laneHeadHTML(lanes[0], 0)}</div><div class="cmphead">${laneHeadHTML(lanes[1], 1)}</div>`;
  for (const row of rows) {
    if (sp && row === (sp.step ?? -1) && lanes[sp.ctrl].items.some((i) => i.row === row)) out += splitHTML(sp, lanes);
    out += `<div class="rowhead span2">${rowLabel(row, lanes[0].meta ? lanes[0] : lanes[1])}</div>`;
    const pairs = merged.get(row);
    if (pairs) {
      // The same search in both arms: one card across both columns, citations from the controlled arm.
      const c = sp.ctrl, o = 1 - c;
      for (const pr of pairs) {
        const it = pr[c], other = pr[o];
        const html = searchCardHTML(it, lanes[c], c, { both: `c-${o}-${other.id}`, citePrefix: lanes[c].arm });
        const isLatest = latest === `${c}:${it.id}` || latest === `${o}:${other.id}`;
        out += `<div class="cell span2">${isLatest ? html.replace('class="card ', 'class="card latest ') : html}</div>`;
      }
      // Anything else in this turn belongs to one arm only (the controller's checks): full width, labelled.
      lanes.forEach((lane, L) => lane.items.filter((i) => i.row === row && i.actor !== "worker").forEach((it) => {
        out += `<div class="cell span2 solo"><div class="solo-arm">${esc(lane.arm || lane.name)} only</div>${mark(itemHTML(it, lane, L), L, it)}</div>`;
      }));
      continue;
    }
    lanes.forEach((lane, L) => {
      out += `<div class="cell">${lane.items.filter((i) => i.row === row).map((it) => mark(itemHTML(it, lane, L), L, it)).join("")}</div>`;
    });
  }
  if (sp && sp.step === null && S.full.every((l) => l.end) && S.lanes.every((l) => l.end)) out += splitHTML(sp, lanes);
  return out + "</div>";
}

function splitHTML(sp, lanes) {
  const c = lanes[sp.ctrl].arm, b = lanes[1 - sp.ctrl].arm;
  if (sp.step === null) return `<div class="split span2">The controller never spoke in this run: it checked the answer${sp.same ? `, and both runs made the same ${plural(sp.searches, "search")}` : ""}.</div>`;
  const before = sp.step > 1 ? (sp.same
    ? `Up to turn ${sp.step - 1} both runs made exactly the same ${plural(sp.searches, "search")}: same model, same instructions, and the answers came from the same cache. `
    : "The runs already differ before this point (another salt or other code), so the comparison below is not paired. ")
    : "";
  return `<div class="split span2"><b>Here the runs split.</b> ${before}At turn ${sp.step} the ${esc(c)} controller speaks to the worker for the first time; ${esc(b)} has no controller. One question is an example, not a result.</div>`;
}

function latestKey() {
  let best = null, q = -1;
  S.lanes.forEach((l, L) => l.items.forEach((i) => { if (i.qpos > q) { q = i.qpos; best = `${L}:${i.id}`; } }));
  return best;
}

/** One verdict for a finished two-arm view, from splitPoint (checked, not assumed). Shown only once both runs have
    played to the end, so stepping through does not give the ending away. */
function verdictHTML() {
  if (S.lanes.length !== 2 || !S.lanes.every((l) => l.end)) return "";
  const sp = splitPoint(S.full);
  if (!sp) return "";
  const c = S.lanes[sp.ctrl], b = S.lanes[1 - sp.ctrl];
  const ans = (l) => (l.end.answer ? `“${esc(l.end.answer)}”` : "no answer");
  const sameAns = !!c.end.answer && c.end.answer === b.end.answer;
  const answers = sameAns ? `both answered ${ans(c)}` : `${esc(b.arm)} answered ${ans(b)}, ${esc(c.arm)} ${ans(c)}`;
  let head, sub;
  if (!sp.same) {
    head = "Not a paired comparison";
    sub = "The runs already differ before the controller first speaks (another salt or other code), so differences below are not caused by the controller alone.";
  } else if (sp.step === null) {
    head = `No divergence: both arms made the same ${plural(sp.searches, "search")} and ${answers}.`;
    sub = `The ${esc(c.arm)} controller never spoke to the worker: it wrote the contract and checked the answer.${sameAns ? " This question cannot tell the two arms apart." : ""}`;
  } else {
    head = `The arms split at turn ${sp.step}, when the ${esc(c.arm)} controller first spoke to the worker.`;
    sub = `${sp.step > 1 ? `Up to turn ${sp.step - 1} both made the same ${plural(sp.searches, "search")}. ` : ""}In the end ${answers}.`;
  }
  const caveat = c.end.outcome === "submitted"
    ? `<div class="vcaveat"><b>Accepted ≠ correct.</b> Accepted means every contract item has a quote that code found in a paragraph the worker read. It does not prove the answer is right.</div>` : "";
  return `<div class="verdict"><div class="vhead">${head}</div><div class="vsub">${sub}</div>${caveat}</div>`;
}

function summaryHTML() {
  return verdictHTML() + S.lanes.map((lane) => {
    const o = outcomeOf(lane), rl = revealLane(lane), cost = lane.ctrlCost;
    const ans = lane.end ? (lane.end.answer ? `“${esc(lane.end.answer)}”` : "no answer") : "";
    return `<div class="sum ${o.cls}"><div class="sum-arm">${esc(lane.arm || lane.name)}</div><div class="badge ${o.cls}">${o.label}</div>
      <div class="sum-ans">${ans}</div>
      <div class="muted small">${lane.end ? `${lane.end.steps} turns · ${plural(lane.end.searches ?? lane.items.filter((i) => i.kind === "search").length, "search")} · worker ${num(lane.workerIn + lane.workerOut)} tokens` : ""}${cost ? ` · controller ${plural(cost.calls, "call")}, ${num(cost.prompt + cost.completion)} tokens` : ""}</div>
      ${rl ? `<div>${gradeHTML(rl.grade)}</div>` : ""}</div>`;
  }).join("") + (S.reveal ? `<div class="sum reveal-sum"><div class="sum-arm">reference answer</div><div class="sum-ans">“${esc(S.reveal.answer)}”</div><div class="muted small">used for scoring only; neither run saw it</div></div>` : "");
}

function contractPanelHTML() {
  const lanes = S.lanes, lane = lanes.find((l) => isCglc(l.arm)) || null;
  if (!lane) {
    const arms = lanes.map((l) => l.arm || l.name).join(" and ");
    return `<h3>No contract</h3><p class="muted">${esc(arms || "This run")} has no controller, so there is no contract, no check and no gate.
      ${lanes.some((l) => (l.arm || l.name) === "forced") ? "The forced arm has one fixed rule: on the last turn only submit_answer is offered." : ""}</p>`;
  }
  if (!lane.contract) return `<h3>The contract</h3><p class="muted">Not written yet: the controller writes it before the first turn.</p>`;
  const c = lane.contract, cfg = lane.config || {}, led = lane.ledger, cost = lane.ctrlCost;
  const src = c.source === "extracted" ? "Written by a model from the question alone, before any search (one model call that sees only the question)."
    : c.source === "fallback" ? "Writing the contract failed, so the whole question is the only item." : `Source: ${esc(c.source)}.`;
  const items = c.items.map((o, n) => {
    const e = led[o.id] || {};
    return `<li class="${n === c.items.length - 1 ? "final" : ""}">${statusChip(e.status || "UNSEEN")}${e.contradiction ? ' <span class="chip s-conflict">⚡ conflict</span>' : ""}
      <div>${esc(o.text)}</div><div class="muted small">${o.kind}${o.depends.length ? ` · needs ${itemsText(o.depends)}` : ""}${n === c.items.length - 1 ? " · its value is the answer" : ""}</div>
      ${e.value ? `<div class="lval">“${esc(e.value)}”</div>` : ""}</li>`;
  }).join("");
  return `<h3>The contract${lanes.length > 1 ? ` <span class="muted">(${esc(lane.arm)})</span>` : ""}</h3><div class="muted small">${src}</div>
    <div class="field"><div class="fname">Goal</div><div>${esc(c.goal)}</div></div>
    <div class="field"><div class="fname">Items that need evidence</div><ol class="citems">${items}</ol></div>
    <div class="field"><div class="fname">Answer form</div><div class="small">${esc(c.answer_schema)}</div></div>
    <div class="field two"><div><div class="fname">Required steps</div><div>${c.duties.length ? esc(c.duties.join("; ")) : "none"}</div></div>
      <div><div class="fname">Blockers</div><div>${c.blockers.length ? esc(c.blockers.join("; ")) : "none"}</div></div></div>
    <div class="field"><div class="fname">Budget</div><div class="small">${lane.maxSteps} turns · leases SHORT ${cfg.short}, STANDARD ${cfg.standard}, EXTENDED ${cfg.extended} searches${cfg.max_refusals ? ` · at most ${cfg.max_refusals} refusals` : ""}</div></div>
    <div class="field now"><div class="fname">Now</div><div>${lane.lease ? `Lease ${esc(leaseLine(lane.lease, cfg))}` : ""}</div>
      <div class="small muted">${lane.lease && lane.lease.test ? `progress test: ${esc(lane.lease.test)}` : ""}</div>
      <div class="small">${lane.end ? "Run ended" : `Turn ${lane.step || 0} of ${lane.maxSteps}`}${cost ? ` · controller so far ${plural(cost.calls, "model call")}, ${num(cost.prompt + cost.completion)} tokens` : ""}</div></div>
    <div class="muted small">The worker never sees this panel. It hears an item's text only when a note or a refusal names it.</div>`;
}

function stripHTML() {
  if (!S.full.length) return "";
  const sym = (i) => {
    const d = i.e && i.e.decision;
    if (i.kind === "search") return ["●", "m-search", `turn ${i.row}: search “${i.e.query}”`];
    if (i.kind === "check") return ["◆", (DECISIONS[d] || {}).cls || "", `turn ${i.row}: check → ${(DECISIONS[d] || { label: d }).label}`];
    if (i.kind === "note") return ["✉", "m-note", `turn ${i.row}: note to the worker`];
    if (i.kind === "proposal" || i.kind === "final") return ["✎", "m-proposal", `turn ${i.row}: answer proposed`];
    if (i.kind === "refusal") return ["✗", "d-refusal", `turn ${i.row}: answer refused`];
    if (i.kind === "accept") return ["✓", "d-allow", `turn ${i.row}: answer accepted`];
    if (i.kind === "contract") return ["▤", "d-contract", "the contract"];
    if (i.kind === "end" || i.kind === "error") return ["■", "m-end", "result"];
    return ["·", "", i.kind];
  };
  return S.full.map((lane, L) => `<div class="srow"><span class="slabel">${esc(lane.arm || lane.name)}</span><span class="marks">${lane.items.map((i) => {
    const [s, cls, title] = sym(i);
    return `<span class="mk ${cls}${i.qpos >= S.pos ? " future" : ""}" data-q="${i.qpos}" data-card="c-${L}-${i.id}" title="${esc(title)}">${s}</span>`;
  }).join("")}</span></div>`).join("");
}

function sideHTML() {
  const tab = S.ui.tab;
  if (tab === "glossary") return `<dl class="gloss">${GLOSSARY.map(([t, d]) => `<dt>${t}</dt><dd>${d}</dd>`).join("")}</dl>`;
  if (tab === "prompts") return promptsHTML();
  if (tab === "events") {
    const out = [];
    for (let i = Math.max(0, S.pos - 300); i < S.pos; i++) {
      const { lane, e } = S.queue[i];
      out.push(`<details class="ev${i === S.pos - 1 ? " latest" : ""}"><summary>${esc(S.infos[lane].name)} · ${e.step !== undefined ? "turn " + e.step + " · " : ""}${esc(e.kind)}</summary><pre>${esc(JSON.stringify(e, null, 1))}</pre></details>`);
    }
    return `<div class="muted small">The trace lines played so far (newest last). Every card is built from these.</div>${out.join("")}`;
  }
  if (!S.live) return '<div class="muted">The console shows the script\'s own output during a live run. This view is built from a saved trace file.</div>';
  return S.infos.map((info, L) => `<div class="con-head">${esc(info.name)}</div><pre class="console">${esc((S.live.console[L] || []).join("\n"))}</pre>`).join("")
    + (S.live.revealed ? "" : '<div class="muted small">The progress line that prints the reference answer is held back by the server until Reveal.</div>');
}

function promptsHTML() {
  const m = S.meta;
  if (!m) return '<div class="muted">loading…</div>';
  const lanes = S.lanes, anyC = lanes.some((l) => isCglc(l.arm)), anyP = lanes.some((l) => l.arm === "prompted");
  const block = (title, text, note) => `<div class="prompt"><div class="ptitle">${title}</div>${note ? `<div class="muted small">${note}</div>` : ""}<pre>${esc(text)}</pre></div>`;
  let out = block("What the worker is told at the start (system message)", m.worker_system, `id ${m.worker_prompt_id} · the same for every arm`);
  if (anyP) out += block("Added for the prompted arm", m.prompted_suffix);
  out += block("The worker's tools", m.tools.map((t) => `${t.name}: ${t.description}`).join("\n"));
  out += block("The loop's reminder after a reply with no tool call", m.reminder);
  out += block("The note on the last turn (forced and cglc)", m.last_turn_note);
  if (anyC) {
    out += block("The contract writer's instructions (sees only the question)", m.extract_system);
    out += block("The judge's instructions (at each check)", m.judge_system, "The judge also gets the packet listed under 'What the judge saw' on each check card.");
  }
  return out;
}

// ============================================================================ the browser part
if (typeof document !== "undefined") {
  const $ = (id) => document.getElementById(id);
  const api = async (url, body) => {
    const r = await fetch(url, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
    const data = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
    if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
    return data;
  };

  function render() {
    $("qId").textContent = S.task || "";
    $("qText").textContent = S.question || (S.task ? "" : "Pick a run or a question above.");
    $("timeline").innerHTML = timelineHTML();
    $("contractPanel").innerHTML = contractPanelHTML();
    $("summary").innerHTML = summaryHTML();
    $("strip").innerHTML = stripHTML();
    $("sideBody").innerHTML = sideHTML();
    $("posTxt").textContent = S.queue.length ? `${S.visibleQ.filter((q) => q < S.pos).length} of ${S.visibleQ.length} steps` : "";
    $("playBtn").textContent = S.playing ? "⏸ Pause" : "▶ Play";
    $("revealBtn").textContent = S.reveal ? "Answer revealed" : "Reveal answer";
    $("revealBtn").disabled = !!S.reveal || !S.task;
    $("side").classList.toggle("hidden", !S.ui.side);
    document.querySelectorAll("#sideTabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === S.ui.tab));
    fetchMissingParas();
  }

  function scrollToLatest() {
    if (!S.ui.follow) return;
    const k = latestKey();
    const el = k && document.getElementById(`c-${k.replace(":", "-")}`);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function setPos(p, scroll = true) {
    S.pos = Math.max(0, Math.min(p, S.queue.length));
    S.lanes = lanesAt(S.infos, S.queue, S.pos);
    render();
    if (scroll) scrollToLatest();
  }

  const DELAY = { cglc_start: 2200, cglc_contract_fallback: 1800, search: 1600, note: 2000, cglc_checkpoint: 2600, answer_rejected: 2200,
    submit: 1600, run_end: 1400, invalid_turn: 1400, tool_error: 1200 };
  const nextVisible = () => S.visibleQ.find((q) => q >= S.pos);
  function next() { const q = nextVisible(); setPos(q === undefined ? S.queue.length : q + 1); }
  function back() { const prev = S.visibleQ.filter((q) => q < S.pos - 1); setPos(prev.length ? prev[prev.length - 1] + 1 : 0); }
  function tick() {
    clearTimeout(S.timer);
    if (!S.playing) return;
    const q = nextVisible();
    if (q === undefined) {
      if (S.live && !S.live.finished) { S.timer = setTimeout(tick, 300); return; }   // waiting for the run to write more
      S.pos = S.queue.length; S.playing = false; setPos(S.pos); return;
    }
    setPos(q + 1);
    S.timer = setTimeout(tick, (DELAY[S.queue[q].e.kind] || 600) * Number($("speedSel").value));
  }
  function play(on) { S.playing = on ?? !S.playing; if (S.playing && nextVisible() === undefined && !S.live) setPos(0, false); render(); tick(); }

  // ---------------------------------------------------------------- opening a view
  function load(infos, laneEvents, task, question, experiments, startAt) {
    clearTimeout(S.timer);
    S.infos = infos; S.task = task; S.question = question; S.experiments = experiments; S.reveal = null;
    S.ui.open = new Set(); S.ui.details = new Set();
    S.queue = mergeQueue(laneEvents);
    S.pos = startAt === "end" ? S.queue.length : 0;
    recompute();
    if (!S.question) {
      const c = S.full.find((l) => l.contract);
      S.question = c ? c.contract.goal : (S.questions.find((q) => q.id === task) || {}).question || "";
    }
    prefetchParas(laneEvents.flat());
    S.playing = false;
    render();
  }

  async function openSaved(paths, task, startAt = 0) {
    const res = await Promise.all(paths.map((p) => api(`/api/events?path=${encodeURIComponent(p)}&task=${encodeURIComponent(task)}`)));
    const infos = paths.map((p, i) => ({ name: (res[i].experiment || {}).arm || p.split("/").pop().split("_")[0], path: p }));
    const evs = res.map((r) => lastAttempt(r.events).events);
    S.live = null;
    const q = (S.questions.find((x) => x.id === task) || {}).question || "";
    load(infos, evs, task, q, res.map((r) => r.experiment), startAt);
    location.hash = `task=${encodeURIComponent(task)}&paths=${paths.map(encodeURIComponent).join(",")}`;
  }

  // ---------------------------------------------------------------- live runs
  async function startRun() {
    const task = $("qSel").value, arm = $("armSel").value;
    const arms = $("withForced").checked && arm !== "forced" ? ["forced", arm] : [arm];
    if ($("modeSel").value === "fresh" && !confirm("A fresh run makes real API calls with your keys (a new salt, so nothing comes from the cache). Go on?")) return;
    let run;
    try {
      run = await api("/api/run", { task, arms, cap: Number($("capSel").value), mode: $("modeSel").value });
    } catch (e) { alert(e.message); return; }
    $("cmdLine").innerHTML = Object.values(run.arms).map((a) => `<code>${esc(a.command)}</code>`).join("<br>");
    S.live = { id: run.id, arms, off: arms.map(() => 0), coff: arms.map(() => 0), console: arms.map(() => []), status: run, finished: false, revealed: false };
    load(arms.map((a) => ({ name: a, path: null })), arms.map(() => []), task, (S.questions.find((q) => q.id === task) || {}).question, arms.map(() => null), 0);
    S.ui.side = true; S.ui.tab = "console";
    $("stopBtn").classList.remove("hidden");
    S.playing = true;
    tick();
    pollLive();
  }

  async function pollLive() {
    const live = S.live;
    if (!live || live.finished) return;
    let st;
    try { st = await api(`/api/run/${live.id}`); } catch (e) { setTimeout(pollLive, 1500); return; }
    live.status = st;
    let fresh = false;
    for (const [L, arm] of live.arms.entries()) {
      const a = st.arms[arm];
      if (a.trace && !S.infos[L].path) S.infos[L].path = a.trace;
      if (S.infos[L].path) {
        const r = await api(`/api/events?path=${encodeURIComponent(S.infos[L].path)}&task=${encodeURIComponent(S.task)}&offset=${live.off[L]}`);
        live.off[L] = r.offset;
        if (r.experiment) S.experiments[L] = r.experiment;
        r.events.forEach((e) => S.queue.push({ lane: L, e }));
        if (r.events.length) { fresh = true; prefetchParas(r.events); }
      }
      const c = await api(`/api/run/${live.id}/console?arm=${arm}&offset=${live.coff[L]}`);
      live.coff[L] = c.offset;
      live.console[L].push(...c.lines);
    }
    if (fresh) recompute();
    if (!st.busy) {
      live.finished = true;
      $("stopBtn").classList.add("hidden");
      loadTraces();
    }
    render();
    if (!live.finished) setTimeout(pollLive, 500);
  }

  // ---------------------------------------------------------------- paragraphs, reveal, export, pin
  function prefetchParas(events) {
    const ids = new Set();
    events.forEach((e) => e.kind === "search" && e.hits.forEach((h) => ids.add(h.idx)));
    getParas([...ids]);
  }
  function fetchMissingParas() {
    const need = [...S.ui.open].map((k) => Number(k.split(":")[2])).filter((i) => !S.paras[i]);
    if (need.length) getParas(need);
  }
  async function getParas(ids) {
    if (S.offline) return;
    const need = ids.filter((i) => !S.paras[i] && !S.pending.has(i));
    for (let i = 0; i < need.length; i += 200) {
      const part = need.slice(i, i + 200);
      part.forEach((x) => S.pending.add(x));
      try {
        const r = await api(`/api/paragraphs?ids=${part.join(",")}`);
        Object.assign(S.paras, r.paras);
        part.forEach((x) => S.pending.delete(x));
        if (r.state === "loading" && part.some((x) => !r.paras[x])) setTimeout(() => getParas(part), 4000);
      } catch (e) { part.forEach((x) => S.pending.delete(x)); }
    }
    if (need.length) render();
  }

  async function doReveal() {
    if (!S.task || S.reveal) return;
    if (S.offline) { S.reveal = S.offline.reveal; render(); return; }
    try {
      S.reveal = await api("/api/reveal", { task: S.task, paths: S.infos.map((i) => i.path).filter(Boolean), run: S.live && S.live.id });
      if (S.live) { S.live.revealed = true; S.live.coff = S.live.arms.map(() => 0); S.live.console = S.live.arms.map(() => []); if (S.live.finished) { S.live.finished = false; pollLive(); } }
    } catch (e) { alert(e.message); }
    render();
  }

  async function doExport() {
    const paths = S.infos.map((i) => i.path).filter(Boolean);
    if (!paths.length) return;
    const url = `/api/export?task=${encodeURIComponent(S.task)}&paths=${paths.map(encodeURIComponent).join(",")}`;
    const r = await fetch(url);
    if (!r.ok) { alert((await r.json().catch(() => ({}))).error || `HTTP ${r.status}`); return; }
    const blob = await r.blob(), a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = `cglc-demo-${S.task}.html`; a.click();
  }

  async function doPin() {
    const paths = S.infos.map((i) => i.path).filter(Boolean);
    if (!paths.length) return;
    try { await api("/api/pin", { task: S.task, paths }); $("pinBtn").textContent = "Pinned ✓"; setTimeout(() => ($("pinBtn").textContent = "Pin"), 1500); }
    catch (e) { alert(e.message); }
  }

  // ---------------------------------------------------------------- health and pickers
  async function loadHealth() {
    if (S.offline) return;
    try { S.health = await api("/api/health"); } catch (e) { S.health = null; }
    const h = S.health, chip = $("health");
    let cls = "ok", txt = "Ready";
    if (!h) { cls = "bad"; txt = "Server not reachable"; }
    else if (h.corpus.state === "loading") { cls = "warn"; txt = "Loading the corpus…"; }
    else if (h.corpus.state === "error") { cls = "bad"; txt = "Corpus error"; }
    else if (h.busy) { cls = "warn"; txt = "A run is going"; }
    else if (!h.env.keys) { cls = "warn"; txt = "Ready (no API keys: saved runs only)"; }
    chip.className = `health ${cls}`;
    chip.querySelector(".txt").textContent = txt;
    if (h) {
      $("healthPop").innerHTML = `<table class="kv">
        <tr><td>corpus</td><td>${esc(h.corpus.state)}${h.corpus.state === "ready" ? ` · ${num(h.corpus.chunks)} chunks · loaded in ${h.corpus.seconds}s` : ""}${h.corpus.error ? " · " + esc(h.corpus.error) : ""}<br>${esc(h.corpus.version)}</td></tr>
        <tr><td>keys file</td><td>${h.env.exists ? `${esc(h.env.file)}<br>${h.env.keys} key(s) · ${esc(h.env.models.join(", "))}` : "not found: live runs will fail; saved runs work"}</td></tr>
        <tr><td>cache</td><td>${num(h.cache_files)} saved model answers</td></tr>
        <tr><td>demo runs folder</td><td>${h.runs_writable ? "writable" : "NOT writable"}</td></tr>
        <tr><td>code version</td><td>${esc(h.code_version)}</td></tr>
        <tr><td>questions</td><td>${h.questions} FRAMES dev questions</td></tr></table>
        <div class="muted small">No API call is made by this check.</div>`;
    }
    setTimeout(loadHealth, h && h.corpus.state === "loading" ? 3000 : 15000);
    if (h && h.corpus.state === "ready" && Object.keys(S.paras).length === 0 && S.queue.length) prefetchParas(S.queue.map((q) => q.e));
  }

  async function loadTraces(selectPath) {
    S.traces = await api("/api/traces");
    const sel = $("traceSel"), keep = selectPath || sel.value;
    const folders = [...new Set(S.traces.map((t) => t.folder))];
    sel.innerHTML = folders.map((f) => `<optgroup label="${esc(f)}">${S.traces.filter((t) => t.folder === f).map((t) =>
      `<option value="${esc(t.path)}">${esc(t.name.replace(/_nvidia-[^_]*/, "").replace(/\.jsonl$/, ""))}</option>`).join("")}</optgroup>`).join("");
    if (keep && S.traces.some((t) => t.path === keep)) sel.value = keep;
  }

  async function onTraceChange(selectTask, selectCompare) {
    const path = $("traceSel").value;
    if (!path) return;
    const tasks = await api(`/api/tasks?path=${encodeURIComponent(path)}`);
    $("taskSel").innerHTML = tasks.map((t) => `<option value="${esc(t.task)}">${esc(t.task)} · ${esc(t.outcome)} · ${esc(t.question.slice(0, 80))}${t.question.length > 80 ? "…" : ""}</option>`).join("");
    if (selectTask) $("taskSel").value = selectTask;
    const tr = S.traces.find((t) => t.path === path);
    const others = S.traces.filter((t) => t.folder === tr.folder && t.path !== path);
    $("compareSel").innerHTML = `<option value="">nothing (one run)</option>` + others.map((t) => `<option value="${esc(t.path)}">${esc(t.name.replace(/_nvidia-[^_]*/, "").replace(/\.jsonl$/, ""))}</option>`).join("");
    const forced = others.find((t) => /frames-forced\d+_/.test(t.name) && t.name.split("_").pop() === tr.name.split("_").pop());
    $("compareSel").value = selectCompare !== undefined ? selectCompare : (isCglc(tr.arm) && forced ? forced.path : "");
    $("savedHint").textContent = `${tasks.length} questions in this file`;
  }

  function fillQuestions() {
    const f = $("qFilter").value.toLowerCase(), cur = $("qSel").value;
    $("qSel").innerHTML = S.questions.filter((q) => !f || q.id.includes(f) || q.question.toLowerCase().includes(f))
      .map((q) => `<option value="${esc(q.id)}">${esc(q.id)} · ${esc(q.question.slice(0, 110))}${q.question.length > 110 ? "…" : ""}</option>`).join("");
    if (cur) $("qSel").value = cur;
  }

  function setMode(m) {
    S.mode = m;
    document.querySelectorAll("#modeTabs button").forEach((b) => b.classList.toggle("on", b.dataset.mode === m));
    $("savedControls").classList.toggle("hidden", m !== "saved");
    $("runControls").classList.toggle("hidden", m !== "run");
  }

  // ---------------------------------------------------------------- events
  document.addEventListener("click", (ev) => {
    const hit = ev.target.closest(".hit-row");
    if (hit) {
      const key = hit.parentElement.dataset.hit;
      S.ui.open.has(key) ? S.ui.open.delete(key) : S.ui.open.add(key);
      render();
      return;
    }
    const mk = ev.target.closest(".mk");
    if (mk) {
      const q = Number(mk.dataset.q);
      setPos((S.mergeTo.get(q) ?? q) + 1, false);    // a merged search plays with its twin
      const el = document.getElementById(mk.dataset.card);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    const act = ev.target.closest("#player [data-act]");
    if (act) {
      const a = act.dataset.act;
      if (a === "play") play();
      else { play(false); if (a === "home") setPos(0); if (a === "end") setPos(S.queue.length); if (a === "next") next(); if (a === "back") back(); }
    }
  });
  document.addEventListener("toggle", (ev) => {
    const k = ev.target.dataset && ev.target.dataset.key;
    if (k) ev.target.open ? S.ui.details.add(k) : S.ui.details.delete(k);
  }, true);
  document.addEventListener("keydown", (ev) => {
    if (["INPUT", "SELECT", "TEXTAREA"].includes(ev.target.tagName)) return;
    const k = ev.key;
    if (k === " " || k === "ArrowRight") { ev.preventDefault(); play(false); next(); }
    else if (k === "ArrowLeft") { ev.preventDefault(); play(false); back(); }
    else if (k === "p" || k === "P") play();
    else if (k === "Home") { play(false); setPos(0); }
    else if (k === "End") { play(false); setPos(S.queue.length); }
    else if (k === "r" || k === "R") doReveal();
    else if (k === "f" || k === "F") document.body.classList.toggle("presenter");
    else if (k === "s" || k === "S") { S.ui.side = !S.ui.side; render(); }
  });

  $("presenterBtn").onclick = () => document.body.classList.toggle("presenter");
  $("sideBtn").onclick = () => { S.ui.side = !S.ui.side; render(); };
  $("sideTabs").onclick = (ev) => { const b = ev.target.closest("button"); if (b) { S.ui.tab = b.dataset.tab; render(); } };
  $("modeTabs").onclick = (ev) => { const b = ev.target.closest("button"); if (b) setMode(b.dataset.mode); };
  $("health").onclick = () => $("healthPop").classList.toggle("hidden");
  $("followChk").onchange = (ev) => (S.ui.follow = ev.target.checked);
  $("revealBtn").onclick = doReveal;
  $("exportBtn").onclick = doExport;
  $("pinBtn").onclick = doPin;
  $("openBtn").onclick = () => {
    const paths = [$("compareSel").value, $("traceSel").value].filter(Boolean);    // the comparison on the left, the chosen run on the right
    openSaved(paths, $("taskSel").value).catch((e) => alert(e.message));
  };
  $("traceSel").onchange = () => onTraceChange();
  $("qFilter").oninput = fillQuestions;
  $("armSel").onchange = () => { $("withForced").disabled = $("armSel").value === "forced"; };
  $("runBtn").onclick = startRun;
  $("stopBtn").onclick = async () => { if (S.live) await api(`/api/run/${S.live.id}/stop`, {}).catch(() => {}); };

  // ---------------------------------------------------------------- start
  async function boot() {
    if (window.DEMO_DATA) {                 // the exported file: everything is inside it, no server
      const d = window.DEMO_DATA;
      S.offline = d; S.meta = d.meta; S.paras = d.paragraphs;
      document.body.classList.add("offline");
      $("health").className = "health ok";
      $("health").querySelector(".txt").textContent = `Offline copy · exported ${d.exported}`;
      const infos = d.lanes.map((l, i) => ({ name: (d.experiments[i] || {}).arm || l.path.split("/").pop().split("_")[0], path: l.path }));
      load(infos, d.lanes.map((l) => lastAttempt(l.events).events), d.task, d.question, d.experiments, 0);
      return;
    }
    loadHealth();
    const [meta, questions] = await Promise.all([api("/api/meta"), api("/api/questions")]);
    S.meta = meta; S.questions = questions;
    $("armSel").innerHTML = meta.run_arms.map((a) => `<option>${a}</option>`).join("");
    $("capSel").innerHTML = meta.caps.map((c) => `<option${c === 20 ? " selected" : ""}>${c}</option>`).join("");
    fillQuestions();
    await loadTraces();
    // what to open first: the address (a refresh), then the pinned view, then the main FRAMES stage
    const h = new URLSearchParams(location.hash.slice(1));
    let task = h.get("task"), paths = h.get("paths") ? h.get("paths").split(",").map(decodeURIComponent) : null;
    if (!task) {
      const pin = await api("/api/pinned").catch(() => null);
      if (pin) { task = pin.task; paths = pin.paths; }
    }
    if (!task) {
      const c = S.traces.find((t) => isCglc(t.arm) && t.folder.endsWith("frames-dev")) || S.traces.find((t) => isCglc(t.arm)) || S.traces[0];
      if (c) {
        const f = S.traces.find((t) => t.folder === c.folder && /frames-forced\d+_/.test(t.name));
        const tasks = await api(`/api/tasks?path=${encodeURIComponent(c.path)}`);
        const done = tasks.find((t) => t.outcome !== "unfinished");
        if (done) { task = done.task; paths = f ? [f.path, c.path] : [c.path]; }
      }
    }
    if (task && paths) {
      const right = paths[paths.length - 1];
      $("traceSel").value = right;
      await onTraceChange(task, paths.length > 1 ? paths[0] : "");
      await openSaved(paths, task, "end").catch((e) => { S.question = e.message; render(); });
    } else {
      await onTraceChange();
      render();
    }
  }
  boot().catch((e) => { $("qText").textContent = "Could not start: " + e.message; });
}

if (typeof module !== "undefined") {
  module.exports = { reduce, newLane, lastAttempt, mergeQueue, lanesAt, splitPoint, mergedRows, verdictHTML, checkHeadline, S, recompute,
    timelineHTML, summaryHTML, contractPanelHTML, stripHTML, sideHTML, itemHTML };
}
