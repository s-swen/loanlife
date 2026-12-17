import threading
import unittest
from unittest.mock import patch

from models import ServiceError
from service import LoanService


def make_active_loan(*, borrower_balance=0, lender_balance=100, principal=60):
    service = LoanService({"borrower": borrower_balance, "lender": lender_balance})
    loan = service.create("borrower", principal)
    service.fund(loan["id"], "lender")
    return service, loan["id"]


def capture_state(service, users, loan_ids):
    """Capture every externally relevant value used by failure-atomicity tests."""
    return (
        {user: service.balance(user) for user in users},
        {loan_id: service.get(loan_id) for loan_id in loan_ids},
        service._next_id,
    )


class ConstructorAndBalanceTests(unittest.TestCase):
    def test_constructor_rejects_empty_or_non_string_user_ids(self):
        for user in ("", 1, None):
            with self.subTest(user=user):
                with self.assertRaises(ValueError):
                    LoanService({user: 0})

    def test_constructor_rejects_negative_non_integer_and_boolean_balances(self):
        for amount in (-1, 1.5, True, False, "10"):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError):
                    LoanService({"user": amount})

    def test_zero_initial_balance_is_valid(self):
        service = LoanService({"borrower": 0})
        self.assertEqual(service.balance("borrower"), 0)

    def test_constructor_copies_input_balances(self):
        initial = {"borrower": 10, "lender": 100}
        service = LoanService(initial)
        initial["borrower"] = 999
        initial["new_user"] = 50
        self.assertEqual(service.balance("borrower"), 10)
        with self.assertRaises(ServiceError) as ctx:
            service.balance("new_user")
        self.assertEqual((ctx.exception.status, ctx.exception.code), (404, "user_not_found"))

    def test_unknown_balance_owner_raises_user_not_found(self):
        service = LoanService({"borrower": 0})
        with self.assertRaises(ServiceError) as ctx:
            service.balance("missing")
        self.assertEqual((ctx.exception.status, ctx.exception.code), (404, "user_not_found"))


class CreateAndGetTests(unittest.TestCase):
    def test_create_returns_exact_pending_shape_without_moving_money(self):
        service = LoanService({"borrower": 5, "lender": 100})
        created = service.create("borrower", 60)
        self.assertEqual(
            created,
            {
                "id": 1,
                "borrower": "borrower",
                "lender": None,
                "principal": 60,
                "outstanding": 60,
                "status": "pending",
            },
        )
        self.assertEqual(service.balance("borrower"), 5)
        self.assertEqual(service.balance("lender"), 100)

    def test_created_loan_is_retrieved_by_returned_id(self):
        service = LoanService({"borrower": 0, "lender": 100})
        created = service.create("borrower", 60)
        self.assertEqual(service.get(created["id"]), created)

    def test_create_and_get_results_are_detached_snapshots(self):
        service = LoanService({"borrower": 0})
        created = service.create("borrower", 10)
        created["principal"] = 999
        created["status"] = "repaid"

        fetched = service.get(1)
        self.assertEqual((fetched["principal"], fetched["status"]), (10, "pending"))
        fetched["outstanding"] = 0
        self.assertEqual(service.get(1)["outstanding"], 10)

    def test_ids_increase_only_after_successful_creation(self):
        service = LoanService({"borrower": 0})
        first = service.create("borrower", 10)
        for amount in (0, -1, True, 1.5):
            with self.subTest(amount=amount):
                with self.assertRaises(ServiceError):
                    service.create("borrower", amount)
        with self.assertRaises(ServiceError) as ctx:
            service.create("missing", 10)
        self.assertEqual(ctx.exception.code, "user_not_found")
        second = service.create("borrower", 20)
        self.assertEqual((first["id"], second["id"]), (1, 2))
        with self.assertRaises(ServiceError) as ctx:
            service.get(3)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (404, "loan_not_found"))

    def test_create_validates_amount_before_borrower_lookup(self):
        service = LoanService({"borrower": 0})
        with self.assertRaises(ServiceError) as ctx:
            service.create("missing", True)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (400, "invalid_amount"))

    def test_failed_create_does_not_consume_id_or_save_a_loan(self):
        service = LoanService({"borrower": 0})
        first = service.create("borrower", 10)
        with patch.object(service, "balance", side_effect=ServiceError(500, "probe")):
            with self.assertRaises(ServiceError):
                service.create("borrower", 20)
        second = service.create("borrower", 30)
        self.assertEqual(second["id"], first["id"] + 1)
        self.assertEqual(service.get(second["id"])["principal"], 30)


