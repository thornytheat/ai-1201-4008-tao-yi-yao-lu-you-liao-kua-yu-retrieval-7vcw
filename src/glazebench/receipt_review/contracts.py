"""Contracts for old-receipt pickup reconciliation.

The workflow answers one operations question: after the tile-trial
re-inspection channel is retired, which material-pickup results do old
receipts carry once batch deactivation rules and kiln-zone facts are
applied?

All timestamps are integer Unix seconds and every window is half-open
``[begin, until)``, matching :mod:`glazebench.firing_match.contracts`.
"""
from dataclasses import dataclass, field

from ..domain import InputError, integer, rows, wording


# Canonical decision vocabulary.  ``status`` is the adjudication result;
# ``action`` is the physical warehouse/kiln-desk action it implies.
ALLOWED = 'pickup-allowed'
BLOCKED = 'pickup-blocked'
HELD = 'pickup-held'
STATUSES = (ALLOWED, BLOCKED, HELD)

ACTIONS = {
    ALLOWED: 'allow-pickup',
    BLOCKED: 'deny-pickup',
    HELD: 'suspend-pickup',
}

# System adjudication for receipts whose kiln zone was never verified.
POLICY_HOLD = 'hold'
POLICY_RELEASE = 'release'
POLICIES = (POLICY_HOLD, POLICY_RELEASE)

# Publication / request collection keys, with tolerated import aliases.
COLLECTION_ALIASES = {
    'receipts': ('receipts', 'old_receipts', 'receipts_to_review'),
    'batch_stops': ('batch_stops', 'deactivations', 'batch_deactivations', 'stops'),
    'zone_checks': ('zone_checks', 'zone_verifications', 'kiln_zone_checks', 'zone_facts'),
    'reinspections': ('reinspections', 'reinspection_records', 'rechecks', 're_checks'),
}

RECEIPT_ID_KEYS = ('receipt_id', 'receipt', 'receipt_no', 'order_id', 'id')
GLAZE_NAME_KEYS = ('glaze', 'glaze_name', 'glaze_label', 'label', 'name', 'glaze_title')
BATCH_KEYS = ('batch', 'batch_id', 'lot', 'lot_id', 'batch_no')
ZONE_KEYS = ('zone', 'kiln_zone', 'kiln_area', 'area', 'kiln')
ISSUED_AT_KEYS = ('issued_at', 'signed_at', 'issued', 'created_at', 'at')
ORIGINAL_TILE_KEYS = ('tile_ref', 'original_tile', 'issued_tile', 'trial_tile',
                      'sample_tile', 'test_tile', 'tile')

STOP_ID_KEYS = ('id', 'rule_id', 'stop_id', 'deactivation_id')
STOP_BATCH_KEYS = ('batch', 'batch_id', 'lot', 'lot_id')
STOP_BATCH_LIST_KEYS = ('batches', 'batch_ids', 'lots', 'batch_list')
STOP_ZONE_KEYS = ('zones', 'kiln_zones', 'stopped_zones', 'areas', 'zone_list')
STOP_ZONE_SCALAR_KEYS = ('zone', 'kiln_zone', 'area')
STOP_BEGIN_KEYS = ('begin', 'effective', 'effective_at', 'start', 'activated_at')
STOP_UNTIL_KEYS = ('until', 'end', 'expires', 'expiry')

CHECK_RECEIPT_KEYS = ('receipt_id', 'receipt', 'receipt_no', 'order_id')
CHECK_ZONE_KEYS = ('zone', 'kiln_zone', 'kiln_area', 'area')
CHECK_AT_KEYS = ('at', 'checked_at', 'verified_at', 'recorded_at', 'fact_at')
CHECK_SEEN_KEYS = ('seen', 'received', 'received_at', 'arrived_at', 'ingested_at')

RECHECK_RECEIPT_KEYS = ('receipt_id', 'receipt', 'receipt_no', 'order_id')
RECHECK_TILE_KEYS = ('tile_ref', 'tile', 'recheck_tile', 'new_tile', 'inspection_tile')
RECHECK_AT_KEYS = ('at', 'inspected_at', 'checked_at', 'recorded_at')
RECHECK_SEEN_KEYS = ('seen', 'received', 'received_at', 'arrived_at')


