"""M7 old-receipt pickup reconciliation tests.

Covers the six business boundaries from the task brief:

* confirmed receipts in effective deactivated kiln zones are denied pickup;
* same-batch receipts with unknown kiln zone are ruled by the system policy;
* other kiln areas stay releasable so their kiln opening is not delayed;
* batch identity (not glaze name) scopes deactivation rules across updates;
* late re-inspection records never rewrite the original issued test tile;
* publication timing / updates / rollback behave like the rest of the ledger.
"""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from threading import Thread

from glazebench.api import credentials, server
from glazebench.cli import options as cli_options, execute as cli_execute
from glazebench.domain import FiringOperator, InputError, canonical
from glazebench.engine import FiringDesk
from glazebench.pickup_review import run_review as alias_run_review
from glazebench.receipt_review.contracts import (
    ALLOWED, BLOCKED, HELD, ReviewCase,
)
from glazebench.receipt_review.adjudication import evaluate_case
from tests.runtime_data import CaseData


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = json.loads((ROOT / 'sample_data' / 'pickup_review.json').read_text(encoding='utf-8'))


def body(**overrides):
    payload = deepcopy(SAMPLE)
    payload.update(overrides)
    return payload


class ReviewDeskCase(unittest.TestCase):
    NOW = 12000

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / 'review.sqlite'
        self.desk = FiringDesk(self.path, lambda: self.NOW)
        self.operator = FiringOperator('ops-desk', frozenset({'workshop'}), True)
        self.reader = FiringOperator('floor-reader', frozenset({'membership'}), False)

    def review(self, payload, actor=None):
        return self.desk.review_pickups(payload, actor or self.operator)

    def by_id(self, report):
        return {item['receipt_id']: item for item in report['decisions']}


