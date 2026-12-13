"""Effort policy, leases and the decision order (doc sections 5.4-5.6, 7 and 14.4-14.6).

Pure functions: no model calls, no trace, no gold. They take what the checkpoint found and return
a decision, so every rule here can be read (and later tested) against the document alone.

Every number a person might want to change is in `Config`, and the whole Config is written to the
trace at the start of each run (doc 14.7: all configured values must be in the run record).
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields

from worker import ALL_TOOLS

LEVEL = {"LOW": 0.0, "MEDIUM": 0.5, "HIGH": 1.0}      # doc 14.5, fixed before any evaluation
ACTIONS = ("VERIFY", "REDIRECT", "CONTINUE")           # also the tie-break order: the doc's fallback order
TRIGGERS = frozenset({"finalize", "lease", "stall", "tier", "silence", "blocker", "every_action"})
MANDATORY = frozenset({"finalize", "lease", "stall", "tier", "silence", "blocker"})     # doc 5.1: every mandatory event
SUBMIT_ONLY = ("submit_answer",)


@dataclass(frozen=True)
class Config:
    # --- when the semantic controller runs (doc 5.1)
    # Default: every mandatory event of doc 5.1: the worker tries to finish, a lease runs out, searches stall,
    # a budget tier is crossed, the search tool returns nothing (the only blocker the controller can see
    # without a model call), or too many searches pass with no checkpoint. Doc 7.4 allows lowering the
    # checkpoint rate only after the controller's cost is measured to exceed its benefit; that lowered setting
    # is the arm `cglc-lean` (finalize, stall, tier). Its reason was a comment from the cap-8 pilot: lease and
    # silence checkpoints had produced 90 of 95 "keep searching" notes to a worker that already held every
    # needed paragraph. That note no longer exists (see cglc._notice), so the full set is measured again.
    triggers: frozenset = MANDATORY
    tiers: tuple = (0.5, 0.75)         # budget tiers: share of the turn budget already used
    max_silence: int = 8               # searches without a checkpoint before one is forced: a backstop, so it must
                                       # be longer than the longest lease (extended = 5), or it never fires first
    blocker_patience: int = 2          # the "blocker" event: this many searches in a row that matched no paragraph
    tau_j: float = 0.5                 # stall: query overlap at or above this ...
    tau_u: float = 0.0                 # ... and share of new paragraphs at or below this ...
    patience: int = 2                  # ... for this many searches in a row. (Set on the 100 pilot questions.)
    window: int = 0                    # compare with the last N queries; 0 = all of them
    # --- leases (doc 5.6): searches allowed before the next checkpoint
    short: int = 1
    standard: int = 3
    extended: int = 5
    # --- action score (doc 14.4-14.5); the doc leaves these open, so they are fixed here once
    use_scoring: bool = True           # False = rule-only policy (the doc's ablation)
    lam_verify: float = 0.3
    lam_redirect: float = 0.3
    lam_gap: float = 0.3
    lam_loop: float = 0.3
    lam_budget: float = 1.0
    epsilon: float = 0.05
    # --- ledger
    sticky: bool = True                # a SUPPORTED item is not lowered unless a contradiction is reported
    persistent_ledger: bool = True     # False = start every checkpoint from nothing (fixed-checkpoint ablation)
    max_receipts: int = 3
    quote_min_overlap: float = 0.8
    value_min_share: float = 0.5       # share of a value's words that must be in the quote or paragraph title (1.0 = all);
                                       # a value that appears whole in the cited paragraph passes regardless
    # --- what the worker is told (cglc.py::_notice and _refusal: facts only, never a search to run)
    leases: bool = True                # False = "answer now" never restricts tools
    notes: bool = True                 # False = checkpoints still run, but only rejections reach the worker
    tell_lease: bool = True            # the worker is told the lease: the items it covers, the searches allowed, and
                                       # for REDIRECT a coarse angle (doc 3.3, 6.2). Never a query. False = the notes
                                       # carry only what the controller counted itself
    redirect: bool = True              # False = REDIRECT is never chosen: a longer lease in the same direction
                                       # takes its place (the "extra budget" side of falsification test 4)
    resolve_placeholders: bool = False # True = show an earlier item's judged value inside a later item's text
                                       # (off: the judge's value was wrong in 29 of 200 cases in the pilot)
    last_turn_submit_only: bool = True # last turn: only submit_answer is offered (same text as the `forced` arm)
    finalize_restricts_tools: bool = False
    finalize_escalate_after: int = 1   # "answer now" notes ignored this many times -> offer only submit_answer
    ask_user: bool = False             # no user in a benchmark: a user-only blocker is reported as blocked
    max_packet_paragraphs: int = 40
    # --- limits that end the waiting, not the checking
    max_refusals: int = 0              # after this many refused answers the next one is passed on, marked
                                       # NOT VERIFIED, without another refusal turn; 0 = no limit (as before)
    backward_check: bool = False       # answer-time judge checks the draft backwards (checkpoint.DRAFT_RULES);
                                       # mid-run checkpoints are unchanged. Off = the judge works as before
    contract_guard: bool = True        # refuse a model-written contract item that names something the question
                                       # does not say (extracted contracts only; the model's own knowledge must
                                       # not become the task)
    # The controller's own calls (judge and contract extraction) with the model's thinking switched
    # off. On the 100-question pilot the thinking judge ran past the 8,192-token limit on 31% of
    # calls (no report at all) and used 14x the tokens; the two agreed on 88% of item statuses and
    # were equally precise against the gold sub-answers (94% vs 92%). Nemotron's own request field;
    # the worker's requests never carry it.
    judge_thinking: bool = False
    salt: str = "0"

    def judge_extra(self) -> dict | None:
        return None if self.judge_thinking else {"chat_template_kwargs": {"enable_thinking": False}}

    @classmethod
    def make(cls, options: dict) -> "Config":
        known = {f.name for f in fields(cls)}
        bad = sorted(set(options) - known)
        if bad:
            raise ValueError(f"unknown CGLC option(s) {bad}; known: {sorted(known)}")
        default = cls()
        cfg = cls(**{k: _coerce(getattr(default, k), v) for k, v in options.items()})
        if not cfg.triggers <= TRIGGERS or "finalize" not in cfg.triggers:
            raise ValueError(f"triggers must include 'finalize' and be within {sorted(TRIGGERS)}")
        if min(cfg.short, cfg.standard, cfg.extended) < 1:
            raise ValueError("lease sizes must be at least 1")
        if cfg.blocker_patience < 1:
            raise ValueError("blocker_patience must be at least 1 (0 would fire a check on every search)")
        return cfg

    def to_json(self) -> dict:
        return {f.name: (sorted(v) if isinstance(v, frozenset) else v)
                for f in fields(self) for v in [getattr(self, f.name)]}


def _coerce(default, raw):
    """Command-line options arrive as text; give them the type of the default."""
    if not isinstance(raw, str):
        return raw
    if isinstance(default, bool):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        return int(raw)
    if isinstance(default, float):
        return float(raw)
    if isinstance(default, frozenset):
        return frozenset(x.strip() for x in raw.split(",") if x.strip())
    if isinstance(default, tuple):
        return tuple(float(x) for x in raw.split(",") if x.strip())
    return raw


@dataclass(frozen=True)
class Lease:
    """A bounded permission to work on one coarse intent (doc section 3)."""
    id: str
    intent: str                        # RESOLVE | VERIFY | REDIRECT | FINALIZE
    targets: tuple[str, ...]           # item ids this lease is about
    cap: int                           # searches before the next checkpoint
    issued_step: int                   # the first turn the lease covers (the next turn if it was issued while an answer was refused)
    start_actions: int                 # how many searches existed when it was issued
    tools: tuple[str, ...] = ALL_TOOLS # allowed action classes
    test: str = ""                     # the expected-progress test, in words
    budget_cap: int = 0                # turns the lease may use; with `cap` it ends the lease (doc 6.1). 0 = no turn limit

    @property
    def forced(self) -> bool:
        return self.tools == SUBMIT_ONLY

    def to_json(self) -> dict:
        return {"id": self.id, "intent": self.intent, "targets": list(self.targets), "cap": self.cap,
                "budget_cap": self.budget_cap, "step": self.issued_step, "tools": list(self.tools),
                "test": self.test}


@dataclass(frozen=True)
class Gate:
    """ALLOW = C_terminal and C_process and C_evidence and C_answer and not C_blocker (doc 7.1)."""
    terminal: bool
    process: bool
    evidence: bool
    answer: bool
    blocker: bool
    reasons: tuple[str, ...] = ()

    @property
    def allow(self) -> bool:
        return self.terminal and self.process and self.evidence and self.answer and not self.blocker

    def to_json(self) -> dict:
        return {"terminal": self.terminal, "process": self.process, "evidence": self.evidence,
                "answer": self.answer, "blocker": self.blocker, "allow": self.allow,
                "reasons": list(self.reasons)}


@dataclass(frozen=True)
class Ctx:
    """Everything `decide` may look at."""
    gate: Gate
    has_draft: bool
    turns_left: int                    # counting the current turn
    max_steps: int
    unresolved: tuple[str, ...]        # items not SUPPORTED
    ready: tuple[str, ...]             # unresolved items whose dependencies are SUPPORTED
    verify: tuple[str, ...]            # SUPPORTED-but-doubtful items, contradictions, a mismatched final item
    process_gap: bool
    alternative: str
    stalled: bool
    productive: bool
    prev_effective: bool               # did the last lease raise any item's status or resolve a contradiction?
    progress: dict                     # action -> LOW/MEDIUM/HIGH from the semantic controller
    confidence: str
    finalize_nudges: int               # how many "answer now" leases were already issued
    cfg: Config


@dataclass
class Decision:
    type: str                          # ALLOW_FINALIZE | CONTINUE | VERIFY | REDIRECT | ASK_USER | REPORT_BLOCKED
    reasons: list = field(default_factory=list)
    intent: str = ""
    cap: int = 0
    targets: tuple[str, ...] = ()
    tools: tuple[str, ...] = ALL_TOOLS
    test: str = ""
    scores: dict = field(default_factory=dict)
    rejected: list = field(default_factory=list)

    @property
    def issues_lease(self) -> bool:
        return self.type in ("CONTINUE", "VERIFY", "REDIRECT")


def rules() -> dict:
    """The rules that are written in the code, not in Config. They go into the trace with the Config (doc 14.7:
    every value that shapes a decision is in the run record), so a run can be reproduced from its log."""
    return {
        "progress_levels": LEVEL,
        "tie_break_order": list(ACTIONS),
        "budget_resource": "turns only (one resource, so its weight is 1)",
        "action_cost_d": "lease cap / max_steps",
        "budget_pressure_rho": "1 - turns_left / max_steps",
        "first_lease": "extended if the contract has 3 or more items, else standard; at most max_steps - 1",
        "lease_size": "VERIFY and REDIRECT: short. Otherwise short if confidence is LOW, one item or fewer is "
                      "unresolved, or 3 turns or fewer are left; extended if 2 or more items are ready and "
                      "budget pressure is under 0.5; else standard. With redirect off, a CONTINUE after a stall or a "
                      "check that made no progress is standard (the lease a REDIRECT would have replaced)",
        "fallback_when_no_action_has_positive_utility": "VERIFY, else REDIRECT if stalled, else the shortest lease",
        "finalize_lease": "cap 1; only submit_answer is offered once `finalize_escalate_after` such notes were ignored",
        "lease_ends_when": "searches since issue >= cap, or turns since issue >= budget_cap",
    }


def initial_cap(n_items: int, max_steps: int, cfg: Config) -> int:
    """The first lease, before any evidence exists: early stage, several items -> longer."""
    size = cfg.extended if n_items >= 3 else cfg.standard
    return max(1, min(size, max_steps - 1))


def _rho(c: Ctx) -> float:
    """Remaining-budget pressure (doc 14.4), over the one enforced resource: turns."""
    return 1.0 - min(1.0, max(0.0, c.turns_left / c.max_steps))


def _no_redirect_instead(c: Ctx) -> bool:
    """With REDIRECT switched off, a check that would have redirected (the search is stalled, or the last lease made no
    progress) gets a longer lease in the same direction instead. A REDIRECT lease is one search; without this the
    switched-off arm would hand out the same one search and falsification test 4 would compare nothing."""
    return not c.cfg.redirect and (c.stalled or not c.productive)


def _cap(action: str, c: Ctx, avail: int) -> int:
    """Searches the lease allows. VERIFY may be 0: re-reading what is already there needs no search."""
    cfg = c.cfg
    if action in ("VERIFY", "REDIRECT"):
        size = cfg.short
    elif _no_redirect_instead(c):
        size = cfg.standard                                 # the "extra budget" side of falsification test 4
    elif c.confidence == "LOW" or len(c.unresolved) <= 1 or c.turns_left <= 3:
        size = cfg.short                                    # high uncertainty or near-final
    elif len(c.ready) >= 2 and _rho(c) < 0.5:
        size = cfg.extended                                 # several independent items, little pressure
    else:
        size = cfg.standard
    return max(0 if action == "VERIFY" else 1, min(size, avail))


def _targets(action: str, c: Ctx) -> tuple[str, ...]:
    if action == "VERIFY":
        return c.verify
    return c.ready or c.unresolved


def _feasible(action: str, c: Ctx, avail: int) -> bool:
    if action == "VERIFY":
        return bool(c.verify)                               # needs no search, so no budget test
    if avail < 1:
        return False                                        # a search now could never be read
    if action == "CONTINUE":
        return bool(c.unresolved) or c.process_gap
    return c.cfg.redirect and bool(c.alternative.strip()) and bool(c.unresolved)   # REDIRECT needs a plausible alternative


def _score(action: str, c: Ctx, cap: int) -> dict:
    cfg = c.cfg
    v = 1.0 if action == "VERIFY" and c.verify else 0.0
    r = 1.0 if action == "REDIRECT" and (c.stalled or not c.productive) else 0.0
    g = 1.0 if ((action in ("CONTINUE", "REDIRECT") and c.ready) or (action == "VERIFY" and c.verify)) else 0.0
    l = 1.0 if action == "CONTINUE" and (c.stalled or not c.prev_effective) else 0.0
    delta = LEVEL[c.progress.get(action, "LOW")]
    psi = cfg.lam_verify * v + cfg.lam_redirect * r + cfg.lam_gap * g - cfg.lam_loop * l
    d = cap / c.max_steps
    pi = cfg.lam_budget * _rho(c) * d
    u = delta + psi - pi
    return {"cap": cap, "delta": delta, "V": v, "R": r, "G": g, "L": l, "psi": round(psi, 4),
            "d": round(d, 4), "pi": round(pi, 4), "u": round(u, 4),
            "r": round(max(0.0, u) / (d + cfg.epsilon), 4)}


def decide(c: Ctx) -> Decision:
    """The deterministic decision order of doc 14.6."""
    g, cfg = c.gate, c.cfg
    if g.allow:
        return Decision("ALLOW_FINALIZE", ["GATE_PASS"])
    if g.blocker:
        return Decision("ASK_USER" if cfg.ask_user else "REPORT_BLOCKED", ["MATERIAL_BLOCKER", *g.reasons])

    # Searches that can still be read: one made in turn t is read in turn t+1, and the last turn's
    # search is never read. Before a turn that is turns_left-1; after the worker has used this turn
    # to propose an answer it is turns_left-2.
    avail = c.turns_left - (2 if c.has_draft else 1)
    if g.evidence and g.process and not c.has_draft:
        # Everything required is supported but the worker has not proposed an answer: the next
        # lease is permission to finalize. (The worker still has to pass the gate.)
        restrict = cfg.leases and (cfg.finalize_restricts_tools or c.finalize_nudges >= cfg.finalize_escalate_after)
        return Decision("CONTINUE", ["READY_NO_CANDIDATE"], intent="FINALIZE", cap=1, targets=(),
                        tools=SUBMIT_ONLY if restrict else ALL_TOOLS, test="the worker proposes an answer")
    if avail < 1 and not c.verify:
        return Decision("REPORT_BLOCKED", ["NO_BUDGET_LEFT", *g.reasons])

    caps = {a: _cap(a, c, avail) for a in ACTIONS}
    scores = {a: _score(a, c, caps[a]) | {"feasible": _feasible(a, c, avail)} for a in ACTIONS}
    feasible = [a for a in ACTIONS if scores[a]["feasible"]]
    if not feasible:
        return Decision("REPORT_BLOCKED", ["NO_FEASIBLE_ACTION", *g.reasons], scores=scores)

    reasons: list[str] = []
    if cfg.use_scoring:
        best = max(feasible, key=lambda a: (scores[a]["r"], -ACTIONS.index(a)))
        if scores[best]["r"] > 0:
            choice, reasons = best, ["BEST_VALUE_PER_BUDGET"]
        else:                          # every feasible action has non-positive utility: doc 14.6 fallback
            if "VERIFY" in feasible:
                choice, reasons = "VERIFY", ["FALLBACK_VERIFY"]
            elif "REDIRECT" in feasible and c.stalled:
                choice, reasons = "REDIRECT", ["FALLBACK_REDIRECT"]
            else:
                choice, reasons = feasible[-1], ["FALLBACK_SHORTEST_LEASE"]
            if not (choice == "CONTINUE" and _no_redirect_instead(c)):      # that lease is meant to be the longer one
                caps[choice] = max(0 if choice == "VERIFY" else 1, min(cfg.short, avail))
                scores[choice]["cap"] = caps[choice]
    else:                              # rule-only policy
        if "VERIFY" in feasible:
            choice, reasons = "VERIFY", ["RULE_VERIFY"]
        elif "REDIRECT" in feasible and (c.stalled or not c.productive):
            choice, reasons = "REDIRECT", ["RULE_REDIRECT"]
        elif "CONTINUE" in feasible:
            choice, reasons = "CONTINUE", ["RULE_CONTINUE"]
        else:
            choice, reasons = feasible[0], ["RULE_FIRST_FEASIBLE"]

    intent = {"CONTINUE": "RESOLVE", "VERIFY": "VERIFY", "REDIRECT": "REDIRECT"}[choice]
    test = ("the doubtful item is confirmed or corrected" if choice == "VERIFY"
            else "a target item rises in status")
    return Decision(choice, reasons, intent=intent, cap=caps[choice], targets=_targets(choice, c),
                    test=test, scores=scores, rejected=[a for a in ACTIONS if a != choice])
