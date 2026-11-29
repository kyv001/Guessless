# pyright: reportWildcardImportFromLibrary=false

import random
import time
from enum import Enum

from guessless.core.board import *
from guessless.core.solver import *


class GameState(Enum):
    NOTSTARTED = 0
    RUNNING = 1
    WON = 2
    LOST = 3

class Minesweeper:
    def __init__(self, size: Size, n_mines: int) -> None:
        self.size = size
        self.n_mines = n_mines
        self.board: Board = {
            (Position(x, y)): Cell(revealed=False, number=0, flagged=False)
            for x in range(size.w)
            for y in range(size.h)
        }
        self.state = GameState.NOTSTARTED
        self.t_start: float | None = None
        self.last_solve_result: SolveResult | None = None
        self.must_be_mine: set[Position] = set()
        self.must_be_safe: set[Position] = set()

    def flag_at(self, position: Position) -> None:
        if self.state != GameState.RUNNING or self.get_at(position).revealed:
            return
        self.get_at(position).flagged ^= True

    def reveal_at(self, position: Position, skip_solve: bool = False) -> None:
        if self.state == GameState.NOTSTARTED:
            self.state = GameState.RUNNING
            self.t_start = time.time()
            init_mines = random.sample( # 保证第一次必展开
                [pos for pos in self.board if pos not in [position, *self.enum_adj(position)]],
                k=self.n_mines
            )
            self.flood_by(position, set(init_mines))
            return
        if self.state != GameState.RUNNING or self.get_at(position).flagged:
            return

        # Chord
        if (cell := self.get_at(position)).revealed:
            neighbours = self.enum_adj(position)
            if ((number := cell.number) and
                sum([self.get_at(pos).flagged for pos in neighbours]) == number):
                for pos in neighbours:
                    if not (cell := self.get_at(pos)).flagged and not cell.revealed:
                        self.reveal_at(pos)
            return

        if skip_solve and self.last_solve_result is not None:
            solve_result = self.last_solve_result
        else:
            solve_result = self.solve()
        if solve_result is None:
            self.check_win()
            return

        if position in solve_result.must_be_mine:
            self.state = GameState.LOST
            return
        if solve_result.must_be_safe: # 有必定安全的地方
            if position in solve_result.must_be_safe:
                self.flood_by(position, solve_result.sample(safe_positions={position}))
            else: # 那就不准猜
                self.state = GameState.LOST
        else: # 没有必定安全的地方
            if solve_result.cannot_deter and position in solve_result.cannot_deter: # 还有能猜的地方
                self.flood_by(position, solve_result.sample(safe_positions={position})) # 那么必须猜中
        self.last_solve_result = None # 发生了状态改变，使缓存过期

    def solve(self) -> SolveResult:
        edge_positions: list[Position] = [] # 保持顺序以利用扫雷空间局部性
        constraints: list[Constraint] = []
        hidden_positions: set[Position] = set()
        for y in range(self.size.h):
            for x in range(self.size.w):
                pos = Position(x, y)
                cell = self.get_at(pos)
                if cell.revealed:
                    constraint_sum = cell.number
                    constraint_positions: set[Position] = set()
                    for adj_pos in self.enum_adj(pos):
                        if not self.get_at(adj_pos).revealed:
                            if adj_pos not in edge_positions:
                                edge_positions.append(adj_pos)
                            constraint_positions.add(adj_pos)
                    if constraint_positions:
                        constraints.append(Constraint(positions=constraint_positions, sum_mines=constraint_sum))
                else:
                    hidden_positions.add(pos)

        # --- 第一步：传播 ---
        while True:
            changed: bool = False
            # 1. 消元
            for i, constraint_a in enumerate(constraints):
                for constraint_b in constraints[i:]:
                    if constraint_b.positions > constraint_a.positions:
                        constraint_b.positions -= constraint_a.positions
                        constraint_b.sum_mines -= constraint_a.sum_mines
                        changed = True
                    elif constraint_a.positions > constraint_b.positions:
                        constraint_a.positions -= constraint_b.positions
                        constraint_a.sum_mines -= constraint_b.sum_mines
                        changed = True

            # 2. 可直接得出结论的约束
            for constraint in [*constraints]:
                if constraint.sum_mines == 0:
                    self.must_be_safe.update(constraint.positions)
                    constraints.remove(constraint)
                    changed = True
                elif constraint.sum_mines == len(constraint.positions):
                    self.must_be_mine.update(constraint.positions)
                    constraints.remove(constraint)
                    changed = True

            # 3. 结论传播给其他约束
            for constraint in constraints:
                for pos in [*constraint.positions]:
                    if pos in self.must_be_mine:
                        constraint.positions.remove(pos)
                        constraint.sum_mines -= 1
                        changed = True
                    elif pos in self.must_be_safe:
                        constraint.positions.remove(pos)
                        changed = True

            if not changed: break

        solve_positions: list[Position] = [
            position for position in edge_positions
            if position not in (self.must_be_mine | self.must_be_safe)
        ] # 此处必须保留原始扫描顺序：扫描顺序把同一个约束的格子放在一起，让剪枝可行

        unsolved_component = UnsolvedComponent([
            pos for pos in hidden_positions
            if pos not in edge_positions and pos not in self.must_be_mine | self.must_be_safe
        ])

        if not solve_positions: # 不需要回溯了
            result = SolveResult(
                total_mines=self.n_mines,
                all_positions=hidden_positions,
                component_results=[unsolved_component.solve()],
                must_be_mine=self.must_be_mine,
                must_be_safe=self.must_be_safe
            )
            self.last_solve_result = result
            return result

        # --- 第二步：分量分解 ---
        parents: dict[Position, Position] = {position: position for position in solve_positions}
        sizes: dict[Position, int] = {position: 1 for position in solve_positions}

        def find(position: Position) -> Position:
            root = position
            while parents[root] != root:
                root = parents[root]
            while parents[position] != position:
                parents[position], position = root, parents[position]
            return root

        for constraint in constraints:
            positions_iter = iter(constraint.positions)
            a = next(positions_iter)
            ra = find(a)
            for b in positions_iter:
                rb = find(b)
                if sizes[ra] < sizes[rb]:
                    ra, rb = rb, ra
                parents[rb] = ra
                sizes[ra] += sizes[rb]

        position_components: dict[Position, SolvedComponent] = {}
        for position in solve_positions:
            root = find(position)
            if root not in position_components:
                position_components[root] = SolvedComponent([position], [])
            else:
                position_components[root].positions.append(position)
        for constraint in constraints:
            root = find(next(iter(constraint.positions)))
            position_components[root].constraints.append(constraint)
        components = [*position_components.values()]

        # --- 第三步：回溯 ---
        component_results = [component.solve() for component in components]

        result = SolveResult(
            total_mines=self.n_mines,
            all_positions=hidden_positions,
            component_results=component_results + [unsolved_component.solve()],
            must_be_mine=self.must_be_mine,
            must_be_safe=self.must_be_safe
        )
        self.last_solve_result = result
        self.must_be_mine.update(result.must_be_mine)
        self.must_be_safe.update(result.must_be_safe)
        return result

    def check_win(self):
        if self.state != GameState.RUNNING:
            return
        if len([cell for cell in self.board.values() if not cell.revealed]) == self.n_mines:
            self.state = GameState.WON

    def get_at(self, position: Position) -> Cell:
        return self.board[position]

    @staticmethod
    def count_adj(center: Position, targets: set[Position]) -> int:
        return sum(center.is_adj(target) for target in targets)

    def enum_adj(self, center: Position) -> set[Position]:
        adj_positions: set[Position] = set()
        for dx, dy in [
            (-1, -1), ( 0, -1), ( 1, -1),
            (-1,  0),           ( 1,  0),
            (-1,  1), ( 0,  1), ( 1,  1)]:
            selected_pos = Position(center.x + dx, center.y + dy)
            if (0 <= selected_pos.x < self.size.w and 0 <= selected_pos.y < self.size.h):
                adj_positions.add(selected_pos)
        return adj_positions

    def flood_by(self, origin: Position, mines: set[Position]):
        stack: list[Position] = [origin]
        while stack:
            pos = stack.pop()
            cell = self.get_at(pos)
            if cell.revealed or cell.flagged: continue

            cell.revealed = True
            cell.flagged = False
            cell.number = self.count_adj(pos, mines)
            if cell.number > 0: continue

            for next_pos in self.enum_adj(pos):
                if not self.get_at(next_pos).revealed:
                    stack.append(next_pos)
        self.check_win()
