"""The experiment arms. Each is a Controller; CGLC will be one more entry here.

"Deep budget" is not an arm of its own: run `base` with --max-steps 16.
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


ARMS: dict[str, type[Controller]] = {c.name: c for c in (Controller, BudgetAware, ForcedAnswer)}
ARMS.update(make_arms())     # cglc and its comparison variants