class TestAdjudicationRules(ReviewDeskCase):
    def test_sample_scenario_matches_every_business_outcome(self):
        report = self.review(body())
        decisions = self.by_id(report)
        self.assertEqual(report['summary']['receipts'], 7)
        # Rule: confirmed in an effective deactivated zone -> no pickup.
        self.assertEqual(decisions['RC-2601']['status'], BLOCKED)
        self.assertEqual(decisions['RC-2601']['action'], 'deny-pickup')
        self.assertEqual(decisions['RC-2601']['reason'], 'deactivated-kiln-zone')
        # Verified later into a stopped zone also blocks.
        self.assertEqual(decisions['RC-2604']['status'], BLOCKED)
        self.assertEqual(decisions['RC-2604']['zone_source'], 'verified')
        self.assertEqual(decisions['RC-2604']['resolved_zone'], 'kiln-b')
        # Other kiln areas must not be delayed by the suspension.
        self.assertEqual(decisions['RC-2602']['status'], ALLOWED)
        self.assertEqual(decisions['RC-2602']['reason'], 'kiln-zone-not-deactivated')
        self.assertEqual(decisions['RC-2605']['status'], ALLOWED)
        # Unverified zone under a zone-scoped stop -> system default hold.
        self.assertEqual(decisions['RC-2603']['status'], HELD)
        self.assertEqual(decisions['RC-2603']['reason'], 'kiln-zone-unverified')
        self.assertIsNone(decisions['RC-2603']['resolved_zone'])
        # Same-name glaze NEW batch is isolated by batch identity.
        self.assertEqual(decisions['RC-2606']['status'], ALLOWED)
        self.assertEqual(decisions['RC-2606']['batch'], 'MW-02')
        self.assertEqual(decisions['RC-2606']['reason'], 'batch-not-deactivated')
        summary = report['summary']
        self.assertEqual((summary['allowed'], summary['blocked'], summary['held']), (3, 3, 1))
        self.assertEqual(summary['orders_to_recover'], 4)
        self.assertTrue(all(report['invariants'].values()))
        canonical(report)  # wire format must be strict-JSON serializable

    def test_unverified_zone_policy_release_is_a_system_ruling(self):
        released = self.review(body(policy={'unverified_zone': 'release'}))
        decision = self.by_id(released)['RC-2603']
        self.assertEqual(decision['status'], ALLOWED)
        self.assertEqual(decision['reason'], 'zone-unverified-released-by-policy')
        self.assertEqual(released['policy'], {'unverified_zone': 'release', 'source': 'request'})
        self.assertEqual(released['summary']['held'], 0)
        self.assertEqual(released['summary']['allowed'], 4)

    def test_unknown_policy_value_is_rejected(self):
        with self.assertRaisesRegex(InputError, 'unknown unverified-zone policy'):
            self.review(body(policy={'unverified_zone': 'if-maybe'}))

    def test_policy_comes_from_published_config_and_request_wins(self):
        patch = {
            'config': {'pickup_review': {'unverified_zone': 'release'}},
            'receipts': SAMPLE['receipts'],
            'batch_stops': SAMPLE['batch_stops'],
            'zone_checks': SAMPLE['zone_checks'],
            'reinspections': SAMPLE['reinspections'],
        }
        self.desk.publish({'expected_cursor': 0, 'effective': 1000, 'patch': patch})
        from_config = self.review({'at': self.NOW})
        self.assertEqual(from_config['policy']['source'], 'config')
        self.assertEqual(self.by_id(from_config)['RC-2603']['status'], ALLOWED)
        overridden = self.review({'at': self.NOW, 'policy': 'hold'})
        self.assertEqual(overridden['policy']['source'], 'request')
        self.assertEqual(self.by_id(overridden)['RC-2603']['status'], HELD)

    def test_half_open_stop_window(self):
        payload = body(receipts=[{
            'id': 'R-WIN', 'glaze': 'g', 'batch': 'BW', 'zone': 'kiln-a',
            'issued_at': 1, 'tile_ref': 'T-1'}],
            batch_stops=[{
                'id': 'S-WIN', 'batch': 'BW', 'zones': ['kiln-a'],
                'begin': 10000, 'until': 20000}])
        before = self.by_id(self.review({**payload, 'at': 9999}))['R-WIN']
        at_begin = self.by_id(self.review({**payload, 'at': 10000}))['R-WIN']
        at_end = self.by_id(self.review({**payload, 'at': 20000}))['R-WIN']
        self.assertEqual(before['status'], ALLOWED)
        self.assertEqual(before['reason'], 'stop-not-effective-at-time')
        self.assertEqual(at_begin['status'], BLOCKED)  # begin inclusive
        self.assertEqual(at_end['status'], ALLOWED)      # until exclusive

    def test_whole_batch_stop_blocks_even_without_zone(self):
        payload = body(receipts=[{
            'id': 'R-ALL', 'glaze': 'g', 'batch': 'BALL', 'zone': '',
            'issued_at': 1, 'tile_ref': 'T-1'}],
            batch_stops=[{'id': 'S-ALL', 'batch': 'BALL', 'zones': [],
                          'begin': 10000, 'until': 20000}])
        decision = self.by_id(self.review(payload))['R-ALL']
        self.assertEqual(decision['status'], BLOCKED)
        self.assertEqual(decision['reason'], 'batch-deactivated-all-zones')

    def test_same_name_new_batch_survives_rule_update(self):
        old = {'id': 'R-OLD', 'glaze': '月白釉', 'batch': 'MW-01',
               'zone': 'kiln-a', 'issued_at': 9000, 'tile_ref': 'T-OLD'}
        new = {'id': 'R-NEW', 'glaze': '月白釉', 'batch': 'MW-02',
               'zone': 'kiln-a', 'issued_at': 11000, 'tile_ref': 'T-NEW'}
        stop_v1 = {'id': 'STOP', 'glaze': '月白釉', 'batch': 'MW-01',
                   'zones': ['kiln-a'], 'begin': 10000, 'until': 20000}
        report = self.review(body(receipts=[old, new], batch_stops=[stop_v1]))
        decisions = self.by_id(report)
        self.assertEqual(decisions['R-OLD']['status'], BLOCKED)
        self.assertEqual(decisions['R-NEW']['status'], ALLOWED)
        self.assertEqual(decisions['R-NEW']['reason'], 'batch-not-deactivated')
        # A name-scoped rule (no batch) is the only case that matches by name;
        # batch-scoped rules never cross batch identity.
        name_rule = {'id': 'NAME-ONLY', 'glaze': '月白釉', 'zones': ['kiln-a'],
                     'begin': 10000, 'until': 20000}
        name_report = self.review(body(receipts=[old, new], batch_stops=[name_rule]))
        self.assertEqual(self.by_id(name_report)['R-NEW']['status'], BLOCKED)

    def test_late_reinspection_never_rewrites_original_tile(self):
        receipt = {'id': 'R-TILE', 'glaze': 'g', 'batch': 'B1', 'zone': 'kiln-a',
                   'issued_at': 9000, 'tile_ref': 'S-ORIGINAL'}
        recheck = {'receipt': 'R-TILE', 'tile': 'RX-LATE-NEW',
                   'at': 11600, 'seen': 11800, 'result': 'different chip'}
        report = self.review(body(receipts=[receipt], batch_stops=[
            {'id': 'S1', 'batch': 'B1', 'zones': ['kiln-a'], 'begin': 10000, 'until': 20000}],
            reinspections=[recheck]))
        decision = self.by_id(report)['R-TILE']
        self.assertEqual(decision['evidence']['original_tile'], 'S-ORIGINAL')
        self.assertEqual(decision['original_tile'], 'S-ORIGINAL')
        self.assertEqual(decision['evidence']['late_reinspection_tile'], 'RX-LATE-NEW')
        self.assertTrue(decision['evidence']['original_tile_preserved'])
        self.assertFalse(decision['evidence']['tile_rewritten_by_reinspection'])
        # The frozen receipt object itself is untouched by the annotation.
        case = ReviewCase.from_request(body(receipts=[receipt], reinspections=[recheck]),
                                       {}, self.NOW)
        self.assertEqual(case.receipts[0].original_tile, 'S-ORIGINAL')

    def test_not_yet_arrived_reinspection_is_invisible(self):
        recheck = {'receipt': 'RC-2603', 'tile': 'RX-FUTURE', 'at': 12800, 'seen': 13000}
        report = self.review(body(reinspections=[recheck]))
        decision = self.by_id(report)['RC-2603']
        self.assertEqual(decision['evidence']['reinspection_count'], 0)
        self.assertIsNone(decision['evidence']['late_reinspection_tile'])

    def test_reader_identity_is_denied(self):
        with self.assertRaisesRegex(InputError, 'operator role'):
            self.review(body(), self.reader)

    def test_malformed_row_is_reported_not_fatal(self):
        payload = body(receipts=[
            {'id': 'R-OK', 'batch': 'B1', 'zone': 'kiln-a', 'tile_ref': 'T'},
            {'glaze': 'missing id and batch'},
        ])
        report = self.review(payload)
        self.assertEqual(report['summary']['receipts'], 1)
        self.assertEqual(report['summary']['validation_errors'], 1)
        self.assertTrue(report['validation']['errors'][0].startswith('receipt row 2'))

    def test_alias_module_shares_implementation(self):
        case = ReviewCase.from_request(body(), {}, self.NOW)
        via_package = evaluate_case(case)
        via_alias = alias_run_review(body(), self.desk.store.frame(self.NOW)[0], self.NOW)
        self.assertEqual(via_alias['summary'], via_package['summary'])