class FundingTests(unittest.TestCase):
    def test_fund_checks_loan_and_lender_existence_before_state(self):
        service = LoanService({"borrower": 0, "lender": 100})
        loan = service.create("borrower", 60)
        service.fund(loan["id"], "lender")

        with self.assertRaises(ServiceError) as ctx:
            service.fund(999, "missing")
        self.assertEqual((ctx.exception.status, ctx.exception.code), (404, "loan_not_found"))

        with self.assertRaises(ServiceError) as ctx:
            service.fund(loan["id"], "missing")
        self.assertEqual((ctx.exception.status, ctx.exception.code), (404, "user_not_found"))

    def test_fund_rejects_non_pending_loan_before_balance_check(self):
        service = LoanService({"borrower": 0, "lender": 100, "second_lender": 0})
        loan = service.create("borrower", 60)
        service.fund(loan["id"], "lender")
        with self.assertRaises(ServiceError) as ctx:
            service.fund(loan["id"], "second_lender")
        self.assertEqual((ctx.exception.status, ctx.exception.code), (409, "invalid_state"))

    def test_borrower_cannot_fund_own_loan(self):
        service = LoanService({"borrower": 100, "lender": 100})
        loan = service.create("borrower", 60)
        with self.assertRaises(ServiceError) as ctx:
            service.fund(loan["id"], "borrower")
        self.assertEqual((ctx.exception.status, ctx.exception.code), (409, "invalid_state"))

    def test_funding_with_exact_balance_succeeds(self):
        service = LoanService({"borrower": 0, "lender": 60})
        loan = service.create("borrower", 60)
        funded = service.fund(loan["id"], "lender")
        self.assertEqual(service.balance("lender"), 0)
        self.assertEqual(service.balance("borrower"), 60)
        self.assertEqual(funded["status"], "active")

    def test_funding_with_more_than_enough_balance_succeeds(self):
        service = LoanService({"borrower": 0, "lender": 100})
        loan = service.create("borrower", 60)
        service.fund(loan["id"], "lender")
        self.assertEqual((service.balance("lender"), service.balance("borrower")), (40, 60))

    def test_insufficient_funding_is_failure_atomic(self):
        service = LoanService({"borrower": 0, "lender": 59})
        loan = service.create("borrower", 60)
        before = capture_state(service, ("borrower", "lender"), (loan["id"],))
        with self.assertRaises(ServiceError) as ctx:
            service.fund(loan["id"], "lender")
        self.assertEqual((ctx.exception.status, ctx.exception.code), (409, "insufficient_balance"))
        self.assertEqual(capture_state(service, ("borrower", "lender"), (loan["id"],)), before)

    def test_rejected_funding_paths_preserve_all_state(self):
        scenarios = (
            ("self funding", {"borrower": 100, "lender": 100}, "borrower"),
            ("insufficient funds", {"borrower": 0, "lender": 59}, "lender"),
        )
        for name, balances, lender in scenarios:
            with self.subTest(name=name):
                service = LoanService(balances)
                loan = service.create("borrower", 60)
                before = capture_state(service, balances, (loan["id"],))
                with self.assertRaises(ServiceError):
                    service.fund(loan["id"], lender)
                self.assertEqual(capture_state(service, balances, (loan["id"],)), before)

        service = LoanService({"borrower": 0, "lender": 100, "other": 100})
        loan = service.create("borrower", 60)
        service.fund(loan["id"], "lender")
        before = capture_state(service, ("borrower", "lender", "other"), (loan["id"],))
        with self.assertRaises(ServiceError):
            service.fund(loan["id"], "other")
        self.assertEqual(
            capture_state(service, ("borrower", "lender", "other"), (loan["id"],)),
            before,
        )

    def test_successful_funding_transfers_principal_and_updates_loan(self):
        service = LoanService({"borrower": 0, "lender": 100})
        loan = service.create("borrower", 60)
        funded = service.fund(loan["id"], "lender")
        self.assertEqual(funded, service.get(loan["id"]))
        self.assertEqual(
            (funded["lender"], funded["principal"], funded["outstanding"], funded["status"]),
            ("lender", 60, 60, "active"),
        )
        self.assertEqual((service.balance("lender"), service.balance("borrower")), (40, 60))

    def test_funding_result_is_a_detached_snapshot(self):
        service = LoanService({"borrower": 0, "lender": 100})
        loan = service.create("borrower", 60)
        funded = service.fund(loan["id"], "lender")
        funded["status"] = "repaid"
        funded["outstanding"] = 0
        self.assertEqual(service.get(loan["id"])["status"], "active")
        self.assertEqual(service.get(loan["id"])["outstanding"], 60)


