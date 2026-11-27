# Moving birds between farms: design

**Status: approved on 26-Nov-2026 with every recommendation in section 5, and built in the order in section 6.
How it works now is in LAYER_MODULE.md, section 3i.**

## 1. What changes for the user

Bird Transfer, which moves birds between two sheds of one farm today, will also accept a shed on another farm.
Same screen, same approval steps, same rule that the receiving shed cannot be filled past its capacity.

A move between farms also records the **vehicle number** and **birds that died on the way**. If 5,000 are
loaded and 12 die, the sending shed loses 5,000 and the receiving shed gains 4,988.

## 2. Why removing the block is not enough

Today the system finds the farm of a flock's records **through the flock**. That is safe only because a flock
never leaves its farm. If the block were removed and the flock's farm changed:

| What would go wrong | Effect |
|---|---|
| Correcting an old feed or medicine entry | The stock would be issued from the **new** farm's store |
| Correcting an old egg collection | The eggs would go into the **new** farm's egg store |
| Egg-withdrawal hold at the old farm | Eggs from the flock still in the old store **could be sold** while under withdrawal |
| Egg revenue on the profit report | The old farm's sales would no longer be shared with the flock that laid those eggs |
| Farm limits | The old farm's staff would **lose sight** of their own past records |
| Spent-hen sales in the sales register | Past sales would appear under the new farm (shed-wise reports already filter by the shed's farm) |

If the flock's farm did not change, entries at the new farm would be refused ("this shed belongs to a different
farm than the flock").

## 3. The rule that fixes it

**Every record belongs to the farm of the shed where it happened, and stays there.** A shed that has birds
or equipment recorded already cannot be moved to another farm, so this never changes afterwards.

The flock keeps its **starting farm**. Where it is **now** is worked out from the bird ledger, like bird counts
today, and is not stored. A flock can then be on one farm, or on two while it is being moved.

## 4. How each part behaves

| Part | Behaviour after the change |
|---|---|
| Shed entries (daily record, feed, weight, health, egg collection and inspection) | Any shed holding the flock, on either farm |
| Feed, medicine and egg stock | The store of the shed's farm. Stock left behind stays there; move it with an Inventory stock transfer |
| Egg-withdrawal hold | Applies at every farm where the flock collected eggs recently, including a farm it has left |
| Flock costs, cost per egg, budget | Stay with the flock, in total. There is no separate profit statement per farm today, and none is added |
| Egg revenue | Each farm's sales are shared among the flocks that collected eggs **at that farm**, so a moved flock gets a share at both |
| Farm filters on shed-wise reports and spent-hen sales | By the shed's farm |
| Flock list, flock register, flock page | Show the farm or farms it is on now |
| Placing more chicks | On a farm where the flock has birds; on its starting farm if it has none |
| Closing a flock | As today: only when no birds are left anywhere |
| Dashboard, alerts, WhatsApp summary | Name the farm or farms it is on now; alerts go to people who can see it |
| Cancel or delete a move | As today: refused if the birds have since died, been sold or moved on from the receiving shed |
| Accounts | A move posts nothing to the accounts, as today |

Deaths on the way count in the flock's mortality. They are kept as a separate kind of bird movement, so the
daily flock reconciliation does not report them as missing from a daily record. The mortality report, "dead
today", the mortality alert and the WhatsApp summary add them to the daily records' deaths, on the date of the
move and against the receiving farm. (Added on 27-Nov-2026; the first build left them out of these four.)

## 5. Choices for you

**A. Part of a flock, or only the whole flock?**
Recommended: **any number of birds.** A move can then be made over several trips, and a flock may be on two
farms in between. Whole-flock only is stricter, but one entry would have to cover every bird.

**B. One entry, or dispatch then receive?**
Recommended: **one entry** with vehicle number and deaths on the way, entered once the count at the receiving
shed is known. Dispatch-then-receive adds an "in transit" stage and a second person's confirmation. It can be
added later.

**C. Who may record a move between farms?**
Recommended: only someone whose access includes **both sheds** may enter, change or delete it. People with
access to **either** farm can view it. (Today a transfer is hidden unless both sheds are permitted; that stays
for moves within a farm.)

**D. What can the old farm's staff see after the birds leave?**
Recommended: they keep their farm's **past records** and can still open the flock. As with shed limits today,
flock totals and **costs are shown whole**, so they would also see costs run up at the new farm. The
alternative is to close the flock page to them once their farm holds none of its birds.

In every option, entering something new needs access to the shed it is for. Flock-wide entries (expense,
closure) would need access to a farm the flock is on now, or was last on.

## 6. Build order

1. **Take the farm from the shed everywhere** in the table in section 2, with moves still blocked. Every
   record today has a shed on its flock's farm, so no figure should change. The full test set must pass and
   the demo figures must match before step 2. No data conversion is needed.
2. **Flock views and access:** farms-now, flock visibility, flock-wide entries, alerts and summary.
3. **Allow the move:** other-farm sheds, vehicle number, deaths on the way (one database change), shed
   dropdowns on the web and phone.
4. **Tests of a moved and a split flock:** old entries corrected after the move, withdrawal hold at both
   farms, revenue shares, farm-limited users, cancel and delete, offline phone entries.

**Phone:** the shed dropdown is narrowed to one farm, and the app can only match one farm at a time. A split
flock needs a small app change. Making it before the first app build that includes Layer avoids a separate
update.

## 7. Not included

- Moving birds into a **different flock**, or merging two flocks.
- Splitting a flock's costs between farms.
- Moving feed or eggs automatically with the birds.