class TestReviewPublicationLedger(ReviewDeskCase):
    def publish_review_state(self, **patch_overrides):
        patch = {
            'receipts': SAMPLE['receipts'],
            'batch_stops': SAMPLE['batch_stops'],
            'zone_checks': SAMPLE['zone_checks'],
            'reinspections': SAMPLE['reinspections'],
        }
        patch.update(patch_overrides)
        return self.desk.publish({'expected_cursor': 0, 'effective': 10000, 'patch': patch})

    def test_frame_published_collections_drive_review(self):
        self.publish_review_state()
        report = self.review({'at': self.NOW})
        self.assertEqual(report['provenance']['cursor'], 1)
        self.assertEqual(report['summary']['blocked'], 3)
        self.assertEqual(report['summary']['held'], 1)

    def test_publication_not_visible_before_its_activation(self):
        self.publish_review_state()
        early = self.review({'at': 9000})
        self.assertEqual(early['provenance']['cursor'], 0)
        self.assertEqual(early['summary']['receipts'], 0)
        self.assertEqual(early['decisions'], [])

    def test_rule_update_and_rollback_replay(self):
        old_a = {'id': 'R-OLD-A', 'glaze': '月白釉', 'batch': 'MW-01',
                 'zone': 'kiln-a', 'issued_at': 9000, 'tile_ref': 'T1'}
        zone_b = {'id': 'R-OLD-B', 'glaze': '月白釉', 'batch': 'MW-01',
                  'zone': 'kiln-b', 'issued_at': 9000, 'tile_ref': 'T2'}
        new_batch = {'id': 'R-NEW', 'glaze': '月白釉', 'batch': 'MW-02',
                     'zone': 'kiln-a', 'issued_at': 11000, 'tile_ref': 'T3'}
        stop_v1 = {'id': 'STOP-1', 'batch': 'MW-01', 'zones': ['kiln-a'],
                   'begin': 10000, 'until': 20000}
        first = self.desk.publish({'expected_cursor': 0, 'effective': 10000,
                                   'patch': {'batch_stops': [stop_v1]}})
        self.assertEqual(first['cursor'], 1)
        inline = {'at': self.NOW, 'receipts': [old_a, zone_b, new_batch]}
        v1 = self.by_id(self.review(inline))
        self.assertEqual(v1['R-OLD-A']['status'], BLOCKED)
        self.assertEqual(v1['R-OLD-B']['status'], ALLOWED)  # zone b not stopped yet
        self.assertEqual(v1['R-NEW']['status'], ALLOWED)
        # Rule update widens the stopped zones; the new same-name batch stays free.
        stop_v2 = dict(stop_v1, zones=['kiln-a', 'kiln-b'], reason='updated rule')
        second = self.desk.publish({'expected_cursor': 1, 'effective': 11000,
                                    'patch': {'batch_stops': [stop_v2]}})
        self.assertEqual(second['cursor'], 2)
        v2 = self.by_id(self.review(inline))
        self.assertEqual(v2['R-OLD-A']['status'], BLOCKED)
        self.assertEqual(v2['R-OLD-B']['status'], BLOCKED)
        self.assertEqual(v2['R-NEW']['status'], ALLOWED)
        # Rollback replays the old rule snapshot.
        restored = self.desk.rollback({'expected_cursor': 2, 'effective': self.NOW,
                                       'generation': first['generation']})
        self.assertEqual(restored['cursor'], 3)
        v3 = self.by_id(self.review(inline))
        self.assertEqual(v3['R-OLD-A']['status'], BLOCKED)
        self.assertEqual(v3['R-OLD-B']['status'], ALLOWED)
        self.assertEqual(v3['R-NEW']['status'], ALLOWED)
        self.assertEqual([item['operation'] for item in self.desk.store.timeline()],
                         ['restore', 'publish', 'publish'])

    def test_review_is_available_through_existing_inspect_entry(self):
        report = self.desk.diagnostics(body(), self.operator)
        self.assertIn('receipt_review', report)
        self.assertEqual(report['receipt_review']['summary']['orders_to_recover'], 4)
        # Ordinary substitution inspect requests keep their original shape.
        ordinary = self.desk.diagnostics(
            {'text': '青瓷', 'context': {'zone': 'shared-kiln'}, 'limit': 3}, self.operator)
        self.assertIn('intake', ordinary)
        self.assertIn('gate', ordinary)

    def test_inspect_entry_still_requires_operator(self):
        with self.assertRaisesRegex(InputError, 'operator role'):
            self.desk.diagnostics(body(), self.reader)


