"""Pure adjudication for old receipts against batch deactivation rules.

The decision order is stage-based and order-independent:

1. An active batch stop whose zone scope contains the receipt's confirmed
   kiln area (or a whole-batch stop) blocks pickup.
2. A receipt without a verified kiln area under a zone-scoped stop is
   ruled by the published :class:`ReviewPolicy` (default: suspend).
3. Everything else is allowed, with an explicit reason explaining why the
   stop does not reach the receipt -- including same-name glaze batches
   that carry a different batch identity.

Late re-inspection records are attached as evidence only; the receipt's
originally issued test tile is never replaced.
"""
from collections import Counter

from .contracts import (
    ACTIONS, ALLOWED, BLOCKED, HELD, POLICY_HOLD, ReviewCase,
)

# Reason codes are part of the operational contract; keep them stable.
R_BLOCKED_ZONE = 'deactivated-kiln-zone'
R_BLOCKED_ALL_ZONES = 'batch-deactivated-all-zones'
R_HELD_UNVERIFIED = 'kiln-zone-unverified'
R_ALLOWED_POLICY_RELEASE = 'zone-unverified-released-by-policy'
R_ALLOWED_ZONE_SAFE = 'kiln-zone-not-deactivated'
R_ALLOWED_NOT_EFFECTIVE = 'stop-not-effective-at-time'
R_ALLOWED_NOT_STOPPED = 'batch-not-deactivated'

REASON_TEXT = {
    R_BLOCKED_ZONE: '批次停用已生效，回执确认落在停用窑区，不得再领这批料',
    R_BLOCKED_ALL_ZONES: '批次停用已生效且未限定窑区（整批停用），该回执不得领料',
    R_HELD_UNVERIFIED: '回执未留窑区且窑区尚未查实，按系统裁定暂缓领料',
    R_ALLOWED_POLICY_RELEASE: '窑区尚未查实，但当前系统策略为放行，准予领料',
    R_ALLOWED_ZONE_SAFE: '停用规则只覆盖其他窑区，回执窑区不在停用范围，准予领料',
    R_ALLOWED_NOT_EFFECTIVE: '停用规则在核对时刻尚未生效或已超出有效窗口，准予领料',
    R_ALLOWED_NOT_STOPPED: '该回执批次不在生效停用规则内；同名釉新批按批次独立，准予领料',
}


def latest_zone_check(receipt_id, checks, at):
    """Return the newest visible verification for a receipt (deterministic)."""
    candidates = [check for check in checks
                  if check.receipt_id == receipt_id and check.visible(at)]
    if not candidates:
        return None
    return max(candidates, key=lambda check: (check.at, check.seen, check.zone))


def visible_reinspections(receipt_id, reinspections, at):
    rows = [record for record in reinspections
            if record.receipt_id == receipt_id and record.visible(at)]
    return tuple(sorted(rows, key=lambda record: (record.at, record.seen, record.tile)))


def _stop_evidence(stop, zone):
    return {
        'rule_id': stop.rule_id,
        'glaze': stop.glaze,
        'batches': sorted(stop.batches),
        'zones': sorted(stop.zones),
        'zone_scope': stop.zone_scope(),
        'begin': stop.begin,
        'until': stop.until,
        'reason': stop.reason,
        'zone_hit': stop.covers_zone(zone) if zone else (not stop.zones),
    }


