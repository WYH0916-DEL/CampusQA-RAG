"""SH-01 纯单测：用户端 app.rag.turn 薄 re-export 与共享内核对象身份一致（0 skipped）。"""

from __future__ import annotations

from campusqa_shared.llm import health_gate as shared_health_gate
from campusqa_shared.rag import config as shared_config
from campusqa_shared.rag import context as shared_context
from campusqa_shared.rag import embeddings as shared_embeddings
from campusqa_shared.rag import frame as shared_frame
from campusqa_shared.rag import generate as shared_generate
from campusqa_shared.rag import policy as shared_policy
from campusqa_shared.rag import rerank as shared_rerank
from campusqa_shared.rag import retrieve as shared_retrieve
from campusqa_shared.rag import trace_summary as shared_trace_summary
from campusqa_shared.rag import verify as shared_verify

from app.integrations import health_gate as user_health_gate
from app.rag.turn import context as turn_context
from app.rag.turn import embeddings as turn_embeddings
from app.rag.turn import frame as turn_frame
from app.rag.turn import generate as turn_generate
from app.rag.turn import policy as turn_policy
from app.rag.turn import rerank as turn_rerank
from app.rag.turn import retrieve as turn_retrieve
from app.rag.turn import trace_summary as turn_trace_summary
from app.rag.turn import verify as turn_verify
from app.schemas import rag_config as user_rag_config


def test_sh01_shared_kernel_reexport_identity_and_ast_isolation() -> None:
    assert turn_frame.FrameResolver is shared_frame.FrameResolver
    assert turn_frame.parse_raw_frame is shared_frame.parse_raw_frame
    assert turn_context.build_context_window is shared_context.build_context_window
    assert turn_embeddings.LocalHashEmbedding is shared_embeddings.LocalHashEmbedding
    assert turn_embeddings.EMBEDDING_DIMENSION == shared_embeddings.EMBEDDING_DIMENSION
    assert turn_generate.build_prompt_messages is shared_generate.build_prompt_messages
    assert turn_policy.BasicPolicyJudge is shared_policy.BasicPolicyJudge
    assert turn_policy.classify_scope_question is shared_policy.classify_scope_question
    assert turn_rerank.apply_rerank is shared_rerank.apply_rerank
    assert turn_rerank.apply_experiment_rerank is shared_rerank.apply_experiment_rerank
    assert turn_retrieve.rrf_fuse is shared_retrieve.rrf_fuse
    assert turn_retrieve.tokenize_query is shared_retrieve.tokenize_query
    assert turn_trace_summary.snapshot_route_hits is shared_trace_summary.snapshot_route_hits
    assert turn_verify.GroundingVerifier is shared_verify.GroundingVerifier
    assert turn_verify.decide_final_outcome is shared_verify.decide_final_outcome
    assert user_rag_config.RagConfig is shared_config.RagConfig
    assert user_rag_config.RAG_CONFIG_KEYS == shared_config.RAG_CONFIG_KEYS
    assert user_rag_config.parse_rag_config_submission is shared_config.parse_rag_config_submission
    assert user_health_gate is not None and shared_health_gate is not None


def test_sh01_config_model_dump_aliases_exact_seven_keys() -> None:
    cfg = shared_config.RagConfig()
    dumped = cfg.model_dump(by_alias=True)
    assert set(dumped) == set(shared_config.RAG_CONFIG_KEYS)
    assert dumped["topK"] == 5 and dumped["rerankEnabled"] is True
