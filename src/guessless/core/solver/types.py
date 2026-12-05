# pyright: reportWildcardImportFromLibrary=false

from collections import defaultdict
from collections.abc import Sequence
from typing import NamedTuple, Protocol, Self

from guessless.core.board import *
from guessless.core.solver.utils import choice_weighted


@dataclass
class Constraint:
    positions: set[Position]
    sum_mines: int

class Solution(NamedTuple):
    mine_positions: set[Position] # 已确定的雷
    n_extra_mines: int # 剩下不确定的雷

class SolveAttempt(NamedTuple):
    idx: int
    value: bool
    finished: bool

class SolveState(NamedTuple):
    idx: int # 当前填的格子
    constraints_state: tuple[int, ...]

ROOT_STATE = SolveState(-1, ())

class Distribution(dict[int, int]):
    def __add__(self, b):
        result = Distribution()
        for k, v in self.items():
            result[k] += v
        for k, v in b.items():
            result[k] += v
        return result

    def __missing__(self, key: int) -> int:
        return 0

    def __rshift__(self, n: int) -> "Distribution":
        result = Distribution({
            k + n: v
            for k, v in self.items()
        })
        return result

    def __lshift__(self, n: int) -> "Distribution":
        result = Distribution({
            k - n: v
            for k, v in self.items()
        })
        return result

    def __mul__(self, b: Self) -> "Distribution": # pyright: ignore[reportIncompatibleMethodOverride]
        result = Distribution()
        for k1, v1 in self.items():
            for k2, v2 in b.items():
                result[k1 + k2] += v1 * v2
        return result

class SolveNode(NamedTuple):
    #       从此以后的雷数：有此雷数的解数量
    n_mines_dist: Distribution # 用于指导“按特定雷数采样”
    #     从此以后的雷数：{位置：此处有雷的解数量}
    pos_mines_dist: dict[int, Distribution] # 用于统计 must_be_*

    def next_node(self, idx: int, is_mine: bool, n_cells: int):
        n_mines_dist = self.n_mines_dist >> int(is_mine)
        pos_mines_dist = {
            k + is_mine: Distribution({
                p: v if p == idx else self.pos_mines_dist[k][p]
                for p in range(idx, n_cells)
                if p in self.pos_mines_dist.get(k, {}) or (is_mine and p == idx)
            })
            for k, v in self.n_mines_dist.items()
        }
        return SolveNode(n_mines_dist, pos_mines_dist)

    def __add__(self, b: Self) -> "SolveNode": # pyright: ignore[reportIncompatibleMethodOverride]
        node = SolveNode(
            self.n_mines_dist + b.n_mines_dist,
            defaultdict(lambda: Distribution())
        )
        for k, d in self.pos_mines_dist.items():
            node.pos_mines_dist[k] += d
        for k, d in b.pos_mines_dist.items():
            node.pos_mines_dist[k] += d
        return node

type Table = dict[SolveState, SolveNode]

class Component(Protocol):
    positions: list[Position]
    def solve(self) -> "ComponentResult": ...

class ComponentResult(Protocol):
    @property
    def is_uniform(self) -> bool: ...
    @property
    def component(self) -> Component: ...
    @property
    def n_mines_dist(self) -> Distribution: ...
    def position_mine_count(self, n_mines: int, idx: int) -> int: ...
    def sample(self, n_mines: int) -> set[Position]: ...
    def sample_safe_at(self, n_mines: int, position: Position) -> set[Position]: ...
    def sample_mine_at(self, n_mines: int, position: Position) -> set[Position]: ...

