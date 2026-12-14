"""Typed errors raised by core services. Interfaces turn these into messages."""


class SentinelError(Exception):
    """Base class for every error Sentinel raises on purpose."""


class NotFoundError(SentinelError):
    """A project, task or record does not exist."""


class ConfigError(SentinelError):
    """Settings are missing or invalid; the message says how to fix them."""


class ProviderError(SentinelError):
    """A model provider failed (network, auth, rate limit or bad response)."""
