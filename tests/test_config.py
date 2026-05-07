"""Config model tests: mode/auto/hitl defaults and persistence gate."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ctxpress.config import (
    AutoConfig,
    Config,
    HitlConfig,
    HitlTriggerConfig,
    ModeConfig,
    ObserveConfig,
    PersistConfig,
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
            hold_timeout_seconds=120,
            ping_interval_seconds=15,
        )
        assert cfg.trigger.threshold == 0.75
        assert cfg.hold_timeout_seconds == 120
        assert cfg.ping_interval_seconds == 15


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
