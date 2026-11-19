"""skill_md:该源技能 SKILL.md 全文取用(code_edit 专用,§5 2026-11-18 修订)。

宿主机/CI 无挂载时 TP_ROOT 自动回退仓内 patient/ 子树(config._resolve_tp_root),
故以下用例独立可跑;真无 patient 的极端环境返回空串不炸。
"""
import pytest

import src.config as config
from src.tools import read_runbook


def test_known_module_returns_full_text():
    txt = read_runbook.skill_md("portwatch")
    assert txt.startswith("---")            # 标准技能 frontmatter
    assert "name: src-portwatch" in txt
    assert 500 < len(txt) < 6000            # 实测 ~2.6KB:全文在内、未被上限裁断


def test_irregular_skill_folder_resolved():
    """context → src-fgis(不规则技能文件夹名)同样取到。"""
    assert "name: src-fgis" in read_runbook.skill_md("context")


def test_max_chars_cap():
    assert len(read_runbook.skill_md("portwatch", max_chars=100)) == 100


def test_unknown_module_and_missing_file_degrade():
    assert read_runbook.skill_md("no-such-module") == ""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "TP_ROOT", config.SCRATCH)
        assert read_runbook.skill_md("portwatch") == ""   # 路径无效:空串降级
