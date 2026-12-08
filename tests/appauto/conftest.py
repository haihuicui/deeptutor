import os
import shutil
import sys
import tempfile

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from aa_common import API, Service  # noqa: E402


@pytest.fixture(scope="session")
def svc():
    data_dir = tempfile.mkdtemp(prefix="appauto-test-")
    service = Service(data_dir, {})
    service.start()
    try:
        yield service
    finally:
        service.stop()
        if os.environ.get("APPAUTO_TEST_KEEP") != "1":
            shutil.rmtree(data_dir, ignore_errors=True)
        else:
            print("保留测试数据：", data_dir)


@pytest.fixture()
def api(svc):
    with httpx.Client(base_url=API, timeout=30) as c:
        yield c
