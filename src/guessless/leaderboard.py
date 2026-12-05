# -*- AI Generated -*-
"""本地排行榜存储（纯标准库）：昵称 + 各难度最快成绩 + 每局回放。

多窗口共享同一 JSON 文件，磁盘/格式问题只设置 warning，不抛异常。
回放数据体积远大于成绩本身，因此单独存放在排行榜目录的 ``replays/`` 下：
成绩条目只保存文件名（``Entry.replay``），打开回放时才读取，避免每次刷新
排行榜都解析整段棋谱。旧版排行榜没有 ``replay`` 字段，仍可正常读取。
"""

from __future__ import annotations

import errno
import json
import math
import os
import re
import secrets
import sys
import tempfile
import time
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path

DEFAULT_NAME = "Player"
MAX_NAME_LEN = 16
MAX_ENTRIES_PER_DIFFICULTY = 10
DIFFICULTIES = ("easy", "medium", "hard")
REPLAY_DIRNAME = "replays"
REPLAY_VERSION = 1
MAX_REPLAY_MOVES = 20000
MOVE_ACTIONS = ("dig", "flag", "chord")
MOVE_STATES = ("running", "won", "lost")

_FILENAME = "leaderboard.json"
_CORRUPT_WARNING = "leaderboard file was corrupt; starting empty"
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_SPACE = re.compile(r"\s+")
_REPLAY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.json$")


@dataclass(frozen=True)
class Move:
    """回放中的一步：点击的格子、该步造成的棋盘变化与当时状态。"""

    x: int
    y: int
    action: str  # dig / flag / chord
    revealed: tuple[tuple[int, int, int], ...] = ()  # 本步新翻开的 (x, y, number)
    flags: tuple[tuple[int, int, bool], ...] = ()  # 本步旗子状态改变的 (x, y, flagged)
    state: str = "running"  # running / won / lost
    elapsed: float = 0.0  # 本步结束时的用时（秒，含提示罚时）


@dataclass(frozen=True)
class Entry:
    name: str
    difficulty: str
    seconds: float
    when: float  # 写入时的 epoch 秒
    replay: str | None = None  # replays/ 下的回放文件名；旧记录或写入失败时为 None


