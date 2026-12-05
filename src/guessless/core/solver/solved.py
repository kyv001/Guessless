# pyright: reportWildcardImportFromLibrary=false

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from guessless.core.board import *
from guessless.core.solver.types import *
from guessless.core.solver.utils import choice_weighted


@dataclass # 不是NamedTuple因为不修改地创建很麻烦
class SolvedComponent:
    positions: list[Position] # 保持顺序以利用扫雷空间局部性
    constraints: list[Constraint]

    def solve(self) -> "SolvedComponentResult":
        stack: list[SolveAttempt] = [SolveAttempt(0, True, False), SolveAttempt(0, False, False)]
        node_stack: list[SolveNode] = [SolveNode(Distribution(), {})]
        component_cells: dict[Position, bool | None] = {position: None for position in self.positions}
        active_constraints: list[list[Constraint]] = [[] for _ in self.positions]
        for constraint in self.constraints:
            indexes = [self.positions.index(position) for position in constraint.positions]
            for idx in range(min(indexes), max(indexes) + 1):
                active_constraints[idx].append(constraint)
        table: Table = defaultdict(lambda: SolveNode(Distribution(), defaultdict(lambda: Distribution())))
        while stack:
            idx, is_mine, finished = stack.pop()
            component_cells[self.positions[idx]] = is_mine

            constraints_state = tuple(
                sum(1 for pos in constraint.positions if component_cells[pos])
                for constraint in active_constraints[idx]
            )
            state = SolveState(idx, constraints_state)

            if finished:
                current = node_stack.pop()
                table[state] = current
                father = node_stack.pop()
                node_stack.append(father + current.next_node(idx, is_mine, len(component_cells)))
                component_cells[self.positions[idx]] = None # 回溯前清理
                continue

            if state in table:
                current = table[state]
                father = node_stack.pop()
                node_stack.append(father + current.next_node(idx, is_mine, len(component_cells)))
                component_cells[self.positions[idx]] = None # 回溯前清理
                continue

            for constraint in active_constraints[idx]:
                unfinished_sum = 0
                actual_sum = 0
                constraint_size = len(constraint.positions)
                for i, pos in enumerate(constraint.positions):
                    if component_cells[pos] is None:
                        unfinished_sum += 1 # 这条限制还有空没填
                    actual_sum += bool(component_cells[pos])
                    if actual_sum > constraint.sum_mines:
                        break # 无论是否有没填完都已经超过了
                    if i + 1 - actual_sum - unfinished_sum > constraint_size - constraint.sum_mines:
                        break # 即使剩下的全部填满都不可能够
                else:
                    continue # 这一条检查通过，继续下一条
                component_cells[self.positions[idx]] = None
                break # 检查不通过，回到上一分支
            else: # 每一条检查都通过了，可以继续
                if idx >= len(self.positions) - 1: # 没得继续了
                    current = SolveNode(Distribution({0: 1}), {})
                    table[state] = current
                    father = node_stack.pop()
                    node_stack.append(father + current.next_node(idx, is_mine, len(component_cells)))
                    component_cells[self.positions[idx]] = None # 回溯前清理
                else: # 还能继续，列举下一个格子
                    node_stack.append(SolveNode(Distribution(), {}))
                    stack.extend([SolveAttempt(idx, is_mine, True), SolveAttempt(idx + 1, True, False), SolveAttempt(idx + 1, False, False)])
        table[ROOT_STATE] = node_stack[0]
        return SolvedComponentResult(self, table)

class SolvedComponentResult(NamedTuple):
    component: SolvedComponent
    table: Table
    is_uniform: bool = False

    def position_mine_count(self, n_mines: int, idx: int) -> int:
        return self.table[ROOT_STATE].pos_mines_dist.get(n_mines, {}).get(idx, 0)

    @property
    def n_mines_dist(self) -> Distribution:
        return self.table[ROOT_STATE].n_mines_dist

    def sample(self, n_mines: int) -> set[Position]:
        return self._sample(n_mines, None, None, False)

    def sample_conditioned(self, n_mines: int, fixed_position: Position, is_mine: bool) -> set[Position]:
        return self._sample(n_mines, fixed_position, is_mine, True)

    def _sample(self, n_mines: int, fixed_position: Position | None, is_mine: bool | None, conditioned: bool) -> set[Position]:
        if conditioned:
            assert fixed_position is not None and is_mine is not None # 来让静态分析通过
            fixed_idx: int | None = self.component.positions.index(fixed_position)
        else:
            fixed_idx = -1
        component_cells: dict[Position, bool | None] = {position: None for position in self.component.positions}
        active_constraints: list[list[Constraint]] = [[] for _ in self.component.positions]
        for constraint in self.component.constraints:
            indexes = [self.component.positions.index(position) for position in constraint.positions]
            for idx in range(min(indexes), max(indexes) + 1):
                active_constraints[idx].append(constraint)
        n_remain = n_mines

        sampled_mines: set[Position] = set()
        for idx, position in enumerate(component_cells):
            weights: list[int] = []
            for option in (False, True):
                if conditioned and fixed_idx == idx and option != is_mine: # 与要求的条件不符
                    weights.append(0)
                    continue
                component_cells[position] = option
                constraints_state = tuple(
                    sum(1 for pos in constraint.positions if component_cells[pos])
                    for constraint in active_constraints[idx]
                )
                state = SolveState(idx, constraints_state)
                if state not in self.table: # 已知这种状态不成立
                    weights.append(0)
                    continue
                total_solutions = self.table[state].n_mines_dist[n_remain - option]
                if idx < fixed_idx: # 需要先走向固定状态
                    mine_solutions: int = (self.table[state].pos_mines_dist
                        .get(n_remain - option, Distribution())[fixed_idx]) # 若这个格子是/不是雷，目标格可能是雷的解数量
                    weights.append(mine_solutions if is_mine else total_solutions - mine_solutions) # 根据要求选择必雷/安全的解
                else:
                    weights.append(total_solutions)

            selected_option = choice_weighted([False, True], weights)
            n_remain -= selected_option
            component_cells[position] = selected_option
            if selected_option:
                sampled_mines.add(position)
        return sampled_mines

    def sample_safe_at(self, n_mines: int, position: Position) -> set[Position]:
        return self.sample_conditioned(n_mines, position, False)

    def sample_mine_at(self, n_mines: int, position: Position) -> set[Position]:
        return self.sample_conditioned(n_mines, position, True)

if TYPE_CHECKING:
    _solved_component: type[Component] = SolvedComponent
    _solved_component_result: type[ComponentResult] = SolvedComponentResult
