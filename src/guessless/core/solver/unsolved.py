# pyright: reportWildcardImportFromLibrary=false

import random
from dataclasses import dataclass
from math import comb
from typing import TYPE_CHECKING

from guessless.core.board import *
from guessless.core.solver.types import *


@dataclass
class UnsolvedComponent:
    positions: list[Position]

    def solve(self) -> "UnsolvedComponentResult":
        return UnsolvedComponentResult(
            component=self,
            n_mines_dist=Distribution({
                k: comb(len(self.positions), k)
                for k in range(len(self.positions) + 1)
            })
        )

class UnsolvedComponentResult(NamedTuple):
    component: UnsolvedComponent
    n_mines_dist: Distribution
    is_uniform: bool = True

    def position_mine_count(self, n_mines: int, idx: int) -> int:
        if not n_mines:
            return 0
        return comb(len(self.component.positions) - 1, n_mines - 1)

    def sample(self, n_mines: int) -> set[Position]:
        return {*random.sample(
            list(set(self.component.positions)),
            k=n_mines
        )}

    def sample_conditioned(self, n_mines: int, fixed_position: Position, is_mine: bool) -> set[Position]:
        safe_positions = {fixed_position} if not is_mine else set()
        mine_positions = {fixed_position} if is_mine else set()
        return {*random.sample(
            list(set(self.component.positions) - safe_positions - mine_positions),
            k=n_mines - len(mine_positions)
        )} | mine_positions

    def sample_safe_at(self, n_mines: int, position: Position) -> set[Position]:
        return self.sample_conditioned(n_mines, position, False)

    def sample_mine_at(self, n_mines: int, position: Position) -> set[Position]:
        return self.sample_conditioned(n_mines, position, True)

if TYPE_CHECKING:
    _unsolved_component: type[Component] = UnsolvedComponent
    _unsolved_component_result: type[ComponentResult] = UnsolvedComponentResult
