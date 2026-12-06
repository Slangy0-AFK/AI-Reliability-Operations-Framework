"""Shared, explicit error types."""


class FrameworkError(Exception):
    """Base class for framework errors."""


class ConfigurationError(FrameworkError):
    """Raised for invalid configuration."""


class IntegrityError(FrameworkError):
    """Raised when persisted data fails integrity verification."""


class PermissionDenied(FrameworkError):
    """Raised when a policy does not authorize an operation."""


class ApprovalRequired(PermissionDenied):
    """Raised when an operation requires human approval."""


class ValidationError(FrameworkError):
    """Raised when an input record fails validation."""


class TaskConflict(FrameworkError):
    """Raised when task ownership or dependencies conflict."""


class CircuitOpen(FrameworkError):
    """Raised when a circuit breaker is open."""
