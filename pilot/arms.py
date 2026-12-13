"""The experiment arms. Each is a Controller; CGLC is one more entry here.

A fixed shallow or deep budget is not an arm of its own: run `forced` with --max-steps 8 or 16 (MuSiQue). `base` is
not the fixed-budget comparator because it returns no answer when it runs out of turns; `forced` always does. Every
one of these is a Controller, so they all run with the same worker and the same tools.

Two arms are reference points, not competitors:
  closed    no search at all: what the model answers from memory (the floor; on FRAMES also a memorisation check)
  prompted  `forced` plus a generic instruction to check the facts before answering (doc 11.1: can a plain
            prompt do what the controller does?). Same turns, same tools, no controller.
"""
from __future__ import annotations

from cglc import make_arms
from worker import Controller, RunState, Turn


class BudgetAware(Controller):
    """Tells the worker how many turns it has left. Nothing is enforced."""
    name = "budget"

    def before_turn(self, state: RunState) -> Turn:
        left = state.turns_left
        if left == 1:
            return Turn(note="This is your last turn. If you do not call submit_answer now, "
                             "the task ends without an answer.")
        return Turn(note=f"Turns left, including this one: {left} of {state.max_steps}.")


class ForcedAnswer(Controller):
    """On the last turn only submit_answer is offered."""
    name = "forced"

    def before_turn(self, state: RunState) -> Turn:
        if state.turns_left > 1:
            return Turn()
        return Turn(note="No searches remain. Call submit_answer with your best answer now.",
                    tools=("submit_answer",), forced=True)


class ClosedBook(Controller):
    """No search tool: the model gets the question and must answer. A reply with no tool call is reminded
    once or twice, then the run ends without an answer."""
    name = "closed"

    def before_turn(self, state: RunState) -> Turn:
        if state.step > 3:
            return Turn(stop=True)
        return Turn(note="No search is available for this question. Call submit_answer with your best answer.",
                    tools=("submit_answer",))


class Prompted(ForcedAnswer):
    """`forced` with a generic reading of what CGLC does, written as an instruction to the worker. It says
    nothing a careful user would not say: no tool, no checker, no mention of turns."""
    name = "prompted"
    system_suffix = (" Work carefully. Before you call submit_answer: (1) list to yourself every fact the "
                     "question depends on; (2) check that each fact is stated in a paragraph you have "
                     "actually read, and search again for any that is not; (3) check that your answer is "
                     "exactly what the question asks for, in the right form and unit. Do not submit a guess "
                     "while a fact is still unconfirmed and you can keep searching.")


ARMS: dict[str, type[Controller]] = {c.name: c for c in (Controller, BudgetAware, ForcedAnswer, ClosedBook, Prompted)}
ARMS.update(make_arms())     # cglc and its comparison variants
