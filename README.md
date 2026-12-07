# eip7805-focil-sim

A pure-Python simulator for **EIP-7805: Fork-Choice Enforced Inclusion Lists (FOCIL)** — Ethereum's mechanism for making transaction censorship expensive.

## The idea in one paragraph

Every slot gets a **16-member inclusion-list (IL) committee**. Each committee member may publish an ordered list of transactions it wants in the next block. The block builder **must** include every transaction that appears in any IL — a transaction may be left out only if it is invalid at execution time, was already included in an earlier block, or would push the block over the gas limit. Attesters enforce the rule at fork choice: a block that ignores a still-valid, fitting IL transaction is not attested to, so a censoring builder's block gets orphaned instead of finalised.

## What this simulates

- `merge_inclusion_lists(lists)` — the union of all ILs in canonical order (first appearance, ILs taken in committee-member order).
- `build_block(lists, mempool, gas_limit)` — builds a block that honours every IL (forced transactions first, in canonical order, skipping invalid / already-included / non-fitting ones with a recorded reason), then fills remaining gas with the highest-fee mempool transactions.
- `validate_block(block, lists, mempool, gas_limit)` — the attester check: gas limit, no duplicates, no invalid transactions, every still-valid fitting IL transaction present, and the canonical IL order preserved. Returns a list of violations; empty means the block is FOCIL-valid.
- `inclusion_probability(p)` — chance at least one of the 16 committee members lists a transaction when each lists it independently with probability `p`: `1 - (1 - p) ** 16`.
- `censorship_resistance(censoring_builders, member_probability)` — per-slot inclusion chance and the chance of being censored for 10 consecutive slots, given a fraction of censoring builders.

## Censorship math (the punchline)

Even if each committee member lists a given transaction with only a 1% chance, the 16-member committee lists it with ~14.9% probability per slot — and with half of all builders censoring, the transaction still lands in ~57% of slots, so the chance of being censored 10 slots in a row is ~0.02%. With each member listing at 50%, a transaction is listed with probability ~1.0 and is effectively uncensorable.

## Run it

```bash
python3 focil.py            # worked example: one slot, end to end
python3 focil.py --test     # doctests (20 passing)
python3 -m doctest focil.py
```

## Example output

```
Committee lists: 69 entries, 9 distinct txs
Block txs:       ['tx0', 'tx1', 'tx3', 'tx5', 'tx6', 'tx2', 'tx7', 'tx4']
Gas used:        168000
Skipped forced:  [('tx8', 'invalid')]
Attester check:  valid — attesters vote for this block

Censorship resistance (each member lists a tx with p=0.5):
  10% censoring builders -> included this slot 100.00%, censored 10 slots in a row 0.0000%
  50% censoring builders -> included this slot 100.00%, censored 10 slots in a row 0.0000%
  90% censoring builders -> included this slot 100.00%, censored 10 slots in a row 0.0000%
```

Standard library only, no dependencies.
