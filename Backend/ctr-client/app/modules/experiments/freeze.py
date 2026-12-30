"""实验创建冻结快照构建与纯计算函数（无 SQLAlchemy/asyncpg 依赖）。"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.contracts import CLARIFY_RULE_VERSION
from campusqa_shared.rag.frame import DEFAULT_TOPIC_NAME, parse_raw_frame
from campusqa_shared.rag.generate import PROMPT_VERSION, SYSTEM_RULES

from app.modules.experiments.constants import (
    BEIJING,
    CUSTOM_SCHEMA_VERSION,
    INDEX_VERSION,
    INPUT_TOKEN_BUDGET_PER_CALL,
    UNIT_CALLS,
    build_arms_map,
    compute_max_estimated_cost,
    custom_arm_params_for,
    custom_arm_unit_calls,
    prepare_custom_arms,
)
from app.modules.experiments.mapper import (
    build_blind_alias_map,
    build_run_order,
    compute_snapshot_id,
)


def beijing_day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    start_bj = datetime.combine(day, time.min, BEIJING)
    end_bj = start_bj + timedelta(days=1)
    return start_bj.astimezone(UTC), end_bj.astimezone(UTC)


def corpus_state_from_rows(
    rows: Sequence[Mapping[str, Any]], *, today: date | None = None
) -> dict[str, Any]:
    documents: list[dict[str, Any]] = []
    all_models: set[str] = set()
    chunk_count = 0
    for row in rows:
        models = sorted({str(m) for m in (row.get("embedding_models") or []) if m})
        all_models.update(models)
        doc = {
            "documentId": str(int(row["document_id"])),
            "versionNo": int(row["version_no"]),
            "fileHash": str(row.get("file_hash") or ""),
            "chunkCount": int(row["chunk_count"]),
            "embeddingModels": models,
        }
        documents.append(doc)
        chunk_count += int(row["chunk_count"])
    documents.sort(key=lambda d: int(d["documentId"]))
    embedding_models = sorted(all_models)
    snapshot_id = compute_snapshot_id(documents, embedding_models)
    return {
        "snapshotId": snapshot_id,
        "embeddingModels": embedding_models,
        "documentCount": len(documents),
        "chunkCount": chunk_count,
        "ready": bool(documents and chunk_count > 0),
        "asOf": today or datetime.now(BEIJING).date(),
        "documents": documents,
    }


def build_corpus_frozen_block(
    state: Mapping[str, Any],
    *,
    embedder_model_id: str,
    embedder_dimension: int,
) -> dict[str, Any]:
    models_list = list(state["embeddingModels"])
    space_matched = embedder_model_id in set(models_list)
    return {
        "snapshotId": str(state["snapshotId"]),
        "indexVersion": INDEX_VERSION,
        "embeddingModelId": embedder_model_id,
        "embeddingDimension": embedder_dimension,
        "embeddingModels": models_list,
        "embeddingSpaceMatched": space_matched,
        "documentCount": int(state["documentCount"]),
        "chunkCount": int(state["chunkCount"]),
        "documents": state["documents"],
    }


def compute_budget_block(
    target_groups: Sequence[str],
    *,
    max_tokens: int,
    input_price: float | None,
    output_price: float | None,
    price_date: str | None,
    custom_arms: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    if custom_arms is not None:
        estimated_calls = sum(
            custom_arm_unit_calls(arm["scheme"]) for arm in custom_arms
        )
        max_llm_calls = len(custom_arms)
    else:
        estimated_calls = sum(UNIT_CALLS[g] for g in target_groups)
        max_llm_calls = len(target_groups)
    prices_configured = input_price is not None and output_price is not None
    max_cost = compute_max_estimated_cost(
        max_llm_calls,
        input_price=input_price,
        output_price=output_price,
        max_tokens=max_tokens,
    )
    return {
        "estimatedCalls": estimated_calls,
        "maxLlmCalls": max_llm_calls,
        "maxBatchCalls": estimated_calls,
        "inputTokenBudgetPerCall": INPUT_TOKEN_BUDGET_PER_CALL,
        "maxTokensPerCall": max_tokens,
        "inputPricePerMillionTokens": input_price,
        "outputPricePerMillionTokens": output_price,
        "currency": "CNY",
        "priceDate": price_date,
        "pricesConfigured": prices_configured,
        "maxEstimatedCost": max_cost,
    }


def resolve_topic_id(
    topic_rows: Sequence[Mapping[str, Any]], *, question: str, topic_name_hint: str
) -> int | None:
    by_name = {str(r["name"]): int(r["id"]) for r in topic_rows}
    if topic_name_hint in by_name:
        return by_name[topic_name_hint]
    if DEFAULT_TOPIC_NAME in by_name:
        return by_name[DEFAULT_TOPIC_NAME]
    return None


def build_frozen_spec(
    *,
    groups: list[str],
    target_groups: list[str],
    custom_arms: Sequence[Mapping[str, Any]] | None = None,
    as_of: date,
    question: str,
    topic_id: int | None,
    config: RagConfig,
    config_version_no: int,
    corpus_block: Mapping[str, Any] | None,
    models_block: Mapping[str, Any] | None,
    settings: Any,
    parent_frozen: Mapping[str, Any] | None = None,
    parent_run_id: int | None = None,
) -> dict[str, Any]:
    """普通创建全新构建 frozen_spec；派生重跑深拷贝父冻结参数并重算执行随机量与预算。"""

    prepared_custom = prepare_custom_arms(custom_arms) if custom_arms is not None else None
    seed = secrets.randbits(63)
    run_order = build_run_order(groups, seed=seed)
    alias_map = build_blind_alias_map(groups)

    if parent_frozen is not None:
        frozen = json.loads(json.dumps(parent_frozen, ensure_ascii=False))
        frozen["blind"] = False
        frozen["blindAliasMap"] = alias_map
        frozen["runOrderSeed"] = seed
        frozen["runOrder"] = run_order
        if prepared_custom is not None:
            frozen["mode"] = "custom"
            frozen["customSchemaVersion"] = CUSTOM_SCHEMA_VERSION
            frozen["customArms"] = prepared_custom
            rerun_targets = sorted(str(group) for group in target_groups)
        else:
            rerun_targets = sorted(target_groups)
        frozen["rerun"] = {
            "parentRunId": str(parent_run_id),
            "targetGroups": rerun_targets,
        }
        return frozen

    raw_frame = parse_raw_frame(
        content=question, topic_id=topic_id, explicit_topic_id=None, as_of=as_of
    )
    bf = raw_frame.to_dict()
    base_frame = {
        "audience": bf.get("audience"),
        "grade": bf.get("grade"),
        "campus": bf.get("campus"),
        "matter": bf.get("matter"),
        "asOf": bf.get("asOf") or as_of.isoformat(),
    }

    model_id = (settings.deepseek_model or "").strip() or None
    model_key = settings.deepseek_api_key.get_secret_value().strip()
    models = (
        models_block
        if models_block is not None
        else {
            "provider": "deepseek",
            "modelId": model_id,
            "modelConfigured": bool(model_id and model_key),
            "maxTokens": int(settings.llm_max_tokens),
            "allowFailover": False,
        }
    )
    budget = compute_budget_block(
        target_groups,
        max_tokens=int(settings.llm_max_tokens),
        input_price=settings.experiment_llm_input_price_per_million,
        output_price=settings.experiment_llm_output_price_per_million,
        price_date=settings.experiment_llm_price_date,
        custom_arms=prepared_custom,
    )

    frozen: dict[str, Any] = {
        "schemaVersion": 1,
        "blind": False,
        "blindAliasMap": alias_map,
        "corpus": dict(corpus_block) if corpus_block is not None else {},
        "models": models,
        "prompt": {
            "promptVersion": PROMPT_VERSION,
            "templateSha256": hashlib.sha256(SYSTEM_RULES.encode("utf-8")).hexdigest(),
        },
        "clarifyRuleVersion": CLARIFY_RULE_VERSION,
        "configVersionNo": int(config_version_no),
        "configSnapshot": config.model_dump(by_alias=True),
        "configSource": "db_active",
        "asOf": as_of.isoformat(),
        "context": {
            "identityMode": "question_only",
            "topicId": topic_id,
            "baseFrame": base_frame,
            "fixedTurns": [],
        },
        "runOrderSeed": seed,
        "runOrder": run_order,
        "budget": budget,
        "arms": (
            {
                arm["armKey"]: custom_arm_params_for(arm["scheme"], config)
                for arm in prepared_custom
            }
            if prepared_custom is not None
            else build_arms_map(groups, config)
        ),
        "rerun": None,
    }
    if prepared_custom is not None:
        frozen["mode"] = "custom"
        frozen["customSchemaVersion"] = CUSTOM_SCHEMA_VERSION
        frozen["customArms"] = prepared_custom
    return frozen


def compute_create_request_hash(
    *,
    question: str,
    groups: list[str] | None,
    custom_arms: list[dict[str, Any]] | None = None,
    as_of: date,
    snapshot_id: str,
    parent_run_id: str | None,
    rerun_groups: list[str] | None,
) -> str:
    payload = {
        "question": question,
        "groups": groups,
        "asOf": as_of.isoformat(),
        "snapshotId": snapshot_id,
        "parentRunId": parent_run_id,
        "targetGroups": rerun_groups,
    }
    if custom_arms is not None:
        payload["customArms"] = custom_arms
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
