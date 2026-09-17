"""Schema modules for services without an existing package for services without an existing package.

Each service owns its wire contract in ``schemas.py``; for groups whose
backing service package does not exist yet (personalization, knowledge-graph,
document-generator, search-notification, self-diagnostic) the schema module
is still the single source of the §3 contract and lives in its own package.
"""

from services.personalization.schemas import (
    InterestRequest,
    LocationRequest,
    NotificationRuleRequest,
)

__all__ = ["InterestRequest", "LocationRequest", "NotificationRuleRequest"]