def pick(row, keys, default=None):
    """Return the first present, non-``None`` value for ``keys``."""
    for key in keys:
        if key in row and row[key] is not None:
            return row[key]
    return default


def text_value(value, label, default=''):
    """Coerce short identifier/zone text; integers are accepted as ids."""
    if value is None:
        return default
    if isinstance(value, str):
        return wording(value, label, 200)
    if type(value) is int:
        return str(value)
    raise InputError(f'{label}: expected text')


def zone_set(value, label):
    if value is None or value == '':
        return frozenset()
    if isinstance(value, str):
        return frozenset({wording(value, label, 64)}) - {''}
    found = set()
    for item in rows(value, label, 64):
        found.add(wording(item, label, 64))
    return frozenset(found) - {''}


@dataclass(frozen=True)
class OldReceipt:
    """A receipt originally signed for a glaze batch and its issued test tile."""

    receipt_id: str
    glaze: str
    batch: str
    zone: str
    issued_at: int
    original_tile: str
    raw: dict = field(default_factory=dict, compare=False)

    @classmethod
    def parse(cls, raw):
        row = object_row(raw, 'old receipt')
        receipt_id = text_value(pick(row, RECEIPT_ID_KEYS), 'receipt id')
        if not receipt_id:
            raise InputError('old receipt requires an id')
        glaze = text_value(pick(row, GLAZE_NAME_KEYS), 'glaze name')
        batch = text_value(pick(row, BATCH_KEYS), 'batch id')
        if not batch:
            raise InputError(f'receipt {receipt_id}: batch id required')
        zone = text_value(pick(row, ZONE_KEYS, ''), 'kiln zone', '')
        issued_at = integer(pick(row, ISSUED_AT_KEYS, 0), 'receipt issued at', 0)
        original_tile = text_value(pick(row, ORIGINAL_TILE_KEYS, ''), 'original test tile', '')
        return cls(receipt_id, glaze, batch, zone, issued_at, original_tile, dict(row))


@dataclass(frozen=True)
class BatchStop:
    """A batch deactivation rule.

    Matching identity is the material batch (``batches``/``batch``); the
    glaze name is descriptive only, so a new batch of a same-named glaze can
    never be swept in by an old batch stop.  An empty ``zones`` set means
    the whole batch is stopped in every kiln area.
    """

    rule_id: str
    glaze: str
    batches: frozenset[str]
    zones: frozenset[str]
    begin: int
    until: int
    reason: str
    raw: dict = field(default_factory=dict, compare=False)

    @classmethod
    def parse(cls, raw):
        row = object_row(raw, 'batch stop')
        rule_id = text_value(pick(row, STOP_ID_KEYS), 'stop id')
        if not rule_id:
            raise InputError('batch stop requires an id')
        glaze = text_value(pick(row, GLAZE_NAME_KEYS, ''), 'glaze name', '')
        batches = zone_set(pick(row, STOP_BATCH_LIST_KEYS), 'stop batches')
        single = text_value(pick(row, STOP_BATCH_KEYS, ''), 'stop batch', '')
        if single:
            batches = batches | {single}
        if not batches and not glaze:
            raise InputError(f'batch stop {rule_id}: batch or glaze scope required')
        zones = zone_set(pick(row, STOP_ZONE_KEYS), 'stopped zones')
        scalar_zone = text_value(pick(row, STOP_ZONE_SCALAR_KEYS, ''), 'stopped zone', '')
        if scalar_zone:
            zones = zones | {scalar_zone}
        begin = integer(pick(row, STOP_BEGIN_KEYS, 0), 'stop begin', 0)
        until = integer(pick(row, STOP_UNTIL_KEYS, 2 ** 52), 'stop until', 0)
        if begin >= until:
            raise InputError(f'batch stop {rule_id}: invalid effective window')
        reason = text_value(pick(row, ('reason', 'note'), 'batch deactivation'),
                             'stop reason', 'batch deactivated')
        return cls(rule_id, glaze, frozenset(batches), frozenset(zones), begin, until,
                   reason, dict(row))

    def active(self, at):
        return self.begin <= at < self.until

    def matches(self, receipt):
        """Batch identity wins; a glaze-only rule is an explicit name scope."""
        if self.batches:
            return receipt.batch in self.batches
        return bool(self.glaze) and receipt.glaze == self.glaze

    def covers_zone(self, zone):
        # Empty zone scope is the established half-open convention from
        # firing_match: no zone restriction means every zone is covered.
        return not self.zones or zone in self.zones

    def zone_scope(self):
        return 'all-kiln-zones' if not self.zones else 'specified-zones'


