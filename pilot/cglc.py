"""CGLC: the Contract-Gated Lease Controller, as one Controller for the worker loop.

How it maps to the architecture document:
  contract plane     contract.py     the contract K, from the benchmark or from one model call
  guard plane        here            cheap triggers: finalize, lease expiry, stall, budget tier, silence
  checkpoint plane   checkpoint.py   one structured judge call that reports status + exact quotes
  ledger             ledger.py       code checks the judge's quotes before anything counts as SUPPORTED
  policy plane       policy.py       gate, decision order, action score, lease size (pure functions)
  audit              here            one `cglc_checkpoint` event per checkpoint, all configuration logged

Seams used (worker.py): before_turn(state) -> Turn(note, tools, forced, stop) and
review_answer(state, answer). The worker still chooses every query and writes every answer.
This module never receives the gold object. The contract is the only task knowledge it has.

Model calls: the contract (once, only if none was given) and one judge call per checkpoint. A call is
skipped when the judge's answer is already known: nothing has been read yet, or the same answer is
proposed again on unchanged evidence (the report is reused, the decision is recomputed), or the evidence
is unchanged and the answer equals the value the ledger already verified.
"""
from __future__ import annotations

import re
from dataclasses import replace

from checkpoint import Judgment, build_packet, run_checkpoint
from contract import DUTY, Contract, ContractError, contains_seq, extract_contract, from_texts, toks
from ledger import Ledger, effectiveness
from policy import Config, Ctx, Decision, Gate, Lease, decide, initial_cap
from signals import search_signals
from worker import ALL_TOOLS, Controller, RunState, Turn

LAST_TURN_NOTE = "No searches remain. Call submit_answer with your best answer now."   # same text as the `forced` arm


def _consistent(draft_tokens: list[str], value_tokens: list[str]) -> bool:
    """The draft says what the verified value says: one contains the other and they share at least half."""
    d, v = set(draft_tokens), set(value_tokens)
    return bool(d) and bool(v) and (d <= v or v <= d) and len(d & v) / max(len(d), len(v)) >= 0.5