class RepaymentTests(unittest.TestCase):
    def test_repay_validates_amount_before_loan_lookup(self):
        service = LoanService({"borrower": 0})
        with self.assertRaises(ServiceError) as ctx:
            service.repay(999, "borrower", True)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (400, "invalid_amount"))

    def test_repay_rejects_invalid_amounts(self):
        service, loan_id = make_active_loan()
        for amount in (0, -1, True, False, 1.5, "10"):
            with self.subTest(amount=amount):
                with self.assertRaises(ServiceError) as ctx:
                    service.repay(loan_id, "borrower", amount)
                self.assertEqual((ctx.exception.status, ctx.exception.code), (400, "invalid_amount"))

    def test_repay_missing_loan_raises_loan_not_found(self):
        service = LoanService({"borrower": 0})
        with self.assertRaises(ServiceError) as ctx:
            service.repay(999, "borrower", 10)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (404, "loan_not_found"))

    def test_only_borrower_can_repay(self):
        service, loan_id = make_active_loan()
        with self.assertRaises(ServiceError) as ctx:
            service.repay(loan_id, "lender", 10)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (403, "forbidden"))

    def test_repayment_requires_active_loan_and_cannot_overpay(self):
        service = LoanService({"borrower": 0, "lender": 100})
        pending = service.create("borrower", 60)
        with self.assertRaises(ServiceError) as ctx:
            service.repay(pending["id"], "borrower", 10)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (409, "invalid_state"))

        service.fund(pending["id"], "lender")
        with self.assertRaises(ServiceError) as ctx:
            service.repay(pending["id"], "borrower", 61)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (409, "invalid_state"))

    def test_insufficient_borrower_balance_is_failure_atomic(self):
        service = LoanService({"borrower": 0, "other_borrower": 0, "lender": 100})
        loan = service.create("borrower", 60)
        service.fund(loan["id"], "lender")
        other = service.create("other_borrower", 50)
        service.fund(other["id"], "borrower")
        users = ("borrower", "other_borrower", "lender")
        before = capture_state(service, users, (loan["id"], other["id"]))

        with self.assertRaises(ServiceError) as ctx:
            service.repay(loan["id"], "borrower", 30)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (409, "insufficient_balance"))
        self.assertEqual(capture_state(service, users, (loan["id"], other["id"])), before)

    def test_partial_repayment_transfers_money_and_keeps_loan_active(self):
        service, loan_id = make_active_loan(borrower_balance=20, principal=20)
        repaid = service.repay(loan_id, "borrower", 10)
        self.assertEqual(repaid["outstanding"], 10)
        self.assertEqual(repaid["status"], "active")
        self.assertEqual((service.balance("borrower"), service.balance("lender")), (30, 90))

    def test_full_repayment_closes_loan_and_restores_lender_funds(self):
        service, loan_id = make_active_loan()
        repaid = service.repay(loan_id, "borrower", 60)
        self.assertEqual((repaid["outstanding"], repaid["status"]), (0, "repaid"))
        self.assertEqual((service.balance("borrower"), service.balance("lender")), (0, 100))

    def test_repayment_result_is_a_detached_snapshot(self):
        service, loan_id = make_active_loan()
        repaid = service.repay(loan_id, "borrower", 10)
        repaid["outstanding"] = 999
        repaid["status"] = "repaid"
        stored = service.get(loan_id)
        self.assertEqual((stored["outstanding"], stored["status"]), (50, "active"))

    def test_failed_repayments_preserve_all_state_and_id_allocation(self):
        cases = (
            ("invalid amount", lambda s, i: s.repay(i, "borrower", 0)),
            ("wrong borrower", lambda s, i: s.repay(i, "lender", 10)),
            ("overpayment", lambda s, i: s.repay(i, "borrower", 61)),
        )
        for name, operation in cases:
            with self.subTest(name=name):
                service, loan_id = make_active_loan()
                before = capture_state(service, ("borrower", "lender"), (loan_id,))
                with self.assertRaises(ServiceError):
                    operation(service, loan_id)
                self.assertEqual(
                    capture_state(service, ("borrower", "lender"), (loan_id,)),
                    before,
                )
                next_loan = service.create("borrower", 5)
                self.assertEqual(next_loan["id"], loan_id + 1)


