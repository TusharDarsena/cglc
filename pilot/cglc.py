"""Contract-gated controller for the worker loop.

The worker controls all searches and answers; the controller handles
checkpointing and verification. It never accesses the gold object.

Unverified answers are never discarded; they are passed on as NOT VERIFIED.
Worker feedback shows what the controller counted, the contract's item texts, the lease, and for REDIRECT the judge's
coarse angle after a filter (_clean_alternative). It never shows the judge's guessed values or internal item IDs.

Model calls: one contract-generation call if needed, and one judge call per
checkpoint. Reuse the previous report when the answer and evidence are unchanged."""

from __future__ import annotations

import re
from dataclasses import replace

import values
from checkpoint import Judgment, build_packet, run_checkpoint
from contract import (DUTY, Contract, ContractError, contains_seq, extract_contract, from_texts, outside_facts,
                      toks)
from ledger import Ledger, effectiveness
from policy import Config, Ctx, Decision, Gate, Lease, decide, initial_cap, rules
from signals import search_signals
from worker import ALL_TOOLS, Controller, RunState, Turn

LAST_TURN_NOTE = "No searches remain. Call submit_answer with your best answer now."   # same text as the `forced` arm


def _consistent(draft: str, value: str) -> bool:
    """The draft says what the verified value says: the same number, date or numeral however written, or
    one contains the other's words and they share at least half."""
    if values.same(draft, value):
        return True
    d, v = set(toks(draft)), set(toks(value))
    return bool(d) and bool(v) and (d <= v or v <= d) and len(d & v) / max(len(d), len(v)) >= 0.5


_PARTS = re.compile(r"\s*(?:;|&|\band\b|,(?!\d{3}\b))\s*", re.I)      # a list answer: "A, B and C" (not "1,200")


def _parts(text: str) -> list[str]:
    return [p for p in _PARTS.split(text) if toks(p)]