@dataclass(frozen=True)
class ZoneCheck:
    """A later verification establishing the kiln area of one receipt."""

    receipt_id: str
    zone: str
    at: int
    seen: int

    @classmethod
    def parse(cls, raw):
        row = object_row(raw, 'zone check')
        receipt_id = text_value(pick(row, CHECK_RECEIPT_KEYS), 'zone check receipt')
        zone = text_value(pick(row, CHECK_ZONE_KEYS), 'verified zone')
        if not receipt_id or not zone:
            raise InputError('zone check requires receipt id and zone')
        at = integer(pick(row, CHECK_AT_KEYS, 0), 'zone check time', 0)
        seen = integer(pick(row, CHECK_SEEN_KEYS, at), 'zone check arrival', 0)
        return cls(receipt_id, zone, at, seen)

    def visible(self, at):
        # Arrival-time clipping: a fact that has not arrived by the review
        # instant cannot participate in the decision.
        return self.seen <= at


@dataclass(frozen=True)
class Reinspection:
    """A late tile re-inspection record.

    Such records are append-only annotations.  They never replace the
    ``original_tile`` signed onto the old receipt.
    """

    receipt_id: str
    tile: str
    at: int
    seen: int
    result: str

    @classmethod
    def parse(cls, raw):
        row = object_row(raw, 'reinspection record')
        receipt_id = text_value(pick(row, RECHECK_RECEIPT_KEYS), 'reinspection receipt')
        tile = text_value(pick(row, RECHECK_TILE_KEYS), 'reinspection tile')
        if not receipt_id or not tile:
            raise InputError('reinspection requires receipt id and tile')
        at = integer(pick(row, RECHECK_AT_KEYS, 0), 'reinspection time', 0)
        seen = integer(pick(row, RECHECK_SEEN_KEYS, at), 'reinspection arrival', 0)
        result = text_value(pick(row, ('result', 'verdict', 'outcome'), ''),
                            'reinspection result', '')
        return cls(receipt_id, tile, at, seen, result)

    def visible(self, at):
        return self.seen <= at


@dataclass(frozen=True)
class ReviewPolicy:
    """System adjudication policy for receipts with unverified kiln zone."""

    unverified_zone: str = POLICY_HOLD
    source: str = 'default'

    @classmethod
    def resolve(cls, raw, frame_config):
        body_policy = raw.get('policy') if isinstance(raw, dict) else None
        mode = None
        source = 'default'
        if isinstance(body_policy, str) and body_policy.strip():
            mode = body_policy.strip()
            source = 'request'
        elif isinstance(body_policy, dict):
            mode = body_policy.get('unverified_zone',
                                   body_policy.get('zone_policy',
                                                   body_policy.get('unverified_kiln_zone')))
            if isinstance(mode, str) and mode.strip():
                mode = mode.strip()
                source = 'request'
        if mode is None:
            section = frame_config.get('pickup_review') if isinstance(frame_config, dict) else None
            if isinstance(section, dict):
                mode = section.get('unverified_zone',
                                  section.get('zone_policy',
                                              section.get('unverified_kiln_zone')))
                if isinstance(mode, str) and mode.strip():
                    mode = mode.strip()
                    source = 'config'
        if mode is None:
            mode = POLICY_HOLD
        if mode not in POLICIES:
            raise InputError(f'unknown unverified-zone policy: {mode!r}')
        return cls(mode, source)