class IsolationAndConcurrencyTests(unittest.TestCase):
    def test_service_instances_have_independent_state(self):
        first = LoanService({"borrower": 0, "lender": 100})
        second = LoanService({"borrower": 0, "lender": 100})
        loan = first.create("borrower", 60)
        first.fund(loan["id"], "lender")
        self.assertEqual(first.balance("borrower"), 60)
        self.assertEqual(second.balance("borrower"), 0)
        with self.assertRaises(ServiceError):
            second.get(loan["id"])

    def test_concurrent_funding_allows_exactly_one_success(self):
        service = LoanService({"borrower": 0, "lender_a": 100, "lender_b": 100, "lender_c": 100})
        loan = service.create("borrower", 60)
        barrier = threading.Barrier(3)
        outcomes = []
        outcomes_lock = threading.Lock()

        def attempt(lender):
            barrier.wait()
            try:
                service.fund(loan["id"], lender)
                outcome = ("success", None)
            except ServiceError as exc:
                outcome = ("error", (exc.status, exc.code))
            with outcomes_lock:
                outcomes.append(outcome)

        threads = [
            threading.Thread(target=attempt, args=(lender,))
            for lender in ("lender_a", "lender_b", "lender_c")
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive(), "funding worker did not finish")

        self.assertEqual(len(outcomes), 3)
        self.assertEqual(sum(result[0] == "success" for result in outcomes), 1)
        self.assertEqual(
            [result[1] for result in outcomes if result[0] == "error"],
            [(409, "invalid_state"), (409, "invalid_state")],
        )
        balances = [service.balance(user) for user in ("borrower", "lender_a", "lender_b", "lender_c")]
        self.assertEqual(sum(balances), 300)
        self.assertTrue(all(balance >= 0 for balance in balances))

    def test_concurrent_partial_repayments_cannot_overpay_or_lose_money(self):
        service, loan_id = make_active_loan()
        barrier = threading.Barrier(3)
        outcomes = []
        outcomes_lock = threading.Lock()

        def attempt():
            barrier.wait()
            try:
                service.repay(loan_id, "borrower", 30)
                outcome = ("success", None)
            except ServiceError as exc:
                outcome = ("error", (exc.status, exc.code))
            with outcomes_lock:
                outcomes.append(outcome)

        threads = [threading.Thread(target=attempt) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive(), "repayment worker did not finish")

        self.assertEqual(len(outcomes), 3)
        self.assertEqual(sum(result[0] == "success" for result in outcomes), 2)
        self.assertEqual(
            [result[1] for result in outcomes if result[0] == "error"],
            [(409, "invalid_state")],
        )
        loan = service.get(loan_id)
        self.assertEqual((loan["outstanding"], loan["status"]), (0, "repaid"))
        self.assertEqual((service.balance("borrower"), service.balance("lender")), (0, 100))
        self.assertEqual(service.balance("borrower") + service.balance("lender"), 100)


if __name__ == "__main__":
    unittest.main()
