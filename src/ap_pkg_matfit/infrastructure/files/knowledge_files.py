"""재료 지식 카탈로그 층 파일(단계 22 K1 §3.1): `KnowledgeSource` 구현.

- builtin: 저장소 `resources/knowledge/catalog.yaml` + `sources.yaml`(읽기만).
- team: 설정 `knowledge_dirs`(절대 경로, 최대 10개, 나열 순서)의 `catalog.local.yaml`·`aliases.local.yaml`(읽기만).
- user: 사용자 설정 폴더 `knowledge/`의 같은 두 파일. 별칭 파일만 프로그램이 쓴다(임시 파일 → 이름 바꾸기, 실패하면
  임시 파일을 지운다). 별칭 파일 자리가 파일이 아니면(폴더 등) 그 층의 별칭 오류(읽지도 쓰지도 않음).
yaml은 `yaml.safe_load`만, 파일당 2 MiB를 넘으면 그 층을 거부한다. 없는 파일 = 빈 층. 로컬 층을 읽다 난 오류는
어떤 것이든(yaml 값 생성 오류 포함) 그 층의 `read_issues`가 된다(예외를 밖으로 내지 않음).

피팅 이력(단계 22 K4 §8): 사용자 층 `history.jsonl`(추가 전용 JSON 줄). 쓰기는 감사 로그와 같은 `LocalLineAppender`
(`"a"` 모드 = O_APPEND, 한 줄을 버퍼 한 번으로 write + flush + fsync, 잠금 파일 없음, 고쳐 쓰지 않음). 한 줄 ≤ 4 KiB라
버퍼(8 KiB)보다 작아 write 한 번이고, Linux에서는 여러 프로그램이 동시에 붙여도 줄이 섞이지 않는다. Windows는 끝으로
옮긴 뒤 쓰는 방식이라 드물게 줄이 깨질 수 있다 → 읽을 때 깨진 줄을 건너뛴다(§8.5). 앞 쓰기가 줄 중간에서
끊겼으면(마지막 바이트가 줄바꿈이 아님) 줄바꿈을 먼저 붙여 새 줄은 온전히 남긴다. 파일 크기 상한 32 MiB(보통 한 줄
≈ 0.5~1 KiB → 3만 줄 이상): 넘으면 더 쓰지 않고(경고) 읽을 때도 끝 32 MiB만 본다 — 정리는 사람이 한다(파일을
옮기거나 지우면 새로 시작)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import yaml

from ap_pkg_matfit.application.ports import KnowledgeLayer
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.knowledge.catalog import AliasEntry
from ap_pkg_matfit.domain.knowledge.history import MAX_LINE_BYTES as MAX_HISTORY_LINE_BYTES

from .line_append import LocalLineAppender
from .replacing import attempts

CATALOG_FILE = "catalog.local.yaml"
ALIASES_FILE = "aliases.local.yaml"
BUILTIN_CATALOG = "catalog.yaml"
BUILTIN_SOURCES = "sources.yaml"
MAX_BYTES = 2 * 1024 * 1024
MAX_TEAM_DIRS = 10
HISTORY_FILE = "history.jsonl"
MAX_HISTORY_BYTES = 32 * 1024 * 1024      # 이력 파일 상한(쓰기 멈춤·읽기는 끝부분만)


def _size_text(n: int) -> str:
    return f"{n // (1024 * 1024)} MiB" if n >= 1024 * 1024 else f"{n} B"


def builtin_knowledge_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "resources" / "knowledge"


def _stat(p: Path) -> str:
    try:
        st = p.stat()
        return f"{p.name}:{st.st_mtime_ns}:{st.st_size}"
    except (OSError, ValueError):       # ValueError: NUL 등 OS가 받지 않는 경로 문자열
        return f"{p.name}:-"


def path_problem(raw: str) -> str:
    """OS 경로로 쓸 수 없는 문자열이면 이유(NUL 문자, 파일 시스템 인코딩 불가 등), 쓸 수 있으면 ""."""
    if "\x00" in raw:
        return "경로에 NUL 문자가 있다"
    try:
        os.fsencode(raw)
    except ValueError as e:              # UnicodeEncodeError 등
        return f"경로 문자열 오류 {type(e).__name__}"
    return ""


def _read_yaml(p: Path) -> tuple[Any, str]:
    """(내용 | None, 오류). 없는 파일 → (None, "")."""
    try:
        if not p.is_file():
            return None, ""
        size = p.stat().st_size
        if size > MAX_BYTES:
            return None, f"{p.name}: 파일이 {MAX_BYTES // (1024 * 1024)} MiB를 넘는다({size} B) — 층 거부"
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        return None, f"{p.name}: 읽기 오류 {type(e).__name__}"
    except yaml.YAMLError as e:
        return None, f"{p.name}: yaml 오류 {str(e).splitlines()[0] if str(e) else type(e).__name__}"
    except Exception as e:  # noqa: BLE001 - safe_load 값 생성 오류(없는 날짜·!!int abc 등)도 그 층만 거부한다(§3.1)
        msg = str(e).splitlines()[0][:200] if str(e) else ""
        return None, f"{p.name}: yaml 값 오류 {type(e).__name__}{': ' + msg if msg else ''}"
    if data is None:
        return {}, ""
    if not isinstance(data, dict):
        return None, f"{p.name}: 최상위가 객체가 아니다"
    return data, ""


def _read_aliases_file(p: Path) -> tuple[Any, str]:
    """별칭 파일(내용 | None, 오류). 없는 파일 → (None, ""). 자리가 파일이 아니면(폴더 등) 오류 — 그 자리에 쓰지 않는다."""
    try:
        if p.exists() and not p.is_file():
            return None, f"{p.name}: 파일이 아니다(폴더 등) — 다른 이름을 읽지도 쓰지도 않는다"
    except (OSError, ValueError) as e:
        return None, f"{p.name}: 읽기 오류 {type(e).__name__}"
    return _read_yaml(p)


class FileKnowledgeSource:  # KnowledgeSource
    def __init__(self, builtin_dir: Path, user_dir: Path, team_dirs: Sequence[str] = ()) -> None:
        self._builtin = Path(builtin_dir)
        self._user = Path(user_dir)
        self._teams = [str(t) for t in team_dirs] if isinstance(team_dirs, (list, tuple)) else []

    # ---- 층

    def _builtin_layer(self) -> KnowledgeLayer:
        cat, e1 = _read_yaml(self._builtin / BUILTIN_CATALOG)
        src, e2 = _read_yaml(self._builtin / BUILTIN_SOURCES)
        issues = tuple(e for e in (e1, e2) if e)
        if cat is None and not issues:
            issues = (f"{BUILTIN_CATALOG}: 파일이 없다",)
        data = None
        if cat is not None:
            data = dict(cat)
            data["sources"] = dict((src or {}).get("sources") or {}) if isinstance(src, dict) else {}
        return KnowledgeLayer("builtin", "기본", data, None, issues, self._stamp_dir(self._builtin, True))

    @staticmethod
    def _stamp_dir(d: Path, builtin: bool = False) -> str:
        names = (BUILTIN_CATALOG, BUILTIN_SOURCES) if builtin else (CATALOG_FILE, ALIASES_FILE)
        return ";".join(_stat(d / n) for n in names)

    def _local(self, layer: str, label: str, d: Path) -> KnowledgeLayer:
        cat, e1 = _read_yaml(d / CATALOG_FILE)
        ali, e2 = _read_aliases_file(d / ALIASES_FILE)
        issues = tuple(e for e in (e1,) if e)
        if e2:            # 별칭 파일 오류는 별칭만 버린다(카탈로그 층은 그대로)
            ali = {"schema": 0, "aliases": [], "_error": e2}
        return KnowledgeLayer(layer, label, cat, ali, issues, self._stamp_dir(d))

    def _team_layer(self, i: int, raw: str, label: str) -> KnowledgeLayer:
        if i >= MAX_TEAM_DIRS:
            return KnowledgeLayer("team", label, None, None, (f"팀 폴더는 {MAX_TEAM_DIRS}개까지 — 무시: {raw}",), "skip")
        why = path_problem(raw)
        if why:            # 읽을 수 없는 층(그 팀 층만 거부, 카탈로그는 아래·다른 층으로 동작)
            return KnowledgeLayer("team", label, None, None, (f"읽을 수 없는 경로({why}) — 무시: {raw!r}",),
                                  "badpath")
        p = Path(raw)
        if not p.is_absolute():
            return KnowledgeLayer("team", label, None, None, (f"절대 경로가 아니다 — 무시: {raw}",), "rel")
        if not p.is_dir():
            return KnowledgeLayer("team", label, None, None, (f"폴더가 없다 — 무시: {raw}",), "missing")
        return self._local("team", label, p)

    @staticmethod
    def _isolated(layer: str, label: str, read: Callable[[], KnowledgeLayer]) -> KnowledgeLayer:
        """로컬 층 하나를 읽다 난 예상 못 한 오류(권한 등)는 그 층만 거부한다(§3.1, 아래 층은 그대로 쓴다)."""
        try:
            return read()
        except Exception as e:  # noqa: BLE001
            return KnowledgeLayer(layer, label, None, None, (f"읽기 오류 {type(e).__name__}: {e}",), "error")

    def _team_layers(self) -> list[KnowledgeLayer]:
        return [self._isolated("team", f"팀 {i + 1}", lambda i=i, raw=raw: self._team_layer(i, raw, f"팀 {i + 1}"))
                for i, raw in enumerate(self._teams)]

    def layers(self) -> tuple[KnowledgeLayer, ...]:
        user = self._isolated("user", "사용자", lambda: self._local("user", "사용자", self._user))
        return (self._builtin_layer(), *self._team_layers(), user)

    def stamp(self) -> str:
        parts = [self._stamp_dir(self._builtin, True)]
        parts += [self._team_stamp(t) for t in self._teams]
        parts.append(self._stamp_dir(self._user))
        return "\n".join(parts)

    def _team_stamp(self, raw: str) -> str:
        """팀 폴더 하나의 변경 표시. 쓸 수 없는 경로 문자열(NUL 등)도 예외 없이 그 문자열로 둔다(층은 읽기 오류)."""
        try:
            if path_problem(raw):
                return repr(raw)
            return f"{raw}|{self._stamp_dir(Path(raw))}" if Path(raw).is_absolute() else raw
        except Exception:  # noqa: BLE001 - 변경 표시 실패로 카탈로그 전체를 막지 않는다
            return repr(raw)

    def user_catalog_path(self) -> str:
        return str(self._user / CATALOG_FILE)

    def read_file(self, path: str, layer: str = "user") -> KnowledgeLayer:
        p = Path(path)

        def read() -> KnowledgeLayer:
            if not p.is_file():
                return KnowledgeLayer(layer, str(p.name), None, None, (f"파일이 없다: {path}",), "")
            data, err = _read_yaml(p)
            return KnowledgeLayer(layer, p.name, data, None, (err,) if err else (), _stat(p))
        return self._isolated(layer, p.name, read)

    # ---- 별칭 쓰기(사용자 층만)

    def read_aliases(self) -> tuple[Any, str, str]:
        """사용자 별칭 파일을 지금 다시 읽는다(쓰기 직전 합치기용): (내용 | None(파일 없음), 오류, 읽은 파일 표시).
        표시(inode·mtime·크기)는 `write_aliases(expect=…)`가 그 사이 다른 쓰기가 있었는지 볼 때 쓴다."""
        target = self._user / ALIASES_FILE
        try:
            stamp = _file_mark(target)
            data, err = _read_aliases_file(target)
        except Exception as e:  # noqa: BLE001 - 어떤 읽기 오류든 오류 문자열로(쓰지 않게)
            return None, f"{ALIASES_FILE}: 읽기 오류 {type(e).__name__}", ""
        if not err and _file_mark(target) != stamp:          # 읽는 사이 바뀜: 다시 읽게 한다
            return data, "", ""
        return data, err, stamp

    def write_aliases(self, entries: tuple[AliasEntry, ...], extra: Mapping[str, Any] | None = None,
                      expect: str | None = None) -> bool:
        """사용자 별칭 파일 전체 교체(임시 파일 → `os.replace`). `extra` = 보존할 맨 위의 모르는 키(schema·aliases 밖,
        다시 쓸 때 그대로 — 주석은 남지 않는다). `expect` = `read_aliases`가 준 파일 표시: 바꾸기 바로 전에 파일이 그와
        다르면(그 사이 다른 창·프로세스가 씀) 쓰지 않고 False(다시 읽어 합치게). 잠금 파일은 없다. 쓰다 실패하면 임시
        파일을 지우고 예외를 그대로 낸다."""
        self._user.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {"schema": 1, "aliases": [
            {"name": e.name, "family": e.family, "added_utc": e.added_utc, "by": e.by} for e in entries]}
        for k, v in (extra or {}).items():
            if k not in data:
                data[k] = v
        target = self._user / ALIASES_FILE
        tmp = target.with_name(target.name + f".{os.getpid()}.tmp")
        try:
            tmp.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
            if expect is not None and _file_mark(target) != expect:
                tmp.unlink(missing_ok=True)
                return False
            for attempt in attempts():
                with attempt:
                    os.replace(tmp, target)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return True

    # ---- 피팅 이력(사용자 층만, 단계 22 K4)

    def history_path(self) -> Path:
        return self._user / HISTORY_FILE

    def history_stamp(self) -> str:
        return _stat(self.history_path())

    def history_lines(self) -> tuple[str, ...]:
        p = self.history_path()
        if not p.is_file():
            return ()
        with open(p, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            cut = size > MAX_HISTORY_BYTES
            if cut:
                f.seek(size - MAX_HISTORY_BYTES)
            data = f.read(MAX_HISTORY_BYTES)
        parts = data.split(b"\n")
        if cut and parts:
            parts = parts[1:]                  # 끝부분만 읽었으면 첫 조각은 줄 중간
        out: list[str] = []
        for raw in parts:
            raw = raw.strip(b"\r")
            if not raw.strip():
                continue
            try:
                out.append(raw.decode("utf-8"))
            except UnicodeDecodeError:
                out.append("\ufffd")          # 깨진 줄 자리(서비스가 해석하다 건너뛴다)
        return tuple(out)

    def append_history(self, line: str) -> None:
        if "\n" in line or "\r" in line:
            raise MatfitError(ErrorCode.INVALID_INPUT, "피팅 이력 줄에 줄바꿈이 있다")
        size_b = len(line.encode("utf-8"))
        if size_b > MAX_HISTORY_LINE_BYTES:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"피팅 이력 줄이 상한({MAX_HISTORY_LINE_BYTES} B)을 넘는다: {size_b} B")
        p = self.history_path()
        size, last = 0, b"\n"
        if p.is_file():
            with open(p, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size > 0:
                    f.seek(size - 1)
                    last = f.read(1)
        if size >= MAX_HISTORY_BYTES:
            raise MatfitError(ErrorCode.INVALID_STATE,
                              f"피팅 이력 파일이 상한({_size_text(MAX_HISTORY_BYTES)})에 닿아 더 쓰지 않습니다 — "
                              f"{HISTORY_FILE}을 옮기거나 지우면 새로 시작합니다")
        appender = LocalLineAppender(self._user)      # 감사 로그와 같은 방식("a" + flush + fsync, 잠금 파일 없음)
        if last != b"\n":
            appender.append_line(HISTORY_FILE, "")     # 앞 쓰기가 줄 중간에서 끊겼다: 새 줄은 온전히(빈 줄은 건너뜀)
        appender.append_line(HISTORY_FILE, line)


def _file_mark(p: Path) -> str:
    """파일이 바뀌었는지 보는 표시(inode·mtime·크기 — `os.replace`마다 inode가 바뀐다). 없으면 "-"."""
    try:
        st = p.stat()
    except FileNotFoundError:
        return "-"
    return f"{st.st_ino}:{st.st_mtime_ns}:{st.st_size}"
