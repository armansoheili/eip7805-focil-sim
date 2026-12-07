"""EIP-7805: Fork-Choice Enforced Inclusion Lists (FOCIL) simulator.

FOCIL gives every slot a 16-member inclusion-list (IL) committee. Each
committee member may publish an inclusion list: a short ordered list of
transactions it wants in the next block. The block builder MUST include
every transaction that appears in any IL, subject to three escape hatches
(a transaction may be left out only if it is invalid at execution time,
already included in an earlier block, or would push the block over the
gas limit). Attesters enforce the rule at fork choice: a block that
ignores a still-valid, fitting IL transaction is not attested to, so a
censoring builder's block is orphaned instead of finalised.

The ILs are merged into one canonical order (first appearance, ILs
taken in committee-member order) and the block must preserve that
order for the forced transactions; the builder then fills the
remaining gas with its own mempool picks (highest fee first). (Individual ILs can disagree on order, so the merged order — not
each IL's own order — is what attesters enforce.) This module simulates the committee, the builder and the
attester check, plus the censorship-resistance math: a transaction that
reaches the mempool is listed by at least one of 16 members with
probability ``1 - (1 - p) ** 16`` when each member lists it
independently with probability ``p``.

Pure Python, standard library only. Run ``python3 focil.py --demo`` for
a worked example or ``python3 -m doctest focil.py`` for the tests.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

__all__ = [
    "COMMITTEE_SIZE",
    "DEFAULT_BLOCK_GAS_LIMIT",
    "Transaction",
    "InclusionList",
    "Block",
    "merge_inclusion_lists",
    "build_block",
    "validate_block",
    "inclusion_probability",
    "censorship_resistance",
]

COMMITTEE_SIZE = 16
DEFAULT_BLOCK_GAS_LIMIT = 30_000_000


@dataclass(frozen=True)
class Transaction:
    """A minimal mempool transaction (identity + fee + validity only)."""

    tx_id: str
    sender: str
    nonce: int
    gas_limit: int
    max_fee_per_gas: int  # wei per gas
    valid: bool = True

    def __repr__(self) -> str:  # keep demo output short
        return f"Tx({self.tx_id!r})"


@dataclass
class InclusionList:
    """One committee member's ordered list of transactions for a slot."""

    member: int
    tx_ids: list[str] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.tx_ids)


@dataclass
class Block:
    """A built block: ordered transactions plus build diagnostics."""

    txs: list[Transaction] = field(default_factory=list)
    skipped_forced: list[tuple[str, str]] = field(default_factory=list)
    # (tx_id, reason) for IL transactions the builder could not include:
    # "invalid", "already-included", or "gas-limit".

    @property
    def gas_used(self) -> int:
        return sum(tx.gas_limit for tx in self.txs)

    @property
    def tx_ids(self) -> list[str]:
        return [tx.tx_id for tx in self.txs]


def merge_inclusion_lists(lists: list[InclusionList]) -> list[str]:
    """Union of all IL transaction ids, in first-appearance order.

    >>> merge_inclusion_lists([InclusionList(0, ["a", "b"]),
    ...                        InclusionList(1, ["b", "c"]),
    ...                        InclusionList(2, [])])
    ['a', 'b', 'c']
    """
    seen: set[str] = set()
    merged: list[str] = []
    for il in lists:
        for tx_id in il.tx_ids:
            if tx_id not in seen:
                seen.add(tx_id)
                merged.append(tx_id)
    return merged


def build_block(
    lists: list[InclusionList],
    mempool: list[Transaction],
    gas_limit: int = DEFAULT_BLOCK_GAS_LIMIT,
    already_included: set[str] | frozenset[str] = frozenset(),
) -> Block:
    """Build a block that honours every inclusion list, then fills up.

    Forced (IL) transactions come first, in merged first-appearance
    order, skipping any that are invalid, already included, or do not
    fit in the remaining gas (each skip is recorded). Remaining gas is
    filled with the highest-fee mempool transactions not already in the
    block, skipping invalid or non-fitting ones.

    >>> txs = [Transaction("a", "alice", 0, 21_000, 50),
    ...        Transaction("b", "bob", 0, 21_000, 100),
    ...        Transaction("c", "carol", 0, 21_000, 10, valid=False)]
    >>> block = build_block([InclusionList(0, ["a", "c"])], txs, gas_limit=100_000)
    >>> block.tx_ids
    ['a', 'b']
    >>> block.skipped_forced
    [('c', 'invalid')]
    >>> block.gas_used
    42000
    """
    by_id = {tx.tx_id: tx for tx in mempool}
    block = Block()
    used = 0

    for tx_id in merge_inclusion_lists(lists):
        tx = by_id.get(tx_id)
        if tx is None or tx_id in already_included:
            block.skipped_forced.append((tx_id, "already-included"))
        elif not tx.valid:
            block.skipped_forced.append((tx_id, "invalid"))
        elif used + tx.gas_limit > gas_limit:
            block.skipped_forced.append((tx_id, "gas-limit"))
        else:
            block.txs.append(tx)
            used += tx.gas_limit

    in_block = set(block.tx_ids)
    for tx in sorted(mempool, key=lambda t: -t.max_fee_per_gas):
        if tx.tx_id in in_block or tx.tx_id in already_included:
            continue
        if not tx.valid:
            continue
        if used + tx.gas_limit > gas_limit:
            continue
        block.txs.append(tx)
        in_block.add(tx.tx_id)
        used += tx.gas_limit
    return block


