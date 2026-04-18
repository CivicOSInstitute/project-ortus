"""
ORTUS Permit Module — Municipal Permitting for Home Improvements.

Pilot permit types:
  - Fence
  - Shed
  - Window replacement
  - Garage door replacement

Workflow: New → InReview → NeedsInfo → Approved/Denied → Closed

Architecture:
  - Data models: SQLAlchemy (SQLite pilot → PostgreSQL production)
  - API: FastAPI
  - Rules pre-check: IR pipeline integration
  - Workflow: State machine with explicit transitions
  - Human-in-the-loop: No silent auto-approval
"""

__version__ = "0.1.0"

from src.permits.models.permit import PermitApplication, PermitStatus, PermitType
from src.permits.workflow.engine import PermitWorkflow
from src.permits.api.routes import create_permit_router