class TestReviewHttp(CaseData):
    def start_review_server(self):
        instance = server(self.desk, credentials({}, self.demo), '127.0.0.1', 0)
        worker = Thread(target=instance.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        worker.start()
        self.addCleanup(instance.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(instance.shutdown)
        return instance

    def post_review(self, service, route, payload, key='field-demo-local'):
        from urllib.error import HTTPError
        from urllib.request import Request, build_opener, ProxyHandler
        content = json.dumps(payload).encode()
        target = Request(f'http://127.0.0.1:{service.server_port}{route}', data=content,
                         headers={'Content-Type': 'application/json',
                                  'Authorization': f'Bearer {key}'})
        opener = build_opener(ProxyHandler({}))
        try:
            response = opener.open(target, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    def test_http_review_route_auth_and_payload(self):
        service = self.start_review_server()
        from urllib.request import urlopen
        with urlopen(f'http://127.0.0.1:{service.server_port}/routes', timeout=5) as response:
            route_doc = json.load(response)
        self.assertIn('/receipt-review', route_doc['POST'])
        self.assertIn('/pickup-review', route_doc['POST'])
        status, doc = self.post_review(service, '/receipt-review', SAMPLE)
        self.assertEqual(status, 200)
        self.assertEqual(doc['entry'], 'operations-receipt-review')
        self.assertEqual(doc['summary']['blocked'], 3)
        self.assertEqual(doc['summary']['held'], 1)
        status_reader, reader_doc = self.post_review(
            service, '/receipt-review', SAMPLE, key='field-reader-local')
        self.assertEqual(status_reader, 403)
        self.assertIn('operator', reader_doc['error'])
        status_bad, _ = self.post_review(service, '/pickup-review', SAMPLE, key='wrong-token')
        self.assertEqual(status_bad, 401)


class TestReviewCli(unittest.TestCase):
    def test_cli_review_and_reconcile_commands(self):
        sample = ROOT / 'sample_data' / 'pickup_review.json'
        with TemporaryDirectory() as scratch:
            db = Path(scratch) / 'cli.sqlite'
            args = cli_options().parse_args(['--db', str(db), 'review', str(sample)])
            result = cli_execute(args)
            self.assertEqual(result['summary']['receipts'], 7)
            self.assertEqual(result['summary']['orders_to_recover'], 4)
            args_alias = cli_options().parse_args(['--db', str(db), 'reconcile', str(sample)])
            alias_result = cli_execute(args_alias)
            self.assertEqual(alias_result['entry'], 'operations-receipt-review')
