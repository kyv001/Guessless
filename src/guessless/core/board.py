from dataclasses import dataclass
from typing import NamedTuple


class Size(NamedTuple):
    w: int
    h: int

class Position(NamedTuple):
    x: int
    y: int

    def is_adj(self, position: "Position") -> bool:
        return max((abs(position.x - self.x), abs(position.y - self.y))) == 1

@dataclass
class Cell:
    revealed: bool
    number: int
    flagged: bool

type Board = dict[Position, Cell]
