from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory


@pytest.mark.filterwarnings("error:Revision .* is present more than once:UserWarning")
def test_alembic_has_one_head_and_unique_revision_ids():
    config_path = Path(__file__).resolve().parents[2] / "alembic.ini"
    scripts = ScriptDirectory.from_config(Config(str(config_path)))

    assert len(scripts.get_heads()) == 1
