"""Config model tests: mode/auto/hitl defaults and persistence gate."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ctxpress.config import (
    AutoConfig,
    BlocksConfig,
    Config,
    HitlConfig,
    HitlTriggerConfig,
    LoggingConfig,
    MemoryConfig,
    MemoryEmbeddingConfig,
    MemoryLLMConfig,
    MemoryRetrievalConfig,
    MemorySegmentationConfig,
    ModeConfig,
    ObserveConfig,
    PersistConfig,
    SummaryConfig,
    validate_persistence_gate,
)


class TestModeDefaults:
    def test_default_config_is_transparent(self) -> None:
        cfg = Config()
        assert cfg.mode.default == "transparent"
        assert cfg.auto.enabled is False
        assert cfg.hitl.enabled is False

    def test_default_transparent_does_not_require_persistence(self) -> None:
        cfg = Config()
        validate_persistence_gate(cfg)

    def test_transparent_without_persist_is_ok(self) -> None:
        cfg = Config(mode=ModeConfig(default="transparent"))
        assert cfg.observe.persist.enabled is False
        validate_persistence_gate(cfg)


class TestPersistenceGate:
    def test_mode_auto_without_persist_raises(self) -> None:
        cfg = Config(mode=ModeConfig(default="auto"))
        with pytest.raises(ValueError, match="observe.persist.enabled=true"):
            validate_persistence_gate(cfg)

    def test_mode_hitl_without_persist_raises(self) -> None:
        cfg = Config(mode=ModeConfig(default="hitl"))
        with pytest.raises(ValueError, match="observe.persist.enabled=true"):
            validate_persistence_gate(cfg)

    def test_auto_enabled_without_persist_raises(self) -> None:
        cfg = Config(auto=AutoConfig(enabled=True))
        with pytest.raises(ValueError, match="observe.persist.enabled=true"):
            validate_persistence_gate(cfg)

    def test_hitl_enabled_without_persist_raises(self) -> None:
        cfg = Config(hitl=HitlConfig(enabled=True))
        with pytest.raises(ValueError, match="observe.persist.enabled=true"):
            validate_persistence_gate(cfg)

    def test_mode_auto_with_persist_ok(self) -> None:
        cfg = Config(
            mode=ModeConfig(default="auto"),
            observe=ObserveConfig(persist=PersistConfig(enabled=True)),
        )
        validate_persistence_gate(cfg)

    def test_mode_hitl_with_persist_ok(self) -> None:
        cfg = Config(
            mode=ModeConfig(default="hitl"),
            observe=ObserveConfig(persist=PersistConfig(enabled=True)),
        )
        validate_persistence_gate(cfg)

    def test_auto_enabled_with_persist_ok(self) -> None:
        cfg = Config(
            auto=AutoConfig(enabled=True),
            observe=ObserveConfig(persist=PersistConfig(enabled=True)),
        )
        validate_persistence_gate(cfg)

    def test_hitl_enabled_with_persist_ok(self) -> None:
        cfg = Config(
            hitl=HitlConfig(enabled=True),
            observe=ObserveConfig(persist=PersistConfig(enabled=True)),
        )
        validate_persistence_gate(cfg)

    def test_auto_and_hitl_enabled_with_persist_ok(self) -> None:
        cfg = Config(
            auto=AutoConfig(enabled=True),
            hitl=HitlConfig(enabled=True),
            observe=ObserveConfig(persist=PersistConfig(enabled=True)),
        )
        validate_persistence_gate(cfg)

    def test_response_text_persistence_cap_is_validated(self) -> None:
        cfg = PersistConfig(response_text_max_chars=1234)
        assert cfg.response_text_max_chars == 1234
        with pytest.raises(ValidationError):
            PersistConfig(response_text_max_chars=-1)


class TestAutoConfigValidation:
    def test_threshold_soft_out_of_range(self) -> None:
        with pytest.raises(ValidationError):
            AutoConfig(threshold_soft=0.0)

    def test_threshold_soft_above_one(self) -> None:
        with pytest.raises(ValidationError):
            AutoConfig(threshold_soft=1.5)

    def test_threshold_hard_out_of_range(self) -> None:
        with pytest.raises(ValidationError):
            AutoConfig(threshold_hard=0.0)

    def test_valid_thresholds(self) -> None:
        cfg = AutoConfig(threshold_soft=0.5, threshold_hard=0.9)
        assert cfg.threshold_soft == 0.5
        assert cfg.threshold_hard == 0.9

    def test_l2_summary_opt_in_defaults_to_false(self) -> None:
        cfg = AutoConfig()
        assert cfg.allow_l2_summary is False
        assert cfg.l2_timeout_s == 3.0
        assert cfg.assembly_threshold == 0.50
        assert cfg.replacement_assembly_enabled is True
        assert cfg.legacy_manifest_assembly_enabled is False
        assert cfg.internal_detail_tools_enabled is False
        assert cfg.detail_tool_turn_list_threshold == 80
        assert cfg.memory_recent_full_turns == 6
        assert cfg.compression_path_enabled is True
        assert cfg.managed_context_window_tokens == 0
        assert cfg.compression_soft_threshold is None
        assert cfg.compression_hard_threshold == 0.95
        assert cfg.compression_cache_defer_enabled is False
        assert cfg.compression_cache_ttl_s == 300
        assert cfg.replacement_no_savings_policy == "allow_within_managed_window"
        assert cfg.memory_card_min_score == 0.0
        assert cfg.memory_context_coverage_filter_enabled is True

    def test_l2_timeout_must_be_positive(self) -> None:
        with pytest.raises(ValidationError):
            AutoConfig(l2_timeout_s=0.0)

    def test_context_assembly_values_are_validated(self) -> None:
        with pytest.raises(ValidationError):
            AutoConfig(assembly_threshold=0.0)
        with pytest.raises(ValidationError):
            AutoConfig(assembly_threshold=1.5)
        with pytest.raises(ValidationError):
            AutoConfig(detail_tool_turn_list_threshold=0)

    def test_memory_auto_policy_values_are_validated(self) -> None:
        with pytest.raises(ValidationError):
            AutoConfig(memory_retrieval_timeout_s=0.0)
        with pytest.raises(ValidationError):
            AutoConfig(memory_assembly_max_tokens=0)
        with pytest.raises(ValidationError):
            AutoConfig(memory_assembly_safety_margin_tokens=-1)
        with pytest.raises(ValidationError):
            AutoConfig(memory_recent_full_turns=-1)
        with pytest.raises(ValidationError):
            AutoConfig(managed_context_window_tokens=-1)
        with pytest.raises(ValidationError):
            AutoConfig(compression_soft_threshold=0.0)
        with pytest.raises(ValidationError):
            AutoConfig(compression_hard_threshold=0.0)
        with pytest.raises(ValidationError):
            AutoConfig(compression_cache_ttl_s=-1)
        with pytest.raises(ValidationError):
            AutoConfig(memory_card_min_score=-0.1)
        cfg = AutoConfig(
            memory_retrieval_enabled=True,
            memory_retrieval_timeout_s=0.5,
            memory_assembly_max_tokens=4096,
            memory_assembly_safety_margin_tokens=128,
            memory_recent_full_turns=4,
            managed_context_window_tokens=100_000,
            compression_soft_threshold=0.8,
            compression_hard_threshold=0.95,
            memory_card_min_score=0.4,
            memory_context_coverage_filter_enabled=False,
        )
        assert cfg.memory_retrieval_enabled is True
        assert cfg.memory_retrieval_timeout_s == 0.5
        assert cfg.memory_recent_full_turns == 4
        assert cfg.managed_context_window_tokens == 100_000
        assert cfg.compression_soft_threshold == 0.8
        assert cfg.compression_hard_threshold == 0.95
        assert cfg.memory_card_min_score == 0.4
        assert cfg.memory_context_coverage_filter_enabled is False


class TestSummaryConfigValidation:
    def test_default_summary_config_is_disabled_static(self) -> None:
        cfg = Config()
        assert cfg.blocks.summarizer.enabled is False
        assert cfg.blocks.summarizer.provider == "static"
        assert cfg.blocks.summarizer.model == "static-summary-v1"
        assert cfg.blocks.summarizer.cache_scope == "store"

    def test_blocks_config_accepts_summary_skeleton(self) -> None:
        cfg = Config(
            blocks=BlocksConfig(
                summarizer=SummaryConfig(
                    enabled=True,
                    provider="anthropic",
                    model="claude-haiku-4-5",
                    api_key_env="ANTHROPIC_API_KEY",
                    base_url="https://api.anthropic.test/",
                    eager_threshold=0.6,
                    max_concurrent=2,
                    protected_recent_atoms=4,
                    daily_budget_usd=0.25,
                    timeout_s=10.0,
                )
            )
        )

        assert cfg.blocks.summarizer.provider == "anthropic"
        assert cfg.blocks.summarizer.api_key_env == "ANTHROPIC_API_KEY"
        assert cfg.blocks.summarizer.base_url == "https://api.anthropic.test"
        assert cfg.blocks.summarizer.eager_threshold == 0.6
        assert cfg.blocks.summarizer.protected_recent_atoms == 4

    def test_eager_threshold_out_of_range(self) -> None:
        with pytest.raises(ValidationError):
            SummaryConfig(eager_threshold=0.0)

    def test_max_concurrent_must_be_positive(self) -> None:
        with pytest.raises(ValidationError):
            SummaryConfig(max_concurrent=0)

    def test_daily_budget_can_be_zero_but_not_negative(self) -> None:
        assert SummaryConfig(daily_budget_usd=0.0).daily_budget_usd == 0.0
        with pytest.raises(ValidationError):
            SummaryConfig(daily_budget_usd=-0.01)

    def test_protected_recent_atoms_must_be_non_negative(self) -> None:
        with pytest.raises(ValidationError):
            SummaryConfig(protected_recent_atoms=-1)

    def test_timeout_must_be_positive(self) -> None:
        with pytest.raises(ValidationError):
            SummaryConfig(timeout_s=0.0)


class TestMemoryConfigValidation:
    def test_default_memory_config_is_disabled_hashing_static(self) -> None:
        cfg = Config()
        assert cfg.memory.enabled is False
        assert cfg.memory.embedding.provider == "hashing"
        assert cfg.memory.llm.provider == "static"

    def test_memory_enabled_requires_persistence(self) -> None:
        cfg = Config(memory=MemoryConfig(enabled=True))
        with pytest.raises(ValueError, match="observe.persist.enabled=true"):
            validate_persistence_gate(cfg)

    def test_memory_full_config_accepts_deepseek_and_local_embedding(self) -> None:
        cfg = Config(
            memory=MemoryConfig(
                enabled=True,
                embedding=MemoryEmbeddingConfig(
                    provider="sentence-transformers",
                    model="bge-m3",
                    model_path="/Users/huangzhenghao/Code/Models/bge-m3",
                ),
                llm=MemoryLLMConfig(
                    provider="deepseek",
                    model="deepseek-v4-flash",
                    api_key_env="DEEPSEEK_API_KEY",
                    base_url="https://api.deepseek.com/",
                ),
                segmentation=MemorySegmentationConfig(
                    mi_quantile=0.35,
                    boundary_threshold=0.75,
                    hybrid_mi_weight=0.7,
                    hybrid_keyword_weight=0.3,
                    event_summary_refresh_turn_interval=3,
                ),
                retrieval=MemoryRetrievalConfig(
                    anchor_top_k=10,
                    expansion_window=3,
                    fusion_alpha=0.70,
                    event_top_k=10,
                ),
            ),
            observe=ObserveConfig(persist=PersistConfig(enabled=True)),
        )

        validate_persistence_gate(cfg)
        assert cfg.memory.embedding.model_path == "/Users/huangzhenghao/Code/Models/bge-m3"
        assert cfg.memory.llm.base_url == "https://api.deepseek.com"

    def test_memory_thresholds_are_validated(self) -> None:
        with pytest.raises(ValidationError):
            MemorySegmentationConfig(mi_quantile=0.0)
        with pytest.raises(ValidationError):
            MemorySegmentationConfig(boundary_threshold=1.5)
        with pytest.raises(ValidationError):
            MemorySegmentationConfig(hybrid_mi_weight=-0.1)
        with pytest.raises(ValidationError):
            MemorySegmentationConfig(hybrid_mi_weight=0.0, hybrid_keyword_weight=0.0)
        with pytest.raises(ValidationError):
            MemorySegmentationConfig(event_summary_refresh_turn_interval=0)
        cfg = MemorySegmentationConfig(event_summary_refresh_turn_interval=5)
        assert cfg.event_summary_refresh_turn_interval == 5

    def test_memory_retrieval_values_are_validated(self) -> None:
        with pytest.raises(ValidationError):
            MemoryRetrievalConfig(anchor_top_k=0)
        with pytest.raises(ValidationError):
            MemoryRetrievalConfig(expansion_window=-1)
        with pytest.raises(ValidationError):
            MemoryRetrievalConfig(fusion_alpha=1.5)
        with pytest.raises(ValidationError):
            MemoryRetrievalConfig(turn_top_k=0)
        with pytest.raises(ValidationError):
            MemoryRetrievalConfig(rrf_k=0)

        cfg = MemoryRetrievalConfig(turn_rerank_enabled=True, turn_top_k=24, rrf_k=50)
        assert cfg.turn_rerank_enabled is True
        assert cfg.turn_top_k == 24
        assert cfg.rrf_k == 50


class TestHitlConfigValidation:
    def test_trigger_threshold_out_of_range(self) -> None:
        with pytest.raises(ValidationError):
            HitlTriggerConfig(threshold=0.0)

    def test_trigger_threshold_above_one(self) -> None:
        with pytest.raises(ValidationError):
            HitlTriggerConfig(threshold=1.5)

    def test_hold_timeout_non_positive(self) -> None:
        with pytest.raises(ValidationError):
            HitlConfig(hold_timeout_seconds=0)

    def test_ping_interval_non_positive(self) -> None:
        with pytest.raises(ValidationError):
            HitlConfig(ping_interval_seconds=-1)

    def test_valid_hitl_config(self) -> None:
        cfg = HitlConfig(
            trigger=HitlTriggerConfig(threshold=0.75),
            manual_only=True,
            hold_timeout_seconds=120,
            ping_interval_seconds=15,
        )
        assert cfg.trigger.threshold == 0.75
        assert cfg.manual_only is True
        assert cfg.memory_builder_enabled is True
        assert cfg.hold_timeout_seconds == 120
        assert cfg.ping_interval_seconds == 15


class TestLoggingConfigValidation:
    def test_default_file_logging_path(self) -> None:
        cfg = Config()
        assert cfg.logging.file_enabled is True
        assert cfg.logging.file_path == "~/.ctxpress/logs/ctxpress.log"
        assert cfg.logging.file_max_bytes > 0
        assert cfg.logging.file_backup_count >= 0

    def test_logging_file_path_must_not_be_empty(self) -> None:
        with pytest.raises(ValidationError):
            LoggingConfig(file_path="")

    def test_logging_rotation_values_are_validated(self) -> None:
        with pytest.raises(ValidationError):
            LoggingConfig(file_max_bytes=0)
        with pytest.raises(ValidationError):
            LoggingConfig(file_backup_count=-1)


class TestConfigFromYaml:
    def test_load_minimal_yaml(self, tmp_path) -> None:
        from ctxpress.config import load_config

        p = tmp_path / "cfg.yaml"
        p.write_text("mode:\n  default: auto\n")
        with pytest.raises(ValueError, match="observe.persist.enabled=true"):
            cfg = load_config(p)
            validate_persistence_gate(cfg)

    def test_load_full_yaml_with_persist(self, tmp_path) -> None:
        from ctxpress.config import load_config

        p = tmp_path / "cfg.yaml"
        p.write_text("mode:\n  default: hitl\nobserve:\n  persist:\n    enabled: true\n")
        cfg = load_config(p)
        validate_persistence_gate(cfg)
        assert cfg.mode.default == "hitl"

    def test_load_persist_response_text_cap_yaml(self, tmp_path) -> None:
        from ctxpress.config import load_config

        p = tmp_path / "cfg.yaml"
        p.write_text(
            "observe:\n"
            "  persist:\n"
            "    enabled: true\n"
            "    response_text_max_chars: 4096\n"
        )
        cfg = load_config(p)
        assert cfg.observe.persist.response_text_max_chars == 4096

    def test_load_summary_yaml(self, tmp_path) -> None:
        from ctxpress.config import load_config

        p = tmp_path / "cfg.yaml"
        p.write_text(
            "blocks:\n"
            "  summarizer:\n"
            "    enabled: true\n"
            "    provider: deepseek\n"
            "    model: deepseek-chat\n"
            "    api_key_env: DEEPSEEK_API_KEY\n"
        )
        cfg = load_config(p)
        assert cfg.blocks.summarizer.enabled is True
        assert cfg.blocks.summarizer.provider == "deepseek"
        assert cfg.blocks.summarizer.api_key_env == "DEEPSEEK_API_KEY"

    def test_load_memory_yaml(self, tmp_path) -> None:
        from ctxpress.config import load_config

        p = tmp_path / "cfg.yaml"
        p.write_text(
            "observe:\n"
            "  persist:\n"
            "    enabled: true\n"
            "memory:\n"
            "  enabled: true\n"
            "  embedding:\n"
            "    provider: sentence-transformers\n"
            "    model: bge-m3\n"
            "    model_path: /Users/huangzhenghao/Code/Models/bge-m3\n"
            "    device: mps\n"
            "  llm:\n"
            "    provider: deepseek\n"
            "    model: deepseek-v4-flash\n"
            "    api_key_env: DEEPSEEK_API_KEY\n"
            "    base_url: https://api.deepseek.com\n"
            "  segmentation:\n"
            "    event_summary_refresh_turn_interval: 5\n"
            "  retrieval:\n"
            "    anchor_top_k: 8\n"
            "    expansion_window: 2\n"
            "    fusion_alpha: 0.6\n"
            "    event_top_k: 6\n"
            "    turn_rerank_enabled: true\n"
            "    turn_top_k: 12\n"
            "    rrf_k: 50\n"
        )
        cfg = load_config(p)
        validate_persistence_gate(cfg)
        assert cfg.memory.enabled is True
        assert cfg.memory.llm.provider == "deepseek"
        assert cfg.memory.embedding.provider == "sentence-transformers"
        assert cfg.memory.embedding.device == "mps"
        assert cfg.memory.segmentation.event_summary_refresh_turn_interval == 5
        assert cfg.memory.retrieval.anchor_top_k == 8
        assert cfg.memory.retrieval.turn_rerank_enabled is True
        assert cfg.memory.retrieval.turn_top_k == 12
        assert cfg.memory.retrieval.rrf_k == 50

    def test_load_auto_l2_yaml(self, tmp_path) -> None:
        from ctxpress.config import load_config

        p = tmp_path / "cfg.yaml"
        p.write_text(
            "auto:\n"
            "  allow_l2_summary: true\n"
            "  l2_timeout_s: 1.5\n"
            "  memory_retrieval_timeout_s: 0.5\n"
            "  memory_assembly_max_tokens: 2048\n"
            "  memory_recent_full_turns: 3\n"
            "  assembly_threshold: 0.55\n"
            "  replacement_assembly_enabled: true\n"
            "  legacy_manifest_assembly_enabled: true\n"
            "  internal_detail_tools_enabled: true\n"
            "  detail_tool_turn_list_threshold: 40\n"
            "  managed_context_window_tokens: 100000\n"
            "  compression_soft_threshold: 0.8\n"
            "  compression_hard_threshold: 0.95\n"
            "  compression_cache_defer_enabled: true\n"
            "  compression_cache_ttl_s: 120\n"
            "  replacement_no_savings_policy: allow_within_managed_window\n"
            "  memory_card_min_score: 0.42\n"
            "  memory_context_coverage_filter_enabled: false\n"
        )
        cfg = load_config(p)
        assert cfg.auto.allow_l2_summary is True
        assert cfg.auto.l2_timeout_s == 1.5
        assert cfg.auto.memory_retrieval_timeout_s == 0.5
        assert cfg.auto.memory_assembly_max_tokens == 2048
        assert cfg.auto.memory_recent_full_turns == 3
        assert cfg.auto.assembly_threshold == 0.55
        assert cfg.auto.replacement_assembly_enabled is True
        assert cfg.auto.legacy_manifest_assembly_enabled is True
        assert cfg.auto.internal_detail_tools_enabled is True
        assert cfg.auto.detail_tool_turn_list_threshold == 40
        assert cfg.auto.managed_context_window_tokens == 100000
        assert cfg.auto.compression_soft_threshold == 0.8
        assert cfg.auto.compression_hard_threshold == 0.95
        assert cfg.auto.compression_cache_defer_enabled is True
        assert cfg.auto.compression_cache_ttl_s == 120
        assert cfg.auto.replacement_no_savings_policy == "allow_within_managed_window"
        assert cfg.auto.memory_card_min_score == 0.42
        assert cfg.auto.memory_context_coverage_filter_enabled is False

    def test_load_logging_yaml(self, tmp_path) -> None:
        from ctxpress.config import load_config

        p = tmp_path / "cfg.yaml"
        p.write_text(
            "logging:\n"
            "  file_enabled: true\n"
            "  file_path: /tmp/ctxpress-test.log\n"
            "  file_max_bytes: 1024\n"
            "  file_backup_count: 2\n"
        )
        cfg = load_config(p)
        assert cfg.logging.file_enabled is True
        assert cfg.logging.file_path == "/tmp/ctxpress-test.log"
        assert cfg.logging.file_max_bytes == 1024
        assert cfg.logging.file_backup_count == 2