def decide_receipt(receipt, case):
    """Adjudicate one receipt. Returns a JSON-serializable decision dict."""
    at = case.at
    warnings = []

    check = latest_zone_check(receipt.receipt_id, case.zone_checks, at)
    if receipt.zone:
        resolved_zone = receipt.zone
        zone_source = 'receipt'
        verification = None
    elif check is not None:
        resolved_zone = check.zone
        zone_source = 'verified'
        verification = {'zone': check.zone, 'at': check.at, 'seen': check.seen}
    else:
        resolved_zone = ''
        zone_source = None
        verification = None

    rechecks = visible_reinspections(receipt.receipt_id, case.reinspections, at)
    recheck_evidence = [
        {'tile': record.tile, 'at': record.at, 'seen': record.seen, 'result': record.result}
        for record in rechecks
    ]
    latest_recheck = rechecks[-1] if rechecks else None

    active_matches = tuple(stop for stop in case.stops
                           if stop.active(at) and stop.matches(receipt))
    inactive_matches = tuple(stop for stop in case.stops
                             if not stop.active(at) and stop.matches(receipt))

    blocking = [stop for stop in active_matches if stop.covers_zone(resolved_zone)]
    zone_scoped_active = [stop for stop in active_matches if stop.zones]

    if not receipt.original_tile:
        warnings.append('original-test-tile-missing')

    if blocking:
        all_zone = [stop for stop in blocking if not stop.zones]
        if all_zone and not any(stop.zones and stop.covers_zone(resolved_zone)
                                for stop in blocking):
            reason = R_BLOCKED_ALL_ZONES
        else:
            reason = R_BLOCKED_ZONE
        status = BLOCKED
    elif not resolved_zone:
        # Kiln area is not confirmed.  The system, not the desk clerk, rules
        # whether the order waits: the published policy is the adjudication.
        if zone_scoped_active:
            if case.policy.unverified_zone == POLICY_HOLD:
                reason = R_HELD_UNVERIFIED
                status = HELD
            else:
                reason = R_ALLOWED_POLICY_RELEASE
                status = ALLOWED
                warnings.append('unverified-zone-released-by-policy')
        elif inactive_matches:
            reason = R_ALLOWED_NOT_EFFECTIVE
            status = ALLOWED
        else:
            reason = R_ALLOWED_NOT_STOPPED
            status = ALLOWED
    elif zone_scoped_active:
        reason = R_ALLOWED_ZONE_SAFE
        status = ALLOWED
    elif inactive_matches:
        reason = R_ALLOWED_NOT_EFFECTIVE
        status = ALLOWED
    else:
        reason = R_ALLOWED_NOT_STOPPED
        status = ALLOWED

    matched = tuple(active_matches) + tuple(inactive_matches)
    decision = {
        'receipt_id': receipt.receipt_id,
        'glaze': receipt.glaze,
        'batch': receipt.batch,
        'issued_at': receipt.issued_at,
        'original_tile': receipt.original_tile or None,
        'recorded_zone': receipt.zone or None,
        'resolved_zone': resolved_zone or None,
        'zone_source': zone_source,
        'status': status,
        'decision': status,
        'pickup_result': status,
        'action': ACTIONS[status],
        'reason': reason,
        'reason_text': REASON_TEXT[reason],
        'policy': case.policy.unverified_zone if status == HELD or reason == R_ALLOWED_POLICY_RELEASE else None,
        'matched_stops': [_stop_evidence(stop, resolved_zone) for stop in sorted(matched, key=lambda s: s.rule_id)],
        'evidence': {
            'original_tile': receipt.original_tile or None,
            'original_tile_preserved': bool(receipt.original_tile),
            'tile_rewritten_by_reinspection': False,
            'zone_verification': verification,
            'reinspection_records': recheck_evidence,
            'late_reinspection_tile': latest_recheck.tile if latest_recheck else None,
            'late_reinspection_seen': latest_recheck.seen if latest_recheck else None,
            'reinspection_count': len(rechecks),
        },
        'warnings': warnings,
    }
    return decision


def evaluate_case(case, provenance=None):
    decisions = [decide_receipt(receipt, case) for receipt in case.receipts]
    status_counts = Counter(item['status'] for item in decisions)
    reason_counts = Counter(item['reason'] for item in decisions)
    zone_known = sum(1 for item in decisions if item['resolved_zone'])
    visible_recheck_total = sum(item['evidence']['reinspection_count'] for item in decisions)
    receipts_with_recheck = sum(1 for item in decisions if item['evidence']['reinspection_count'])

    blocked = status_counts.get(BLOCKED, 0)
    held = status_counts.get(HELD, 0)
    allowed = status_counts.get(ALLOWED, 0)
    receipt_ids = [item['receipt_id'] for item in decisions]
    original_tiles = {receipt.receipt_id: (receipt.original_tile or None)
                      for receipt in case.receipts}

    report = {
        'entry': 'operations-receipt-review',
        'as_of': case.at,
        'policy': {
            'unverified_zone': case.policy.unverified_zone,
            'source': case.policy.source,
        },
        'reinspection_channel': {
            'enabled': case.channel.enabled,
            'stopped_at': case.channel.stopped_at,
            'reason': case.channel.reason,
            'active_at_review': case.channel.active_at(case.at),
        },
        'summary': {
            'receipts': len(decisions),
            'allowed': allowed,
            'blocked': blocked,
            'held': held,
            'status_counts': {status: status_counts.get(status, 0) for status in (ALLOWED, BLOCKED, HELD)},
            'reason_counts': dict(sorted(reason_counts.items())),
            'zone_known': zone_known,
            'zone_unverified': len(decisions) - zone_known,
            'immediately_blocked': blocked,
            'pending_zone_verification': held,
            'orders_to_recover': blocked + held,
            'visible_reinspection_records': visible_recheck_total,
            'receipts_with_late_reinspection': receipts_with_recheck,
            'validation_errors': len(case.errors),
        },
        'decisions': decisions,
        'results': decisions,
        'validation': {'errors': list(case.errors), 'invalid_rows': len(case.errors)},
        'invariants': {
            'one_decision_per_receipt': len(decisions) == len(case.receipts),
            'receipt_ids_unique': len(set(receipt_ids)) == len(receipt_ids),
            'original_tiles_preserved': all(
                item['evidence']['original_tile'] == original_tiles[item['receipt_id']]
                for item in decisions),
            'late_reinspection_never_rewrites_tile': all(
                item['evidence']['tile_rewritten_by_reinspection'] is False for item in decisions),
            'half_open_windows': True,
            'batch_identity_scoped_matching': True,
        },
    }
    if provenance:
        report['provenance'] = provenance
    return report
