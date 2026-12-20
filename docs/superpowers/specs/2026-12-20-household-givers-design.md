# Gifts from the owners' household count as ours

Date: 2026-12-20. This extends `2026-11-12-gift-tracker-design.md` and `2026-11-24-ideas-and-typed-givers-design.md`;
it does not edit them. Where they disagree, this document is newer.

## Why

A child in the owners' household gives a gift (a child drew a cousin's name in the family exchange; a sister gives
her sister something). A parent pays for it, orders it and wraps it. Today that gift is on the theirs track: its price
is in no total, it has no order details and it is in no "not here yet" or "to wrap" list. The home screen shows
`$0.00` for a person whose only gift cost $40.

## Goals

- A gift whose giver lives in the owners' household is on the ours track: counted in spent and planned money, with
  the ours statuses, the order card and the order lists.
- The board's Assign menu can name one member of the owners' household alone, so nobody has to type their name.
- Gifts already typed that way are fixed at the next start, with no manual step.

Not goals: changing what the wishlist is told, who Santa can be, or what the lock hides.

## Approaches

1. **Household rule (chosen).** A gift is ours when any giver shares a household with an owner. The household is
   already data (`people.household`), and it is the question being asked: who pays.
2. **Protected rule.** A gift is ours when any giver is protected. Rejected: protected is about what the lock hides,
   and an adult relative living in the household could be unprotected.
3. **Co-givers.** Add every owner as a giver whenever a household member gives, as `exchanges.expand_givers` does
   for a protected drawer. Rejected: the gift would read as from three people wherever givers are shown, and the
   wishlist would be told it is from the owners' household.

## Design

- `people.household_person_ids(con)`: the owners, plus every person (active or not) whose non-empty `household` equals
  an owner's. With owners in different households, both households count.
- `gifts.track(giver_ids, ours_ids, giver_name)` keeps its shape; its second argument becomes that set in
  `gifts.py`, `budgets.py` and `boards.py`. A typed name alone is still theirs.
- **Santa is unchanged:** still only with an owner among the givers (`people.user_person_ids`). The board shows the
  Santa box only on a gift an owner gives.
- **The wishlist is unchanged:** `wishlist._expected`, `wishlist.refuse_agent_flip` and `wishlist.label` keep
  asking about owners only, so what the wishlist shows for a child's gift is what it showed before (as for a
  protected drawer's exchange gift, `exchanges.drawer_only`).
- **Privacy is unchanged:** `gifts.PROTECTED_SQL` is not touched.
- **Assign menu** (`board.js` `assignChoices`): after the households and each owner alone, each other active member
  of an owner's household alone, labelled `<name> only`.
- **Migration (schema v10), family mode only.** A gift with a typed giver name, no giver people, no exchange and no
  wish link, in an occasion that is not archived, whose name equals (trimmed, case-insensitive) the name of exactly
  one member of the owners' household: that person becomes its giver, the name is cleared, and a status of `told` or
  `confirmed` becomes `decided` (`given` stays). A wish-linked gift is left alone, because the migration cannot tell
  the wishlist.
- A person joining or leaving the owners' household later moves their gifts' track at once (the track is worked out
  on read), but a stored status is not rewritten: a `told` gift now on the ours track keeps `told` until its status
  is next set. This already holds for any track change that does not go through `gifts._set_givers`; the status
  steps offer the ours statuses, so one tap fixes it.

## Tests

`tests/test_household_givers.py`: track, default status, totals, the order lists, Santa refused, wishlist
expectation unchanged, typed name still theirs, the migration (each skip condition) and a second migrate a no-op.
`tests/frontend.test.mjs`: the Assign menu and the Santa box.
