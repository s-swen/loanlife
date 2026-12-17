from copy import deepcopy
from threading import RLock

from models import ServiceError


class LoanService:
    def __init__(self, balances: dict[str, int]):
        """Validate and copy the initial nonnegative integer-cent balances."""
        for user, amount in balances.items():
            if not isinstance(user, str) or not user:
                raise ValueError("user id must be a nonempty string")
            if type(amount) is not int or amount < 0:
                raise ValueError("balance must be a nonnegative integer")

        self._balances = dict(balances)
        self._loans: dict[int, dict] = {}
        self._next_id = 1
        # UPDATE: RLock keeps each read-check-write operation atomic; nested
        # public calls (get/balance) may safely acquire the same instance lock.
        self._lock = RLock()

    def balance(self, user: str) -> int:
        """Return one user's balance, or user_not_found for an unknown ID."""
        with self._lock:
            if user not in self._balances:
                raise ServiceError(404, "user_not_found")
            # UPDATE: integers are immutable, so returning the value is already safe.
            return self._balances[user]

    def create(self, borrower: str, amount: int) -> dict:
        """Create a pending loan without moving money or consuming failed IDs."""
        with self._lock:
            if type(amount) is not int or amount <= 0:
                raise ServiceError(400, "invalid_amount")
            self.balance(borrower)

            loan_id = self._next_id
            loan = {
                "id": loan_id,
                "borrower": borrower,
                "lender": None,
                "principal": amount,
                "outstanding": amount,
                "status": "pending",
            }
            self._loans[loan_id] = loan
            self._next_id += 1
            return deepcopy(loan)

    def get(self, loan_id: int) -> dict:
        """Return a detached loan snapshot, or loan_not_found."""
        with self._lock:
            if loan_id not in self._loans:
                raise ServiceError(404, "loan_not_found")
            return deepcopy(self._loans[loan_id])

    def fund(self, loan_id: int, lender: str) -> dict:
        """Atomically validate and transfer the full principal for a pending loan."""
        with self._lock:
            loan = self.get(loan_id)

            # UPDATE: preserve the required validation order: existence, state,
            # self-funding, then available funds.
            if lender not in self._balances:
                raise ServiceError(404, "user_not_found")
            if loan["status"] != "pending" or lender == loan["borrower"]:
                raise ServiceError(409, "invalid_state")

            principal = loan["principal"]
            if self._balances[lender] < principal:
                raise ServiceError(409, "insufficient_balance")

            # No state changes occur until every validation has passed.
            self._balances[lender] -= principal
            self._balances[loan["borrower"]] += principal
            loan["lender"] = lender
            loan["status"] = "active"
            self._loans[loan_id] = loan
            return deepcopy(loan)

    def repay(self, loan_id: int, borrower: str, amount: int) -> dict:
        """Atomically repay principal, closing the loan when outstanding reaches zero."""
        with self._lock:
            # The order here is part of the public error contract.
            if type(amount) is not int or amount <= 0:
                raise ServiceError(400, "invalid_amount")

            loan = self.get(loan_id)
            if loan["borrower"] != borrower:
                raise ServiceError(403, "forbidden")
            if loan["status"] != "active" or amount > loan["outstanding"]:
                raise ServiceError(409, "invalid_state")
            if self.balance(borrower) < amount:
                raise ServiceError(409, "insufficient_balance")

            # UPDATE: validate first, then perform both balance writes and the
            # loan update under the same lock so failures cannot partially apply.
            self._balances[borrower] -= amount
            self._balances[loan["lender"]] += amount
            loan["outstanding"] -= amount
            if loan["outstanding"] == 0:
                loan["status"] = "repaid"

            self._loans[loan_id] = loan
            return deepcopy(loan)
