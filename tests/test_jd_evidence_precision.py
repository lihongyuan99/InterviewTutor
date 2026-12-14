"""Curated red/green counterexamples; no external services or held-out cases."""

import pytest

from app.prep import pack


def docs(resume, requirement="有独立开发 Python 服务的生产经历。"):
    return (
        {"id": "a" * 32, "kind": "resume", "sections": [{"location": "合成项目", "text": resume}]},
        {"id": "b" * 32, "kind": "jd", "sections": [{"location": "合成要求", "text": requirement}]},
    )


@pytest.mark.parametrize("resume", [
    "没有在生产环境部署过 Python 服务，只有随堂笔记。",
    "报名页用静态表格维护；这个系统从未使用过 Python。",
    "Python 并未上线到我们的服务。",
    "I have never deployed a Python HTTP server.",
])
def test_explicit_no_experience_is_not_a_positive_resume_citation(resume):
    row = pack._evidence(*docs(resume))[0]
    assert row["evidence"] is None
    assert "Python" in row["missing_keywords"]


def test_negative_outcome_is_not_negative_experience():
    row = pack._evidence(*docs("我独立开发并部署 Python 服务，复测没有出现同类错误。"))[0]
    assert row["evidence"] and "Python" not in row["missing_keywords"]


@pytest.mark.parametrize("resume,requirement", [
    ("我实现 React 排期表单，但没有做性能诊断。", "独立诊断和量化 React 的重复渲染。"),
    ("监控台用 FastAPI 推送 SSE，我接了页面；断线清理由同事负责。", "本人用 FastAPI SSE 做过断线资源清理。"),
    ("LangGraph 的节点我画过，检查点沿用示例配置，只参与过演示。", "独立设计并验证 LangGraph 检查点。"),
])
def test_partial_or_other_owners_are_not_positive_direct_evidence(resume, requirement):
    row = pack._evidence(*docs(resume, requirement))[0]
    assert row["evidence"] is None
    assert row["evidence_disposition"] == "limited"


def test_pair_work_can_still_include_clear_ownership():
    row = pack._evidence(*docs(
        "我和搭档一起梳理 Docker 发布，我亲自执行 Docker 失败回滚并复测健康检查。",
        "有 Docker 部署失败与回滚经验。",
    ))[0]
    assert row["evidence"] and row["evidence_disposition"] == "candidate"


def test_adjacent_support_recovers_complete_verbatim_citation_and_rejects_forged_range():
    from copy import deepcopy
    from app.prep import jd_tools

    original = "本人设计并部署了 Docker 镜像；  健康检查失败时我回滚到旧版本并完成复测。"
    pair = docs(original, "需要本人执行 Docker 镜像部署和失败回滚。")
    output = pack._evidence(*pair)
    quote = output[0]["evidence"]
    assert quote["chunk_index"] == 0 and quote["end_chunk_index"] == 1
    assert pack._source_span(original, quote["chunk_index"], quote["end_chunk_index"]) == original
    assert jd_tools._validate_evidence(output, pair, jd_tools._Budget())[0]["evidence"]["end_chunk_index"] == 1
    tampered = deepcopy(output)
    tampered[0]["evidence"]["end_chunk_index"] = 3
    with pytest.raises(jd_tools.ToolFailure, match="核对"):
        jd_tools._validate_evidence(tampered, pair, jd_tools._Budget())


def test_compound_citation_does_not_cross_a_sentence_or_a_topic_change():
    for tail in ("。我回滚了另外一个完全无关的任务。", "；另一个项目我回滚了 Redis。"):
        row = pack._evidence(*docs("我执行了 Docker 镜像上线" + tail, "有 Docker 上线和回滚经验。"))[0]
        assert row["evidence"] and "end_chunk_index" not in row["evidence"]


def test_frozen_recommendations_do_not_fill_with_generic_only_questions(tmp_path):
    import sqlite3
    from app.knowledge.snapshot import KnowledgeSnapshot

    path = tmp_path / "synthetic.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE knowledge (id, question, dimension, tags, source_file)")
        db.executemany("INSERT INTO knowledge VALUES (?, ?, ?, ?, ?)", [
            ("broad", "如何安排发布窗口？", "ops", '["部署"]', "broad.md"),
            ("actual", "Docker 发布失败时如何从旧镜像回滚？", "ops", '["Docker","部署"]', "original.md"),
            ("other", "Kubernetes 集群的发布批次如何分配？", "ops", '["Kubernetes","部署"]', "other.md"),
        ])
    snapshot = KnowledgeSnapshot("synthetic-frozen", path, tmp_path, {})
    prep = [{"keywords": ["Docker", "部署"]}]
    rows = pack._questions("goal", prep, snapshot=snapshot, check=lambda: None)
    assert [row["question_id"] for row in rows] == ["actual"]
    assert rows[0]["href"] == "/goals/goal/practice?question_id=actual&snapshot_id=synthetic-frozen"


def test_frozen_recommendations_respect_a_general_requirement_explicitly(tmp_path):
    import sqlite3
    from app.knowledge.snapshot import KnowledgeSnapshot

    path = tmp_path / "synthetic.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE knowledge (id, question, dimension, tags, source_file)")
        db.executemany("INSERT INTO knowledge VALUES (?, ?, ?, ?, ?)", [
            ("tag-only", "如何设置 JVM 参数？", "ops", '["监控"]', "jvm.md"),
            ("title-match", "如何用监控区分业务错误和探针波动？", "ops", '["监控"]', "original.md"),
        ])
    snapshot = KnowledgeSnapshot("synthetic-frozen", path, tmp_path, {})
    assert [q["question_id"] for q in pack._questions(
        "goal", [{"keywords": ["监控"]}], snapshot=snapshot, check=lambda: None
    )] == ["title-match"]
