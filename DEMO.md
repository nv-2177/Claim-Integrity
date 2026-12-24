# Five-minute demo

Made-up data only. Start the service (README; set `PRECEPT_API_KEY`: the page itself uses your sign-in, scripts use the key), sign in as a user with all three roles (the Docker admin has them; approving a rule needs a second user), and open <http://127.0.0.1:8000/>. The **Demo** tab does steps 1 to 6 for you; this is what to say. Have a terminal ready for step 2.

| Min | Do | Say |
|---|---|---|
| before 0:00 | Overview, **Try a claim**, while people settle: drag the claim (3 units of Z4005) from 2026Q4 left into 2026Q3 | "Paid in October, denied in September: same claim, different date, different table. The date of service decides, never today." |
| 0:00 | Claims tab: press the first three examples and **Decide** each | "A line over its unit limit, a pair that can't be billed together, a clean line. Every outcome has a reason: PAY, DENY, NOT_EVALUABLE or QUARANTINED." |
| 0:45 | Click the DENY row; read the trace | "The edit, its rule id, the quarter and the table release it came from. The quarter is the date of service, not today." |
| 1:15 | **Download decision certificate**; in a terminal run `python verify.py certificate-<n>.json`, then change one character in the file and run it again | "Valid. Now one byte changed: rejected. The checker imports nothing from our code." |
| 1:45 | Quarters tab: **Stream claims and load it** | "2027Q2 was not held. Claims kept running while it loaded: none lost, none doubled. On the left, a February claim is still denied under 2027Q1. On the right, a May claim had no table before and is decided under 2027Q2 now." |
| 2:15 | Proof tab: **Run both** (judge challenge) | "A second, slow, independent engine decides the same lines. They agree line by line. If they didn't, this panel would turn red." |
| 2:45 | Rules tab: type "Deny Z4001 over 1 units on practitioner claims", **Draft**, **Save**, **Run generated tests**, **Check for conflicts** | "Plain words in, a rule out, with a person reading it first. The tests are generated from its boundaries and run on both engines." |
| 3:30 | **Simulate…** on recent lines | "What would change if this went live. Nothing goes live from here. CMS edits stay identical, and a custom rule can only add scrutiny." |
| 3:50 | Try **Approve** as the author | "Refused: you can't approve your own rule. The server checks the sign-in, not the page." |
| 4:15 | Proof tab: **Run every attack** | "Eight attacks on a separate demo store: flip a byte in a table, edit or delete an audit entry, load a bad row, activate an untested rule, approve your own, forge a certificate. Each says CAUGHT, and that your real store was not touched." |
| 4:45 | Quarters tab, **Roll back**, then say the limits | "Rollback shows which results were decided under the bad release. Everything here is made-up data; LIMITATIONS.md says what we haven't proven." |

**Reset**: Demo tab, **Start / reset the demo** (rebuilds the demo store). Rules and lines you created stay in the real store's history; for a clean slate start a new store. 2027Q2, 2027Q3 and 2027Q4 wait to be loaded, so the load can be shown three times; after that, roll back first.

**If something fails**: the message at the foot of the window says why in plain words. A 401 means the session ended; sign in again.