def default_leaderboard_path() -> Path:
    """按平台规则返回排行榜文件路径（环境变量优先）。"""
    custom = os.environ.get("GUESSLESS_DATA_DIR")
    if custom:
        return Path(custom).expanduser() / _FILENAME
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata).expanduser() if appdata else Path.home() / "AppData" / "Roaming"
        return base / "Guessless" / _FILENAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Guessless" / _FILENAME
    xdg = os.environ.get("XDG_DATA_HOME")
    return (Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share") / "guessless" / _FILENAME


def sanitize_name(name: str | None) -> str:
    """去控制字符、压缩空白、截断到 16 字符；空值用默认名。"""
    if not isinstance(name, str):
        name = "" if name is None else str(name)
    # 先压缩空白（含换行/制表），再删除其余不可打印控制符
    return _CONTROL.sub("", _SPACE.sub(" ", name)).strip()[:MAX_NAME_LEN].strip() or DEFAULT_NAME


def _number(value: object, default: float) -> float:
    try:
        result = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _integer(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _valid_replay_name(name: object) -> str | None:
    """只接受 replays/ 下的普通文件名，避免路径穿越。"""
    if not isinstance(name, str) or _REPLAY_NAME.fullmatch(name) is None:
        return None
    return name


def _parse_revealed(value: object) -> tuple[tuple[int, int, int], ...]:
    if not isinstance(value, list):
        return ()
    cells: list[tuple[int, int, int]] = []
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            continue
        x, y, number = _integer(item[0]), _integer(item[1]), _integer(item[2])
        if x is None or y is None or number is None:
            continue
        if x < 0 or y < 0 or not 0 <= number <= 8:
            continue
        cells.append((x, y, number))
    return tuple(cells)


def _parse_flags(value: object) -> tuple[tuple[int, int, bool], ...]:
    if not isinstance(value, list):
        return ()
    cells: list[tuple[int, int, bool]] = []
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            continue
        x, y = _integer(item[0]), _integer(item[1])
        raw = item[2]
        if isinstance(raw, bool):
            flagged = raw
        elif isinstance(raw, int) and raw in (0, 1):
            flagged = bool(raw)
        else:
            continue
        if x is None or y is None or x < 0 or y < 0:
            continue
        cells.append((x, y, flagged))
    return tuple(cells)


def _parse_moves(value: object) -> tuple[Move, ...]:
    """容错解析回放步骤；无法识别的单步会被跳过。"""
    if not isinstance(value, list):
        return ()
    moves: list[Move] = []
    for item in value[:MAX_REPLAY_MOVES]:
        if not isinstance(item, dict):
            continue
        x, y = _integer(item.get("x")), _integer(item.get("y"))
        action = item.get("action")
        if x is None or y is None or x < 0 or y < 0:
            continue
        if not isinstance(action, str) or action not in MOVE_ACTIONS:
            continue
        state = item.get("state")
        if not isinstance(state, str) or state not in MOVE_STATES:
            state = "running"
        moves.append(Move(x, y, action,
                          _parse_revealed(item.get("revealed")),
                          _parse_flags(item.get("flags")),
                          state,
                          max(_number(item.get("elapsed"), 0.0), 0.0)))
    return tuple(moves)


def _describe_error(exc: OSError) -> str:
    if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return "read-only"
    return exc.strerror or str(exc)


class Leaderboard:
    """排行榜存储；公开方法不会因磁盘问题抛异常（参数校验除外）。"""

    def __init__(self, path: Path | None = None) -> None:
        self.warning: str | None = None
        self._entries: list[Entry] = []
        self._last_name: str = DEFAULT_NAME
        self._storage_warning: str | None = None
        self._corrupt_pending = False
        requested = Path(path) if path is not None else default_leaderboard_path()
        self._path = self._resolve_storage(requested)
        self.refresh()

    def _resolve_storage(self, requested: Path) -> Path:
        reason = self._probe_directory(requested.parent)
        if reason is None:
            return requested
        fallback = Path(tempfile.gettempdir()) / "guessless" / _FILENAME
        self._probe_directory(fallback.parent)  # 回退目录通常可写；失败则后续仅内存保存
        self._storage_warning = f"storage unavailable ({reason}); using fallback {fallback}"
        return fallback

    def _probe_directory(self, directory: Path) -> str | None:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            fd, probe = tempfile.mkstemp(prefix=".guessless-probe.", dir=directory)
            os.close(fd)
            os.unlink(probe)
        except OSError as exc:
            return _describe_error(exc)
        return None

    def refresh(self) -> None:
        """重新读取文件（多窗口共享）；读失败时保留内存状态。"""
        entries, last_name, issue = self._load()
        self._entries, self._last_name = entries, last_name
        self._corrupt_pending = self._corrupt_pending or issue == _CORRUPT_WARNING
        self.warning = issue or self._storage_warning

    def _load(self) -> tuple[list[Entry], str, str | None]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return [], DEFAULT_NAME, None
        except OSError as exc:  # 读失败保留内存数据，避免成绩凭空消失
            return list(self._entries), self._last_name, f"storage unavailable ({_describe_error(exc)})"
        except ValueError:
            return [], DEFAULT_NAME, _CORRUPT_WARNING
        if not isinstance(raw, dict):
            return [], DEFAULT_NAME, _CORRUPT_WARNING
        raw_entries = raw.get("entries")
        parsed = (self._parse_entry(item) for item in raw_entries) if isinstance(raw_entries, list) else ()
        # 字典去重（保留首次出现顺序），容错未知字段/错误类型/重复记录
        entries = list({(e.name, e.difficulty, e.seconds, e.when): e for e in parsed if e is not None}.values())
        raw_last = raw.get("last_name")
        return entries, sanitize_name(raw_last if isinstance(raw_last, str) else None), None

    def _parse_entry(self, item: object) -> Entry | None:
        if not isinstance(item, dict):
            return None
        difficulty = item.get("difficulty")
        seconds = _number(item.get("seconds"), -1.0)
        if not isinstance(difficulty, str) or difficulty not in DIFFICULTIES or seconds <= 0:
            return None
        name = item.get("name")
        when = max(_number(item.get("when"), 0.0), 0.0)
        return Entry(sanitize_name(name if isinstance(name, str) else None), difficulty, seconds,
                     when, _valid_replay_name(item.get("replay")))

    def _save(self) -> bool:
        if self._corrupt_pending:  # 重建前把损坏文件改名备份，绝不直接删除玩家数据
            with suppress(OSError):
                os.replace(self._path, self._path.with_name(self._path.name + ".corrupt"))
            self._corrupt_pending = False
        payload = {"version": 2, "last_name": self._last_name, "entries": [asdict(e) for e in self._entries]}
        temp_path: Path | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=".leaderboard.", suffix=".tmp", dir=self._path.parent)
            temp_path = Path(temp_name)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=1)
            os.replace(temp_path, self._path)
        except OSError as exc:  # 写失败不丢内存成绩，只告警
            self.warning = f"storage unavailable ({_describe_error(exc)}); scores kept in memory"
            return False
        finally:
            if temp_path is not None:
                with suppress(OSError):
                    temp_path.unlink()
        self.warning = self._storage_warning
        return True

    def add(self, name: str | None, difficulty: str, seconds: float,
            moves: Sequence[Move] = ()) -> Entry:
        if difficulty not in DIFFICULTIES:
            raise ValueError(f"unknown difficulty: {difficulty!r}")
        if (value := _number(seconds, -1.0)) <= 0:
            raise ValueError("seconds must be a positive number")
        self.refresh()
        replay = self._write_replay(difficulty, tuple(moves)[:MAX_REPLAY_MOVES])
        entry = Entry(sanitize_name(name), difficulty, value, time.time(), replay)  # 即使随后被 prune 挤出，也返回本次新增记录
        self._entries.append(entry)
        self._prune()
        self._save()
        return entry

    def load_replay(self, entry: Entry) -> tuple[Move, ...] | None:
        """读取一条记录的回放步骤；文件缺失、损坏或与难度不符时返回 None。"""
        name = _valid_replay_name(entry.replay)
        if name is None:
            return None
        path = self._path.parent / REPLAY_DIRNAME / name
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict):
            return None
        stored = raw.get("difficulty")
        if stored is not None and stored != entry.difficulty:
            return None
        moves = _parse_moves(raw.get("moves"))
        return moves if moves else None

    def _write_replay(self, difficulty: str, moves: tuple[Move, ...]) -> str | None:
        """把回放写成独立文件；失败只返回 None，不影响成绩保存。"""
        if not moves:
            return None
        directory = self._path.parent / REPLAY_DIRNAME
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}.json"
        temp_path: Path | None = None
        try:
            directory.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=".replay.", suffix=".tmp", dir=directory)
            temp_path = Path(temp_name)
            payload = {"version": REPLAY_VERSION, "difficulty": difficulty,
                       "moves": [asdict(move) for move in moves]}
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=1)
            os.replace(temp_path, directory / name)
            temp_path = None
            return name
        except (OSError, TypeError, ValueError):
            return None
        finally:
            if temp_path is not None:
                with suppress(OSError):
                    temp_path.unlink()

    def _delete_replay(self, name: str | None) -> None:
        name = _valid_replay_name(name)
        if name is None:
            return
        with suppress(OSError):
            (self._path.parent / REPLAY_DIRNAME / name).unlink()

    def _prune(self) -> None:
        kept: list[Entry] = []
        dropped: list[Entry] = []
        for difficulty in DIFFICULTIES:
            group = sorted((e for e in self._entries if e.difficulty == difficulty), key=lambda e: (e.seconds, e.when))
            kept.extend(group[:MAX_ENTRIES_PER_DIFFICULTY])
            dropped.extend(group[MAX_ENTRIES_PER_DIFFICULTY:])
        for entry in dropped:  # 被挤出榜单的记录连同回放文件一起清理
            self._delete_replay(entry.replay)
        self._entries = kept

    def top(self, difficulty: str, limit: int = 10) -> list[Entry]:
        if limit <= 0:
            return []
        matching = sorted((e for e in self._entries if e.difficulty == difficulty), key=lambda e: (e.seconds, e.when))
        return matching[:limit]

    def best(self, difficulty: str) -> Entry | None:
        return leaders[0] if (leaders := self.top(difficulty, 1)) else None

    def last_name(self) -> str:
        return self._last_name

    def set_last_name(self, name: str) -> None:
        self.refresh()
        self._last_name = sanitize_name(name)
        self._save()
