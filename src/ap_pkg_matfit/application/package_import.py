"""가져온 패키지(`kind: imported`) 서비스 (단계 9, 계약 stage9-package-import.md §1.4·§2·§5).

저장 배치(프로젝트 루트 기준): `inputs/packages/<package_id>/<sha[:12]>/`
- `package.k` — 원본 바이트 그대로(덱 작성 때 재번호 카드의 출처)
- `mesh.npz` — 원본 메쉬 배열(판독 결과, allow_pickle=False)
- `model.json` — 판독 요약(`RigModel`: 파트·재료·세트·접촉·경고)
패키지 사양(`PackageSpec`, 연결·장착면·배치·파생 치수)은 project.json에 둔다(`ProjectService.update_package`).
"""
from __future__ import annotations

import dataclasses
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec, is_imported, material_slots
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.package_import import (
    PACKAGE_MESH_FILE, PACKAGE_MODEL_FILE, PACKAGE_SOURCE_FILE, ImportedPackage, ImportedPart,
    ImportedPlacement, MountDetection, PartLink, default_links, detect_mount, imported_parts, local_frame,
    mount_segments, package_store_dir, unit_warnings,
)
from ap_pkg_matfit.domain.rig import RigMesh, RigModel

from ._codec import decode
from .ports import PackageKeywordIO, ProjectFiles, RigReadResult
from .project_service import check_package_slot

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_MESH_KEYS = ("node_ids", "nodes", "element_ids", "element_part_ids", "conn", "kinds")


@dataclass(frozen=True, eq=False, slots=True)
class PackageImportPreview:
    """판독 결과 요약(쓰기 없음). GUI 표·CLI 출력용."""
    model: RigModel
    mesh: RigMesh
    parts: tuple[ImportedPart, ...]
    links: tuple[PartLink, ...]
    detection: MountDetection
    issues: tuple[Issue, ...]          # 판독 경고 + 단위 의심 + 연결 경고


# ---------------------------------------------------------------- 모듈 함수 (ModelBuilder·레시피·덱 공용)

def mesh_to_bytes(mesh: RigMesh) -> bytes:
    buf = io.BytesIO()
    np.savez(buf, **{k: np.asarray(getattr(mesh, k)) for k in _MESH_KEYS})
    return buf.getvalue()


def mesh_from_bytes(data: bytes) -> RigMesh:
    with np.load(io.BytesIO(data), allow_pickle=False) as z:
        return RigMesh(*(z[k] for k in _MESH_KEYS))


_MESH_CACHE: dict[tuple[str, str], RigMesh] = {}


def load_package_source(files: ProjectFiles, pkg: PackageSpec) -> bytes:
    imp = _imported(pkg)
    rel = f"{package_store_dir(pkg.package_id, imp.source_sha256)}/{PACKAGE_SOURCE_FILE}"
    if not files.exists(rel):
        raise MatfitError(ErrorCode.NOT_FOUND, f"가져온 패키지 원본 없음: {rel}", detail=(("path", rel),))
    return files.read_bytes(rel, imp.source_sha256)


def load_package_mesh(files: ProjectFiles, pkg: PackageSpec) -> RigMesh:
    """가져온 패키지 원본 메쉬(sha 확인, 프로세스 캐시)."""
    imp = _imported(pkg)
    root = str(getattr(files, "root", id(files)))
    key = (root, f"{pkg.package_id}/{imp.source_sha256}")
    hit = _MESH_CACHE.get(key)
    if hit is not None:
        return hit
    load_package_source(files, pkg)                       # 원본 sha 확인(변조 → HASH_MISMATCH)
    rel = f"{package_store_dir(pkg.package_id, imp.source_sha256)}/{PACKAGE_MESH_FILE}"
    mesh = mesh_from_bytes(files.read_bytes(rel))
    _MESH_CACHE[key] = mesh
    return mesh


def load_package_model(files: ProjectFiles, pkg: PackageSpec) -> RigModel:
    imp = _imported(pkg)
    rel = f"{package_store_dir(pkg.package_id, imp.source_sha256)}/{PACKAGE_MODEL_FILE}"
    return decode(RigModel, files.read_json(rel))  # type: ignore[no-any-return]


def package_mesh_loader(files: ProjectFiles):
    """ModelBuilder·레시피 서비스에 넘길 `PackageSpec → RigMesh` 함수."""
    return lambda pkg: load_package_mesh(files, pkg)