class CGLC(Controller):
    name = "cglc"

    def __init__(self, client=None, contract: Contract | None = None, *, judge_client=None, **options):
        super().__init__(client, contract)
        self.cfg = Config.make(options)
        self.judge = judge_client or client
        self.ledger: Ledger | None = None
        self.lease: Lease | None = None
        self.snapshot: dict = {}              # ledger state at the previous checkpoint
        self.n_checkpoints = self.n_leases = 0
        self.checkpoint_actions = 0           # how many searches existed at the previous checkpoint
        self._stall_fired_from: int | None = None   # step of the first search of the repeat streak that already fired
        self.tiers_done: set[float] = set()
        self.nudges = 0                       # "answer now" leases issued
        self.judge_failures = 0               # failures at finalization only
        self.judged_ids: frozenset = frozenset()   # paragraph ids the last successful judge call had seen
        self.last_judgment = None             # ((draft tokens, paragraph ids), Judgment) of the last finalize check
        self.last_report = None               # (paragraph ids, Judgment) of the last judge call really made and usable
        self.cost = {"calls": 0, "prompt": 0, "completion": 0, "latency_s": 0.0}   # the controller's own, apart from the worker's
        self._started = False
        self._stop_next = False
        self._unverified = ""                 # why the latest answer could not be verified; "" = nothing wrong
        self.refusals = 0                     # answers refused so far (see Config.max_refusals)
        self._contract_problems: list[str] = []   # why extraction replies were refused (audit log only)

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
            if message:
                return Turn(note=message, tools=self.lease.tools, forced=self.lease.forced)
        return Turn(tools=self.lease.tools, forced=self.lease.forced)

    def review_answer(self, state: RunState, answer: str) -> str | None:
        self._start(state)
        self._unverified = ""                  # set again below if this answer is refused or cannot be checked
        decision, message = self._checkpoint(state, ["finalize"], draft=answer)
        if decision.type == "ALLOW_FINALIZE":
            return None
        if decision.type in ("REPORT_BLOCKED", "ASK_USER") and state.turns_left > 1:
            self._stop_next = True
        return message

    def unverified_reason(self) -> str:
        return self._unverified

    # ------------------------------------------------------------------ setup
    def _start(self, state: RunState) -> None:
        if self._started:
            return
        self._started = True
        cfg = self.cfg
        if self.contract is None:
            seconds: list[float] = []
            try:
                self.contract, used = extract_contract(self.judge, state.question, cfg.salt, extra=cfg.judge_extra(),
                                                       guard=cfg.contract_guard, problems=self._contract_problems,
                                                       timing=seconds)
                self._spend(*used, sum(seconds))
            except ContractError as e:     # fall back to one item: the whole question
                self._spend(*e.used, sum(seconds))
                self.contract = from_texts(state.question, [state.question], source="fallback")
                self.log("cglc_contract_fallback", reason=str(e)[:200], refused_replies=self._contract_problems)
        self.ledger = Ledger(self.contract, cfg.max_receipts, cfg.quote_min_overlap, cfg.value_min_share)
        self.snapshot = self.ledger.snapshot()
        self.lease = self._new_lease("RESOLVE", tuple(o.id for o in self.contract.obligations),
                                     initial_cap(len(self.contract.obligations), state.max_steps, cfg),
                                     state.step, 0, ALL_TOOLS, "at least one item rises in status")
        self.log("cglc_start", step=state.step, arm=self.name, config=cfg.to_json(), rules=rules(),
                 contract=self.contract.describe(), lease=self.lease.to_json(), cost=dict(self.cost),
                 **({"contract_refused_replies": self._contract_problems} if self._contract_problems else {}))

    def _new_lease(self, intent, targets, cap, first_turn, start_actions, tools, test) -> Lease:
        """`first_turn`: the first turn the lease covers. The turn budget equals the search cap (doc 6.1: a lease
        has an action cap and a budget cap), so a lease also ends when its turns run out, for instance after turns
        the worker lost on invalid replies. A check needs at least one new search to judge, so a worker that makes
        no search at all gets no turn-based check (it either submits, which is a check, or runs out of turns)."""
        self.n_leases += 1
        return Lease(f"L{self.n_leases}", intent, tuple(targets), cap, first_turn, start_actions, tools, test,
                     budget_cap=cap)

    def _spend(self, calls: int, prompt: int, completion: int, latency: float = 0.0) -> None:
        self.cost["calls"] += calls
        self.cost["prompt"] += prompt
        self.cost["completion"] += completion
        self.cost["latency_s"] = round(self.cost["latency_s"] + latency, 3)

    # ------------------------------------------------------------------ guard plane
    def _triggers(self, state: RunState) -> list[str]:
        """Which mandatory events fired before this turn (finalize is handled in review_answer)."""
        cfg, n = self.cfg, len(state.actions)
        if n <= self.checkpoint_actions:        # nothing new to judge since the last checkpoint
            return []
        out = []
        lease = self.lease
        if (n - lease.start_actions >= lease.cap
                or (lease.budget_cap and state.step - lease.issued_step >= lease.budget_cap)):
            out.append("lease")
        if self._stalled(state.actions):
            out.append("stall")
        if self._empty_streak(state.actions) >= cfg.blocker_patience:
            out.append("blocker")
        if any(t not in self.tiers_done and state.step / state.max_steps >= t for t in cfg.tiers):
            out.append("tier")
        if n - self.checkpoint_actions >= cfg.max_silence:
            out.append("silence")
        return out

    def _empty_streak(self, actions) -> int:
        """How many searches in a row, ending with the latest, matched no paragraph at all (only searches made
        since the previous checkpoint count). The search tool giving nothing back is the one blocker the
        controller can see by itself; a contract's own blockers (B_mat) are judged at a checkpoint."""
        streak = 0
        for a in actions[self.checkpoint_actions:]:
            streak = streak + 1 if not a.hits else 0
        return streak

    def _stall_streak(self, actions) -> int:
        """How many searches in a row, ending with the latest, repeated an earlier query (overlap >= tau_j) and,
        if tau_u < 1, also found no more than tau_u new paragraphs (CGDP-style structural stall, doc 14.2).
        The streak runs across checkpoints. (stall_across_checkpoints=False restores the pilot rule: only searches
        since the previous checkpoint, which cannot reach `patience` when every lease is 1 search long.)"""
        cfg, streak = self.cfg, 0
        signals = list(search_signals(actions, cfg.window or None))
        if not cfg.stall_across_checkpoints:
            signals = signals[self.checkpoint_actions:]
        for _, overlap, upr in signals:
            streak = streak + 1 if overlap >= cfg.tau_j and upr <= cfg.tau_u else 0
        return streak

    def _streak_start(self, actions, streak: int) -> int | None:
        return actions[len(actions) - streak].step if streak else None

    def _stalled(self, actions) -> bool:
        """The stall trigger: a streak of `patience` repeats has formed that has not fired a checkpoint yet.
        A streak fires once; it must break (a search that is not a repeat) before another can fire."""
        streak = self._stall_streak(actions)
        return streak >= self.cfg.patience and self._streak_start(actions, streak) != self._stall_fired_from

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
        if any(contains_seq(d, toks(t)) or values.in_text(draft, t) for t in texts.values()):
            return True
        return self._says_verified(draft)

    def _says_verified(self, draft: str) -> bool:
        """The answer agrees with what the ledger has verified. One part: it agrees with the final item's value.
        A list answer ("A and B"): every part is the value of some supported item, and at least one part is the
        final item's own value, so a list that leaves out the final answer, or adds something no item states, fails."""
        led, final = self.ledger, self.contract.final
        if led.entries[final.id].status != "SUPPORTED":
            return False
        want = led.entries[final.id].value
        parts = _parts(draft)
        if len(parts) <= 1 or set(toks(draft)) == set(toks(want)):
            return _consistent(draft, want)
        known = [p for o in self.contract.obligations if led.entries[o.id].status == "SUPPORTED"
                 for p in _parts(led.entries[o.id].value)]
        return (all(any(_consistent(p, k) for k in known) for p in parts)
                and any(_consistent(p, w) for p in parts for w in _parts(want)))

    def _fast_allow(self, draft: str, ids: frozenset, read: list) -> bool:
        """Evidence unchanged since a judge call that already found every item supported, and the
        answer equals the value the ledger verified: the gate is satisfied without a new model call."""
        if not ids or ids != self.judged_ids or self.contract.blockers:
            return False
        led, final = self.ledger, self.contract.final
        if led.unresolved() or led.contradictions() or not self._process_ok(read) or final.kind == "compute":
            return False
        return self._says_verified(draft)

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
        """The judge's 'different angle'. It is logged, it decides whether a REDIRECT is possible, and a REDIRECT note
        passes it to the worker as a coarse direction (doc 3.3), never as a query.
        Drop it if it names an internal item id, or anything (a capitalised word or a number) that is in
        neither the question, the contract nor a paragraph already read: that would be the judge's own
        knowledge, not the task's. LIMIT: a lower-case noun or an implied query still passes this filter, so the angle
        can carry the judge's own idea of where to look."""
        if not text or re.search(r"\bo\d+\b", text):
            return ""
        known = set(toks(self.contract.goal))
        for o in self.contract.obligations:
            known |= set(toks(o.text))
        for h in paras.values():
            known |= set(toks(h.title)) | set(toks(h.text))
        return "" if outside_facts(text, known) else text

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
        streak = self._stall_streak(read)       # measured before the checkpoint resets the count
        empty = self._empty_streak(read)
        stalled = streak >= cfg.patience        # "is stalled now", for the decision; the trigger fires once per streak
        if "stall" in triggers and stalled:
            self._stall_fired_from = self._streak_start(read, streak)
        expired = self.lease.id

        key = (tuple(toks(draft)), ids) if finalizing else None
        if finalizing and self._fast_allow(draft, ids, read):
            decision = Decision("ALLOW_FINALIZE", ["GATE_PASS_VERIFIED_VALUE"])
            self._audit_short(state, triggers, draft, decision, "", expired,
                              reused="evidence unchanged; answer equals the verified value")
            return decision, ""

        self.n_checkpoints += 1
        ledger = self.ledger
        reused = False
        skipped = None
        if not ids:
            judgment = self._blank(finalizing)
        elif finalizing and self.last_judgment and self.last_judgment[0] == key:
            # Same answer on the same evidence: the judge's report cannot change, so do not pay for it
            # again. The decision and the message are still worked out afresh from the current turn.
            judgment = replace(self.last_judgment[1], calls=0, prompt_tokens=0, completion_tokens=0, latency_s=0.0)
            reused = True
        elif not finalizing and self.last_report and self.last_report[0] == ids:
            # Mid-run, and the worker has read no paragraph the last judge call had not seen: its report cannot change,
            # so do not pay for it again. Nothing new was read, so the reused report is marked not productive (the judge
            # said so in 191 of the 194 such calls in the first FRAMES review). The decision is worked out afresh. LIMIT:
            # the REDIRECT angle is the old one, so the worker can be told the same angle twice.
            skipped = self.last_report[1]
            judgment = replace(skipped, calls=0, prompt_tokens=0, completion_tokens=0, latency_s=0.0, productive=False)
        else:
            packet = build_packet(contract, ledger, [(a.step, a.query, a.ids) for a in read],
                                  self._select(paras), draft, self._lease_text())
            judgment = run_checkpoint(self.judge, packet, contract, has_draft=finalizing, salt=cfg.salt,
                                       extra=cfg.judge_extra(), backward=cfg.backward_check)
            if finalizing and judgment.ok:
                self.last_judgment = (key, judgment)
            if judgment.ok:
                self.last_report = (ids, judgment)
        self._spend(judgment.calls, judgment.prompt_tokens, judgment.completion_tokens, judgment.latency_s)
        if skipped is not None:       # saved = what the call that made this report cost; a new one would cost about the same
            self.log("cglc_judge_skipped", step=state.step, checkpoint=self.n_checkpoints, triggers=triggers,
                     paragraphs=len(ids), saved={"calls": skipped.calls, "prompt": skipped.prompt_tokens,
                                                 "completion": skipped.completion_tokens})
        self.checkpoint_actions = n_actions
        self.tiers_done |= {t for t in cfg.tiers if state.step / state.max_steps >= t}
        if not judgment.ok:
            return self._judge_failed(state, triggers, draft, judgment, n_actions, expired, streak, empty)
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
        if finalizing and reused and decision.type != "ALLOW_FINALIZE":
            # This exact answer on this exact evidence was refused already, so the verdict cannot change and
            # every turn spent on it is wasted. Stop refusing: pass it on, marked NOT VERIFIED.
            decision = Decision("REPORT_BLOCKED", ["NO_NEW_EVIDENCE", *gate.reasons], scores=decision.scores)
        elif finalizing and decision.type != "ALLOW_FINALIZE":
            self.refusals += 1
            if cfg.max_refusals and self.refusals >= cfg.max_refusals and decision.type not in ("REPORT_BLOCKED", "ASK_USER"):
                decision = Decision("REPORT_BLOCKED", ["REFUSAL_LIMIT", *gate.reasons], scores=decision.scores)
        elif skipped is not None and decision.issues_lease and decision.intent != "FINALIZE" and state.turns_left > 1:
            # Nothing was read that the last judge call had not seen, so its report cannot change and the controller
            # has nothing new to say. Renew the lease in force (same items, same size) instead of deciding afresh on a
            # stale report: that report always reads "not productive", which turned into a new REDIRECT repeating the
            # old angle (191 of 309 REDIRECTs on the MuSiQue dev run). The note says only what the controller counted.
            old = self.lease
            decision = Decision("CONTINUE", ["NOTHING_NEW_READ"], intent=old.intent,
                                cap=max(1, min(old.cap, state.turns_left - 1)), targets=old.targets,
                                tools=old.tools, test=old.test, scores=decision.scores)

        if decision.issues_lease:
            # While an answer is being refused this turn is spent, so the lease starts with the next one.
            self.lease = self._new_lease(decision.intent, decision.targets, decision.cap,
                                         state.step + (1 if finalizing else 0), n_actions, decision.tools,
                                         decision.test)
            self.nudges += decision.intent == "FINALIZE"
        if decision.type == "ALLOW_FINALIZE":
            message, says = "", []
        elif finalizing:
            message, says = self._refusal(decision, ctx), ["refusal"]
            self._unverified = self._why_unverified(ctx)
        else:
            message, says = self._notice(state, triggers, streak, empty, decision, alternative)
        self.log("cglc_checkpoint", step=state.step, checkpoint=self.n_checkpoints, triggers=triggers,
                 reused_judgment=reused, says=says,
                 contract_id=contract.contract_id, expired_lease=expired, draft=draft, gate=gate.to_json(),
                 decision=decision.type, reasons=decision.reasons, scores=decision.scores,
                 rejected=decision.rejected, lease=self.lease.to_json() if decision.issues_lease else None,
                 ledger={o.id: {"status": ledger.status(o.id), "value": ledger.entries[o.id].value,
                                "contradiction": ledger.entries[o.id].contradiction}
                         for o in contract.obligations},
                 receipts=[r.to_json() for e in ledger.entries.values() for r in e.receipts],
                 eff_support=round(eff_support, 4), eff_contradiction=round(eff_contra, 4),
                 stalled=stalled, productive=judgment.productive, confidence=judgment.confidence,
                 alternative=alternative, verify=list(ctx.verify), code_changes=changes,
                 judge={"calls": judgment.calls, "prompt": judgment.prompt_tokens,
                        "completion": judgment.completion_tokens, "latency_s": round(judgment.latency_s, 3)},
                 turns_left=state.turns_left, cost=dict(self.cost), note=message)
        return decision, message

    def _audit_short(self, state, triggers, draft, decision, message, expired, **extra) -> None:
        self.log("cglc_checkpoint", step=state.step, checkpoint=self.n_checkpoints, triggers=triggers,
                 contract_id=self.contract.contract_id, expired_lease=expired, draft=draft,
                 decision=decision.type, reasons=decision.reasons, turns_left=state.turns_left,
                 cost=dict(self.cost), note=message,
                 receipts=[r.to_json() for e in self.ledger.entries.values() for r in e.receipts], **extra)

    def _judge_failed(self, state: RunState, triggers: list[str], draft: str | None, judgment,
                      n_actions: int, expired: str, streak: int, empty: int = 0) -> tuple[Decision, str]:
        """The judge gave no usable report twice. Never allow on a guess: at a finalize request refuse once
        (if a turn is left to fix anything); a second failure, or none left, lets the answer through but
        passes it on marked NOT VERIFIED. Between finalize requests, keep the lease and try again after new
        searches; what the controller counted itself (stuck searches, turns left) is still worth saying."""
        says: list[str] = []
        if draft is None:
            self.lease = replace(self.lease, start_actions=n_actions, issued_step=state.step)   # a fresh window, not an expired one
            decision = Decision("JUDGE_FAILED", ["JUDGE_UNUSABLE"])
            message, says = self._notice(state, triggers, streak, empty, decision)
        else:
            self.judge_failures += 1
            self._unverified = "NOT VERIFIED: the evidence check could not be completed"
            if state.turns_left <= 1 or self.judge_failures >= 2:
                decision, message = Decision("ALLOW_FINALIZE", ["JUDGE_UNUSABLE_ALLOWED_UNVERIFIED"]), ""
            else:
                decision, says = Decision("VERIFY", ["JUDGE_UNUSABLE"]), ["refusal"]
                message = ("Answer not accepted yet: the evidence check could not be completed. "
                           "Submit your answer again to repeat it.")
        self._audit_short(state, triggers, draft, decision, message, expired, says=says,
                          judge_problem=judgment.problem)
        return decision, message

    # ------------------------------------------------------------------ what the worker is told
    def _lease_text(self) -> str:
        lease = self.lease
        return f"{lease.intent} {', '.join(lease.targets) or 'the final answer'}; up to {lease.cap} searches"

    @staticmethod
    def _stop(sentence: str) -> str:
        """End a sentence once: item texts are questions, so adding a full stop after them would print '?.'."""
        sentence = sentence.strip()
        return sentence if sentence[-1:] in (".", "?", "!") else sentence + "."

    def _gaps(self, ids) -> str:
        return "; ".join(f"({i[1:]}) {self.ledger.display(self.contract.get(i), self.cfg.resolve_placeholders)}"
                         for i in ids)

    def _lease_note(self, d: Decision, alternative: str) -> str:
        """The lease, as the worker hears it (doc 3.3 and 6.2): which items it covers, how many searches it allows
        and, for REDIRECT, a coarse angle. It is said as the check's finding (the check can be wrong), and it never
        gives a query: what to search, and how to check a doubtful item, stay the worker's choice. Empty when
        there is nothing to name."""
        if not d.targets:
            return ""
        n = d.cap
        left = f"{n} more search{'' if n == 1 else 'es'}"
        if d.type == "CONTINUE":
            lead = ("The check found no support yet, in the paragraphs you have read, for: " if self.judged_ids
                    else "No search has returned a paragraph yet, so nothing supports: ")
            return f"{self._stop(lead + self._gaps(d.targets))} The next check comes after {left} at most."
        if d.type == "VERIFY":
            when = "after your next search" if n == 0 else f"after {left} at most"
            return (f"{self._stop('The check found these items doubtful or in conflict: ' + self._gaps(d.targets))} "
                    f"How to check them is up to you; the next check comes {when}.")
        if d.type == "REDIRECT" and alternative:
            return (f"{self._stop('Your recent searches have not settled: ' + self._gaps(d.targets))} "
                    f"{self._stop('A different angle the check suggests: ' + alternative)} "
                    f"The next check comes after {left} at most.")
        return ""

    def _notice(self, state: RunState, triggers: list[str], streak: int, empty: int, decision: Decision,
                alternative: str = "") -> tuple[str, list[str]]:
        """What the worker is told between answers, and the kinds of statement in it (for the audit log):
          enough  the check confirmed every required item (each with an exact, code-verified quote)
          stuck   the controller counted searches that repeated an earlier query (and, if tau_u < 1, found nothing new)
          empty   the controller counted searches that matched no paragraph at all
          lease   the lease: the items it covers and the searches it allows; for REDIRECT a
                  coarse angle. Said as the check's finding, with no query and no instruction on how to search
          time    at a budget tier: how many turns are left
        Everything is either counted by the controller or the check's own finding. Telling the worker which
        items are unsupported mid-run is the doc's design (a lease names its gap)."""
        parts, kinds = [], []
        if decision.intent == "FINALIZE":
            parts.append("The paragraphs you have read cover every required item. "
                         "Submit your answer when you are ready.")
            kinds.append("enough")
        else:
            if "stall" in triggers and streak >= self.cfg.patience:
                what = ("repeated earlier searches" if self.cfg.tau_u >= 1.0
                        else "found little or nothing you had not already read")
                parts.append(f"Your last {streak} search{'' if streak == 1 else 'es'} {what}.")
                kinds.append("stuck")
            if "blocker" in triggers and empty >= self.cfg.blocker_patience:
                parts.append(f"Your last {empty} search{'' if empty == 1 else 'es'} matched no paragraph at all.")
                kinds.append("empty")
            renewed = "NOTHING_NEW_READ" in decision.reasons      # a renewed lease: its items were already named
            if decision.issues_lease and not renewed and (note := self._lease_note(decision, alternative)):
                parts.append(note)
                kinds.append("lease")
        if "tier" in triggers:
            parts.append(f"Turns left, including this one: {state.turns_left} of {state.max_steps}.")
            kinds.append("time")
        return " ".join(parts), kinds

    def _refusal(self, d: Decision, c: Ctx) -> str:
        """The reply to an answer that did not pass the gate: what the check found, said as the check's
        finding (it can be wrong), and the turns left. No instruction, no search, no judged value."""
        r, why = c.gate.reasons, []
        if "EVIDENCE_GAP" in r:
            why.append(self._stop(f"The check found no support, in the paragraphs you have read, for: "
                                  f"{self._gaps(c.unresolved)}"))
        if "CONTRADICTION" in r:
            why.append(self._stop(f"The check found paragraphs that conflict on: "
                                  f"{self._gaps(self.ledger.contradictions())}"))
        if "ANSWER_MISMATCH" in r:
            why.append(self._stop("The check found that your answer does not match the paragraphs for the final item: "
                                  f"{self._gaps([self.contract.final.id])}"))
        if "ANSWER_UNGROUNDED" in r:
            why.append("Your answer is not stated in the paragraphs you have read.")
        if "PROCESS_DUTY" in r:
            why.append(self._duty_text())
        if c.gate.blocker:
            why.append("A condition that blocks this task applies.")
        if d.type == "REDIRECT" and c.alternative:          # the refusal's lease is a REDIRECT: pass on its angle
            why.append(self._stop("A different angle the check suggests: " + c.alternative))
        if "REFUSAL_LIMIT" in d.reasons:
            tail = f"{self.refusals} answers did not pass, so your answer is passed on marked NOT VERIFIED."
        elif "NO_NEW_EVIDENCE" in d.reasons:
            tail = ("You submitted the same answer again without reading anything new, so it is passed on "
                    "marked NOT VERIFIED.")
        elif d.type in ("REPORT_BLOCKED", "ASK_USER") or c.turns_left <= 1:      # nothing can be repaired any more
            tail = ("No search could still be read before the turns run out, so your answer is passed on "
                    "marked NOT VERIFIED.")
        else:
            tail = f"Turns left after this one: {c.turns_left - 1}."
        return " ".join(["Answer not accepted yet.", *why, tail])

    def _why_unverified(self, c: Ctx) -> str:
        """The same findings as _refusal, for the person who reads the result (item numbers, no instructions)."""
        r, parts = c.gate.reasons, []
        items = lambda ids: ("items " if len(ids) > 1 else "item ") + ", ".join(i[1:] for i in ids)  # noqa: E731
        if "EVIDENCE_GAP" in r:
            parts.append(f"no support found for {items(c.unresolved)}")
        if "CONTRADICTION" in r:
            parts.append(f"paragraphs conflict on {items(self.ledger.contradictions())}")
        if "ANSWER_MISMATCH" in r:
            parts.append("the answer does not match the final item")
        if "ANSWER_UNGROUNDED" in r:
            parts.append("the answer is not stated in the paragraphs read")
        if "PROCESS_DUTY" in r:
            parts.append(self._duty_text().rstrip(".").lower())
        if c.gate.blocker:
            parts.append("a blocking condition applies")
        return "NOT VERIFIED: " + "; ".join(parts) if parts else "NOT VERIFIED"

    def _duty_text(self) -> str:
        need = max((int(m.group(1)) for d in self.contract.process_duties if (m := DUTY.match(d))), default=0)
        return f"A required step has not been done: at least {need} searches must be made."