class CGLC(Controller):
    name = "cglc"
    defaults: dict = {}                 # per-arm presets (see PRESETS)

    def __init__(self, client=None, contract: Contract | None = None, *, judge_client=None, **options):
        super().__init__(client, contract)
        self.cfg = Config.make({**self.defaults, **options})
        self.judge = judge_client or client
        self.ledger: Ledger | None = None
        self.lease: Lease | None = None
        self.snapshot: dict = {}              # ledger state at the previous checkpoint
        self.n_checkpoints = self.n_leases = 0
        self.checkpoint_actions = 0           # how many searches existed at the previous checkpoint
        self.tiers_done: set[float] = set()
        self.nudges = 0                       # "answer now" leases issued
        self.judge_failures = 0               # failures at finalization only
        self.judged_ids: frozenset = frozenset()   # paragraph ids the last successful judge call had seen
        self.last_judgment = None             # ((draft tokens, paragraph ids), Judgment) of the last finalize check
        self.cost = {"calls": 0, "prompt": 0, "completion": 0}
        self._started = False
        self._stop_next = False

    # ------------------------------------------------------------------ worker seams
    def before_turn(self, state: RunState) -> Turn:
        self._start(state)
        if self._stop_next:
            return Turn(stop=True)
        if state.turns_left == 1:       # a search now would never be read, so there is nothing to judge
            if self.cfg.last_turn_submit_only:
                return Turn(note=LAST_TURN_NOTE, tools=("submit_answer",), forced=True)
            return Turn(tools=self.lease.tools, forced=self.lease.forced)
        triggers = self._triggers(state)
        if triggers:
            decision, message = self._checkpoint(state, triggers, draft=None)
            # Stopping the run early is only for a blocker the contract named. Running out of
            # options is reported at finalization, where the worker's own answer can still be judged.
            if decision.type in ("REPORT_BLOCKED", "ASK_USER") and "MATERIAL_BLOCKER" in decision.reasons:
                return Turn(stop=True)
            if message and self.cfg.notes:
                return Turn(note=message, tools=self.lease.tools, forced=self.lease.forced)
        return Turn(tools=self.lease.tools, forced=self.lease.forced)

    def review_answer(self, state: RunState, answer: str) -> str | None:
        self._start(state)
        decision, message = self._checkpoint(state, ["finalize"], draft=answer)
        if decision.type == "ALLOW_FINALIZE":
            return None
        if decision.type in ("REPORT_BLOCKED", "ASK_USER") and state.turns_left > 1:
            self._stop_next = True
        return message

    # ------------------------------------------------------------------ setup
    def _start(self, state: RunState) -> None:
        if self._started:
            return
        self._started = True
        cfg = self.cfg
        if self.contract is None:
            try:
                self.contract, used = extract_contract(self.judge, state.question, cfg.salt, extra=cfg.judge_extra())
                self._spend(*used)
            except ContractError as e:     # fall back to one item: the whole question
                self._spend(*e.used)
                self.contract = from_texts(state.question, [state.question], source="fallback")
                self.log("cglc_contract_fallback", reason=str(e)[:200])
        self.ledger = Ledger(self.contract, cfg.max_receipts, cfg.quote_min_overlap, cfg.sticky, cfg.value_min_share)
        self.snapshot = self.ledger.snapshot()
        self.lease = self._new_lease("RESOLVE", tuple(o.id for o in self.contract.obligations),
                                     initial_cap(len(self.contract.obligations), state.max_steps, cfg),
                                     state.step, 0, ALL_TOOLS, "at least one item rises in status")
        self.log("cglc_start", step=state.step, arm=self.name, config=cfg.to_json(),
                 contract=self.contract.describe(), lease=self.lease.to_json(), cost=dict(self.cost))

    def _new_lease(self, intent, targets, cap, step, start_actions, tools, test) -> Lease:
        self.n_leases += 1
        return Lease(f"L{self.n_leases}", intent, tuple(targets), cap, step, start_actions, tools, test)

    def _spend(self, calls: int, prompt: int, completion: int) -> None:
        self.cost["calls"] += calls
        self.cost["prompt"] += prompt
        self.cost["completion"] += completion

    # ------------------------------------------------------------------ guard plane
    def _triggers(self, state: RunState) -> list[str]:
        """Which mandatory events fired before this turn (finalize is handled in review_answer)."""
        cfg, n = self.cfg, len(state.actions)
        if n <= self.checkpoint_actions:        # nothing new to judge since the last checkpoint
            return []
        out = []
        if "lease" in cfg.triggers and n - self.lease.start_actions >= self.lease.cap:
            out.append("lease")
        if "stall" in cfg.triggers and self._stalled(state.actions):
            out.append("stall")
        if "tier" in cfg.triggers and any(t not in self.tiers_done and state.step / state.max_steps >= t
                                          for t in cfg.tiers):
            out.append("tier")
        if "silence" in cfg.triggers and n - self.checkpoint_actions >= cfg.max_silence:
            out.append("silence")
        if "every_action" in cfg.triggers:
            out.append("every_action")
        return out

    def _stalled(self, actions) -> bool:
        """CGDP-style structural stall (doc 14.2): repeated queries AND no new paragraphs, p searches in a
        row. Only searches made since the previous checkpoint count, so one stall fires one checkpoint."""
        cfg, streak = self.cfg, 0
        for _, jaccard, upr in list(search_signals(actions, cfg.window or None))[self.checkpoint_actions:]:
            streak = streak + 1 if jaccard >= cfg.tau_j and upr <= cfg.tau_u else 0
        return streak >= cfg.patience

    def _process_ok(self, read: list) -> bool:
        for duty in self.contract.process_duties:
            if len(read) < int(DUTY.match(duty).group(1)):
                return False
        return True

    def _grounded(self, draft: str, texts: dict) -> bool:
        """The answer must be stated in something the worker read, or agree with the item-value the
        ledger has verified. (Computed answers are exempt: they are not in any document.)"""
        final = self.contract.final
        if final.kind == "compute":
            return True
        d = toks(draft)
        if not d:
            return False
        if any(contains_seq(d, toks(t)) for t in texts.values()):
            return True
        e = self.ledger.entries[final.id]
        return e.status == "SUPPORTED" and _consistent(d, toks(e.value))

    def _fast_allow(self, draft: str, ids: frozenset, read: list) -> bool:
        """Evidence unchanged since a judge call that already found every item supported, and the
        answer equals the value the ledger verified: the gate is satisfied without a new model call."""
        if not self.cfg.persistent_ledger or not ids or ids != self.judged_ids or self.contract.blockers:
            return False
        led, final = self.ledger, self.contract.final
        if led.unresolved() or led.contradictions() or not self._process_ok(read) or final.kind == "compute":
            return False
        return _consistent(toks(draft), toks(led.entries[final.id].value))

    # ------------------------------------------------------------------ checkpoint plane
    def _select(self, paras: dict) -> list:
        """Every paragraph read, unless there are too many: then keep the cited ones and the newest."""
        hits, cap = list(paras.values()), self.cfg.max_packet_paragraphs
        if len(hits) <= cap:
            return hits
        cited = {r.paragraph_id for e in self.ledger.entries.values() for r in e.receipts}
        rest = [h.idx for h in hits if h.idx not in cited]
        room = cap - len(cited & set(paras))
        keep = (cited & set(paras)) | set(rest[max(0, len(rest) - room):] if room > 0 else [])
        return [h for h in hits if h.idx in keep]

    def _clean_alternative(self, text: str, paras: dict) -> str:
        """The judge's 'different angle' goes to the worker. Drop it if it names anything (a capitalised
        word or a number) that is in neither the question, the contract nor a paragraph already read:
        that would be the judge's own knowledge, not the task's."""
        if not text:
            return ""
        known = set(toks(self.contract.goal))
        for o in self.contract.obligations:
            known |= set(toks(o.text))
        for h in paras.values():
            known |= set(toks(h.title)) | set(toks(h.text))
        for i, w in enumerate(re.findall(r"\w+", text)):
            if (i > 0 and w[0].isupper()) or w.isdigit():
                if w.lower() not in known:
                    return ""
        return text

    def _blank(self, has_draft: bool) -> Judgment:
        """The judge's verdict when nothing has been read yet: every item is UNSEEN. No model call."""
        items = {o.id: {"id": o.id, "status": "UNSEEN", "value": "", "paragraph_id": -1, "quote": "",
                        "contradiction": False} for o in self.contract.obligations}
        return Judgment(ok=True, items=items, draft_matches_final=False if has_draft else None,
                        productive=False, confidence="MEDIUM")

    def _checkpoint(self, state: RunState, triggers: list[str], draft: str | None) -> tuple[Decision, str]:
        cfg, contract = self.cfg, self.contract
        finalizing = draft is not None
        read = [a for a in state.actions if a.step < state.step]      # searches a model call has read
        n_actions = len(state.actions)
        paras: dict = {}
        for a in read:
            for h in a.hits:
                paras.setdefault(h.idx, h)
        ids = frozenset(paras)
        stalled = self._stalled(read)           # measured before the checkpoint resets the count
        expired = self.lease.id

        key = (tuple(toks(draft)), ids) if finalizing else None
        if finalizing and self._fast_allow(draft, ids, read):
            decision = Decision("ALLOW_FINALIZE", ["GATE_PASS_VERIFIED_VALUE"])
            self._audit_short(state, triggers, draft, decision, "", expired,
                              reused="evidence unchanged; answer equals the verified value")
            return decision, ""

        self.n_checkpoints += 1
        if not cfg.persistent_ledger:
            self.ledger = Ledger(contract, cfg.max_receipts, cfg.quote_min_overlap, cfg.sticky, cfg.value_min_share)
        ledger = self.ledger
        reused = False
        if not ids:
            judgment = self._blank(finalizing)
        elif finalizing and self.last_judgment and self.last_judgment[0] == key:
            # Same answer on the same evidence: the judge's report cannot change, so do not pay for it
            # again. The decision and the message are still worked out afresh from the current turn.
            judgment = replace(self.last_judgment[1], calls=0, prompt_tokens=0, completion_tokens=0)
            reused = True
        else:
            packet = build_packet(contract, ledger, [(a.step, a.query, a.ids) for a in read],
                                  self._select(paras), draft, self._lease_text())
            judgment = run_checkpoint(self.judge, packet, contract, has_draft=finalizing, salt=cfg.salt,
                                       extra=cfg.judge_extra())
            if finalizing and judgment.ok:
                self.last_judgment = (key, judgment)
        self._spend(judgment.calls, judgment.prompt_tokens, judgment.completion_tokens)
        self.checkpoint_actions = n_actions
        self.tiers_done |= {t for t in cfg.tiers if state.step / state.max_steps >= t}
        if not judgment.ok:
            return self._judge_failed(state, triggers, draft, judgment, n_actions, expired)
        self.judged_ids = ids

        texts = {i: f"{h.title}. {h.text}" for i, h in paras.items()}
        changes = ledger.update(judgment.items, texts, self.n_checkpoints, {i: h.title for i, h in paras.items()})
        snap = ledger.snapshot()
        eff_support, eff_contra = effectiveness(contract, self.snapshot, snap)
        self.snapshot = snap

        unresolved, ready, contra = tuple(ledger.unresolved()), tuple(ledger.ready()), tuple(ledger.contradictions())
        terminal = finalizing and bool(draft.strip())
        process_ok = self._process_ok(read)
        answer_ok = terminal and judgment.draft_matches_final is True and self._grounded(draft, texts)
        # A wrong-answer finding needs a settled final item to compare with; otherwise the evidence gap says it all.
        mismatch = terminal and not answer_ok and ledger.status(contract.final.id) == "SUPPORTED"
        reasons = ([] if terminal else ["NO_CANDIDATE"]) + ([] if process_ok else ["PROCESS_DUTY"]) \
            + (["EVIDENCE_GAP"] if unresolved else []) + (["CONTRADICTION"] if contra else []) \
            + (["ANSWER_MISMATCH" if judgment.draft_matches_final is not True else "ANSWER_UNGROUNDED"]
               if mismatch else [])
        gate = Gate(terminal, process_ok, not unresolved and not contra, answer_ok,
                    bool(contract.blockers) and bool(judgment.blockers_hit), tuple(reasons))

        verify = [i for i in judgment.weak if i in ledger.entries and ledger.status(i) == "SUPPORTED"]
        verify += list(contra)
        if mismatch:
            verify.append(contract.final.id)
        alternative = self._clean_alternative(judgment.alternative, paras)
        ctx = Ctx(gate, terminal, state.turns_left, state.max_steps, unresolved, ready,
                  tuple(dict.fromkeys(verify)), not process_ok, alternative,
                  stalled, judgment.productive, eff_support > 0 or eff_contra > 0,
                  judgment.progress, judgment.confidence, self.nudges, cfg)
        decision = decide(ctx)

        if decision.issues_lease:
            self.lease = self._new_lease(decision.intent, decision.targets, decision.cap, state.step,
                                         n_actions, decision.tools, decision.test)
            self.nudges += decision.intent == "FINALIZE"
        message = "" if decision.type == "ALLOW_FINALIZE" else self._message(decision, ctx, finalizing)
        self.log("cglc_checkpoint", step=state.step, checkpoint=self.n_checkpoints, triggers=triggers,
                 reused_judgment=reused,
                 contract_id=contract.contract_id, expired_lease=expired, draft=draft, gate=gate.to_json(),
                 decision=decision.type, reasons=decision.reasons, scores=decision.scores,
                 rejected=decision.rejected, lease=self.lease.to_json() if decision.issues_lease else None,
                 ledger={o.id: {"status": ledger.status(o.id), "value": ledger.entries[o.id].value,
                                "contradiction": ledger.entries[o.id].contradiction}
                         for o in contract.obligations},
                 receipts=[{"item": r.obligation, "paragraph": r.paragraph_id, "quote": r.quote}
                           for e in ledger.entries.values() for r in e.receipts],
                 eff_support=round(eff_support, 4), eff_contradiction=round(eff_contra, 4),
                 stalled=stalled, productive=judgment.productive, confidence=judgment.confidence,
                 alternative=alternative, verify=list(ctx.verify), code_changes=changes,
                 judge={"calls": judgment.calls, "prompt": judgment.prompt_tokens,
                        "completion": judgment.completion_tokens},
                 turns_left=state.turns_left, cost=dict(self.cost), note=message)
        return decision, message

    def _audit_short(self, state, triggers, draft, decision, message, expired, **extra) -> None:
        self.log("cglc_checkpoint", step=state.step, checkpoint=self.n_checkpoints, triggers=triggers,
                 contract_id=self.contract.contract_id, expired_lease=expired, draft=draft,
                 decision=decision.type, reasons=decision.reasons, turns_left=state.turns_left,
                 cost=dict(self.cost), note=message,
                 receipts=[{"item": r.obligation, "paragraph": r.paragraph_id, "quote": r.quote}
                           for e in self.ledger.entries.values() for r in e.receipts], **extra)

    def _judge_failed(self, state: RunState, triggers: list[str], draft: str | None, judgment,
                      n_actions: int, expired: str) -> tuple[Decision, str]:
        """The judge gave no usable report twice. Never allow on a guess: at a finalize request refuse once
        (if a turn is left to fix anything); a second failure, or none left, lets the answer through but
        records it as unverified. Between finalize requests, keep the lease and try again after new searches."""
        if draft is None:
            self.lease = replace(self.lease, start_actions=n_actions)      # a fresh window, not an expired one
            decision, message = Decision("JUDGE_FAILED", ["JUDGE_UNUSABLE"]), ""
        else:
            self.judge_failures += 1
            if state.turns_left <= 1 or self.judge_failures >= 2:
                decision, message = Decision("ALLOW_FINALIZE", ["JUDGE_UNUSABLE_ALLOWED_UNVERIFIED"]), ""
            else:
                decision = Decision("VERIFY", ["JUDGE_UNUSABLE"])
                message = ("Answer not accepted yet: the evidence check could not be completed. "
                           "Re-read the paragraphs for each required item, then submit again.")
        self._audit_short(state, triggers, draft, decision, message, expired, judge_problem=judgment.problem)
        return decision, message

    # ------------------------------------------------------------------ what the worker is told
    def _lease_text(self) -> str:
        lease = self.lease
        return f"{lease.intent} {', '.join(lease.targets) or 'the final answer'}; up to {lease.cap} searches"

    def _gaps(self, ids) -> str:
        return "; ".join(f"({i[1:]}) {self.ledger.display(self.contract.get(i), self.cfg.resolve_placeholders)}"
                         for i in ids)

    def _message(self, d: Decision, c: Ctx, finalizing: bool) -> str:
        n = self.n_checkpoints
        cap = f" You have up to {d.cap} searches before the next checkpoint." if self.cfg.leases and d.cap else ""
        if not finalizing:
            if d.intent == "FINALIZE":
                return (f"Checkpoint {n}: the evidence you have gathered covers every required item. "
                        "Submit your answer now with submit_answer.")
            if d.type == "CONTINUE":
                return f"Checkpoint {n}: still needed - {self._gaps(d.targets)}.{cap}"
            if d.type == "VERIFY":
                return (f"Checkpoint {n}: check before relying on it - {self._gaps(d.targets)}. "
                        "Find a paragraph that confirms or corrects it.")
            if d.type == "REDIRECT":
                return (f"Checkpoint {n}: your recent searches are not closing the gap. "
                        f"Still needed - {self._gaps(d.targets)}. Try a different angle: {c.alternative}")
            return ""
        why, reasons = [], c.gate.reasons
        if "EVIDENCE_GAP" in reasons:
            why.append(f"Not yet established: {self._gaps(c.unresolved)}.")
        if "CONTRADICTION" in reasons:
            why.append(f"The paragraphs conflict on: {self._gaps(self.ledger.contradictions())}.")
        if "ANSWER_MISMATCH" in reasons:
            why.append("Your answer does not match what the evidence shows for the final item: "
                       f"{self._gaps([self.contract.final.id])}.")
        if "ANSWER_UNGROUNDED" in reasons:
            why.append("Your answer is not stated in the paragraphs you have read.")
        if "PROCESS_DUTY" in reasons:
            why.append("A required step has not been done yet.")
        tail = {"CONTINUE": f"Search for the missing item(s).{cap}",
                "VERIFY": "Re-check the evidence for these items, then answer again.",
                "REDIRECT": f"Your searches have stopped finding new material; try a different angle: {c.alternative}",
                }.get(d.type, "No turns remain to fix this." if "NO_BUDGET_LEFT" in d.reasons
                      else "This cannot be completed.")
        return " ".join(["Answer not accepted yet.", *why, tail])


# ------------------------------------------------------------------ arms for the comparisons in doc 11.1
FULL = frozenset({"finalize", "lease", "stall", "tier", "silence"})
PRESETS: dict[str, dict] = {
    "cglc": {},                                                         # the full controller
    "cglc-nostall": {"triggers": FULL - {"stall"}},                     # without the structural stall trigger
    "cglc-noscore": {"use_scoring": False},                             # rule-only policy
    "cglc-gate": {"triggers": frozenset({"finalize"}), "notes": False}, # finalization gate only
    "cglc-fixed": {"triggers": frozenset({"finalize", "silence"}), "max_silence": 2, "leases": False,
                   "persistent_ledger": False, "sticky": False, "use_scoring": False},   # fixed checkpoints, no ledger memory, no leases
    "cglc-always": {"triggers": FULL | {"every_action"}},               # always-on judge: the overhead upper bound
}


def make_arms() -> dict[str, type[CGLC]]:
    return {n: type(f"CGLC_{n.replace('-', '_')}", (CGLC,), {"name": n, "defaults": d}) for n, d in PRESETS.items()}
