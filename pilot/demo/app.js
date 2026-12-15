/* CGLC demo page.

Everything shown is read from trace events (one JSON object per line, written by the run as it happens). One function,
reduce(lane, event), turns events into state; saved runs, live runs, stepping and the exported file all feed it the same
events, so they cannot disagree.

The page has one screen in three parts: the run and its questions (left), one question with its result and a turn strip
(top), and below that the story of the run next to the contract as it stands at the current step. Each fact is shown in
one place. Words for the audience are in the tables below; icons are in ICON. Gold (the reference answer) is not in any
trace; it arrives only on Reveal. */
"use strict";

// ============================================================================ plain words
const ARM_INFO = {
  cglc: "The full controller: a contract of facts to establish, checks at set events, leases of a few searches, and a gate every answer must pass.",
  forced: "No controller. One fixed rule: on the last turn only submit_answer is offered, so there is always an answer.",
  prompted: "forced, plus one written instruction to check every fact before answering. No controller.",
  base: "No controller. The worker decides when to stop; if the turns run out first, there is no answer.",
  closed: "No search at all: what the model answers from memory alone.",
};
// tone: t-ok passed, t-warn partial or not verified, t-bad refused, t-ctrl a controller step, t-mute nothing decided
const DECISIONS = {
  ALLOW_FINALIZE: { label: "Allowed", icon: "allow", tone: "t-ok", gloss: "Every gate condition holds, so the worker may finish." },
  CONTINUE: { label: "Continue", icon: "cont", tone: "t-ctrl", gloss: "A lease of a few more searches on the named items." },
  VERIFY: { label: "Verify", icon: "verify", tone: "t-warn", gloss: "An item looks doubtful or in conflict; the worker chooses how to check it." },
  REDIRECT: { label: "New angle", icon: "redirect", tone: "t-ctrl", gloss: "Work remains, but recent searches are not getting there: a different angle is suggested (never a query)." },
  ASK_USER: { label: "Ask user", icon: "user", tone: "t-ctrl", gloss: "Only the user could supply what is missing." },
  REPORT_BLOCKED: { label: "Not verified", icon: "unverified", tone: "t-warn", gloss: "The gate cannot pass with what is left. The best answer is passed on, marked; never counted as a success." },
  JUDGE_FAILED: { label: "Check failed", icon: "failed", tone: "t-mute", gloss: "The judge gave no usable report; nothing is decided on a guess." },
};
const REFUSED = { label: "Refused", icon: "refused", tone: "t-bad", gloss: "The proposed answer did not pass the gate." };
const TRIGGERS = {  // the checkpoint events of the architecture (doc 5.1): [short, full]
  finalize: ["answer proposed", "the worker proposed an answer (every answer is checked)"],
  lease: ["lease used up", "the searches or turns of the current lease were used up"],
  stall: ["searches stalled", "the last searches repeated earlier ones"],
  blocker: ["nothing found", "the last searches matched no paragraph at all"],
  tier: ["budget mark", "half, then three-quarters of the turns were used"],
  silence: ["long silence", "many searches passed with no check"],
  every_action: ["every search", "this setting checks after every search"],
};
const REASONS = {
  GATE_PASS: "every gate condition holds",
  GATE_PASS_VERIFIED_VALUE: "nothing new was read since a check that found every item supported, and the answer equals the checked value",
  BEST_VALUE_PER_BUDGET: "picked by the value-per-cost score among the allowed actions",
  FALLBACK_VERIFY: "no action scored above zero; the fallback order picks Verify first",
  FALLBACK_REDIRECT: "no action scored above zero; searches are stalled, so the fallback picks a new angle",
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
  JUDGE_UNUSABLE_ALLOWED_UNVERIFIED: "the check failed twice, so the answer goes through marked not verified",
};
const STATUS = {
  UNSEEN: { cls: "s-unseen", gloss: "nothing relevant read yet" },
  PARTIAL: { cls: "s-partial", gloss: "something relevant, not settled" },
  SUPPORTED: { cls: "s-supported", gloss: "a quote that code found in a paragraph the worker read" },
};
const GATE = [  // the conjunctive finalization gate (doc 7.1), as the trace logs it; true = "bad when set"
  ["terminal", "answer proposed"], ["process", "required steps done"], ["evidence", "every item quoted"],
  ["answer", "answer matches"], ["blocker", "nothing blocks", true],
];
const INTENT = { RESOLVE: "find support for", VERIFY: "check", REDIRECT: "try a new angle on", FINALIZE: "answer" };
const GLOSSARY = [
  ["Worker", "The model that searches and answers. It writes every search query and every answer."],
  ["Controller", "Code around the worker. It decides whether the worker may stop and says what is missing. It never writes a query or an answer."],
  ["Contract", "The facts (items) that each need evidence before an answer is allowed. Here it is either the benchmark's own sub-questions (an upper bound) or written by a model from the question alone (the real test). The worker never sees it."],
  ["Item status", "○ nothing relevant read · ◐ something relevant, not settled · ● a quote that code found in a paragraph the worker read."],
  ["Check", "The controller looks at the work: always when the worker proposes an answer, and when a lease is used up, searches stall or find nothing, a budget mark is crossed, or many searches pass unchecked."],
  ["Judge", "The model call inside a check. For each item it must copy the exact sentence that supports it. Code then verifies the quote; the judge's word alone is not enough."],
  ["Gate", "Five conditions every answer must pass: an answer was proposed, required steps are done, every item is quoted, the answer matches the evidence, and nothing blocks the task."],
  ["Lease", "Permission for a few more searches on named items: 1, 3 or 5. When it is used up, the next check comes."],
  ["Decisions", "Allowed (finish) · Continue · Verify · New angle · Refused (the answer goes back) · Not verified (the run ends; the answer is passed on, marked)."],
  ["Accepted ≠ correct", "Accepted means every item has a quote that code checked. It does not prove the answer is right; only Reveal says that."],
  ["Not verified", "The run ended without the gate passing. The best answer is still shown, marked, and never counted as a success."],
  ["Value-per-cost score", "Ranks the allowed next actions (Continue, Verify, New angle). It can never allow an answer."],
  ["Turn, step", "A turn is one model call of the worker; the cap is the most turns a run may use. A step is one thing that happens on this page."],
  ["Cache", "Every model answer is saved on disk, keyed by the exact request. The same request again gets the saved answer, with no API call."],
  ["Reveal", "The benchmark's reference answer. Neither the worker nor the controller ever sees it; it is used only for grading."],
];
const KEYS = [
  ["Space or →", "next step"], ["←", "step back"], ["P", "play or pause"], ["Home / End", "start / end"],
  ["J / K", "next / previous question"], ["/", "search questions"], ["L", "show or hide the question list"],
  ["R", "reveal the answer (at the end)"], ["F", "presenter view"], ["Esc", "close"],
];

// ============================================================================ icons (Lucide shapes, ISC licence; one stroke, 24-unit box)
const ICON = {
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  answer: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  allow: '<circle cx="12" cy="12" r="9"/><path d="m8.5 12 2.5 2.5 4.5-5"/>',
  refused: '<circle cx="12" cy="12" r="9"/><path d="m15 9-6 6M9 9l6 6"/>',
  cont: '<path d="M5 12h14"/><path d="m13 6 6 6-6 6"/>',
  redirect: '<path d="m15 14 5-5-5-5"/><path d="M4 20v-7a4 4 0 0 1 4-4h12"/>',
  verify: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  unverified: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4M12 17h.01"/>',
  failed: '<path d="M7.9 2h8.2L22 7.9v8.2L16.1 22H7.9L2 16.1V7.9Z"/><path d="M12 8v4M12 16h.01"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  none: '<circle cx="12" cy="12" r="9"/><path d="m5.6 5.6 12.8 12.8"/>',
  contract: '<path d="m3 5 2 2 3-3M3 12l2 2 3-3M3 19l2 2 3-3"/><path d="M12 6h9M12 13h9M12 20h9"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  play: '<path d="M7 4v16l13-8Z" fill="currentColor"/>',
  pause: '<path d="M7 4h3v16H7zM14 4h3v16h-3z" fill="currentColor"/>',
  first: '<path d="M18 19 9 12l9-7Z" fill="currentColor"/><path d="M6 5v14"/>',
  last: '<path d="m6 5 9 7-9 7Z" fill="currentColor"/><path d="M18 5v14"/>',
  prev: '<path d="m15 18-6-6 6-6"/>',
  next: '<path d="m9 18 6-6-6-6"/>',
  star: '<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2L12 17.3l-5.6 2.9 1.1-6.2L3 9.6l6.2-.9Z" fill="currentColor"/>',
  dots: '<circle cx="5" cy="12" r="1.6" fill="currentColor"/><circle cx="12" cy="12" r="1.6" fill="currentColor"/><circle cx="19" cy="12" r="1.6" fill="currentColor"/>',
  list: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>',
  present: '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
  zap: '<path d="M13 2 3 14h9l-1 8 10-12h-9Z"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="1" fill="currentColor"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>',
};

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
const plural = (n, word) => `${n} ${n === 1 ? word : /(ch|sh|s|x)$/.test(word) ? word + "es" : /[^aeiou]y$/.test(word) ? word.slice(0, -1) + "ies" : word + "s"}`;
const ratio = (a, b) => (b ? (a / b).toFixed(1).replace(/\.0$/, "") : "?");
const kTok = (n) => (n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));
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

