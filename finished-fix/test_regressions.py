import threading
import unittest
from unittest.mock import patch

from models import ServiceError
from service import LoanService


class CreateGetTests(unittest.TestCase):
    def test_created_loan_is_retrieved_by_returned_id(self):
        service = LoanService({"b": 0, "l": 100})
        created = service.create("b", 60)
        fetched = service.get(created["id"])
        self.assertEqual(fetched, created)

    def test_failed_create_keeps_id_and_does_not_save_loan(self):
        service = LoanService({"b": 0, "l": 100})
        first = service.create("b", 60)
        saved_id = first["id"]
        with patch.object(service, "balance", side_effect=ServiceError(500, "boom")):
            with self.assertRaises(ServiceError):
                service.create("b", 40)
        next_loan = service.create("b", 30)
        self.assertEqual(next_loan["id"], saved_id + 1)
        self.assertEqual(service.get(next_loan["id"])["principal"], 30)


class ConstructorTests(unittest.TestCase):
    def test_empty_string_user_id_raises(self):
        with self.assertRaises(Exception):
            LoanService({"": 0, "l": 100})

    def test_negative_balance_raises(self):
        with self.assertRaises(Exception):
            LoanService({"b": -1, "l": 100})


class CreateValidationTests(unittest.TestCase):
    def test_create_with_missing_borrower_raises_user_not_found(self):
        service = LoanService({"b": 0, "l": 100})
        with self.assertRaises(ServiceError) as ctx:
            service.create("missing", 60)
        self.assertEqual(ctx.exception.code, "user_not_found")

    def test_create_with_zero_amount_raises(self):
        service = LoanService({"b": 0, "l": 100})
        with self.assertRaises(ServiceError) as ctx:
            service.create("b", 0)
        self.assertEqual(ctx.exception.code, "invalid_amount")

    def test_create_with_boolean_or_non_integer_amount_raises(self):
        service = LoanService({"b": 0, "l": 100})
        for amount in (True, False, 1.5):
            with self.subTest(amount=amount):
                with self.assertRaises(ServiceError) as ctx:
                    service.create("b", amount)
                self.assertEqual(ctx.exception.code, "invalid_amount")


class RepayValidationTests(unittest.TestCase):
    def test_repay_with_zero_amount_raises(self):
        service = LoanService({"b": 0, "l": 100})
        loan = service.create("b", 60)
        with self.assertRaises(ServiceError) as ctx:
            service.repay(loan["id"], "b", 0)
        self.assertEqual(ctx.exception.code, "invalid_amount")

    def test_repay_with_boolean_or_non_integer_amount_raises(self):
        service = LoanService({"b": 0, "l": 100})
        loan = service.create("b", 60)
        for amount in (True, False, 1.5):
            with self.subTest(amount=amount):
                with self.assertRaises(ServiceError) as ctx:
                    service.repay(loan["id"], "b", amount)
                self.assertEqual(ctx.exception.code, "invalid_amount")


class FundStateTests(unittest.TestCase):
    def test_fund_non_pending_loan_raises_invalid_state(self):
        service = LoanService({"b": 0, "l": 100, "l2": 100})
        loan = service.create("b", 60)
        service.fund(loan["id"], "l")
        with self.assertRaises(ServiceError) as ctx:
            service.fund(loan["id"], "l2")
        self.assertEqual(ctx.exception.code, "invalid_state")


class FundTests(unittest.TestCase):
    def test_fund_missing_loan_or_lender_raises(self):
        service = LoanService({"b": 0, "l": 100})
        loan = service.create("b", 60)
        with self.assertRaises(ServiceError) as ctx:
            service.fund(999, "l")
        self.assertEqual(ctx.exception.code, "loan_not_found")
        with self.assertRaises(ServiceError) as ctx:
            service.fund(loan["id"], "nobody")
        self.assertEqual(ctx.exception.code, "user_not_found")

    def test_fund_by_borrower_raises_invalid_state(self):
        service = LoanService({"b": 100, "l": 100})
        loan = service.create("b", 60)
        with self.assertRaises(ServiceError) as ctx:
            service.fund(loan["id"], "b")
        self.assertEqual(ctx.exception.code, "invalid_state")

    def test_fund_with_exact_balance_succeeds(self):
        service = LoanService({"b": 0, "l": 60})
        loan = service.create("b", 60)
        funded = service.fund(loan["id"], "l")
        self.assertEqual(funded["status"], "active")
        self.assertEqual(service.balance("l"), 0)
        self.assertEqual(service.balance("b"), 60)

    def test_successful_fund_updates_balances_and_loan_fields(self):
        service = LoanService({"b": 0, "l": 100})
        loan = service.create("b", 60)
        funded = service.fund(loan["id"], "l")
        self.assertEqual(funded["lender"], "l")
        self.assertEqual(funded["status"], "active")
        self.assertEqual(funded["outstanding"], 60)
        self.assertEqual(service.get(loan["id"]), funded)
        self.assertEqual(service.balance("l"), 40)
        self.assertEqual(service.balance("b"), 60)


class FundHappyPathTests(unittest.TestCase):
    def test_create_then_fund_moves_principal_and_sets_loan_fields(self):
        service = LoanService({"b": 0, "l": 100})
        loan = service.create("b", 60)
        funded = service.fund(loan["id"], "l")
        self.assertEqual(service.balance("l"), 40)
        self.assertEqual(service.balance("b"), 60)
        self.assertEqual(funded["lender"], "l")
        self.assertEqual(funded["status"], "active")
        self.assertEqual(funded["outstanding"], 60)