def validate_block(
    block: Block,
    lists: list[InclusionList],
    mempool: list[Transaction],
    gas_limit: int = DEFAULT_BLOCK_GAS_LIMIT,
    already_included: set[str] | frozenset[str] = frozenset(),
) -> list[str]:
    """Attester check: every violation that would make a block unworthy.

    Returns a list of human-readable violations; an empty list means the
    block is FOCIL-valid and attesters should vote for it. Checks: the
    gas limit, no duplicates, no invalid transactions, every still-valid
    fitting IL transaction present, and the merged canonical IL order
    preserved inside the block.

    >>> txs = [Transaction("a", "alice", 0, 21_000, 50),
    ...        Transaction("b", "bob", 0, 21_000, 100)]
    >>> block = build_block([InclusionList(0, ["a"])], txs)
    >>> validate_block(block, [InclusionList(0, ["a"])], txs)
    []
    >>> bad = Block(txs=[txs[1]])
    >>> validate_block(bad, [InclusionList(0, ["a"])], txs)
    ["missing IL tx 'a'"]
    >>> out_of_order = Block(txs=[txs[1], txs[0]])
    >>> validate_block(out_of_order, [InclusionList(0, ["a", "b"])], txs)
    ["IL order violated: 'a' must come before 'b'"]
    """
    violations: list[str] = []
    by_id = {tx.tx_id: tx for tx in mempool}

    if block.gas_used > gas_limit:
        violations.append(
            f"gas limit exceeded: used {block.gas_used} > {gas_limit}"
        )
    if len(block.tx_ids) != len(set(block.tx_ids)):
        violations.append("duplicate transaction in block")
    for tx in block.txs:
        if not tx.valid:
            violations.append(f"invalid tx {tx.tx_id!r} in block")

    used = 0
    present = set(block.tx_ids)
    for tx_id in merge_inclusion_lists(lists):
        tx = by_id.get(tx_id)
        if tx is None or tx_id in already_included or not tx.valid:
            continue  # legitimately excludable
        if used + tx.gas_limit > gas_limit:
            continue  # legitimately excludable: would not fit
        used += tx.gas_limit
        if tx_id not in present:
            violations.append(f"missing IL tx {tx_id!r}")

    positions = {tx_id: i for i, tx_id in enumerate(block.tx_ids)}
    ordered = [t for t in merge_inclusion_lists(lists) if t in positions]
    for first, second in zip(ordered, ordered[1:]):
        if positions[first] > positions[second]:
            violations.append(
                f"IL order violated: {first!r} must come before {second!r}"
            )
    return violations


def inclusion_probability(
    member_probability: float, committee_size: int = COMMITTEE_SIZE
) -> float:
    """Chance at least one committee member lists a given transaction.

    >>> round(inclusion_probability(0.5), 4)
    1.0
    >>> round(inclusion_probability(0.1), 4)
    0.8147
    >>> round(inclusion_probability(0.01), 4)
    0.1485
    """
    if not 0.0 <= member_probability <= 1.0:
        raise ValueError("member_probability must be between 0 and 1")
    if committee_size <= 0:
        raise ValueError("committee_size must be positive")
    return 1.0 - (1.0 - member_probability) ** committee_size


def censorship_resistance(
    censoring_builders: float, member_probability: float = 0.5
) -> dict[str, float]:
    """Censorship math for one slot.

    ``censoring_builders`` is the fraction of block builders that would
    censor a transaction if they could. With FOCIL the censoring builder
    still has to include the transaction when it is in any IL, so the
    transaction is only censored when no committee member listed it AND
    the builder is a censor. Returns the per-slot inclusion chance and
    the chance of being censored for ``n`` consecutive slots.

    >>> r = censorship_resistance(0.5, member_probability=0.01)
    >>> round(r["listed_by_committee"], 4)
    0.1485
    >>> round(r["included_this_slot"], 4)
    0.5743
    >>> round(r["censored_10_slots"], 6)
    0.000196
    """
    p_listed = inclusion_probability(member_probability)
    # Included if listed (builder is forced) or the builder is honest.
    p_included = p_listed + (1.0 - p_listed) * (1.0 - censoring_builders)
    p_censored_slot = 1.0 - p_included
    return {
        "listed_by_committee": round(p_listed, 6),
        "included_this_slot": round(p_included, 6),
        "censored_10_slots": round(p_censored_slot ** 10, 6),
    }


def demo(seed: int = 7) -> None:
    """One slot, end to end: committee, builder, attester, censorship math."""
    rng = random.Random(seed)
    mempool = [
        Transaction(f"tx{i}", f"user{i}", 0, 21_000, fee)
        for i, fee in enumerate([30, 120, 45, 200, 15, 90, 60, 5])
    ]
    mempool.append(Transaction("tx8", "user8", 0, 21_000, 80, valid=False))

    # Each of the 16 committee members lists a random subset of the pool.
    committee = [
        InclusionList(m, [tx.tx_id for tx in mempool if rng.random() < 0.4])
        for m in range(COMMITTEE_SIZE)
    ]
    print("Committee lists:", sum(len(il) for il in committee), "entries,",
          len(merge_inclusion_lists(committee)), "distinct txs")

    block = build_block(committee, mempool)
    print("Block txs:      ", block.tx_ids)
    print("Gas used:       ", block.gas_used)
    print("Skipped forced: ", block.skipped_forced)
    print("Attester check: ", validate_block(block, committee, mempool)
          or "valid — attesters vote for this block")

    print()
    print("Censorship resistance (each member lists a tx with p=0.5):")
    for frac in (0.1, 0.5, 0.9):
        r = censorship_resistance(frac)
        print(f"  {int(frac * 100)}% censoring builders -> "
              f"included this slot {r['included_this_slot']:.2%}, "
              f"censored 10 slots in a row {r['censored_10_slots']:.4%}")


if __name__ == "__main__":
    import sys

    if "--test" in sys.argv:
        import doctest

        failures, _ = doctest.testmod(verbose=False)
        raise SystemExit(1 if failures else 0)
    demo()