const icon = (name, cls = "") => `<svg class="i${cls ? " " + cls : ""}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[name] || ""}</svg>`;
const dot = (st) => { const s = STATUS[st] || STATUS.UNSEEN; return `<span class="dot ${s.cls}" title="${esc(st)}: ${esc(s.gloss)}"></span>`; };
const clip = (s, n) => { s = String(s ?? ""); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
const armChip = (arm) => `<span class="arm ${isCglc(arm) ? "a-c" : "a-f"}" title="${esc(ARM_INFO[String(arm).replace(/-.*/, "")] || "")}">${esc(arm)}</span>`;
const norm = (a) => String(a ?? "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
const enc = encodeURIComponent;

// ============================================================================ the reducer
function newLane(info) {
  return {
    name: info.name, path: info.path, arm: null, meta: null, attempts: 0, lastError: null, contract: null, config: null,
    items: [], ledger: {}, receipts: [], lease: null, step: 0, maxSteps: null, seen: {}, pendingCall: null,
    workerCalls: 0, cachedCalls: 0, workerIn: 0, workerOut: 0, ctrlCost: null, contractCost: null, end: null, firstSpoke: null,
    seenChanges: new Set(),   // code_changes already shown at an earlier check, so each check shows only what is new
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
      const changes = e.code_changes || [];
      const newChanges = changes.filter((c) => !lane.seenChanges.has(c));
      const oldChanges = changes.filter((c) => lane.seenChanges.has(c));
      changes.forEach((c) => lane.seenChanges.add(c));
      push(lane, { kind: "check", row: e.step, actor: "controller", e, prev, fin, nSearches: before.length, nRead: read.size,
        newChanges, oldChanges, receiptsAt: lane.receipts }, qpos);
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
  const led = e.ledger || it.prev || null;   // a reused verdict has no ledger of its own: the one before it still holds
  const open = led ? Object.keys(led).filter((k) => led[k].status !== "SUPPORTED") : [];
  const conflict = e.ledger ? Object.keys(e.ledger).filter((k) => e.ledger[k].contradiction) : [];
  if (it.fin) {
    if (d === "ALLOW_FINALIZE") {
      if (r.includes("GATE_PASS_VERIFIED_VALUE")) return "Answer allowed: nothing new since the last check, and it equals the checked value";
      if (r.includes("JUDGE_UNUSABLE_ALLOWED_UNVERIFIED")) return "Answer let through, marked NOT VERIFIED: the evidence check failed twice";
      return "Answer allowed: every item has a quote that code found in a paragraph the worker read";
    }
    if (d === "VERIFY" && r.includes("JUDGE_UNUSABLE")) return "Answer not accepted yet: the evidence check could not be completed";
    const why = [], g = e.gate || {};
    if ((r.includes("EVIDENCE_GAP") || g.evidence === false) && open.length) why.push(`no checked quote yet for ${itemsText(open)}`);
    if (r.includes("CONTRADICTION")) why.push(`paragraphs conflict on ${itemsText(conflict)}`);
    if (r.includes("ANSWER_MISMATCH")) why.push("the answer does not match what the paragraphs say for the final item");
    if (r.includes("ANSWER_UNGROUNDED")) why.push("the answer is not stated in any paragraph read");
    else if (g.answer === false && !r.includes("ANSWER_MISMATCH")) why.push("the answer does not match the evidence");
    if (r.includes("PROCESS_DUTY") || g.process === false) why.push("a required step has not been done");
    if (g.blocker === true) why.push("a blocking condition applies");
    const because = why.join("; ") || (REASONS[r[0]] || "the gate did not pass");
    if (d === "REPORT_BLOCKED") {
      const tail = r.includes("NO_BUDGET_LEFT") ? ", and no turn is left to fix it" : r.includes("REFUSAL_LIMIT") ? ", after too many refusals"
        : r.includes("NO_NEW_EVIDENCE") && why.length ? ": the same answer again, nothing new read" : "";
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

/** The badge of a check: what happened to the worker. A refused answer is a refusal, whatever work decision (Continue,
 *  Verify, New angle) came with it; that decision is kept in `work`. */
function checkBadge(it) {
  const e = it.e, d = DECISIONS[e.decision] || { label: e.decision, icon: "info", tone: "t-mute", gloss: "" };
  if (it.fin && !["ALLOW_FINALIZE", "REPORT_BLOCKED", "JUDGE_FAILED", "ASK_USER"].includes(e.decision)) return { ...REFUSED, work: d };
  return { ...d, work: null };
}

/** The reason of a check in a few words, without repeating the decision. */
function checkReason(it) {
  const e = it.e, d = e.decision, t = e.lease ? e.lease.targets : [];
  const tail = (s) => s.replace(/^[^:]*:\s*/, "");
  if (it.fin) return tail(checkHeadline(it));
  if (d === "CONTINUE" && e.lease && e.lease.intent === "FINALIZE") return "every item is supported; the worker may answer";
  if (d === "CONTINUE") return `no checked quote yet for ${itemsText(t) || "some items"}`;
  if (d === "VERIFY") return `${itemsText(t) || "an item"} doubtful or in conflict`;
  if (d === "REDIRECT") return `${itemsText(t) || "items"} not settling`;
  return tail(checkHeadline(it));
}

const refusals = (lane) => lane.items.filter((i) => i.kind === "check" && checkBadge(i).label === REFUSED.label).length;
const laneTokens = (l) => l.workerIn + l.workerOut + (l.ctrlCost ? l.ctrlCost.prompt + l.ctrlCost.completion : 0);

/** How a run ended (or where it is), from its trace or from the outcome word /api/tasks gives. */
function outcomeInfo(outcome, arm) {
  if (outcome === "submitted") return isCglc(arm)
    ? { key: "accepted", label: "Accepted", icon: "allow", tone: "t-ok", title: "Every item has a quote that code found in a paragraph the worker read. Accepted is not the same as correct." }
    : { key: "submitted", label: "Submitted", sub: "unchecked", icon: "answer", tone: "t-mute", title: "No controller in this arm: nothing checked the answer." };
  if (outcome === "blocked") return { key: "blocked", label: "Not verified", icon: "unverified", tone: "t-warn", title: "Ended without the gate passing. The best answer is passed on, marked; never counted as a success." };
  if (outcome === "capped") return { key: "capped", label: "No answer", icon: "none", tone: "t-mute", title: "The turns ran out before an answer was proposed." };
  if (outcome === "error") return { key: "error", label: "Error", icon: "failed", tone: "t-bad", title: "The run stopped on an API error." };
  return { key: "running", label: outcome === "unfinished" ? "Unfinished" : "In progress", icon: "clock", tone: "t-mute", title: "" };
}
function outcomeOf(lane) {
  const o = outcomeInfo(lane.end ? lane.end.outcome : "running", lane.arm);
  if (lane.end && lane.end.outcome === "error") o.title = lane.end.error || o.title;
  return o;
}

// ============================================================================ page state
const S = {
  offline: null, meta: null, health: null, questions: [], traces: [], sets: [], set: null, rows: [], gen: 0, grades: null, report: null,
  cache: new Map(), paras: {}, pending: new Set(),
  infos: [], queue: [], pos: 0, lanes: [], full: [], sp: null, twins: [], unitEnd: new Map(), task: null, question: "",
  experiments: [], visibleQ: [], mergeTo: new Map(), reveal: null, live: null, playing: false, timer: null,
  ui: { open: new Set(), details: new Set(), list: true, presenter: false, follow: true, filter: "all", search: "", grades: false,
    drawer: false, tab: "glossary", storyArm: "all" },
};

/** Every turn any lane has, in order: 0 (before turn 1), 1, 2, …, "end". */
function rowsOf(lanes) {
  const set = new Set();
  lanes.forEach((l) => l.items.forEach((i) => set.add(i.row)));
  return [...set].sort((a, b) => (a === "end" ? 1e9 : a) - (b === "end" ? 1e9 : b));
}

/** Worker steps that are the same in both arms before the controller first speaks: drawn and played once. Only when
 *  splitPoint found the runs identical up to the split, turn by turn, stopping at the first turn that differs. */
function twinPairs(lanes, sp) {
  const out = [];
  if (!sp || !sp.same || lanes.length !== 2) return out;
  const until = sp.step === null ? Infinity : sp.step;
  const sig = (i) => i.kind === "search" ? "s|" + searchSig(i) : i.kind === "invalid" ? "i|" + (i.e.text || "")
    : i.kind === "toolerror" ? `t|${i.e.tool}|${i.e.reason}` : null;
  for (const row of rowsOf(lanes)) {
    if (typeof row !== "number" || row === 0) continue;
    if (row >= until) break;
    const w = lanes.map((l) => l.items.filter((i) => i.row === row && i.actor === "worker"));
    if (!w[0].length && !w[1].length) continue;
    if (w[0].length !== w[1].length || w[0].some((a, n) => !sig(a) || sig(a) !== sig(w[1][n]))) break;
    w[0].forEach((a, n) => out.push([a, w[1][n]]));
  }
  return out;
}

const UNIT_TAIL = ["note", "refusal", "accept"];

function recompute() {
  S.full = lanesAt(S.infos, S.queue, S.queue.length);
  S.sp = splitPoint(S.full);
  S.twins = twinPairs(S.full, S.sp);
  // A twin pair is one step: the earlier is played together with the later.
  S.mergeTo = new Map();
  S.twins.forEach(([a, b]) => S.mergeTo.set(Math.min(a.qpos, b.qpos), Math.max(a.qpos, b.qpos)));
  // A check and the message it sends are one step too, so the reason and the message are read together.
  S.unitEnd = new Map();
  const absorbed = new Set();
  S.full.forEach((lane) => lane.items.forEach((it, n) => {
    if (it.kind !== "check") return;
    let end = it.qpos;
    for (let k = n + 1; k < lane.items.length && lane.items[k].row === it.row && UNIT_TAIL.includes(lane.items[k].kind); k++) {
      end = lane.items[k].qpos;
      absorbed.add(end);
    }
    S.unitEnd.set(it.qpos, end);
  }));
  S.visibleQ = S.full.flatMap((l) => l.items.map((i) => i.qpos)).filter((q) => !S.mergeTo.has(q) && !absorbed.has(q)).sort((a, b) => a - b);
  S.lanes = lanesAt(S.infos, S.queue, S.pos);
}
const stepEnd = (q) => S.unitEnd.get(q) ?? S.mergeTo.get(q) ?? q;

/** The item played last, and its turn. */
function latestItem() {
  let best = null;
  S.lanes.forEach((l) => l.items.forEach((i) => { if (!best || i.qpos > best.qpos) best = i; }));
  return best;
}

// ============================================================================ the question head
function goldDocs() {
  return S.reveal ? new Set(S.reveal.docs.map((d) => d.doc)) : null;
}
function revealLane(lane) {
  return S.reveal ? S.reveal.lanes.find((l) => l.path === lane.path) : null;
}

function gradeHTML(g) {
  if (!g) return "";
  const ok = g.correct === true, bad = g.correct === false;
  const word = g.how === "no answer" ? "no answer" : ok ? "correct" : bad ? "wrong" : "not graded";
  return `<span class="grade ${ok ? "g-ok" : bad ? "g-bad" : ""}" title="${esc(g.how || "")}${g.reason ? ": " + esc(g.reason) : ""}">${icon(ok ? "check" : bad ? "x" : "info")}${word}</span>`;
}

/** One sentence on why the comparison came out as it did. Only once every run has ended. */
function whyText() {
  const L = S.lanes;
  if (!L.length || !L.every((l) => l.end)) return "";
  const out = [], sp = S.sp, c = L.find((l) => isCglc(l.arm));
  if (sp && !sp.same) out.push("Not a paired comparison: the runs already differ before the controller first speaks.");
  else if (sp && sp.step === null) out.push(`The controller never spoke to the worker; it only checked the answer.`);
  else if (sp && sp.step > 1) out.push(`Both arms made the same ${plural(sp.searches, "search")} until turn ${sp.step}, when the controller first spoke.`);
  if (c) {
    const e = c.end, nRef = refusals(c), nNew = c.items.filter((i) => i.kind === "check" && i.e.decision === "REDIRECT").length;
    const reason = fixIds(String(e.unverified || "").replace(/^NOT VERIFIED:\s*/i, "").replace(/\.$/, ""));
    if (e.outcome === "blocked") out.push(`${c.arm} ended not verified${nRef ? ` after ${plural(nRef, "refusal")}` : ""}${reason ? `: ${reason}` : ""}.`);
    else if (e.outcome === "submitted" && nRef) out.push(`${c.arm} was accepted after ${plural(nRef, "refusal")}.`);
    else if (e.outcome === "capped") out.push(`${c.arm} ran out of turns before proposing an answer${nNew ? `, after ${plural(nNew, "new angle")}` : ""}.`);
  }
  return out.join(" ");
}

function armRowHTML(l) {
  const o = outcomeOf(l), done = !!l.end;
  let ans = done ? l.end.answer : null, draft = false;
  if (!done) {
    const last = [...l.items].reverse().find((i) => ["proposal", "final", "invalid"].includes(i.kind));
    if (last && last.kind === "invalid") { ans = last.e.text && last.e.text.length < 80 ? last.e.text : null; draft = !!ans; }
    else if (last) ans = last.answer;
  }
  const ctl = l.ctrlCost ? l.ctrlCost.prompt + l.ctrlCost.completion : 0, tok = laneTokens(l), nRef = refusals(l);
  let times = "";
  if (isCglc(l.arm) && S.lanes.length === 2 && S.lanes.every((x) => x.end)) {
    const b = S.lanes.find((x) => x !== l);
    times = ` · ${ratio(tok, laneTokens(b))}× ${esc(b.arm)}`;
  }
  const rl = revealLane(l);
  const ansHTML = ans ? (draft ? `<span class="draft" title="written in a reply without a tool call; not submitted">draft “${esc(ans)}”</span>` : `“${esc(ans)}”`) : '<span class="muted">—</span>';
  return `<div class="armrow">${armChip(l.arm || l.name)}<span class="ans">${ansHTML}</span>
    <span class="out ${o.tone}" title="${esc(o.title)}">${icon(o.icon)}${o.label}${o.sub ? ` <span class="sub">${o.sub}</span>` : ""}${nRef ? ` <span class="sub">after ${plural(nRef, "refusal")}</span>` : ""}</span>
    <span class="nums" title="${ctl ? `worker ${num(tok - ctl)} + controller ${num(ctl)} tokens` : `${num(tok)} tokens`}">${l.meta ? `${done ? l.end.steps : l.step || 0} of ${l.maxSteps} turns` : ""}${tok ? ` · ${kTok(tok)} tokens` : ""}${times}</span>
    <span class="gcell">${rl && done ? gradeHTML(rl.grade) : ""}</span></div>`;
}

function refHTML() {
  if (!S.reveal) return "";
  const parts = S.full.map((l) => {
    const rl = revealLane(l);
    if (!rl) return "";
    const read = new Set(rl.docs_read);
    return `${esc(l.arm)} ${S.reveal.docs.filter((d) => read.has(d.doc)).length} of ${S.reveal.docs.length}`;
  }).filter(Boolean);
  const titles = S.reveal.docs.map((d) => d.title || "article " + d.doc).join("\n");
  return `<div class="ref">${icon("star")}<span>Reference</span><b>“${esc(S.reveal.answer)}”</b>
    <span class="ref-sub" title="${esc(titles)}">needed articles read: ${parts.join(", ")}</span></div>`;
}

function headHTML() {
  if (!S.task) return '<p class="empty">Pick a question on the left.</p>';
  const atEnd = S.pos >= S.queue.length && (!S.live || S.live.finished);
  const meta = [`<span class="qid">${esc(S.task)}</span>`];
  const c = S.full.find((l) => l.contract);
  if (c) meta.push(plural(c.contract.items.length, "contract item"));
  const cap = S.full.find((l) => l.maxSteps);
  if (cap) meta.push(`cap ${cap.maxSteps} turns`);
  const live = S.live ? liveHTML() : "";
  const actions = `${S.offline || S.live || (S.meta && S.meta.live === false) ? "" : `<button class="btn ghost" data-act="live" title="Run this question again, live">${icon("zap")}Run live</button>`}
    <button class="btn" data-act="reveal"${S.reveal || !atEnd ? " disabled" : ""} title="${atEnd ? "Show the reference answer and the grades (R)" : "Play to the end first"}">${S.reveal ? "Revealed" : "Reveal answer"}</button>`;
  const why = whyText();
  return `<div class="qmeta">${meta.join('<span class="sep">·</span>')}${live}<span class="grow"></span>${actions}</div>
    <h1 class="qtext">${esc(S.question)}</h1>
    <div class="armrows">${S.lanes.map(armRowHTML).join("")}</div>
    ${why ? `<p class="why">${esc(why)}</p>` : ""}${refHTML()}`;
}

function liveHTML() {
  const L = S.live, st = L.status && L.status.arms;
  if (!st) return "";
  const states = Object.values(st), secs = Math.max(0, ...states.map((a) => a.seconds || 0));
  const text = L.console.flat().join("\n");
  let phase = "starting: loading the corpus";
  if (/checking \d+ key/.test(text)) phase = "checking the API key";
  if (/running \d+ question/.test(text)) phase = "running";
  if (L.finished) phase = states.some((a) => a.state === "failed") ? "failed: see Details › Console" : states.some((a) => a.state === "stopped") ? "stopped" : "finished";
  const spin = L.finished ? "" : '<span class="spin"></span>';
  const btn = L.finished ? (L.setKey ? `<button class="btn small" data-act="openLiveSet">Open its run</button>` : "") : `<button class="btn small danger" data-act="stop">${icon("stop")}Stop</button>`;
  return `<span class="livechip">${spin}Live · ${esc(phase)} · ${secs}s ${btn}</span>`;
}

// ============================================================================ the strip (one row per arm, one column per turn; it is also the map to click)
function markHTML(i, lane) {
  const fut = i.qpos >= S.pos ? " fut" : "";
  let inner, tone = "", title;
  if (i.kind === "search") { inner = '<i class="m-dot"></i>'; title = `search “${i.e.query}”`; }
  else if (i.kind === "proposal" || i.kind === "final") { inner = icon("answer"); tone = "t-ink"; title = `answer “${i.answer}”`; }
  else if (i.kind === "invalid") { inner = '<i class="m-dash"></i>'; title = "a reply without a tool call"; }
  else if (i.kind === "toolerror") { inner = icon("failed"); tone = "t-mute"; title = "tool error"; }
  else if (i.kind === "contract" || i.kind === "fallback") { inner = icon("contract"); tone = "t-ctrl"; title = "the contract is written"; }
  else if (i.kind === "check") { const b = checkBadge(i); inner = icon(b.icon); tone = b.tone; title = `check: ${b.label}`; }
  else { const o = outcomeOf(lane); inner = icon(o.icon); tone = o.tone; title = `end: ${o.label}`; }
  const where = i.row === 0 ? "before turn 1" : i.row === "end" ? "" : `turn ${i.row}: `;
  return `<button class="mk ${tone}${fut}" data-q="${i.qpos}" title="${esc(where + title)}" aria-label="${esc(where + title)}">${inner}</button>`;
}

function stripHTML() {
  if (!S.full.length) return "";
  const rows = rowsOf(S.full), sp = S.sp, cur = latestItem(), now = cur ? cur.row : null;
  const shared = new Set(S.twins.map(([a]) => a.row));
  const tracks = [];
  S.full.forEach((lane, L) => {
    tracks.push({ L, label: armChip(lane.arm || lane.name), kinds: ["search", "proposal", "final", "invalid", "toolerror", "end", "error"] });
    if (isCglc(lane.arm)) tracks.push({ L, label: '<span class="trk-sub">controller</span>', kinds: ["contract", "fallback", "check"] });
  });
  const colCls = (r) => `${r === now ? " now" : ""}${shared.has(r) ? " shared" : ""}${sp && sp.step !== null && r === sp.step ? " split" : ""}`;
  let h = '<div class="trk-corner">turn</div>' + rows.map((r) => `<div class="trk-turn${colCls(r)}">${r === 0 ? "·" : r === "end" ? "end" : r}</div>`).join("");
  const seen = new Set();
  for (const t of tracks) {
    const lane = S.full[t.L];
    h += `<div class="trk-label">${t.label}</div>`;
    h += rows.map((r) => `<div class="trk-cell${colCls(r)}">${lane.items.filter((i) => i.row === r && t.kinds.includes(i.kind)).map((i) => {
      seen.add(i.kind === "check" ? checkBadge(i).label : i.kind);
      return markHTML(i, lane);
    }).join("")}</div>`).join("");
  }
  const key = [["search", '<i class="m-dot"></i>', "search"], ["proposal", `<span class="t-ink">${icon("answer")}</span>`, "answer"],
    ["final", `<span class="t-ink">${icon("answer")}</span>`, "answer"], ["invalid", '<i class="m-dash"></i>', "no tool call"]]
    .concat([DECISIONS.CONTINUE, DECISIONS.VERIFY, DECISIONS.REDIRECT, REFUSED, DECISIONS.ALLOW_FINALIZE, DECISIONS.REPORT_BLOCKED, DECISIONS.JUDGE_FAILED]
      .map((d) => [d.label, `<span class="${d.tone}">${icon(d.icon)}</span>`, d.label.toLowerCase()]));
  const shown = new Set();
  const legend = key.filter(([k, , w]) => seen.has(k) && !shown.has(w) && shown.add(w)).map(([, g, w]) => `<span>${g}${w}</span>`).join("")
    + (shared.size ? '<span><i class="m-shared"></i>same in both arms</span>' : "");
  return `<div class="trk-scroll"><div class="trk" style="grid-template-columns: 6.2rem repeat(${rows.length}, minmax(1.9rem, max-content))">${h}</div></div>
    <div class="trk-legend">${legend}</div>`;
}

// ============================================================================ the story (one column, in the order things happened)
/** The steps played so far, each once: twins are one unit marked "both", a check carries the message it sent. */
function storyUnits() {
  const sp = S.sp, drop = new Set(), both = new Map();
  if (sp) S.twins.forEach((pr) => { drop.add(pr[1 - sp.ctrl].qpos); both.set(pr[sp.ctrl].qpos, pr[1 - sp.ctrl].qpos); });
  const all = [];
  S.lanes.forEach((lane, L) => lane.items.forEach((it, n) => all.push({ L, lane, it, n })));
  all.sort((a, b) => a.it.qpos - b.it.qpos);
  const units = [], absorbed = new Set();
  for (const x of all) {
    if (drop.has(x.it.qpos) || absorbed.has(x.it.qpos)) continue;
    const u = { L: x.L, lane: x.lane, it: x.it, both: both.has(x.it.qpos), qs: [x.it.qpos], tail: [] };
    if (u.both) u.qs.push(both.get(x.it.qpos));
    if (x.it.kind === "check") {
      for (let k = x.n + 1; k < x.lane.items.length; k++) {
        const y = x.lane.items[k];
        if (y.row !== x.it.row || !UNIT_TAIL.includes(y.kind)) break;
        u.tail.push(y); u.qs.push(y.qpos); absorbed.add(y.qpos);
      }
    }
    units.push(u);
  }
  return units;
}

/** Units grouped by turn and arm; turns of routine searching by the same arm are folded into one block. */
function storyBlocks(units) {
  const blocks = [];
  for (const u of units) {
    const arm = u.both ? "both" : u.L, last = blocks[blocks.length - 1];
    if (last && last.row === u.it.row && last.arm === arm) last.units.push(u);
    else blocks.push({ row: u.it.row, rows: [u.it.row], arm, units: [u] });
  }
  const routine = (b) => typeof b.row === "number" && b.row > 0 && b.units.every((u) => ["search", "invalid", "toolerror"].includes(u.it.kind));
  const out = [];
  for (const b of blocks) {
    const prev = out[out.length - 1];
    if (prev && prev.arm === b.arm && routine(prev) && routine(b)) { prev.units.push(...b.units); prev.rows.push(b.row); }
    else out.push(b);
  }
  return out;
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

function callLine(c) {
  if (!c) return "";
  const u = c.usage || {};
  return `<div class="fine">model call · ${num(u.prompt_tokens)} tokens in, ${num(u.completion_tokens)} out${c.cached ? " · from the cache" : ` · ${c.latency_s}s`}</div>`;
}

function hitHTML(h, it, lane, L) {
  const key = `h:${L}:${it.id}:${h.idx}`, open = S.ui.open.has(key), gold = goldDocs();
  const cited = lane.receipts.filter((r) => r.paragraph === h.idx);
  const neverRead = lane.end && lane.end.steps !== undefined && it.row >= lane.end.steps;
  const tags = [];
  if (cited.length) {
    const items = [...new Set(cited.map((r) => r.item).filter((x) => x != null))];
    tags.push(`<span class="tag t-cited">cited · ${items.length ? itemsText(items) : "evidence"}</span>`);
  }
  if (gold && gold.has(h.doc ?? h.idx)) tags.push(`<span class="tag t-gold" title="the benchmark lists this article as needed">${icon("star")}needed</span>`);
  if (h.seenAt !== undefined) tags.push(`<span class="tag">seen at turn ${h.seenAt}</span>`);
  if (neverRead) tags.push('<span class="tag" title="made on the last turn">never read</span>');
  const p = S.paras[h.idx];
  let body = "";
  if (open) {
    if (!p) body = '<div class="para muted">loading the paragraph…</div>';
    else {
      const m = markQuotes(p.text, cited.map((r) => r.quote));
      body = `<div class="para"><div class="para-text">${m.html}</div>
        ${m.missing.map((q) => `<div class="para-quote">Cited, matched near-verbatim by code: “${esc(q)}”</div>`).join("")}
        <div class="fine">The exact text the worker received · id ${h.idx}</div></div>`;
    }
  }
  return `<div class="hit${open ? " open" : ""}${cited.length ? " cited" : ""}">
    <button class="hit-row" data-toggle="${key}" data-para="${h.idx}" title="BM25 score ${Number(h.score).toFixed(1)}"><span class="hit-id">${h.idx}</span><span class="hit-title">${esc(p ? p.title : "paragraph " + h.idx)}</span>${tags.join("")}</button>${body}</div>`;
}

function searchHTML(u) {
  const it = u.it, lane = u.lane, key = `s:${u.L}:${it.id}`, open = S.ui.open.has(key);
  const fresh = it.hits.filter((h) => h.seenAt === undefined).length;
  const cited = it.hits.some((h) => lane.receipts.some((r) => r.paragraph === h.idx));
  const gold = goldDocs(), nGold = gold ? it.hits.filter((h) => gold.has(h.doc ?? h.idx)).length : 0;
  const meta = !it.hits.length ? '<span class="meta warn">nothing matched</span>'
    : fresh === 0 ? `<span class="meta warn">nothing new</span>` : `<span class="meta">${fresh} new of ${it.hits.length}</span>`;
  return `<div class="ln search${open ? " open" : ""}">
    <button class="ln-main" data-toggle="${key}" aria-expanded="${open}">${icon("search", "t-faint")}<span class="query">${esc(it.e.query)}</span>${meta}${cited ? '<span class="tag t-cited">cited</span>' : ""}${nGold ? `<span class="tag t-gold">${icon("star")}${nGold}</span>` : ""}</button>
    ${open ? `<div class="hits">${it.hits.map((h) => hitHTML(h, it, lane, u.L)).join("") || '<div class="muted">No paragraph matched this query.</div>'}${callLine(it.call)}</div>` : ""}</div>`;
}

function bubble(text, caption) {
  return `<div class="bubble"><div class="bubble-cap">${caption}</div>${esc(text)}</div>`;
}

function details(key, summary, inner) {
  if (!inner) return "";
  return `<details data-key="${key}"${S.ui.details.has(key) ? " open" : ""}><summary>${summary}</summary><div class="det">${inner}</div></details>`;
}

function scoresHTML(e) {
  if (!e.scores || !Object.keys(e.scores).length) return "";
  const rows = Object.entries(e.scores).map(([a, s]) => `<tr class="${a === e.decision ? "chosen" : ""}">
    <td>${esc((DECISIONS[a] || { label: a }).label)}</td><td>${s.feasible ? "yes" : "no"}</td><td>${s.delta}</td><td>${s.psi} <span class="muted">(V ${s.V}, R ${s.R}, G ${s.G}, L ${s.L})</span></td>
    <td>${s.pi}</td><td>${s.u}</td><td><b>${s.r}</b></td><td>${s.cap}</td></tr>`).join("");
  return `<div class="scroll-x"><table class="scores"><tr><th>action</th><th>allowed</th><th>progress</th><th>adjustment <span class="muted">(verify, new angle, gap, loop)</span></th><th>budget penalty</th><th>value</th><th>value per cost</th><th>lease</th></tr>${rows}</table></div>
    <p class="fine">The score only ranks the allowed next actions; it can never allow an answer.</p>`;
}

function gateHTML(g) {
  return `<div class="gate">${GATE.map(([k, label, bad]) => {
    const ok = bad ? !g[k] : !!g[k];
    return `<span class="gchip ${ok ? "ok" : "no"}">${icon(ok ? "check" : "x")}${label}</span>`;
  }).join("")}</div>`;
}

/** Which items changed status at this check, and how many of the judge's claims code overruled. */
function changesHTML(it, lane) {
  const e = it.e, c = lane.contract, out = [];
  if (!e.ledger || !c) return "";
  for (const o of c.items) {
    const was = it.prev && it.prev[o.id] ? it.prev[o.id].status : "UNSEEN", now = (e.ledger[o.id] || {}).status || "UNSEEN";
    if (was !== now) out.push(`<span class="chg">item ${itemNo(o.id)} ${dot(was)}<span class="arr">→</span>${dot(now)}</span>`);
    if ((e.ledger[o.id] || {}).contradiction) out.push(`<span class="chg bad">conflict on item ${itemNo(o.id)}</span>`);
  }
  const n = (it.newChanges || []).length;
  if (n) out.push(`<span class="chg bad" title="${esc(it.newChanges.map(codeNote).join("\n"))}">code overruled ${plural(n, "judge claim")}</span>`);
  return out.length ? `<div class="chgs">${out.join("")}</div>` : "";
}

function checkDetailsHTML(it, lane) {
  const e = it.e, b = checkBadge(it), p = [];
  const trig = (e.triggers || []).map((t) => (TRIGGERS[t] || [t, t])[1]).join("; ");
  if (trig) p.push(`<p><b>Why the check ran:</b> ${esc(trig)}.</p>`);
  if (b.work) p.push(`<p><b>Next:</b> ${esc(b.work.label)}. ${esc(b.work.gloss)}</p>`);
  if (it.fin && e.gate) p.push(gateHTML(e.gate));
  const last = lane.contract && lane.contract.items[lane.contract.items.length - 1];
  const lastVal = last && e.ledger && e.ledger[last.id] && e.ledger[last.id].value;
  if (it.fin && e.draft != null && lastVal) p.push(`<p><b>Proposed</b> “${esc(e.draft)}” · ${last.kind === "compute" ? "judge's calculation" : "judge's value"} for item ${itemNo(last.id)}: “${esc(lastVal)}”</p>`);
  if ((it.newChanges || []).length) p.push(`<p><b>Code overruled the judge:</b></p><ul>${it.newChanges.map((c) => `<li title="as logged: ${esc(c)}">${esc(codeNote(c))}</li>`).join("")}</ul>`);
  if ((it.oldChanges || []).length) p.push(`<p class="fine">${plural(it.oldChanges.length, "overrule")} repeated from earlier checks.</p>`);
  if (e.lease) p.push(`<p><b>Lease:</b> ${esc(leaseLine(e.lease, lane.config))}</p>`);
  if (e.decision === "REDIRECT" && e.alternative) p.push(`<p><b>Angle from the judge:</b> “${esc(e.alternative)}” <span class="muted">(filtered for names and numbers not seen in the question, contract or paragraphs; a direction, never a query)</span></p>`);
  const reasons = (e.reasons || []).map((r) => REASONS[r] || r);
  if (reasons.length) p.push(`<p><b>Rule:</b> ${esc(reasons.join("; "))}.</p>`);
  p.push(scoresHTML(e));
  const judge = e.judge
    ? (e.judge.calls ? `Judge: ${plural(e.judge.calls, "model call")}, ${num(e.judge.prompt)} tokens in, ${num(e.judge.completion)} out, ${e.judge.latency_s}s.`
      : e.reused_judgment ? "No judge call: the same answer on the same evidence, so the previous verdict was reused." : "No judge call: nothing has been read yet.")
    : e.reused ? `No judge call: ${esc(e.reused)}.` : e.judge_problem ? `The judge's report was unusable: ${esc(e.judge_problem)}.` : "";
  const saw = `It saw the question, the contract, the ledger with its quotes, the lease, ${plural(it.nSearches, "search")} and ${it.nRead > 40 ? `40 of ${it.nRead} paragraphs (those cited and the newest)` : plural(it.nRead, "paragraph")}${it.fin ? ", and the proposed answer" : ""}; never the worker's reasoning or the reference answer.`;
  p.push(`<p class="fine">${judge} ${e.judge && e.judge.calls ? saw : ""} ${e.cost ? `Controller so far: ${plural(e.cost.calls, "model call")}, ${num(e.cost.prompt + e.cost.completion)} tokens. Turns left: ${e.turns_left}.` : ""}</p>`);
  return p.join("");
}

function checkHTML(u, repeat) {
  const it = u.it, b = checkBadge(it), key = `${u.L}:${it.id}`;
  const trig = (it.e.triggers || []).map((t) => (TRIGGERS[t] || [t])[0]).join(", ");
  const ends = it.e.decision === "REPORT_BLOCKED";
  const bubbles = u.tail.filter((x) => x.kind === "note" || x.kind === "refusal")
    .map((x) => bubble(x.kind === "note" ? x.e.text : x.e.feedback, ends ? "Last message to the worker; the run ends" : "Sent to the worker")).join("");
  const head = `<div class="ck-head ${b.tone}">${icon(b.icon)}<b>${b.label}</b><span class="ck-why">${repeat ? "same reason and message as before" : esc(checkReason(it))}</span>${trig ? `<span class="ck-trig">${esc(trig)}</span>` : ""}</div>`;
  if (repeat) return `<div class="unit ck repeat">${head}${details(key, "Show", bubbles + checkDetailsHTML(it, u.lane))}</div>`;
  return `<div class="unit ck">${head}${bubbles}${changesHTML(it, u.lane)}${details(key, "Details", checkDetailsHTML(it, u.lane))}</div>`;
}

function unitHTML(u, repeat) {
  const it = u.it, e = it.e || {};
  switch (it.kind) {
    case "search": return searchHTML(u);
    case "check": return checkHTML(u, repeat);
    case "proposal": return `<div class="ln">${icon("answer", "t-ink")}<span>Proposes <b class="ans">“${esc(it.answer)}”</b></span></div>`;
    case "final": return `<div class="ln">${icon("answer", "t-ink")}<span>Submits <b class="ans">“${esc(it.answer)}”</b> <span class="muted">unchecked</span></span></div>`;
    case "invalid": return `<div class="ln mute">${'<i class="m-dash"></i>'}<span>No tool call${e.text ? `: <span class="muted">“${esc(clip(e.text, 140))}”</span>` : ""} <span class="fine" title="${esc(S.meta ? S.meta.reminder : "")}">· got the standard reminder</span></span></div>`;
    case "toolerror": return `<div class="ln mute">${icon("failed")}<span>Tool error: ${esc(e.tool || "?")}, ${esc(e.reason)}</span></div>`;
    case "note": return bubble(e.text, it.actor === "rule" ? `Fixed rule of the ${esc(u.lane.arm)} arm` : "Sent to the worker");
    case "refusal": return bubble(e.feedback, "Sent to the worker");
    case "accept": return "";
    case "contract": {
      const c = e.contract, refused = e.contract_refused_replies || [];
      return `<div class="ln">${icon("contract", "t-ctrl")}<span>Contract written: ${plural(c.items.length, "item")}, from the question alone${refused.length ? ` <span class="muted" title="${esc(refused.map(fixIds).join("\n"))}">· code refused ${plural(refused.length, "first draft")}</span>` : ""}</span></div>`;
    }
    case "fallback": return `<div class="ln warn">${icon("unverified")}<span>Writing the contract failed, so the whole question is the only item.</span></div>`;
    case "end": { const o = outcomeOf(u.lane); return `<div class="ln ${o.tone}">${icon(o.icon)}<span>Ends: <b>${o.label}</b>${e.answer ? ` with “${esc(e.answer)}”` : ""} <span class="muted">· ${e.steps} turns, ${plural(e.searches || 0, "search")}</span></span></div>`; }
    case "error": return `<div class="ln t-bad">${icon("failed")}<span>Stopped on an API error <span class="muted">${esc(clip(e.error, 160))}</span></span></div>`;
    default: return "";
  }
}

function storyHTML() {
  if (!S.full.length) return "";
  const two = S.full.length === 2;
  const seg = two ? `<div class="seg" role="group" aria-label="Show">${[["all", "both arms"], ...S.full.map((l, L) => [String(L), l.arm || l.name])]
    .map(([k, w]) => `<button data-story-arm="${k}" class="${S.ui.storyArm === k ? "on" : ""}">${esc(w)}</button>`).join("")}</div>` : "";
  const units = storyUnits();
  const head = `<div class="pane-head"><h2>What happened</h2>${seg}</div>`;
  if (!units.length) return head + '<p class="empty">Press <kbd>Space</kbd> or Play to start.</p>';
  const nowQ = S.pos - 1, lastSig = {};
  const blocks = storyBlocks(units).filter((b) => S.ui.storyArm === "all" || b.arm === "both" || String(b.arm) === S.ui.storyArm);
  const body = blocks.map((b) => {
    const label = b.rows.length > 1 ? `Turns ${b.rows[0]}–${b.rows[b.rows.length - 1]}` : b.row === 0 ? "Before turn 1" : b.row === "end" ? "End" : `Turn ${b.row}`;
    const arm = b.arm === "both" ? '<span class="arm a-b">both arms</span>' : armChip(S.lanes[b.arm].arm || S.lanes[b.arm].name);
    const isNow = b.units.some((u) => nowQ >= Math.min(...u.qs) && nowQ <= Math.max(...u.qs));
    const inner = b.units.map((u) => {
      let repeat = false;
      if (u.it.kind === "check") {
        const sig = checkBadge(u.it).label + "|" + checkReason(u.it) + "|" + u.tail.map((x) => x.e.text || x.e.feedback || "").join("|");
        repeat = lastSig[u.L] === sig;
        lastSig[u.L] = sig;
      }
      const isU = nowQ >= Math.min(...u.qs) && nowQ <= Math.max(...u.qs);
      const html = unitHTML(u, repeat);
      return isU ? `<div class="cur">${html}</div>` : html;
    }).join("");
    return `<section class="blk${isNow ? " now" : ""}"><div class="blk-head"><span class="blk-turn">${label}</span>${arm}</div>${inner}</section>`;
  }).join("");
  return head + `<div class="blocks">${body || '<p class="empty">Nothing from this arm yet.</p>'}</div>`;
}

// ============================================================================ the contract, as it stands at the current step
function valueHTML(o, st, recs) {
  if (!st || !st.value) return "";
  if (o.kind === "compute") return `<span class="val claim" title="The judge wrote this result; code checks only that a value is present and does not replay the arithmetic">judge calculated “${esc(st.value)}”</span>`;
  if (st.status === "SUPPORTED" && recs.length) return `<span class="val">“${esc(st.value)}”</span>`;
  return `<span class="val claim" title="The judge's word: no quote checked by code covers it yet">judge says “${esc(st.value)}”</span>`;
}

function contractHTML() {
  const lane = S.lanes.find((l) => isCglc(l.arm || l.name));
  if (!lane) return "";
  const where = lane.end ? "final" : `at turn ${lane.step || 0}`;
  const head = `<div class="pane-head"><h2 title="Written by a model from the question alone, before any search. The worker never sees it.">Contract</h2><span class="muted">${lane.contract ? where : ""}</span></div>`;
  if (!lane.contract) return head + '<p class="empty">Written before turn 1, from the question alone.</p>';
  const c = lane.contract, cfg = lane.config || {}, led = lane.ledger;
  const checks = lane.items.filter((i) => i.kind === "check"), lastCk = checks[checks.length - 1];
  const items = c.items.map((o, n) => {
    const st = led[o.id] || {}, status = st.status || "UNSEEN", rec = (lane.receipts || []).filter((r) => r.item === o.id);
    const was = lastCk && lastCk.e.ledger ? (lastCk.prev && lastCk.prev[o.id] ? lastCk.prev[o.id].status : "UNSEEN") : status;
    const changed = was !== status;
    const over = lastCk ? (lastCk.newChanges || []).filter((x) => x.startsWith(o.id + ":")).map((x) => codeNote(x).replace(/^Item \d+: /, "")) : [];
    const deps = o.depends && o.depends.length ? ` <span class="muted">(uses ${itemsText(o.depends)})</span>` : "";
    return `<li class="citem${changed ? " changed" : ""}"><div class="ci-head"><span class="ci-n">${n + 1}</span>${changed ? `${dot(was)}<span class="arr">→</span>` : ""}${dot(status)}
        <span class="ci-text">${esc(o.text)}${deps}</span>${st.contradiction ? '<span class="chg bad">conflict</span>' : ""}</div>
      ${st.value ? `<div class="ci-val">${valueHTML(o, st, rec)}</div>` : ""}
      ${rec.map((r) => `<blockquote class="quote" title="checked by code · strength ${r.strength}">${esc(r.quote)} <cite>¶${r.paragraph}</cite></blockquote>`).join("")}
      ${over.map((x) => `<div class="over">${icon("x")}${esc(x)}</div>`).join("")}</li>`;
  }).join("");
  const fin = [...checks].reverse().find((i) => i.fin && i.e.gate);
  const gate = fin ? `<h3>Last answer check <span class="muted">· turn ${fin.row}, “${esc(clip(fin.e.draft ?? "", 40))}”</span></h3>${gateHTML(fin.e.gate)}` : "";
  const lease = lane.lease && !lane.end ? `<h3>Lease</h3><p class="lease">${esc(leaseLine(lane.lease, cfg))}</p>` : "";
  const cost = lane.ctrlCost;
  const more = `<table class="kv"><tr><td>goal</td><td>${esc(c.goal)}</td></tr><tr><td>answer form</td><td>${esc(c.answer_schema)}</td></tr>
    <tr><td>required steps</td><td>${c.duties.length ? esc(c.duties.join("; ")) : "none"}</td></tr>
    <tr><td>blockers</td><td>${c.blockers.length ? esc(c.blockers.join("; ")) : "none"}</td></tr>
    <tr><td>budget</td><td>${lane.maxSteps} turns · leases ${cfg.short}, ${cfg.standard}, ${cfg.extended} searches${cfg.max_refusals ? ` · at most ${cfg.max_refusals} refusals` : ""}</td></tr>
    ${cost ? `<tr><td>controller</td><td>${plural(cost.calls, "model call")}, ${num(cost.prompt + cost.completion)} tokens</td></tr>` : ""}
    <tr><td>source</td><td>${c.source === "extracted" ? "written by a model from the question alone" : c.source === "fallback" ? "fallback: the whole question" : esc(c.source)}</td></tr></table>`;
  return `${head}<ol class="citems">${items}</ol>${gate}${lease}${details("contract-more", "Goal, answer form, budget", more)}`;
}

// ============================================================================ the run and its questions (left)
const FILTERS = [
  ["all", "All", () => true],
  ["acted", "Controller stepped in", (r) => r.by.cglc && r.by.cglc.checks > 1, "The controller did more than check the final answer"],
  ["unverified", "Not verified", (r) => r.by.cglc && r.by.cglc.outcome === "blocked"],
  ["differ", "Answers differ", (r) => r.by.forced && r.by.cglc && r.by.forced.loaded && r.by.cglc.loaded && norm(r.by.forced.answer) !== norm(r.by.cglc.answer)],
  ["won", "cglc right, forced wrong", (r) => r.g && r.g.pair === "cglc won", "", true],
  ["lost", "cglc wrong, forced right", (r) => r.g && r.g.pair === "cglc lost", "", true],
  ["bothwrong", "Both wrong", (r) => r.g && r.g.pair === "both wrong", "", true],
];

/** The saved report's SUMMARY and twins numbers for the two files shown (server.headline_of: same definitions as
 * 07/04's text report). What CGLC does well comes first; what it costs and how far to trust it is on the same panel. */
function headlineHTML() {
  const h = S.report && S.report.headline;
  if (!S.ui.grades || !h) return "";
  const f = h.forced, c = h.cglc, n = h.n;
  const row = (label, a, b, title = "", cls = "") => `<tr${title ? ` title="${esc(title)}"` : ""}${cls ? ` class="${cls}"` : ""}><th scope="row">${label}</th><td>${a}</td><td class="g">${b}</td></tr>`;
  const tw = c.twins;
  const upper = S.report.contract === "benchmark";
  return `<div class="hl"><div class="rs-head"><b>The saved report, ${n} questions</b><span class="muted">forced → cglc</span></div>
    <table class="rs hl-t"><thead><tr><th></th><th scope="col">forced</th><th scope="col">cglc</th></tr></thead><tbody>
    ${row("Wrong answers released as final", `${f.wrong_released}`, `${c.wrong_released}`, "Wrong answers handed over as the final answer. Forced has no check, so every wrong answer counts; for cglc only the ones the controller accepted.")}
    ${row("No answer at all", `${f.no_answer}`, `${c.no_answer}`, "The run ended without any answer")}
    ${row("Right answers delivered", `${f.right}`, `${c.right}`, "Right by the grade, whether the controller accepted it or delivered it marked NOT verified")}
    ${row("Unanswerable twins caught", "–", `${tw.twin_flagged}/${tw.pairs}`, "Questions with no answer in the paragraphs, labelled NOT VERIFIED. Forced has no label, so it cannot catch any.")}
    ${row("cglc right, forced wrong", "", `${h.won}`, "Questions where only cglc was right")}
    ${row("forced right, cglc wrong", `${h.lost}`, "", "Questions where only forced was right")}
    <tr class="sep-row"><td colspan="3"></td></tr>
    ${row("Tokens per question", num(Math.round(f.tokens)), `${num(Math.round(c.tokens))}`, `${(100 * (c.tokens / f.tokens - 1)).toFixed(0)}% more for cglc; the controller's own tokens are counted`, "cost")}
    ${row("Model calls per question", f.calls.toFixed(1), c.calls.toFixed(1), "", "cost")}
    ${row("Right and verified", "–", `${c.right_released}`, "Right answers that the controller accepted. Forced has no check, so it has none (the saved text report counts all its right answers here: " + f.right_released + ").", "cost")}
    ${row("Right but NOT verified", "–", `${c.right_unverified}`, "Right answers delivered with the NOT verified label", "cost")}
    </tbody></table>
    <p class="fine hl-note">${esc(h.verdict)}: ${h.won} won, ${h.lost} lost. This p is not corrected for comparing several arms (the saved text report corrects it). One run per arm: a hint, not a finding.${upper ? " The benchmark contract is the benchmark's own decomposition, so read this arm as an upper bound; the extracted contract is the real test." : ""}</p></div>`;
}

function runSumHTML() {
  const set = S.set;
  if (!set) return "";
  const arms = set.shown.map((f) => f.arm), rows = S.rows, n = rows.length;
  const loaded = rows.filter((r) => arms.every((a) => r.by[a] && r.by[a].loaded)).length;
  const count = (a, k) => rows.filter((r) => r.by[a] && outcomeInfo(r.by[a].outcome, a).key === k).length;
  const cell = (a, k) => (k === "submitted" && isCglc(a)) || (["accepted", "blocked"].includes(k) && !isCglc(a)) ? '<td class="muted">–</td>' : `<td>${count(a, k)}</td>`;
  const tok = (a) => { const v = rows.map((r) => r.by[a] && r.by[a].tokens).filter((x) => x != null); return v.length ? kTok(Math.round(v.reduce((s, x) => s + x, 0) / v.length)) : "…"; };
  const line = (label, cells, title = "") => `<tr${title ? ` title="${esc(title)}"` : ""}><th scope="row">${label}</th>${cells}</tr>`;
  let body = line("Unchecked", arms.map((a) => cell(a, "submitted")).join(""), "submitted with nothing checking it")
    + line("Accepted", arms.map((a) => cell(a, "accepted")).join(""), "every item has a quote checked by code; not the same as correct")
    + line("Not verified", arms.map((a) => cell(a, "blocked")).join(""))
    + line("No answer", arms.map((a) => cell(a, "capped")).join(""))
    + line("Tokens / question", arms.map((a) => `<td>${tok(a)}</td>`).join(""), "worker and controller together");
  if (S.ui.grades && S.grades && !S.grades.error) {
    const g = [...S.grades.values()];
    const right = (i) => g.filter((x) => x.sides[i] && x.sides[i].result === "right").length;
    const ver = (i) => g.filter((x) => x.sides[i] && x.sides[i].result === "right" && !x.sides[i].unverified).length;
    const out = (i) => g.filter((x) => x.sides[i] && x.sides[i].result === "wrong" && !x.sides[i].unverified).length;
    body += `<tr class="sep-row"><td colspan="${arms.length + 1}"></td></tr>`
      + line("Right", arms.map((a, i) => `<td class="g">${right(i)}</td>`).join(""))
      + line("Right, verified", arms.map((a, i) => isCglc(a) ? `<td class="g">${ver(i)}</td>` : '<td class="muted">–</td>').join(""))
      + line("Wrong, passed on", arms.map((a, i) => `<td class="g">${out(i)}</td>`).join(""), "a wrong answer that was not marked not verified");
  }
  const gradesNote = S.ui.grades && S.grades && S.grades.error ? `<p class="fine">No grades for this run: ${esc(S.grades.error)}</p>` : "";
  return `${headlineHTML()}<div class="rs-head"><b>${n} questions</b>${loaded < n ? `<span class="muted">reading ${loaded} of ${n}…</span>` : ""}</div>
    <table class="rs"><thead><tr><th></th>${arms.map((a) => `<th scope="col">${armChip(a)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>
    <label class="switch" title="Right or wrong for every question. Leave off while presenting."><input type="checkbox" id="gradeChk"${S.ui.grades ? " checked" : ""}> Show grades</label>${gradesNote}`;
}

function filtersHTML() {
  const withGrades = S.ui.grades && S.grades && !S.grades.error;
  return FILTERS.filter((f) => !f[4] || withGrades).map(([k, label, pred, title]) => {
    const n = S.rows.filter(pred).length;
    return `<button data-filter="${k}" class="${S.ui.filter === k ? "on" : ""}"${title ? ` title="${esc(title)}"` : ""}>${esc(label)} <span class="n">${n}</span></button>`;
  }).join("");
}

function listHTML() {
  const set = S.set;
  if (!set) return '<p class="empty">No run files found.</p>';
  const f = FILTERS.find((x) => x[0] === S.ui.filter) || FILTERS[0], q = S.ui.search.trim().toLowerCase();
  const rows = S.rows.filter((r) => f[2](r) && (!q || r.task.toLowerCase().includes(q) || r.question.toLowerCase().includes(q)));
  const arms = set.shown.map((f) => f.arm), withGrades = S.ui.grades && S.grades && !S.grades.error;
  const hdr = `<div class="qrow qhdr"><span></span><span>Question</span>${arms.map((a) => `<span class="col">${esc(a)}</span>`).join("")}<span class="col" title="checks by the controller">checks</span></div>`;
  const body = rows.map((r) => {
    const cells = arms.map((a, i) => {
      const x = r.by[a];
      if (!x) return '<span class="col muted">–</span>';
      const o = outcomeInfo(x.outcome, a), g = withGrades && r.g && r.g.sides[i];
      const gm = g ? (g.result === "right" ? `<span class="gm g-ok">${icon("check")}</span>` : `<span class="gm g-bad">${icon("x")}</span>`) : "";
      return `<span class="col ${o.tone}" title="${esc(a)}: ${esc(o.label)}${x.answer ? ` “${esc(x.answer)}”` : ""}${g ? ` · ${g.result}` : ""}">${icon(o.icon)}${gm}</span>`;
    }).join("");
    const c = r.by.cglc && r.by.cglc.checks;
    return `<button class="qrow${r.task === S.task ? " on" : ""}" data-task="${esc(r.task)}"><span class="qid">${esc(r.task.replace(/^frames_/, ""))}</span><span class="qt">${esc(r.question)}</span>${cells}<span class="col cnt">${c > 1 ? c : ""}</span></button>`;
  }).join("");
  return hdr + (body || '<p class="empty">No question in this group.</p>');
}

// ============================================================================ the details drawer
function recordHTML() {
  const meta = S.meta || {}, corpus = S.offline ? S.offline.corpus_version : S.health && S.health.corpus.version;
  return S.full.map((lane, L) => {
    const m = lane.meta || {}, exp = S.experiments[L] || null, checks = [];
    if (m.search && corpus) checks.push(m.search.startsWith(corpus) ? "✓ same corpus as loaded here: paragraph texts are exactly what the worker received" : `⚠ this run searched ${esc(m.search)}, the page has ${esc(corpus)}: texts may differ`);
    if (m.prompt_id && meta.worker_prompt_id) checks.push(m.prompt_id === meta.worker_prompt_id ? `✓ worker instructions as in Prompts (id ${m.prompt_id})` : `⚠ the run used instructions ${m.prompt_id}; Prompts shows today's (${meta.worker_prompt_id})`);
    if (m.code && meta.code_version) checks.push(m.code === meta.code_version ? `✓ made by today's code (${m.code})` : `⚠ made by other code (${m.code}; today ${meta.code_version}): a replay now may differ`);
    const kv = [["model", m.model], ["key", m.profile], ["turn cap", m.max_steps], ["results per search", m.top_k], ["output limit", m.max_tokens],
      ["salt", m.salt], ["search", m.search], ["code", m.code], ["trace file", lane.path], ["attempts", lane.attempts > 1 ? `${lane.attempts} (the earlier ended in an API error)` : null],
      ["from the cache", lane.workerCalls ? `${lane.cachedCalls} of ${plural(lane.workerCalls, "worker model call")}` : null]]
      .filter(([, v]) => v !== undefined && v !== null).map(([k, v]) => `<tr><td>${k}</td><td>${esc(v)}</td></tr>`).join("");
    return `<h3>${armChip(lane.arm || lane.name)}</h3><p class="fine">${esc(ARM_INFO[lane.arm] || "")}</p><table class="kv">${kv}
      ${exp ? `<tr><td>command</td><td><code>py 03_smoke_test.py ${esc((exp.argv || []).join(" "))}</code></td></tr>` : ""}</table>
      <ul class="checks">${checks.map((c) => `<li>${c}</li>`).join("")}</ul>`;
  }).join("") || '<p class="empty">Open a question first.</p>';
}

function promptsHTML() {
  const m = S.meta;
  if (!m) return '<p class="muted">loading…</p>';
  const block = (title, text, note) => `<div class="prompt"><h3>${title}</h3>${note ? `<p class="fine">${note}</p>` : ""}<pre>${esc(text)}</pre></div>`;
  let out = block("Worker: system message", m.worker_system, `id ${m.worker_prompt_id} · the same for every arm`);
  if (S.full.some((l) => l.arm === "prompted")) out += block("Added for the prompted arm", m.prompted_suffix);
  out += block("Worker: tools", m.tools.map((t) => `${t.name}: ${t.description}`).join("\n"));
  out += block("Reminder after a reply with no tool call", m.reminder);
  out += block("Note on the last turn (forced and cglc)", m.last_turn_note);
  out += block("Contract writer (sees only the question)", m.extract_system);
  out += block("Judge (at each check)", m.judge_system);
  return out;
}

function drawerHTML() {
  const tabs = [["glossary", "Glossary"], ["prompts", "Prompts"], ["record", "Run record"], ["steps", "Raw steps"]];
  if (S.live) tabs.push(["console", "Console"]);
  const tab = tabs.some((t) => t[0] === S.ui.tab) ? S.ui.tab : "glossary";
  let body = "";
  if (tab === "glossary") body = `<dl class="gloss">${GLOSSARY.map(([t, d]) => `<dt>${esc(t)}</dt><dd>${esc(d)}</dd>`).join("")}</dl>`;
  else if (tab === "prompts") body = promptsHTML();
  else if (tab === "record") body = recordHTML();
  else if (tab === "steps") {
    const out = [];
    for (let i = Math.max(0, S.pos - 300); i < S.pos; i++) {
      const { lane, e } = S.queue[i];
      out.push(`<details class="ev"><summary>${esc(S.infos[lane].name)} · ${e.step !== undefined ? "turn " + e.step + " · " : ""}${esc(e.kind)}</summary><pre>${esc(JSON.stringify(e, null, 1))}</pre></details>`);
    }
    body = `<p class="fine">The trace lines played so far, newest last. Everything on the page is built from these.</p>${out.join("")}`;
  } else if (tab === "console") {
    body = S.infos.map((info, L) => `<h3>${esc(info.name)}</h3><pre class="console">${esc((S.live.console[L] || []).join("\n"))}</pre>`).join("")
      + (S.live.revealed ? "" : '<p class="fine">The line that prints the reference answer is held back until Reveal.</p>');
  }
  return `<div class="drawer-tabs">${tabs.map(([k, w]) => `<button data-tab="${k}" class="${k === tab ? "on" : ""}">${w}</button>`).join("")}
    <span class="grow"></span><button class="icon-btn" data-act="closeDrawer" title="Close (Esc)">${icon("x")}</button></div><div class="drawer-body">${body}</div>`;
}

// ============================================================================ run files → run sets
/** Files that belong together: same folder, model, turn cap and stamp. Shown: forced on the left, cglc on the right. */
function buildSets(traces) {
  const by = new Map();
  for (const t of traces) {
    const parts = t.name.replace(/\.jsonl$/, "").split("_");
    const stamp = parts.length > 2 ? parts[parts.length - 1] : "";
    const model = parts.length > 1 ? parts[1].replace(/^nvidia-/, "").split("-").slice(0, 3).join("-") : "";
    const cap = ((parts[0] || "").match(/(\d+)/) || [])[1] || "";
    const key = [t.folder, model, cap, stamp].join("|");
    if (!by.has(key)) by.set(key, { key, folder: t.folder, model, cap, stamp, mtime: 0, files: [] });
    const s = by.get(key);
    s.files.push(t);
    s.mtime = Math.max(s.mtime, t.mtime || 0);
  }
  const rank = (t) => (t.arm === "forced" ? 0 : isCglc(t.arm) ? 1 : 2);
  // One set per cglc file, each with the forced file of the same group: the MuSiQue-Full run has two cglc arms (the benchmark
  // contract and the extracted contract), and a set shows only two files side by side.
  const CONTRACT = { benchmark: "benchmark contract (an upper bound)", extract: "extracted contract (the real test)" };
  const sets = [];
  for (const g of by.values()) {
    g.files.sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
    const f = g.files.find((t) => t.arm === "forced"), cs = g.files.filter((t) => isCglc(t.arm));
    const groups = f && cs.length ? cs.map((c) => [f, c]) : [g.files.slice(0, 2)];
    for (const files of groups) {
      const c = files.find((t) => isCglc(t.arm)), tag = c && c.tag ? c.tag : "";
      const s = { ...g, files, shown: files, key: tag ? `${g.key}|${tag}` : g.key, tag, mtime: Math.max(...files.map((t) => t.mtime || 0)) };
      const date = s.mtime ? new Date(s.mtime * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
      s.label = [s.folder.replace(/^runs\//, ""), s.model, s.cap ? `cap ${s.cap}` : "", date, CONTRACT[tag] || tag].filter(Boolean).join(" · ");
      sets.push(s);
    }
  }
  return sets.sort((a, b) => b.mtime - a.mtime);
}

/** A run of one question in a few numbers, for the list. */
function summarize(evs, arm) {
  const end = evs.filter((e) => e.kind === "run_end").pop();
  let ctl = 0, checks = 0, refused = 0;
  for (const e of evs) {
    if ((e.kind === "cglc_start" || e.kind === "cglc_checkpoint") && e.cost) ctl = e.cost.prompt + e.cost.completion;
    if (e.kind === "cglc_checkpoint") checks += 1;
    if (e.kind === "answer_rejected") refused += 1;
  }
  const out = { loaded: true, answer: end ? end.answer : null, tokens: end ? (end.prompt_tokens || 0) + (end.completion_tokens || 0) + ctl : null,
    checks: isCglc(arm) ? checks : null, refused };
  if (end) out.outcome = end.outcome;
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
  const narrow = () => window.matchMedia("(max-width: 899px)").matches;

  // ---------------------------------------------------------------- rendering
  function renderView() {
    $("qhead").innerHTML = headHTML();
    $("strip").innerHTML = stripHTML();
    $("story").innerHTML = storyHTML();
    const c = contractHTML();
    $("contract").innerHTML = c;
    $("view").classList.toggle("no-contract", !c);
    $("view").classList.toggle("no-question", !S.task);
    const n = S.visibleQ.length, done = S.visibleQ.filter((q) => stepEnd(q) < S.pos).length;
    $("posTxt").textContent = S.queue.length ? `step ${done} of ${n}` : "";
    $("playBtn").innerHTML = icon(S.playing ? "pause" : "play") + (S.playing ? "Pause" : "Play");
    if (S.ui.drawer) $("drawer").innerHTML = drawerHTML();
    fetchMissingParas();
  }
  function renderList() {
    $("runSum").innerHTML = runSumHTML();
    $("filters").innerHTML = filtersHTML();
    $("qList").innerHTML = listHTML();
  }
  function renderChrome() {
    document.documentElement.classList.toggle("presenter", S.ui.presenter);
    document.body.classList.toggle("list-off", !S.ui.list || S.ui.presenter);
    document.body.classList.toggle("list-on", S.ui.list && !S.ui.presenter);
    $("drawer").classList.toggle("hidden", !S.ui.drawer);
    if (S.ui.drawer) $("drawer").innerHTML = drawerHTML();
  }
  function renderAll() { renderChrome(); renderList(); renderView(); }

  // Follow the current step, unless the reader has scrolled away themselves (the next step they take follows again).
  function scrollToNow() {
    if (!S.ui.follow) return;
    const el = document.querySelector("#story .cur") || document.querySelector("#story .blk.now");
    if (el) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
    const col = document.querySelector("#strip .trk-turn.now");
    const box = document.querySelector("#strip .trk-scroll");
    if (col && box) box.scrollLeft = Math.max(0, col.offsetLeft - box.clientWidth / 2);
  }
  ["wheel", "touchmove"].forEach((t) => document.addEventListener(t, (ev) => { if (ev.target.closest && ev.target.closest("#story, .view")) S.ui.follow = false; }, { passive: true }));

  // ---------------------------------------------------------------- playback
  function setPos(p, follow = true) {
    S.pos = Math.max(0, Math.min(p, S.queue.length));
    S.lanes = lanesAt(S.infos, S.queue, S.pos);
    if (follow) S.ui.follow = true;
    renderView();
    if (follow) scrollToNow();
  }
  const DELAY = { cglc_start: 2200, cglc_contract_fallback: 1800, search: 1400, note: 2000, cglc_checkpoint: 3200, answer_rejected: 2200,
    submit: 1600, run_end: 1400, invalid_turn: 1200, tool_error: 1200 };
  const nextVisible = () => S.visibleQ.find((q) => stepEnd(q) >= S.pos);
  function next() { const q = nextVisible(); setPos(q === undefined ? S.queue.length : stepEnd(q) + 1); }
  function back() {
    const prev = S.visibleQ.filter((q) => stepEnd(q) < S.pos - 1);
    setPos(prev.length ? stepEnd(prev[prev.length - 1]) + 1 : 0);
  }
  function tick() {
    clearTimeout(S.timer);
    if (!S.playing) return;
    const q = nextVisible();
    if (q === undefined) {
      if (S.live && !S.live.finished) { S.timer = setTimeout(tick, 300); return; }   // waiting for the run to write more
      S.playing = false; setPos(S.queue.length); return;
    }
    setPos(stepEnd(q) + 1);
    S.timer = setTimeout(tick, (DELAY[S.queue[q].e.kind] || 600) * Number($("speedSel").value));
  }
  function play(on) {
    S.playing = on ?? !S.playing;
    if (S.playing && nextVisible() === undefined && !S.live) setPos(0);
    renderView(); tick();
  }
  function jumpTo(q) { play(false); setPos(stepEnd(q) + 1); }

  // ---------------------------------------------------------------- opening a question
  function load(infos, laneEvents, task, question, experiments, startAt) {
    clearTimeout(S.timer);
    S.playing = false;
    S.infos = infos; S.task = task; S.question = question; S.experiments = experiments; S.reveal = null;
    if (!S.offline) { S.paras = {}; S.pending = new Set(); }      // paragraph numbers are per question: never carry texts over to another one
    S.ui.open = new Set(); S.ui.details = new Set(); S.ui.storyArm = "all"; S.ui.follow = true;
    S.queue = mergeQueue(laneEvents);
    S.pos = startAt === "end" ? S.queue.length : 0;
    recompute();
    if (!S.question) {
      const c = S.full.find((l) => l.contract);
      S.question = c ? c.contract.goal : (S.questions.find((q) => q.id === task) || {}).question || "";
    }
    prefetchParas(laneEvents.flat());
    renderList();
    renderView();
    $("story").scrollTop = 0;
  }

  async function getEvents(path, task) {
    const key = `${path}|${task}`;
    if (S.cache.has(key)) return S.cache.get(key);
    const r = await api(`/api/events?path=${enc(path)}&task=${enc(task)}`);
    const d = { events: lastAttempt(r.events).events, experiment: r.experiment || null };
    if (d.events.some((e) => e.kind === "run_end")) S.cache.set(key, d);   // an unfinished run may still grow
    return d;
  }

  async function openQuestion(task, startAt = "end") {
    const files = S.set.shown;
    const ds = await Promise.all(files.map((f) => getEvents(f.path, task)));
    S.live = null;
    const row = S.rows.find((r) => r.task === task);
    const q = (row && row.question) || (S.questions.find((x) => x.id === task) || {}).question || "";
    load(files.map((f, i) => ({ name: (ds[i].experiment || {}).arm || f.arm, path: f.path })), ds.map((d) => d.events), task, q, ds.map((d) => d.experiment), startAt);
    history.replaceState(null, "", `#task=${enc(task)}&paths=${files.map((f) => enc(f.path)).join(",")}`);
    if (narrow() && S.ui.list) { S.ui.list = false; renderChrome(); }
    const on = document.querySelector("#qList .qrow.on");
    if (on) on.scrollIntoView({ block: "nearest" });
  }

  function visibleRows() {
    const f = FILTERS.find((x) => x[0] === S.ui.filter) || FILTERS[0], q = S.ui.search.trim().toLowerCase();
    return S.rows.filter((r) => f[2](r) && (!q || r.task.toLowerCase().includes(q) || r.question.toLowerCase().includes(q)));
  }
  function moveQuestion(d) {
    const rows = visibleRows(), i = rows.findIndex((r) => r.task === S.task);
    const r = rows[i < 0 ? 0 : Math.max(0, Math.min(rows.length - 1, i + d))];
    if (r && r.task !== S.task) openQuestion(r.task).catch((e) => alert(e.message));
  }

  // ---------------------------------------------------------------- a run set: its questions, read in the background
  async function loadSet(set, wantTask) {
    const gen = ++S.gen;
    S.set = set; S.rows = []; S.grades = null; S.report = null;
    $("runSel").value = set.key;
    renderList();
    const lists = await Promise.all(set.shown.map((f) => api(`/api/tasks?path=${enc(f.path)}`)));
    if (gen !== S.gen) return;
    const by = new Map();
    lists.forEach((list, i) => list.forEach((t) => {
      if (!by.has(t.task)) by.set(t.task, { task: t.task, question: t.question, by: {}, g: null });
      by.get(t.task).by[set.shown[i].arm] = { outcome: t.outcome, steps: t.steps };
    }));
    S.rows = [...by.values()].sort((a, b) => a.task.localeCompare(b.task));
    renderList();
    if (S.ui.grades) loadGrades();
    const task = wantTask && by.has(wantTask) ? wantTask : S.task && by.has(S.task) ? S.task : (S.rows[0] || {}).task;
    if (task) await openQuestion(task, "end");
    else { S.task = null; renderView(); }
    readRows(gen);
  }

  async function readRows(gen) {
    const jobs = [];
    S.rows.forEach((r) => S.set.shown.forEach((f) => jobs.push([r, f])));
    let i = 0, pending = null;
    const flush = () => { if (!pending) pending = setTimeout(() => { pending = null; if (gen === S.gen) renderList(); }, 300); };
    const worker = async () => {
      while (i < jobs.length && gen === S.gen) {
        const [r, f] = jobs[i++];
        try { const d = await getEvents(f.path, r.task); r.by[f.arm] = Object.assign(r.by[f.arm] || {}, summarize(d.events, f.arm)); flush(); } catch (e) { /* the row keeps what /api/tasks said */ }
      }
    };
    await Promise.all([0, 1, 2, 3, 4, 5].map(worker));
    if (gen === S.gen) renderList();
  }

  async function loadGrades() {
    const set = S.set, f = set.shown.find((t) => t.arm === "forced"), c = set.shown.find((t) => isCglc(t.arm));
    if (!f || !c) { S.grades = { error: "grades compare a forced and a cglc file" }; renderList(); return; }
    try {
      const data = await api(`/api/report?paths=${enc(f.path)},${enc(c.path)}`);
      if (set !== S.set) return;
      S.report = data;
      S.grades = new Map(data.rows.map((r) => [r.task, r]));
      S.rows.forEach((r) => { r.g = S.grades.get(r.task) || null; });
    } catch (e) { S.grades = { error: e.message }; }
    renderList();
  }

  async function loadTraces() {
    S.traces = await api("/api/traces");
    S.sets = buildSets(S.traces);
    $("runSel").innerHTML = S.sets.map((s) => `<option value="${esc(s.key)}">${esc(s.label)}</option>`).join("");
    if (S.set) $("runSel").value = S.set.key;
  }

  // ---------------------------------------------------------------- live runs
  function openLiveDialog() {
    if (!S.meta || !S.task) return;
    $("liveArms").innerHTML = S.meta.run_arms.map((a) => `<label class="check"><input type="checkbox" value="${esc(a)}"${a === "cglc" || a === "forced" ? " checked" : ""}> ${esc(a)}</label>`).join("");
    $("liveCap").innerHTML = S.meta.caps.map((c) => `<option${c === (S.full[0] && S.full[0].maxSteps || 20) ? " selected" : ""}>${c}</option>`).join("");
    $("liveTask").textContent = `${S.task} · ${clip(S.question, 90)}`;
    $("liveDlg").showModal();
  }
  async function startRun() {
    const chosen = [...document.querySelectorAll("#liveArms input:checked")].map((x) => x.value);
    const arms = [...chosen.filter((a) => a === "forced"), ...chosen.filter((a) => a !== "forced")];
    if (!arms.length) { alert("Pick at least one arm."); return; }
    const mode = $("liveMode").value, task = S.task;
    if (mode === "fresh" && !confirm("A fresh run makes real API calls with your keys (a new salt, so nothing comes from the cache). Go on?")) return;
    let run;
    try { run = await api("/api/run", { task, arms, cap: Number($("liveCap").value), mode }); } catch (e) { alert(e.message); return; }
    $("liveDlg").close();
    const question = S.question;
    S.live = { id: run.id, arms, off: arms.map(() => 0), coff: arms.map(() => 0), console: arms.map(() => []), status: run, finished: false, revealed: false, setKey: null };
    const live = S.live;
    load(arms.map((a) => ({ name: a, path: null })), arms.map(() => []), task, question, arms.map(() => null), 0);
    S.live = live;
    S.playing = true; renderView(); tick();
    pollLive();
  }
  async function pollLive() {
    const live = S.live;
    if (!live || live.finished) return;
    let st;
    try { st = await api(`/api/run/${live.id}`); } catch (e) { setTimeout(pollLive, 1500); return; }
    if (S.live !== live) return;
    live.status = st;
    let fresh = false;
    for (const [L, arm] of live.arms.entries()) {
      const a = st.arms[arm];
      if (a.trace && !S.infos[L].path) S.infos[L].path = a.trace;
      if (S.infos[L].path) {
        const r = await api(`/api/events?path=${enc(S.infos[L].path)}&task=${enc(S.task)}&offset=${live.off[L]}`);
        live.off[L] = r.offset;
        if (r.experiment) S.experiments[L] = r.experiment;
        r.events.forEach((e) => S.queue.push({ lane: L, e }));
        if (r.events.length) { fresh = true; prefetchParas(r.events); }
      }
      const c = await api(`/api/run/${live.id}/console?arm=${enc(arm)}&offset=${live.coff[L]}`);
      live.coff[L] = c.offset;
      live.console[L].push(...c.lines);
    }
    if (fresh) recompute();
    if (!st.busy) {
      live.finished = true;
      await loadTraces().catch(() => {});
      const p = S.infos.map((i) => i.path).filter(Boolean);
      const set = S.sets.find((s) => p.length && p.every((x) => s.files.some((f) => f.path === x)));
      live.setKey = set ? set.key : null;
    }
    renderView();
    if (!live.finished) setTimeout(pollLive, 500);
  }

  // ---------------------------------------------------------------- paragraphs, reveal, export, pin
  function prefetchParas(events) {
    const ids = new Set();
    events.forEach((e) => e.kind === "search" && e.hits.forEach((h) => ids.add(h.idx)));
    getParas([...ids]);
  }
  function fetchMissingParas() {
    const need = [...S.ui.open].filter((k) => k.startsWith("h:")).map((k) => Number(k.split(":")[3])).filter((i) => !S.paras[i]);
    if (need.length) getParas(need);
  }
  // A paragraph number means something only inside one question's pool, so S.paras and S.pending hold the open question's
  // paragraphs only (load() empties them) and an answer that arrives after the reader moved on is dropped.
  async function getParas(ids) {
    if (S.offline) return;
    const task = S.task, need = ids.filter((i) => !S.paras[i] && !S.pending.has(i));
    for (let i = 0; i < need.length; i += 200) {
      const part = need.slice(i, i + 200);
      part.forEach((x) => S.pending.add(x));
      try {
        const r = await api(`/api/paragraphs?task=${enc(task)}&ids=${part.join(",")}`);
        if (task !== S.task) return;
        Object.assign(S.paras, r.paras);
        part.forEach((x) => S.pending.delete(x));
      } catch (e) { if (task === S.task) part.forEach((x) => S.pending.delete(x)); }
    }
    if (need.length && task === S.task) renderView();
  }

  async function doReveal() {
    if (!S.task || S.reveal || S.pos < S.queue.length || (S.live && !S.live.finished)) return;
    if (S.offline) { S.reveal = S.offline.reveal; renderView(); return; }
    try {
      S.reveal = await api("/api/reveal", { task: S.task, paths: S.infos.map((i) => i.path).filter(Boolean), run: S.live && S.live.id });
      if (S.live) { S.live.revealed = true; }
    } catch (e) { alert(e.message); }
    renderView();
  }

  async function doExport() {
    const paths = S.infos.map((i) => i.path).filter(Boolean);
    if (!paths.length) return;
    const r = await fetch(`/api/export?task=${enc(S.task)}&paths=${paths.map(enc).join(",")}`);
    if (!r.ok) { alert((await r.json().catch(() => ({}))).error || `HTTP ${r.status}`); return; }
    const blob = await r.blob(), a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = `cglc-demo-${S.task}.html`; a.click();
  }
  async function doPin() {
    const paths = S.infos.map((i) => i.path).filter(Boolean);
    if (!paths.length) return;
    try { await api("/api/pin", { task: S.task, paths }); flash("This view now opens when the page loads."); } catch (e) { alert(e.message); }
  }
  function flash(text) {
    const el = $("toast");
    el.textContent = text; el.classList.remove("hidden");
    clearTimeout(flash.t); flash.t = setTimeout(() => el.classList.add("hidden"), 2200);
  }

  // ---------------------------------------------------------------- server health
  async function loadHealth() {
    if (S.offline) return;
    try { S.health = await api("/api/health"); } catch (e) { S.health = null; }
    const h = S.health, chip = $("health");
    let cls = "ok", txt = "Ready";
    if (!h) { cls = "bad"; txt = "Server not reachable"; }
    else if (h.stale) { cls = "bad"; txt = "Restart the server"; }
    else if (h.corpus.state === "loading") { cls = "warn"; txt = "Loading corpus"; }
    else if (h.corpus.state === "error") { cls = "bad"; txt = "Corpus error"; }
    else if (h.busy) { cls = "warn"; txt = "Run going"; }
    else if (!h.env.keys) { cls = "warn"; txt = "No API keys"; }
    chip.className = `health ${cls}`;
    chip.querySelector(".txt").textContent = txt;
    if (h) {
      $("healthBody").innerHTML = `<table class="kv">
        <tr><td>corpus</td><td>${esc(h.corpus.state)}${h.corpus.state === "ready" ? ` · ${num(h.corpus.chunks)} chunks · loaded in ${h.corpus.seconds}s` : ""}${h.corpus.error ? " · " + esc(h.corpus.error) : ""}<br>${esc(h.corpus.version)}</td></tr>
        <tr><td>keys file</td><td>${h.env.exists ? `${esc(h.env.file)}<br>${h.env.keys} key(s) · ${esc(h.env.models.join(", "))}` : "not found: live runs will fail; saved runs work"}</td></tr>
        <tr><td>cache</td><td>${num(h.cache_files)} saved model answers</td></tr>
        <tr><td>demo runs folder</td><td>${h.runs_writable ? "writable" : "NOT writable"}</td></tr>
        <tr><td>code version</td><td>${esc(h.code_version)}${h.stale ? " · the server is older than the code on disk: stop it and start it again" : ""}</td></tr>
        <tr><td>questions</td><td>${h.questions} MuSiQue-Full mf-dev questions (100 answerable, 100 unanswerable twins)</td></tr></table><p class="fine">No API call is made by this check.</p>`;
    }
    setTimeout(loadHealth, h && h.corpus.state === "loading" ? 3000 : 15000);
    if (h && h.corpus.state === "ready" && Object.keys(S.paras).length === 0 && S.queue.length) prefetchParas(S.queue.map((q) => q.e));
  }

  // ---------------------------------------------------------------- input
  document.addEventListener("click", (ev) => {
    const t = ev.target;
    const tog = t.closest("[data-toggle]");
    if (tog) {
      const key = tog.dataset.toggle;
      S.ui.open.has(key) ? S.ui.open.delete(key) : S.ui.open.add(key);
      renderView();
      return;
    }
    const q = t.closest(".mk[data-q]");
    if (q) { jumpTo(Number(q.dataset.q)); return; }
    const row = t.closest("[data-task]");
    if (row) { openQuestion(row.dataset.task).catch((e) => alert(e.message)); return; }
    const f = t.closest("[data-filter]");
    if (f) { S.ui.filter = f.dataset.filter; renderList(); return; }
    const sa = t.closest("[data-story-arm]");
    if (sa) { S.ui.storyArm = sa.dataset.storyArm; renderView(); return; }
    const tab = t.closest("[data-tab]");
    if (tab) { S.ui.tab = tab.dataset.tab; renderChrome(); return; }
    const quote = t.closest(".quote");
    if (quote) { quote.classList.toggle("full"); return; }
    const m = t.closest("[data-menu]");
    if (m) {
      $("menu").open = false;
      const k = m.dataset.menu;
      if (k === "pin") doPin();
      if (k === "link") navigator.clipboard.writeText(location.href).then(() => flash("Link copied."), () => alert(location.href));
      if (k === "export") doExport();
      if (k === "keys") $("keysDlg").showModal();
      return;
    }
    const a = t.closest("[data-act]");
    if (!a) { if (!t.closest("#menu")) $("menu").open = false; return; }
    const act = a.dataset.act;
    if (act === "play") play();
    else if (act === "first") { play(false); setPos(0); }
    else if (act === "last") { play(false); setPos(S.queue.length); }
    else if (act === "next") { play(false); next(); }
    else if (act === "back") { play(false); back(); }
    else if (act === "reveal") doReveal();
    else if (act === "live") openLiveDialog();
    else if (act === "startRun") startRun();
    else if (act === "stop") { if (S.live) api(`/api/run/${S.live.id}/stop`, {}).catch(() => {}); }
    else if (act === "openLiveSet") { const s = S.sets.find((x) => x.key === S.live.setKey); if (s) loadSet(s, S.task); }
    else if (act === "list") { S.ui.list = !S.ui.list; if (S.ui.presenter) S.ui.presenter = false; renderChrome(); }
    else if (act === "present") { S.ui.presenter = !S.ui.presenter; renderChrome(); scrollToNow(); }
    else if (act === "drawer") { S.ui.drawer = !S.ui.drawer; renderChrome(); }
    else if (act === "closeDrawer") { S.ui.drawer = false; renderChrome(); }
    else if (act === "health") $("healthDlg").showModal();
    else if (act === "closeDlg") a.closest("dialog").close();
  });
  document.addEventListener("change", (ev) => {
    if (ev.target.id === "gradeChk") {
      S.ui.grades = ev.target.checked;
      try { localStorage.setItem("cglc.grades", S.ui.grades ? "1" : "0"); } catch (e) { /* storage may be off */ }
      if (!S.ui.grades && FILTERS.find((x) => x[0] === S.ui.filter)[4]) S.ui.filter = "all";
      if (S.ui.grades && !S.grades) loadGrades(); else renderList();
    }
    if (ev.target.id === "runSel") { const s = S.sets.find((x) => x.key === ev.target.value); if (s) loadSet(s, S.task).catch((e) => alert(e.message)); }
  });
  $("qSearch").addEventListener("input", (ev) => { S.ui.search = ev.target.value; renderList(); });
  document.addEventListener("toggle", (ev) => {
    const k = ev.target.dataset && ev.target.dataset.key;
    if (k) ev.target.open ? S.ui.details.add(k) : S.ui.details.delete(k);
  }, true);
  document.addEventListener("keydown", (ev) => {
    const tag = ev.target.tagName;
    if (["INPUT", "SELECT", "TEXTAREA"].includes(tag)) { if (ev.key === "Escape") ev.target.blur(); return; }
    if (document.querySelector("dialog[open]") || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const k = ev.key;
    if (k === " " || k === "ArrowRight") { ev.preventDefault(); play(false); next(); }
    else if (k === "ArrowLeft") { ev.preventDefault(); play(false); back(); }
    else if (k === "p" || k === "P") play();
    else if (k === "Home") { ev.preventDefault(); play(false); setPos(0); }
    else if (k === "End") { ev.preventDefault(); play(false); setPos(S.queue.length); }
    else if (k === "j" || k === "J") moveQuestion(1);
    else if (k === "k" || k === "K") moveQuestion(-1);
    else if (k === "/") { ev.preventDefault(); if (!S.ui.list || S.ui.presenter) { S.ui.list = true; S.ui.presenter = false; renderChrome(); } $("qSearch").focus(); }
    else if (k === "l" || k === "L") { S.ui.list = !S.ui.list; renderChrome(); }
    else if (k === "r" || k === "R") doReveal();
    else if (k === "f" || k === "F") { S.ui.presenter = !S.ui.presenter; renderChrome(); scrollToNow(); }
    else if (k === "?") $("keysDlg").showModal();
    else if (k === "Escape") { $("menu").open = false; if (S.ui.drawer) { S.ui.drawer = false; renderChrome(); } else if (narrow() && S.ui.list) { S.ui.list = false; renderChrome(); } }
  });

  // ---------------------------------------------------------------- start
  async function boot() {
    document.querySelectorAll("[data-icon]").forEach((b) => b.insertAdjacentHTML("afterbegin", icon(b.dataset.icon)));
    $("keysBody").innerHTML = `<table class="kv">${KEYS.map(([k, w]) => `<tr><td><kbd>${esc(k)}</kbd></td><td>${esc(w)}</td></tr>`).join("")}</table>`;
    S.ui.list = !narrow();
    S.ui.grades = true;                      // this page exists to report the numbers: grades are on unless the reader turned them off
    try { S.ui.grades = localStorage.getItem("cglc.grades") !== "0"; } catch (e) { /* storage may be off */ }
    if (window.DEMO_DATA) {                 // the exported file: everything is inside it, no server
      const d = window.DEMO_DATA;
      S.offline = d; S.meta = d.meta; S.paras = d.paragraphs; S.ui.list = false;
      document.body.classList.add("offline");
      $("health").className = "health ok";
      $("health").querySelector(".txt").textContent = `Offline copy · ${d.exported}`;
      renderChrome();
      const infos = d.lanes.map((l, i) => ({ name: (d.experiments[i] || {}).arm || l.path.split("/").pop().split("_")[0], path: l.path }));
      load(infos, d.lanes.map((l) => lastAttempt(l.events).events), d.task, d.question, d.experiments, 0);
      return;
    }
    renderChrome();
    loadHealth();
    const [meta, questions] = await Promise.all([api("/api/meta"), api("/api/questions")]);
    S.meta = meta; S.questions = questions;
    await loadTraces();
    // what to open first: the address (a refresh), then the pinned view, then the newest set (the extracted-contract run)
    const h = new URLSearchParams(location.hash.slice(1));
    let task = h.get("task"), paths = h.get("paths") ? h.get("paths").split(",").map(decodeURIComponent) : null;
    if (!task) {
      const pin = await api("/api/pinned").catch(() => null);
      if (pin) { task = pin.task; paths = pin.paths; }
    }
    let set = paths ? S.sets.find((s) => paths.every((p) => s.files.some((f) => f.path === p))) : null;
    if (!set) set = S.sets.find((s) => s.folder.endsWith("frames-dev") && s.shown.some((f) => isCglc(f.arm))) || S.sets.find((s) => s.shown.some((f) => isCglc(f.arm))) || S.sets[0];
    if (!set) { renderAll(); return; }
    await loadSet(set, task);
  }
  boot().catch((e) => { $("qhead").innerHTML = `<p class="empty">Could not start: ${esc(e.message)}</p>`; });
}

if (typeof module !== "undefined") {
  module.exports = { reduce, newLane, lastAttempt, mergeQueue, lanesAt, splitPoint, mergedRows, checkHeadline, checkBadge, checkReason, S, recompute,
    twinPairs, storyUnits, storyBlocks, storyHTML, stripHTML, contractHTML, headHTML, whyText, outcomeOf, outcomeInfo, runSumHTML, listHTML,
    filtersHTML, buildSets, summarize, drawerHTML };
}
