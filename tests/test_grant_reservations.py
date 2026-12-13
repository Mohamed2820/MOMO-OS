"""A grant use is reserved for a step, not spent by asking for it."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from intelligence.runtime.momo_runtime import CapabilityGrant, Risk, ToolRequest
from intelligence.runtime.persistent_permission_broker import PersistentPermissionBroker


class GrantReservationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "permissions.sqlite3"
        self.broker = PersistentPermissionBroker(self.database)
        self.now = datetime.now(timezone.utc)
        self.request = ToolRequest("agent:secretary", "calendar.read", "calendar:primary", Risk.R1)
        self.grant = CapabilityGrant(
            subject=self.request.subject,
            action=self.request.action,
            resource=self.request.resource,
            risk=self.request.risk,
            expires_at=self.now + timedelta(minutes=5),
            max_uses=1,
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def uses(self) -> int:
        import sqlite3

        with sqlite3.connect(str(self.database)) as connection:
            row = connection.execute(
                "SELECT uses FROM capability_grants WHERE grant_id = ?", (self.grant.grant_id,)
            ).fetchone()
        return row[0]

    def test_a_reservation_takes_one_use_and_records_the_grant(self) -> None:
        self.broker.add_grant(self.grant)
        decision = self.broker.reserve(self.request, "res-1", now=self.now)
        self.assertTrue(decision.allowed, decision.reason)
        self.assertEqual(decision.grant_id, self.grant.grant_id)
        self.assertEqual(self.uses(), 1)
        reservation = self.broker.reservation("res-1")
        self.assertEqual(reservation["state"], "reserved")

    def test_the_same_reservation_never_spends_a_second_use(self) -> None:
        self.broker.add_grant(self.grant)
        first = self.broker.reserve(self.request, "res-1", now=self.now)
        second = self.broker.reserve(self.request, "res-1", now=self.now)
        self.assertTrue(first.allowed)
        self.assertTrue(second.allowed)
        self.assertEqual(second.grant_id, first.grant_id)
        self.assertEqual(self.uses(), 1)

    def test_release_hands_the_use_back(self) -> None:
        self.broker.add_grant(self.grant)
        self.assertTrue(self.broker.reserve(self.request, "res-1", now=self.now).allowed)
        self.assertTrue(self.broker.release("res-1"))
        self.assertEqual(self.uses(), 0)
        self.assertEqual(self.broker.reservation("res-1")["state"], "released")

    def test_a_released_reservation_can_be_armed_again(self) -> None:
        self.broker.add_grant(self.grant)
        self.broker.reserve(self.request, "res-1", now=self.now)
        self.broker.release("res-1")
        self.assertEqual(self.uses(), 0)
        again = self.broker.reserve(self.request, "res-1", now=self.now)
        self.assertTrue(again.allowed, again.reason)
        self.assertEqual(self.uses(), 1)
        self.assertEqual(self.broker.reservation("res-1")["state"], "reserved")

    def test_commit_ends_the_reservation_and_blocks_reuse(self) -> None:
        self.broker.add_grant(self.grant)
        self.broker.reserve(self.request, "res-1", now=self.now)
        self.assertTrue(self.broker.commit("res-1"))
        self.assertTrue(self.broker.commit("res-1"))
        self.assertEqual(self.broker.reservation("res-1")["state"], "committed")
        self.assertFalse(self.broker.release("res-1"))
        again = self.broker.reserve(self.request, "res-1", now=self.now)
        self.assertFalse(again.allowed)
        self.assertEqual(again.reason, "Reservation was already committed")

    def test_an_expired_reservation_returns_the_use_and_refuses(self) -> None:
        self.broker.add_grant(self.grant)
        self.assertTrue(
            self.broker.reserve(self.request, "res-1", ttl_seconds=30, now=self.now).allowed
        )
        late = self.now + timedelta(minutes=1)
        decision = self.broker.reserve(self.request, "res-1", now=late)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "Reservation expired before the step started")
        self.assertEqual(self.uses(), 0)

    def test_one_reservation_identifier_cannot_serve_another_request(self) -> None:
        self.broker.add_grant(self.grant)
        self.broker.reserve(self.request, "res-1", now=self.now)
        other = ToolRequest("agent:secretary", "calendar.write", "calendar:primary", Risk.R1)
        decision = self.broker.reserve(other, "res-1", now=self.now)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "Reservation identifier is bound to another request")

    def test_no_grant_means_no_reservation_row(self) -> None:
        decision = self.broker.reserve(self.request, "res-1", now=self.now)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "No active matching capability grant")
        self.assertIsNone(self.broker.reservation("res-1"))
        self.assertEqual(self.broker.open_reservations(now=self.now), [])

    def test_open_reservations_lists_only_live_ones(self) -> None:
        self.broker.add_grant(self.grant)
        self.broker.reserve(self.request, "res-1", now=self.now)
        self.assertEqual([item["reservation_id"] for item in self.broker.open_reservations(self.now)],
                         ["res-1"])
        self.assertEqual(
            self.broker.open_reservations(self.now + timedelta(hours=1)), []
        )

    def test_plain_authorize_still_consumes_a_use(self) -> None:
        self.broker.add_grant(self.grant)
        self.assertTrue(self.broker.authorize(self.request, now=self.now).allowed)
        self.assertEqual(self.uses(), 1)
        self.assertFalse(self.broker.authorize(self.request, now=self.now).allowed)

    def test_a_reservation_needs_an_identifier(self) -> None:
        self.broker.add_grant(self.grant)
        with self.assertRaises(ValueError):
            self.broker.reserve(self.request, "   ", now=self.now)


if __name__ == "__main__":
    unittest.main()
