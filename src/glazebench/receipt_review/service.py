"""Service entry points for the operations old-receipt review.

The desk calls :func:`review_pickups` (actor-checked in ``FiringDesk``);
the existing ``inspect`` verification entry delegates review-shaped
requests to :func:`run_review`.  All data comes from the temporal
publication frame plus any inline request collections, so publications,
cursor conflicts and rollbacks apply to this workflow exactly as they do
for substitution decisions.
"""
from ..domain import integer
from .adjudication import evaluate_case
from .contracts import ReviewCase

# Request keys that mark an inspect/review body as a reconciliation query.
REVIEW_INPUT_KEYS = (
    'receipts', 'old_receipts',
    'batch_stops', 'deactivations',
    'zone_checks', 'zone_verifications',
    'reinspections', 'reinspection_records',
    'policy',
)


def has_review_input(raw):
    return isinstance(raw, dict) and any(key in raw for key in REVIEW_INPUT_KEYS)


def run_review(raw, frame, now):
    """Build a :class:`ReviewCase` from request + frame and adjudicate it."""
    at = integer(raw.get('at', now), 'as-of review time') if isinstance(raw, dict) else now
    case = ReviewCase.from_request(raw, frame.data, at)
    release = frame.recipe_revision
    provenance = {
        'cursor': release.cursor,
        'generation': release.generation,
        'edition_digest': release.digest,
    }
    return evaluate_case(case, provenance)


def review_frame(frame, at, raw=None):
    """Convenience helper for callers that already hold a frame."""
    body = raw if isinstance(raw, dict) else {'at': at}
    return run_review(body, frame, at)


def review_pickups(raw, frame, now=None):
    """Module-level convenience: ``review_pickups(body, frame, clock_now)``."""
    if now is None:
        from time import time
        now = int(time())
    return run_review(raw, frame, now)


# Descriptive aliases for callers that prefer the workflow name.
review_receipts = run_review
reconcile_receipts = run_review
check_pickup_results = run_review
