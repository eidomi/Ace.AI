"""Model routing with task classification and fallback chains.

Routes tasks to optimal models based on task type, then provides
fallback chains when a provider is down. The router is stateless --
circuit breaker state is handled separately.

Models:
  - claude-3.5-haiku: fast tasks (autocomplete, summarize, translate)
  - claude-4-sonnet: standard tasks (chat, reasoning, vision, content)
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Provider(StrEnum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GOOGLE = "google"


class ModelTier(StrEnum):
    FAST = "fast"  # Low latency, low cost -- Haiku-class
    STANDARD = "standard"  # Balanced -- Sonnet-class
    PREMIUM = "premium"  # Max quality -- Opus-class (reserved for future)


@dataclass(frozen=True)
class ModelConfig:
    model_id: str
    provider: Provider
    tier: ModelTier
    max_tokens: int
    supports_vision: bool = False
    supports_streaming: bool = True


@dataclass(frozen=True)
class TaskClassification:
    task: str
    model_id: str
    provider: Provider
    tier: ModelTier
    max_tokens: int


# Model registry -- single source of truth for all model configurations
_MODELS: dict[str, ModelConfig] = {
    "claude-3.5-haiku": ModelConfig(
        model_id="claude-3-5-haiku-20241022",
        provider=Provider.ANTHROPIC,
        tier=ModelTier.FAST,
        max_tokens=4096,
    ),
    "claude-4-sonnet": ModelConfig(
        model_id="claude-sonnet-4-20250514",
        provider=Provider.ANTHROPIC,
        tier=ModelTier.STANDARD,
        max_tokens=8192,
        supports_vision=True,
    ),
    "gpt-4o-mini": ModelConfig(
        model_id="gpt-4o-mini",
        provider=Provider.OPENAI,
        tier=ModelTier.FAST,
        max_tokens=4096,
    ),
    "gpt-4o": ModelConfig(
        model_id="gpt-4o",
        provider=Provider.OPENAI,
        tier=ModelTier.STANDARD,
        max_tokens=8192,
        supports_vision=True,
    ),
    "gemini-2-flash": ModelConfig(
        model_id="gemini-2.0-flash",
        provider=Provider.GOOGLE,
        tier=ModelTier.FAST,
        max_tokens=4096,
    ),
}

# Task -> preferred model mapping
_TASK_ROUTING: dict[str, str] = {
    "autocomplete": "claude-3.5-haiku",
    "summarize": "claude-3.5-haiku",
    "translate": "claude-3.5-haiku",
    "chat": "claude-4-sonnet",
    "reasoning": "claude-4-sonnet",
    "analyze_image": "claude-4-sonnet",
    "content_create": "claude-4-sonnet",
    "scam_detect": "claude-4-sonnet",
}

# Fallback chains -- per provider, ordered by preference
_FALLBACK_CHAINS: dict[Provider, list[str]] = {
    Provider.ANTHROPIC: ["claude-4-sonnet", "claude-3.5-haiku"],
    Provider.OPENAI: ["gpt-4o", "gpt-4o-mini"],
    Provider.GOOGLE: ["gemini-2-flash"],
}


class ModelRouter:
    """Routes tasks to optimal models with fallback chain support.

    The router is stateless -- it classifies based on task type and message
    characteristics. Circuit breaker state is handled separately.
    """

    def classify(self, task: str, messages: list[dict]) -> TaskClassification:
        """Determine the optimal model for a given task and message set."""
        model_key = _TASK_ROUTING.get(task, "claude-4-sonnet")
        model = _MODELS[model_key]

        # Override: if messages contain image content, force vision model
        has_images = any(
            isinstance(m.get("content"), list)
            and any(c.get("type") == "image" for c in m["content"])
            for m in messages
        )
        if has_images and not model.supports_vision:
            model = _MODELS["claude-4-sonnet"]
            model_key = "claude-4-sonnet"

        return TaskClassification(
            task=task,
            model_id=model.model_id,
            provider=model.provider,
            tier=model.tier,
            max_tokens=model.max_tokens,
        )

    def get_fallback_chain(
        self, failed_provider: Provider, tier: ModelTier
    ) -> list[ModelConfig]:
        """Return ordered fallback models when the primary provider is down.

        Tries same-tier models from other providers first, then degrades tier.
        """
        fallbacks: list[ModelConfig] = []

        # Phase 1: Same tier, different providers
        for provider, chain in _FALLBACK_CHAINS.items():
            if provider == failed_provider:
                continue
            for model_key in chain:
                model = _MODELS[model_key]
                if model.tier == tier:
                    fallbacks.append(model)

        # Phase 2: Lower tier from any provider (something is better than nothing)
        if tier == ModelTier.STANDARD:
            for model_key, model in _MODELS.items():
                if model.tier == ModelTier.FAST and model not in fallbacks:
                    fallbacks.append(model)

        return fallbacks


__all__ = [
    "ModelConfig",
    "ModelRouter",
    "ModelTier",
    "Provider",
    "TaskClassification",
]