class SolveResult:
    def __init__(self, total_mines: int, all_positions: set[Position], component_results: Sequence[ComponentResult],
                must_be_safe: set[Position] | None = None, must_be_mine: set[Position] | None = None) -> None:
        self.all_positions = all_positions
        self.must_be_mine = (must_be_mine or set()) & all_positions
        n_fixed_mines = len(self.must_be_mine)
        self.must_be_safe = (must_be_safe or set()) & all_positions
        self.component_results = component_results
        self.total_mines = total_mines

        self.mines_dist_suffix = [Distribution({0: 1})]
        for cr in component_results[::-1]:
            self.mines_dist_suffix.insert(0, cr.n_mines_dist * self.mines_dist_suffix[0])

        self.mines_dist_preffix = [Distribution({0: 1})]
        for cr in component_results:
            self.mines_dist_preffix.append(cr.n_mines_dist * self.mines_dist_preffix[-1])

        n_total_solutions = self.mines_dist_suffix[0][total_mines - n_fixed_mines]

        for i, component_result in enumerate(component_results):
            others_dist = self.mines_dist_preffix[i] * self.mines_dist_suffix[i + 1] # (总雷数 - 该分量可取雷数 = 其他分量可取雷数): 方案数量

            if component_result.is_uniform: # 该分量的每个格子都是等价的
                count_mines = sum(
                    component_result.position_mine_count(n, 0) * # 这个分量取n个雷时这个格子可能是雷的方案数
                    others_dist[self.total_mines - n_fixed_mines - n] # 这个分量取n个雷时其他格子的方案数
                    for n in component_result.n_mines_dist
                )
                if count_mines == 0:
                    self.must_be_safe.update(component_result.component.positions)
                elif count_mines == n_total_solutions:
                    self.must_be_mine.update(component_result.component.positions)
                continue

            # 各个格子不等价，需要逐个讨论
            for j, position in enumerate(component_result.component.positions):
                count_mines = sum(
                    component_result.position_mine_count(n, j) * # 这个分量取n个雷时这个格子可能是雷的方案数
                    others_dist[self.total_mines - n_fixed_mines - n] # 这个分量取n个雷时其他格子的方案数
                    for n in component_result.n_mines_dist
                )

                if count_mines == 0: # 不存在这个格子是雷时还能满足其他所有分量的方案
                    self.must_be_safe.add(position)
                elif count_mines == n_total_solutions: # 这个格子是雷的方案数量等于所有可能满足总雷数的方案数量，即这个格子必须是雷
                    self.must_be_mine.add(position)

        self.cannot_deter = self.all_positions - self.must_be_mine - self.must_be_safe

    def sample_conditioned(self, fixed_position: Position, is_mine: bool) -> set[Position]:
        if not self.component_results:
            return self.must_be_mine

        cond_component_idx = 0
        for cond_component_idx, component_result in enumerate(self.component_results):
            if fixed_position in component_result.component.positions:
                pos_idx = component_result.component.positions.index(fixed_position)
                if is_mine:
                    conditioned = Distribution({
                        n: component_result.position_mine_count(n, pos_idx) # 只留下必须是雷的可能性
                        for n in component_result.n_mines_dist
                    })
                else:
                    conditioned = Distribution({
                        n: component_result.n_mines_dist[n] - component_result.position_mine_count(n, pos_idx) # 去掉所有可能是雷的可能性
                        for n in component_result.n_mines_dist
                    })

                mines_dist_suffix = [Distribution({0: 1})]
                distributions = [
                    conditioned if i == cond_component_idx else original.n_mines_dist
                    for i, original in enumerate(self.component_results)
                ]
                for dist in distributions[::-1]:
                    mines_dist_suffix.insert(0, dist * mines_dist_suffix[0])
                conditioned = True
                break
        else: # 该位置不属于任何分量，是已固定的
            conditioned = False
            mines_dist_suffix = self.mines_dist_suffix
            distributions = [
                original.n_mines_dist
                for original in self.component_results
            ]

        component_positions = {
            p for cr in self.component_results for p in cr.component.positions
        }
        outside_fixed_mines = self.must_be_mine - component_positions # 去除由__init__加入的属于分量内的雷
        n_remain = self.total_mines - len(outside_fixed_mines)
        mines = set(outside_fixed_mines)
        for component_idx, component_result in enumerate(self.component_results):
            options: list[int] = []
            weights: list[int] = []
            for option, n_solutions in distributions[component_idx].items():
                if option <= n_remain and (weight := n_solutions * mines_dist_suffix[component_idx + 1][n_remain - option]) > 0:
                    options.append(option)
                    weights.append(weight)
            selected_option = choice_weighted(options, weights)
            if conditioned and component_idx == cond_component_idx:
                if is_mine:
                    mines |= component_result.sample_mine_at(selected_option, fixed_position)
                else:
                    mines |= component_result.sample_safe_at(selected_option, fixed_position)
            else:
                mines |= component_result.sample(selected_option)
            n_remain -= selected_option

        return mines

    def sample_safe_at(self, position: Position) -> set[Position]:
        return self.sample_conditioned(position, False)

    def sample_mine_at(self, position: Position) -> set[Position]:
        return self.sample_conditioned(position, True)
