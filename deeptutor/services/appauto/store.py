"""产物存储。

所有二进制产物（脚本工程压缩包，以后还有截图、录像、报告）都经过这里，业务代码只认「键」。
当前实现是本地目录（DEEPTUTOR_APPAUTO_ARTIFACT_DIR，默认 数据目录/artifacts）；换成对象存储时只需要再写一个同样接口的类。
"""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
from typing import BinaryIO, Iterator

from .core import DATA_DIR

_SAFE = re.compile(r"^[A-Za-z0-9._-]+$")


class LocalStore:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    def _path(self, key: str) -> str:
        parts = [p for p in key.split("/") if p]
        if not parts or any(not _SAFE.match(p) or p in (".", "..") for p in parts):
            raise ValueError(f"非法的存储键：{key}")
        return os.path.join(self.root, *parts)

    def put(self, key: str, data: bytes) -> dict:
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)   # 原子替换：不会留下写了一半的文件
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return {"key": key, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}

    def get(self, key: str) -> bytes:
        with open(self._path(key), "rb") as fh:
            return fh.read()

    def open(self, key: str) -> BinaryIO:
        return open(self._path(key), "rb")

    def stream(self, key: str, chunk: int = 256 * 1024) -> Iterator[bytes]:
        with self.open(key) as fh:
            while True:
                data = fh.read(chunk)
                if not data:
                    return
                yield data

    def exists(self, key: str) -> bool:
        return os.path.isfile(self._path(key))

    def size(self, key: str) -> int:
        return os.path.getsize(self._path(key))

    def delete(self, key: str) -> None:
        path = self._path(key)
        if os.path.isfile(path):
            os.unlink(path)

    def delete_prefix(self, prefix: str) -> int:
        """删除某个前缀下的全部文件，返回删除个数。"""
        base = self._path(prefix)
        n = 0
        if os.path.isdir(base):
            for cur, _dirs, files in os.walk(base, topdown=False):
                for f in files:
                    os.unlink(os.path.join(cur, f))
                    n += 1
                os.rmdir(cur)
        return n

    def usage(self) -> dict:
        files = size = 0
        for cur, _dirs, names in os.walk(self.root):
            for f in names:
                files += 1
                size += os.path.getsize(os.path.join(cur, f))
        return {"backend": "local", "files": files, "bytes": size}


store = LocalStore(os.environ.get("DEEPTUTOR_APPAUTO_ARTIFACT_DIR", "").strip() or os.path.join(DATA_DIR, "artifacts"))
