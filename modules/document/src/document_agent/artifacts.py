from __future__ import annotations

import json
from pathlib import Path

from .errors import DocumentError
from .safety import clean, sha


class ArtifactStore:
    """One exclusively reserved run directory; manifest is the final completion receipt."""

    def __init__(self, directory: Path):
        self.directory = directory.resolve()
        self.owned = False
        self.files: dict[str, str] = {}

    def reserve(self) -> None:
        try:
            self.directory.parent.mkdir(parents=True, exist_ok=True)
            self.directory.mkdir(exist_ok=False)
            self.owned = True
        except FileExistsError:
            raise DocumentError("OUTPUT_EXISTS", "기존 출력 폴더를 덮어쓰지 않습니다.") from None
        except OSError:
            raise DocumentError("OUTPUT_UNAVAILABLE", "출력 폴더를 만들 수 없습니다.") from None

    def write(self, relative: str, value) -> None:
        path = self.directory / relative
        if not self.owned or not path.resolve().is_relative_to(self.directory):
            raise DocumentError("OUTPUT_PATH_FORBIDDEN", "예약한 출력 경로만 사용할 수 있습니다.")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            text = value if isinstance(value, str) else json.dumps(clean(value), ensure_ascii=False, indent=2) + "\n"
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
            self.files[relative] = sha(path.read_bytes())
        except OSError:
            raise DocumentError("ARTIFACT_WRITE_FAILED", "실행 결과 저장에 실패했습니다.") from None

    def finish(self, completion="complete") -> None:
        # Verify bytes after all writes; a missing manifest is never a successful run.
        for relative, digest in self.files.items():
            try:
                actual = sha((self.directory / relative).read_bytes())
            except OSError:
                raise DocumentError("ARTIFACT_READ_FAILED", "저장 결과를 재검사할 수 없습니다.") from None
            if actual != digest:
                raise DocumentError("ARTIFACT_CHANGED", "저장 중 결과 파일이 변경되었습니다.")
        self.write("manifest.json", {"schema_version": "1.0", "artifact_completion": completion,
                                     "files": dict(self.files), "hash_algorithm": "sha256",
                                     "semantic_validation": "not_performed"})