class RepayRuleTests(unittest.TestCase):
    def test_repay_by_non_borrower_raises_forbidden(self):
        service = LoanService({"b": 0, "l": 100})
        loan = service.create("b", 60)
        service.fund(loan["id"], "l")
        with self.assertRaises(ServiceError) as ctx:
            service.repay(loan["id"], "l", 10)
        self.assertEqual(ctx.exception.code, "forbidden")

    def test_repay_non_active_loan_or_above_outstanding_raises_invalid_state(self):
        service = LoanService({"b": 0, "l": 100})
        loan = service.create("b", 60)
        with self.assertRaises(ServiceError) as ctx:
            service.repay(loan["id"], "b", 10)
        self.assertEqual(ctx.exception.code, "invalid_state")

        service.fund(loan["id"], "l")
        with self.assertRaises(ServiceError) as ctx:
            service.repay(loan["id"], "b", 61)
        self.assertEqual(ctx.exception.code, "invalid_state")

    def test_repay_with_balance_below_payment_raises_insufficient_balance(self):
        service = LoanService({"b": 0, "c": 0, "l": 60})
        loan = service.create("b", 60)
        service.fund(loan["id"], "l")
        other = service.create("c", 50)
        service.fund(other["id"], "b")
        with self.assertRaises(ServiceError) as ctx:
            service.repay(loan["id"], "b", 30)
        self.assertEqual(ctx.exception.code, "insufficient_balance")


class RepayHappyPathTests(unittest.TestCase):
    def test_partial_repay_moves_money_and_keeps_loan_active(self):
        service = LoanService({"b": 20, "l": 100})
        loan = service.create("b", 20)
        service.fund(loan["id"], "l")
        self.assertEqual(service.balance("b"), 40)

        repaid = service.repay(loan["id"], "b", 10)

        self.assertEqual(service.balance("l"), 90)
        self.assertEqual(service.balance("b"), 30)
        self.assertEqual(repaid["outstanding"], 10)
        self.assertEqual(repaid["status"], "active")


def _active_loan():
    service = LoanService({"b": 0, "c": 0, "l": 100})
    loan = service.create("b", 60)
    service.fund(loan["id"], "l")
    return service, loan["id"]


def _pending_loan():
    service = LoanService({"b": 0, "l": 100})
    loan = service.create("b", 60)
    return service, loan["id"]


def _low_balance_loan():
    service, loan_id = _active_loan()
    other = service.create("c", 50)
    service.fund(other["id"], "b")
    return service, loan_id


class RepayFailureTests(unittest.TestCase):
    def test_failed_repay_leaves_loan_unchanged(self):
        cases = [
            ("invalid amount", _active_loan, lambda s, i: s.repay(i, "b", 0)),
            ("not borrower", _active_loan, lambda s, i: s.repay(i, "l", 10)),
            ("not active", _pending_loan, lambda s, i: s.repay(i, "b", 10)),
            ("above outstanding", _active_loan, lambda s, i: s.repay(i, "b", 61)),
            ("balance too low", _low_balance_loan, lambda s, i: s.repay(i, "b", 30)),
        ]
        for name, setup, call in cases:
            with self.subTest(name):
                service, loan_id = setup()
                snapshot = service.get(loan_id)
                try:
                    call(service, loan_id)
                except ServiceError:
                    pass
                else:
                    self.fail("repay did not raise")
                self.assertEqual(service.get(loan_id), snapshot)


class SnapshotTests(unittest.TestCase):
    def test_modifying_returned_loan_does_not_change_stored_loan(self):
        service = LoanService({"b": 0, "l": 100})
        created = service.create("b", 60)
        created["outstanding"] = 999
        created["status"] = "repaid"

        stored = service.get(created["id"])
        self.assertEqual(stored["outstanding"], 60)
        self.assertEqual(stored["status"], "pending")

        stored["outstanding"] = 1
        stored["status"] = "active"

        again = service.get(created["id"])
        self.assertEqual(again["outstanding"], 60)
        self.assertEqual(again["status"], "pending")


class ConcurrentFundTests(unittest.TestCase):
    def test_three_threads_funding_same_loan_only_one_succeeds(self):
        service = LoanService({"b": 0, "l1": 100, "l2": 100, "l3": 100})
        loan = service.create("b", 60)
        barrier = threading.Barrier(3)
        results = []
        results_lock = threading.Lock()

        def attempt(lender):
            barrier.wait()
            try:
                service.fund(loan["id"], lender)
                outcome = ("ok", None)
            except ServiceError as exc:
                outcome = ("error", (exc.status, exc.code))
            with results_lock:
                results.append(outcome)

        threads = [threading.Thread(target=attempt, args=(name,))
                   for name in ("l1", "l2", "l3")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        self.assertEqual(len(results), 3)
        successes = [r for r in results if r[0] == "ok"]
        failures = [r[1] for r in results if r[0] == "error"]
        self.assertEqual(len(successes), 1)
        self.assertEqual(failures, [(409, "invalid_state")] * 2)


class ConcurrentTransferTests(unittest.TestCase):
    def test_three_threads_transferring_keep_total_and_non_negative_balances(self):
        users = {"b1": 0, "b2": 0, "b3": 0, "l": 100}
        service = LoanService(users)
        loans = [service.create(b, 40) for b in ("b1", "b2", "b3")]
        total_before = sum(service.balance(u) for u in users)
        barrier = threading.Barrier(3)

        def attempt(loan_id):
            barrier.wait()
            try:
                service.fund(loan_id, "l")
            except ServiceError:
                pass

        threads = [threading.Thread(target=attempt, args=(loan["id"],))
                   for loan in loans]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        balances = [service.balance(u) for u in users]
        self.assertEqual(sum(balances), total_before)
        for balance in balances:
            self.assertGreaterEqual(balance, 0)


if __name__ == "__main__":
    unittest.main()
