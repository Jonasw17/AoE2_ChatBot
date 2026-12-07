import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from manager.data_manager import DataManager  # noqa: E402
from manager.retriever import DataRetriever  # noqa: E402


@pytest.fixture(scope='session')
def live_dm(tmp_path_factory):
    """DataManager with the latest upstream data, downloaded once per test run.

    Set AOE2_TEST_DATA_DIR to reuse a cache folder between local runs.
    """
    data_dir = os.getenv('AOE2_TEST_DATA_DIR') or tmp_path_factory.mktemp('aoe2data')
    dm = DataManager(data_dir=data_dir, github_token=os.getenv('GITHUB_TOKEN'))
    if os.getenv('AOE2_TEST_DATA_DIR'):
        dm.refresh()  # pick up upstream changes in the reused folder
    return dm


@pytest.fixture(scope='session')
def live_retriever(live_dm):
    return DataRetriever(data_manager=live_dm)