def _imported(pkg: PackageSpec) -> ImportedPackage:
    if not is_imported(pkg) or pkg.imported is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"패키지 {pkg.package_id}는 가져온 모델이 아니다")
    return pkg.imported


def derive_spec(package_id: str, imp: ImportedPackage, mesh: RigMesh,
                modes: dict[str, str] | None = None) -> PackageSpec:
    """연결·장착면·배치 → 파생 치수·재료 슬롯을 다시 계산한 PackageSpec."""
    frame = local_frame(mesh, imp.mount, imp.placement)
    imp2 = dataclasses.replace(imp, height_mm=float(frame.height_mm))
    layers = material_slots(imp2.link_keys(), frame.height_mm, modes)
    return PackageSpec(package_id, float(frame.length_mm), float(frame.width_mm), layers, "imported", imp2)


def _modes(pkg: PackageSpec | None) -> dict[str, str]:
    if pkg is None:
        return {}
    return {la.material: la.material_model for la in pkg.layers}


# ---------------------------------------------------------------- 서비스

class PackageImportService:
    def __init__(self, files: ProjectFiles, io_: PackageKeywordIO, projects) -> None:
        self._files = files
        self._io = io_
        self._projects = projects

    # -------------------------------------------------------------- 판독(쓰기 없음)

    def read(self, data: bytes, name: str) -> PackageImportPreview:
        res: RigReadResult = self._io.read_package(data, name)
        assert res.mesh is not None
        parts = imported_parts(res.model, res.mesh)
        links, link_issues = default_links(res.model, parts)
        det = detect_mount(res.mesh)
        frame = local_frame(res.mesh, det.auto, ImportedPlacement())
        unit = unit_warnings(frame.length_mm, frame.width_mm, frame.height_mm, res.model.materials)
        return PackageImportPreview(res.model, res.mesh, parts, links, det,
                                    tuple(res.model.issues) + tuple(unit) + tuple(link_issues))

    # -------------------------------------------------------------- 가져오기·편집(쓰기)

    def import_package(self, source: Path | bytes, package_id: str, name: str | None = None) -> PackageSpec:
        """원본 보관 + 판독 요약 저장 + 패키지 등록(같은 ID면 교체; 같은 PID 연결·배치는 유지)."""
        if not isinstance(package_id, str) or not _ID_RE.fullmatch(package_id):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"패키지 ID 형식 오류: {package_id!r}",
                              issues=(Issue(ErrorCode.INVALID_INPUT, "package_id", "형식 오류"),))
        if isinstance(source, (bytes, bytearray)):
            data, src_name = bytes(source), name or "package.k"
        else:
            p = Path(source)
            if not p.is_file():
                raise MatfitError(ErrorCode.NOT_FOUND, f"패키지 파일 없음: {p}")
            data, src_name = p.read_bytes(), name or p.name
        pv = self.read(data, src_name)
        sha = sha256_bytes(data)
        old = self._projects.load().package(package_id)
        links = pv.links
        mount, tol, placement = pv.detection.auto, 0.0, ImportedPlacement()
        if old is not None and is_imported(old) and old.imported is not None:
            prev = {lk.pid: lk for lk in old.imported.links}
            pids = {p.pid for p in pv.parts}
            if set(prev) == pids:
                links = tuple(prev[p] for p in sorted(pids))
            tol, placement = old.imported.mount_tol_mm, old.imported.placement
            if old.imported.mount != old.imported.mount_auto:      # 사용자가 고른 장착면만 유지(자동이면 새 판정)
                mount = old.imported.mount
        imp = ImportedPackage(src_name, sha, pv.parts, links, mount, pv.detection.auto,  # type: ignore[arg-type]
                              float(tol), placement, 0.0)
        try:
            pkg = derive_spec(package_id, imp, pv.mesh, _modes(old))
            mount_segments(pv.mesh, pkg.imported.mount, pkg.imported.mount_tol_mm)  # type: ignore[union-attr]
        except MatfitError:
            imp = dataclasses.replace(imp, mount=pv.detection.auto, mount_tol_mm=0.0)
            pkg = derive_spec(package_id, imp, pv.mesh, _modes(old))
        check_package_slot(old, pkg)            # 저장할 수 없는 ID면 원본·판독 파일도 남기지 않는다
        self._store(package_id, sha, data, pv)
        self._projects.update_package(pkg)
        return pkg

    def _store(self, package_id: str, sha: str, data: bytes, pv: PackageImportPreview) -> None:
        """원본과 판독 결과를 PKG 보관 폴더에 쓴다."""
        base = package_store_dir(package_id, sha)
        self._files.write_bytes_atomic(f"{base}/{PACKAGE_SOURCE_FILE}", data, kind="package_source")
        self._files.write_bytes_atomic(f"{base}/{PACKAGE_MESH_FILE}", mesh_to_bytes(pv.mesh), kind="package_mesh")
        model = dataclasses.replace(pv.model, issues=pv.issues)
        self._files.write_json_atomic(f"{base}/{PACKAGE_MODEL_FILE}", model, kind="package_model")

    # -------------------------------------------------------------- 라이브러리 시편(단계 39)

    def source(self, pkg: PackageSpec) -> bytes:
        """가져온 PKG의 원본 바이트(sha 확인)."""
        return load_package_source(self._files, pkg)

    def rebuild(self, package: PackageSpec, data: bytes) -> tuple[PackageSpec, PackageImportPreview]:
        """원본을 다시 읽어 저장해 둔 연결·장착면·배치 그대로의 PKG를 만든다(쓰기 없음). 원본이 그 PKG의 것이 아니거나 연결한 파트가
        원본과 다르면 INVALID_INPUT."""
        imp = _imported(package)
        if sha256_bytes(data) != imp.source_sha256:
            raise MatfitError(ErrorCode.HASH_MISMATCH, f"가져온 PKG의 원본이 등록 때와 다릅니다: {imp.source_name}")
        pv = self.read(data, imp.source_name)
        if {p.pid for p in pv.parts} != {lk.pid for lk in imp.links}:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"가져온 PKG의 파트가 등록 때와 다르게 읽힙니다: {imp.source_name}")
        pkg = derive_spec(package.package_id, dataclasses.replace(imp, parts=pv.parts), pv.mesh, _modes(package))
        mount_segments(pv.mesh, pkg.imported.mount, pkg.imported.mount_tol_mm)  # type: ignore[union-attr]
        return pkg, pv

    def store(self, package: PackageSpec, data: bytes, pv: PackageImportPreview) -> None:
        """`rebuild`한 PKG의 원본·판독 결과를 보관 폴더에 쓴다(프로젝트 등록은 부르는 쪽이 한다)."""
        self._store(package.package_id, _imported(package).source_sha256, data, pv)

    def get(self, package_id: str) -> PackageSpec:
        pkg = self._projects.load().package(package_id)
        if pkg is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 패키지: {package_id}")
        _imported(pkg)
        return pkg  # type: ignore[no-any-return]

    def mesh(self, package_id: str) -> RigMesh:
        return load_package_mesh(self._files, self.get(package_id))

    def model(self, package_id: str) -> RigModel:
        return load_package_model(self._files, self.get(package_id))

    def detection(self, package_id: str) -> MountDetection:
        pkg = self.get(package_id)
        return detect_mount(self.mesh(package_id), pkg.imported.mount_tol_mm)  # type: ignore[union-attr]

    def mount_segments(self, package_id: str) -> np.ndarray:
        pkg = self.get(package_id)
        imp = _imported(pkg)
        segs, _ = mount_segments(self.mesh(package_id), imp.mount, imp.mount_tol_mm)
        return segs

    def _update(self, package_id: str, **changes) -> PackageSpec:
        pkg = self.get(package_id)
        imp = dataclasses.replace(_imported(pkg), **changes)
        mesh = self.mesh(package_id)
        new = derive_spec(package_id, imp, mesh, _modes(pkg))
        mount_segments(mesh, new.imported.mount, new.imported.mount_tol_mm)  # type: ignore[union-attr]
        self._projects.update_package(new)
        return new

    def set_links(self, package_id: str, links: Sequence[PartLink]) -> PackageSpec:
        return self._update(package_id, links=tuple(sorted(links, key=lambda lk: lk.pid)))

    def set_mount(self, package_id: str, face: str, tol_mm: float = 0.0) -> PackageSpec:
        return self._update(package_id, mount=face, mount_tol_mm=float(tol_mm))

    def set_placement(self, package_id: str, placement: ImportedPlacement) -> PackageSpec:
        return self._update(package_id, placement=placement)

    def set_material_mode(self, package_id: str, material: str, mode: str) -> PackageSpec:
        pkg = self.get(package_id)
        layers = tuple(dataclasses.replace(la, material_model=mode) if la.material == material else la
                       for la in pkg.layers)
        new = dataclasses.replace(pkg, layers=layers)
        self._projects.update_package(new)
        return new