@dataclass(frozen=True)
class ReviewChannel:
    """State of the tile-trial re-inspection channel at the review instant."""

    enabled: bool
    stopped_at: int | None
    reason: str

    @classmethod
    def resolve(cls, raw, frame_config, at):
        source = None
        candidate = raw.get('reinspection') if isinstance(raw, dict) else None
        if isinstance(candidate, dict):
            source = candidate
        elif isinstance(raw, dict) and isinstance(raw.get('reinspection_stop'), dict):
            source = raw['reinspection_stop']
        if source is None and isinstance(frame_config, dict):
            section = frame_config.get('trial_recheck')
            if not isinstance(section, dict):
                section = frame_config.get('reinspection')
            if isinstance(section, dict):
                source = section
        if source is None:
            return cls(True, None, '')
        enabled = source.get('enabled', True)
        if not isinstance(enabled, bool):
            raise InputError('reinspection channel enabled must be boolean')
        stopped_raw = pick(source, ('stopped_at', 'effective', 'stopped'), None)
        stopped_at = integer(stopped_raw, 'reinspection stopped at', 0) if stopped_raw is not None else None
        reason = text_value(source.get('reason', ''), 'reinspection stop reason', '')
        return cls(enabled, stopped_at, reason)

    def active_at(self, at):
        if not self.enabled:
            return False
        if self.stopped_at is None:
            return True
        return at < self.stopped_at


@dataclass(frozen=True)
class ReviewCase:
    at: int
    receipts: tuple[OldReceipt, ...]
    stops: tuple[BatchStop, ...]
    zone_checks: tuple[ZoneCheck, ...]
    reinspections: tuple[Reinspection, ...]
    policy: ReviewPolicy
    channel: ReviewChannel
    errors: tuple[str, ...] = ()

    @classmethod
    def from_request(cls, raw, frame_data, now):
        object_row(raw, 'review request')
        at = integer(raw.get('at', now), 'as-of review time')
        frame_data = frame_data if isinstance(frame_data, dict) else {}
        errors = []

        receipts, receipt_errors = parse_rows(
            collection_rows(raw, frame_data, 'receipts'), OldReceipt.parse, 'receipt')
        stops, stop_errors = parse_rows(
            collection_rows(raw, frame_data, 'batch_stops'), BatchStop.parse, 'batch stop')
        checks, check_errors = parse_rows(
            collection_rows(raw, frame_data, 'zone_checks'), ZoneCheck.parse, 'zone check')
        rechecks, recheck_errors = parse_rows(
            collection_rows(raw, frame_data, 'reinspections'), Reinspection.parse, 'reinspection')
        errors = tuple(receipt_errors + stop_errors + check_errors + recheck_errors)
        seen_ids = {}
        for receipt in receipts:
            seen_ids[receipt.receipt_id] = seen_ids.get(receipt.receipt_id, 0) + 1
        errors += tuple(f'receipt duplicate id: {receipt_id}'
                         for receipt_id in sorted(seen_ids) if seen_ids[receipt_id] > 1)

        policy = ReviewPolicy.resolve(raw, frame_data.get('config', {}))
        channel = ReviewChannel.resolve(raw, frame_data.get('config', {}), at)
        return cls(at, receipts, stops, checks, rechecks, policy, channel, errors)


def object_row(value, label):
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise InputError(f'{label}: expected object')
    return value


def collection_rows(raw, frame_data, canonical):
    """Resolve a collection from the request body first, else the frame."""
    aliases = COLLECTION_ALIASES[canonical]
    for key in aliases:
        if key in raw and raw[key] is not None:
            return rows(raw[key], key, 2000)
    for key in aliases:
        if key in frame_data and frame_data[key] is not None:
            return rows(frame_data[key], key, 2000)
    return []


def parse_rows(values, parser, label):
    items = []
    errors = []
    for index, row in enumerate(values, 1):
        try:
            items.append(parser(row))
        except InputError as error:
            errors.append(f'{label} row {index}: {error}')
    return tuple(items), errors
