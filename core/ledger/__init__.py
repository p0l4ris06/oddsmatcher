"""SQLite ORM layer for the Bankroll Ledger."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional


@dataclass
class Account:
    id: int
    provider_name: str
    provider_type: str
    account_name: str
    currency: str
    cleared_balance: float
    pending_exposure: float
    updated_at: datetime


@dataclass
class Transaction:
    id: int
    account_id: int
    txn_type: str
    amount: float
    balance_after: float
    reference_id: Optional[str]
    description: Optional[str]
    created_at: datetime


@dataclass
class Bet:
    id: int
    opportunity_id: str
    event_name: str
    selection_name: str
    sport_key: Optional[str]
    start_time: Optional[datetime]
    bookmaker_account_id: int
    bookmaker_name: str
    back_odds: float
    back_stake: float
    back_bet_id: Optional[str]
    back_status: str
    exchange_account_id: int
    exchange_name: str
    lay_odds: float
    lay_stake: float
    liability: float
    lay_bet_id: Optional[str]
    lay_status: str
    mode: str
    rating_percentage: float
    commission: float
    projected_profit: float
    placed_at: datetime
    settled_at: Optional[datetime]
    settled_profit: Optional[float]


@dataclass
class LedgerEntry:
    id: int
    account_id: int
    bet_id: Optional[int]
    txn_id: Optional[int]
    entry_type: str
    amount: float
    running_balance: float
    running_exposure: float
    description: Optional[str]
    created_at: datetime


class LedgerDB:
    """SQLite database connection with WAL mode and connection pooling."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self._local = threading.local()
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """Get a thread-local connection with WAL mode enabled."""
        if not hasattr(self._local, "conn") or self._local.conn is None:
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            self._local.conn = conn
        return self._local.conn

    @contextmanager
    def transaction(self):
        """Context manager for atomic transactions."""
        conn = self._get_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def _init_db(self) -> None:
        """Initialize the database with schema."""
        schema_path = Path(__file__).parent / "schema.sql"
        if schema_path.exists():
            with open(schema_path) as f:
                schema_sql = f.read()
        else:
            raise FileNotFoundError(f"Schema file not found at {schema_path}")

        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(schema_sql)
        conn.commit()
        conn.close()

    def migrate(self) -> None:
        """Run any pending migrations. Currently just ensures schema exists."""
        self._init_db()

    # Account methods
    def create_account(
        self,
        provider_name: str,
        provider_type: str,
        account_name: str,
        currency: str = "GBP",
        cleared_balance: float = 0.0,
        pending_exposure: float = 0.0,
    ) -> Account:
        """Create a new account."""
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO accounts (provider_name, provider_type, account_name, currency, cleared_balance, pending_exposure)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (provider_name, provider_type, account_name, currency, cleared_balance, pending_exposure),
            )
            account_id = cursor.lastrowid
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            return self._row_to_account(row)

    def get_account(self, account_id: int) -> Optional[Account]:
        """Get an account by ID."""
        conn = self._get_connection()
        row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return self._row_to_account(row) if row else None

    def get_account_by_provider(self, provider_name: str, account_name: str) -> Optional[Account]:
        """Get an account by provider and account name."""
        conn = self._get_connection()
        row = conn.execute(
            "SELECT * FROM accounts WHERE provider_name = ? AND account_name = ?",
            (provider_name, account_name),
        ).fetchone()
        return self._row_to_account(row) if row else None

    def list_accounts(self) -> list[Account]:
        """List all accounts."""
        conn = self._get_connection()
        rows = conn.execute("SELECT * FROM accounts ORDER BY id").fetchall()
        return [self._row_to_account(row) for row in rows]

    def update_account_balance(self, account_id: int, cleared_balance: float, pending_exposure: float) -> None:
        """Update account balances atomically."""
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE accounts SET cleared_balance = ?, pending_exposure = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (cleared_balance, pending_exposure, account_id),
            )

    # Transaction methods
    def add_transaction(
        self,
        account_id: int,
        txn_type: str,
        amount: float,
        balance_after: float,
        reference_id: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Transaction:
        """Add a transaction record."""
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO transactions (account_id, txn_type, amount, balance_after, reference_id, description)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (account_id, txn_type, amount, balance_after, reference_id, description),
            )
            txn_id = cursor.lastrowid
            row = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()
            return self._row_to_transaction(row)

    def get_transactions(self, account_id: int, limit: int = 100) -> list[Transaction]:
        """Get recent transactions for an account."""
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT * FROM transactions WHERE account_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
            (account_id, limit),
        ).fetchall()
        return [self._row_to_transaction(row) for row in rows]

    # Bet methods
    def create_bet(self, bet: Bet) -> Bet:
        """Create a new bet record."""
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO bets (
                    opportunity_id, event_name, selection_name, sport_key, start_time,
                    bookmaker_account_id, bookmaker_name, back_odds, back_stake, back_bet_id, back_status,
                    exchange_account_id, exchange_name, lay_odds, lay_stake, liability, lay_bet_id, lay_status,
                    mode, rating_percentage, commission, projected_profit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bet.opportunity_id,
                    bet.event_name,
                    bet.selection_name,
                    bet.sport_key,
                    bet.start_time.isoformat() if bet.start_time else None,
                    bet.bookmaker_account_id,
                    bet.bookmaker_name,
                    bet.back_odds,
                    bet.back_stake,
                    bet.back_bet_id,
                    bet.back_status,
                    bet.exchange_account_id,
                    bet.exchange_name,
                    bet.lay_odds,
                    bet.lay_stake,
                    bet.liability,
                    bet.lay_bet_id,
                    bet.lay_status,
                    bet.mode,
                    bet.rating_percentage,
                    bet.commission,
                    bet.projected_profit,
                ),
            )
            bet_id = cursor.lastrowid
            row = conn.execute("SELECT * FROM bets WHERE id = ?", (bet_id,)).fetchone()
            return self._row_to_bet(row)

    def get_bet(self, bet_id: int) -> Optional[Bet]:
        """Get a bet by ID."""
        conn = self._get_connection()
        row = conn.execute("SELECT * FROM bets WHERE id = ?", (bet_id,)).fetchone()
        return self._row_to_bet(row) if row else None

    def get_bet_by_opportunity(self, opportunity_id: str) -> Optional[Bet]:
        """Get a bet by opportunity ID."""
        conn = self._get_connection()
        row = conn.execute("SELECT * FROM bets WHERE opportunity_id = ?", (opportunity_id,)).fetchone()
        return self._row_to_bet(row) if row else None

    def update_bet_status(self, bet_id: int, back_status: Optional[str] = None, lay_status: Optional[str] = None,
                          back_bet_id: Optional[str] = None, lay_bet_id: Optional[str] = None,
                          settled_at: Optional[datetime] = None, settled_profit: Optional[float] = None) -> None:
        """Update bet status fields."""
        updates = []
        params = []
        if back_status is not None:
            updates.append("back_status = ?")
            params.append(back_status)
        if lay_status is not None:
            updates.append("lay_status = ?")
            params.append(lay_status)
        if back_bet_id is not None:
            updates.append("back_bet_id = ?")
            params.append(back_bet_id)
        if lay_bet_id is not None:
            updates.append("lay_bet_id = ?")
            params.append(lay_bet_id)
        if settled_at is not None:
            updates.append("settled_at = ?")
            params.append(settled_at.isoformat())
        if settled_profit is not None:
            updates.append("settled_profit = ?")
            params.append(settled_profit)

        if not updates:
            return

        params.append(bet_id)
        with self.transaction() as conn:
            conn.execute(
                f"UPDATE bets SET {', '.join(updates)} WHERE id = ?",
                params,
            )

    def get_open_bets(self) -> list[Bet]:
        """Get all bets with pending status."""
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT * FROM bets WHERE back_status = 'pending' OR lay_status IN ('pending', 'matched', 'unmatched')"
        ).fetchall()
        return [self._row_to_bet(row) for row in rows]

    # Ledger entry methods
    def add_ledger_entry(
        self,
        account_id: int,
        entry_type: str,
        amount: float,
        running_balance: float,
        running_exposure: float,
        bet_id: Optional[int] = None,
        txn_id: Optional[int] = None,
        description: Optional[str] = None,
    ) -> LedgerEntry:
        """Add a ledger entry."""
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO ledger_entries (account_id, bet_id, txn_id, entry_type, amount, running_balance, running_exposure, description)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (account_id, bet_id, txn_id, entry_type, amount, running_balance, running_exposure, description),
            )
            entry_id = cursor.lastrowid
            row = conn.execute("SELECT * FROM ledger_entries WHERE id = ?", (entry_id,)).fetchone()
            return self._row_to_ledger_entry(row)

    def get_ledger_entries(self, account_id: int, limit: int = 100) -> list[LedgerEntry]:
        """Get recent ledger entries for an account."""
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT * FROM ledger_entries WHERE account_id = ? ORDER BY created_at DESC LIMIT ?",
            (account_id, limit),
        ).fetchall()
        return [self._row_to_ledger_entry(row) for row in rows]

    # Business logic methods
    def deposit(self, account_id: int, amount: float, description: Optional[str] = None) -> Transaction:
        """Record a deposit to an account."""
        with self.transaction() as conn:
            # Get current balance
            row = conn.execute(
                "SELECT cleared_balance, pending_exposure FROM accounts WHERE id = ?", (account_id,)
            ).fetchone()
            if not row:
                raise ValueError(f"Account {account_id} not found")
            current_balance = row["cleared_balance"]
            current_exposure = row["pending_exposure"]
            new_balance = current_balance + amount

            # Update account
            conn.execute(
                "UPDATE accounts SET cleared_balance = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_balance, account_id),
            )

            # Add transaction
            cursor = conn.execute(
                """
                INSERT INTO transactions (account_id, txn_type, amount, balance_after, description)
                VALUES (?, 'deposit', ?, ?, ?)
                """,
                (account_id, amount, new_balance, description),
            )
            txn_id = cursor.lastrowid

            # Add ledger entry
            conn.execute(
                """
                INSERT INTO ledger_entries (account_id, txn_id, entry_type, amount, running_balance, running_exposure, description)
                VALUES (?, ?, 'credit', ?, ?, ?, ?)
                """,
                (account_id, txn_id, amount, new_balance, current_exposure, description),
            )

            txn_row = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()
            return self._row_to_transaction(txn_row)

    def withdraw(self, account_id: int, amount: float, description: Optional[str] = None) -> Transaction:
        """Record a withdrawal from an account."""
        with self.transaction() as conn:
            row = conn.execute("SELECT cleared_balance, pending_exposure FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                raise ValueError(f"Account {account_id} not found")
            current_balance = row["cleared_balance"]
            if current_balance < amount:
                raise ValueError(f"Insufficient funds: {current_balance} < {amount}")
            new_balance = current_balance - amount

            conn.execute(
                "UPDATE accounts SET cleared_balance = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_balance, account_id),
            )

            cursor = conn.execute(
                """
                INSERT INTO transactions (account_id, txn_type, amount, balance_after, description)
                VALUES (?, 'withdrawal', ?, ?, ?)
                """,
                (account_id, -amount, new_balance, description),
            )
            txn_id = cursor.lastrowid

            conn.execute(
                """
                INSERT INTO ledger_entries (account_id, txn_id, entry_type, amount, running_balance, running_exposure, description)
                VALUES (?, ?, 'debit', ?, ?, ?, ?)
                """,
                (account_id, txn_id, -amount, new_balance, row["pending_exposure"], description),
            )

            txn_row = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()
            return self._row_to_transaction(txn_row)

    def place_bet(self, bet: Bet) -> Bet:
        """Place a bet, reserving liability on the exchange account."""
        with self.transaction() as conn:
            # Check exchange account has sufficient balance for liability
            exchange_row = conn.execute(
                "SELECT cleared_balance, pending_exposure FROM accounts WHERE id = ?",
                (bet.exchange_account_id,),
            ).fetchone()
            if not exchange_row:
                raise ValueError(f"Exchange account {bet.exchange_account_id} not found")

            available = exchange_row["cleared_balance"] - exchange_row["pending_exposure"]
            if available < bet.liability:
                raise ValueError(f"Insufficient funds for liability: available={available}, required={bet.liability}")

            # Reserve liability on exchange account
            new_exposure = exchange_row["pending_exposure"] + bet.liability
            conn.execute(
                "UPDATE accounts SET pending_exposure = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_exposure, bet.exchange_account_id),
            )

            # Add ledger entry for reservation
            conn.execute(
                """
                INSERT INTO ledger_entries (account_id, entry_type, amount, running_balance, running_exposure, description)
                VALUES (?, 'reservation', ?, ?, ?, ?)
                """,
                (bet.exchange_account_id, bet.liability, exchange_row["cleared_balance"], new_exposure,
                 f"Liability reservation for bet {bet.opportunity_id}"),
            )

            # Create the bet record
            cursor = conn.execute(
                """
                INSERT INTO bets (
                    opportunity_id, event_name, selection_name, sport_key, start_time,
                    bookmaker_account_id, bookmaker_name, back_odds, back_stake, back_bet_id, back_status,
                    exchange_account_id, exchange_name, lay_odds, lay_stake, liability, lay_bet_id, lay_status,
                    mode, rating_percentage, commission, projected_profit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bet.opportunity_id,
                    bet.event_name,
                    bet.selection_name,
                    bet.sport_key,
                    bet.start_time.isoformat() if bet.start_time else None,
                    bet.bookmaker_account_id,
                    bet.bookmaker_name,
                    bet.back_odds,
                    bet.back_stake,
                    bet.back_bet_id,
                    bet.back_status,
                    bet.exchange_account_id,
                    bet.exchange_name,
                    bet.lay_odds,
                    bet.lay_stake,
                    bet.liability,
                    bet.lay_bet_id,
                    bet.lay_status,
                    bet.mode,
                    bet.rating_percentage,
                    bet.commission,
                    bet.projected_profit,
                ),
            )
            bet_id = cursor.lastrowid

            # Update bookmaker account - debit back stake
            bookmaker_row = conn.execute(
                "SELECT cleared_balance FROM accounts WHERE id = ?",
                (bet.bookmaker_account_id,),
            ).fetchone()
            if not bookmaker_row:
                raise ValueError(f"Bookmaker account {bet.bookmaker_account_id} not found")

            new_bookmaker_balance = bookmaker_row["cleared_balance"] - bet.back_stake
            conn.execute(
                "UPDATE accounts SET cleared_balance = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_bookmaker_balance, bet.bookmaker_account_id),
            )

            # Add transaction for back bet
            cursor = conn.execute(
                """
                INSERT INTO transactions (account_id, txn_type, amount, balance_after, reference_id, description)
                VALUES (?, 'back_bet', ?, ?, ?, ?)
                """,
                (bet.bookmaker_account_id, -bet.back_stake, new_bookmaker_balance, str(bet_id),
                 f"Back bet on {bet.event_name} - {bet.selection_name}"),
            )

            # Add ledger entry for back bet
            conn.execute(
                """
                INSERT INTO ledger_entries (account_id, bet_id, txn_id, entry_type, amount, running_balance, running_exposure, description)
                VALUES (?, ?, ?, 'debit', ?, ?, ?, ?)
                """,
                (bet.bookmaker_account_id, bet_id, cursor.lastrowid, -bet.back_stake,
                 new_bookmaker_balance, bookmaker_row["pending_exposure"],
                 f"Back bet on {bet.event_name} - {bet.selection_name}"),
            )

            bet_row = conn.execute("SELECT * FROM bets WHERE id = ?", (bet_id,)).fetchone()
            return self._row_to_bet(bet_row)

    def settle_bet(self, bet_id: int, settled_profit: float) -> Bet:
        """Settle a bet, releasing liability and recording profit/loss."""
        with self.transaction() as conn:
            bet_row = conn.execute("SELECT * FROM bets WHERE id = ?", (bet_id,)).fetchone()
            if not bet_row:
                raise ValueError(f"Bet {bet_id} not found")

            bet = self._row_to_bet(bet_row)

            # Release liability on exchange account
            exchange_row = conn.execute(
                "SELECT cleared_balance, pending_exposure FROM accounts WHERE id = ?",
                (bet.exchange_account_id,),
            ).fetchone()
            new_exposure = exchange_row["pending_exposure"] - bet.liability
            conn.execute(
                "UPDATE accounts SET pending_exposure = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (max(0, new_exposure), bet.exchange_account_id),
            )

            # Add ledger entry for release
            conn.execute(
                """
                INSERT INTO ledger_entries (account_id, bet_id, entry_type, amount, running_balance, running_exposure, description)
                VALUES (?, ?, 'release', ?, ?, ?, ?)
                """,
                (bet.exchange_account_id, bet_id, bet.liability,
                 exchange_row["cleared_balance"], max(0, new_exposure),
                 f"Liability release for settled bet {bet.opportunity_id}"),
            )

            # Update bet status
            back_won = settled_profit > -bet.back_stake  # profit > -stake means back won
            back_status = "won" if back_won else "lost"
            lay_status = "lost" if back_won else "won"

            conn.execute(
                """
                UPDATE bets SET back_status = ?, lay_status = ?, settled_at = CURRENT_TIMESTAMP, settled_profit = ?
                WHERE id = ?
                """,
                (back_status, lay_status, settled_profit, bet_id),
            )

            # Add settlement transaction to exchange account
            # Profit/loss goes to exchange account
            new_exchange_balance = exchange_row["cleared_balance"] + settled_profit
            conn.execute(
                "UPDATE accounts SET cleared_balance = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_exchange_balance, bet.exchange_account_id),
            )

            cursor = conn.execute(
                """
                INSERT INTO transactions (account_id, txn_type, amount, balance_after, reference_id, description)
                VALUES (?, 'settlement', ?, ?, ?, ?)
                """,
                (bet.exchange_account_id, settled_profit, new_exchange_balance, str(bet_id),
                 f"Settlement for {bet.event_name} - {bet.selection_name}"),
            )

            conn.execute(
                """
                INSERT INTO ledger_entries (account_id, bet_id, txn_id, entry_type, amount, running_balance, running_exposure, description)
                VALUES (?, ?, ?, 'credit', ?, ?, ?, ?)
                """,
                (bet.exchange_account_id, bet_id, cursor.lastrowid, settled_profit,
                 new_exchange_balance, max(0, new_exposure),
                 f"Settlement for {bet.event_name} - {bet.selection_name}"),
            )

            updated_row = conn.execute("SELECT * FROM bets WHERE id = ?", (bet_id,)).fetchone()
            return self._row_to_bet(updated_row)

    def void_bet(self, bet_id: int) -> Bet:
        """Void a bet, releasing full liability reservation."""
        with self.transaction() as conn:
            bet_row = conn.execute("SELECT * FROM bets WHERE id = ?", (bet_id,)).fetchone()
            if not bet_row:
                raise ValueError(f"Bet {bet_id} not found")

            bet = self._row_to_bet(bet_row)

            # Release liability on exchange account
            exchange_row = conn.execute(
                "SELECT cleared_balance, pending_exposure FROM accounts WHERE id = ?",
                (bet.exchange_account_id,),
            ).fetchone()
            new_exposure = exchange_row["pending_exposure"] - bet.liability
            conn.execute(
                "UPDATE accounts SET pending_exposure = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (max(0, new_exposure), bet.exchange_account_id),
            )

            conn.execute(
                """
                INSERT INTO ledger_entries (account_id, bet_id, entry_type, amount, running_balance, running_exposure, description)
                VALUES (?, ?, 'release', ?, ?, ?, ?)
                """,
                (bet.exchange_account_id, bet_id, bet.liability,
                 exchange_row["cleared_balance"], max(0, new_exposure),
                 f"Liability release for voided bet {bet.opportunity_id}"),
            )

            # Update bet status to void
            conn.execute(
                """
                UPDATE bets SET back_status = 'void', lay_status = 'void', settled_at = CURRENT_TIMESTAMP, settled_profit = 0
                WHERE id = ?
                """,
                (bet_id,),
            )

            updated_row = conn.execute("SELECT * FROM bets WHERE id = ?", (bet_id,)).fetchone()
            return self._row_to_bet(updated_row)

    def get_available_cash(self, account_id: int) -> float:
        """Get available cash for an account (cleared_balance - pending_exposure)."""
        conn = self._get_connection()
        row = conn.execute(
            "SELECT cleared_balance, pending_exposure FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
        if not row:
            raise ValueError(f"Account {account_id} not found")
        return row["cleared_balance"] - row["pending_exposure"]

    def get_open_liability(self, account_id: int) -> float:
        """Get open liability (pending_exposure) for an account."""
        conn = self._get_connection()
        row = conn.execute("SELECT pending_exposure FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise ValueError(f"Account {account_id} not found")
        return row["pending_exposure"]

    def get_bankroll_snapshot(self) -> dict:
        """Get a snapshot of all account balances."""
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT id, provider_name, account_name, cleared_balance, pending_exposure FROM accounts"
        ).fetchall()

        snapshot = {}
        total_cleared = 0.0
        total_exposure = 0.0
        for row in rows:
            available = row["cleared_balance"] - row["pending_exposure"]
            snapshot[row["provider_name"]] = {
                "account_name": row["account_name"],
                "cleared_balance": row["cleared_balance"],
                "pending_exposure": row["pending_exposure"],
                "available_cash": available,
            }
            total_cleared += row["cleared_balance"]
            total_exposure += row["pending_exposure"]

        snapshot["total"] = {
            "cleared_balance": total_cleared,
            "pending_exposure": total_exposure,
            "available_cash": total_cleared - total_exposure,
        }
        return snapshot

    # Row conversion helpers
    def _row_to_account(self, row: sqlite3.Row) -> Account:
        return Account(
            id=row["id"],
            provider_name=row["provider_name"],
            provider_type=row["provider_type"],
            account_name=row["account_name"],
            currency=row["currency"],
            cleared_balance=row["cleared_balance"],
            pending_exposure=row["pending_exposure"],
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def _row_to_transaction(self, row: sqlite3.Row) -> Transaction:
        return Transaction(
            id=row["id"],
            account_id=row["account_id"],
            txn_type=row["txn_type"],
            amount=row["amount"],
            balance_after=row["balance_after"],
            reference_id=row["reference_id"],
            description=row["description"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    def _row_to_bet(self, row: sqlite3.Row) -> Bet:
        return Bet(
            id=row["id"],
            opportunity_id=row["opportunity_id"],
            event_name=row["event_name"],
            selection_name=row["selection_name"],
            sport_key=row["sport_key"],
            start_time=datetime.fromisoformat(row["start_time"]) if row["start_time"] else None,
            bookmaker_account_id=row["bookmaker_account_id"],
            bookmaker_name=row["bookmaker_name"],
            back_odds=row["back_odds"],
            back_stake=row["back_stake"],
            back_bet_id=row["back_bet_id"],
            back_status=row["back_status"],
            exchange_account_id=row["exchange_account_id"],
            exchange_name=row["exchange_name"],
            lay_odds=row["lay_odds"],
            lay_stake=row["lay_stake"],
            liability=row["liability"],
            lay_bet_id=row["lay_bet_id"],
            lay_status=row["lay_status"],
            mode=row["mode"],
            rating_percentage=row["rating_percentage"],
            commission=row["commission"],
            projected_profit=row["projected_profit"],
            placed_at=datetime.fromisoformat(row["placed_at"]),
            settled_at=datetime.fromisoformat(row["settled_at"]) if row["settled_at"] else None,
            settled_profit=row["settled_profit"],
        )

    def _row_to_ledger_entry(self, row: sqlite3.Row) -> LedgerEntry:
        return LedgerEntry(
            id=row["id"],
            account_id=row["account_id"],
            bet_id=row["bet_id"],
            txn_id=row["txn_id"],
            entry_type=row["entry_type"],
            amount=row["amount"],
            running_balance=row["running_balance"],
            running_exposure=row["running_exposure"],
            description=row["description"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    def close(self) -> None:
        """Close the database connection."""
        if hasattr(self._local, "conn") and self._local.conn is not None:
            self._local.conn.close()
            self._local.conn = None


# Global instance for convenience
_ledger_db: Optional[LedgerDB] = None


def get_ledger_db(db_path: str | Path = "oddsmatcher_ledger.sqlite") -> LedgerDB:
    """Get or create the global LedgerDB instance."""
    global _ledger_db
    if _ledger_db is None:
        _ledger_db = LedgerDB(db_path)
    return _ledger_db