"""Check a PRECEPT decision certificate on its own. Standard library only; it imports nothing from PRECEPT.

    python verify.py certificate.json [--key SECRET]

It checks, and says which check failed:
  1. the certificate id is the SHA-256 of the body, so changing any byte of the body fails;
  2. the HMAC signature, if the certificate has one and the key is given (the key is the
     server's PRECEPT_AUDIT_KEY; without it anyone could recompute the id after editing);
  3. the snapshot id is the hash of the snapshot text, and each bound rule matches its hash;
  4. each edit names the table release the snapshot holds for the line's quarter and table;
  5. each edit has evidence rows that justify it (dates, units, both codes present);
  6. the outcome follows from the edits (DENY over NOT_EVALUABLE over PAY).
It does not re-run the modifier logic and cannot prove the table rows are the real CMS rows:
the snapshot hashes pin the releases, and anyone holding the files can compare them.
Exit code 0 only if every check passes.
"""
import hashlib
import hmac
import json
import re
import sys
from datetime import date


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def day(text):
    m = re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})|([0-9]{4})([0-9]{2})([0-9]{2})", str(text).strip())
    if not m:
        return None
    y, mo, d = (int(g) for g in m.groups() if g is not None)
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def as_day(number):
    return date(number // 10000, number // 100 % 100, number % 100)


def got_disposition(result):
    return result.get("disposition")


def verify(cert, key=None):
    """Return a list of (name, ok, detail)."""
    out = []

    def check(name, ok, detail=""):
        out.append((name, bool(ok), detail))
        return bool(ok)

    try:
        body, stated = cert["body"], cert["certificate_id"]
    except (KeyError, TypeError):
        check("shape", False, "not a certificate")
        return out
    if not check("certificate id matches the body", hmac.compare_digest(stated, hashlib.sha256(canon(body).encode()).hexdigest()),
                 "the body was changed" if stated != hashlib.sha256(canon(body).encode()).hexdigest() else ""):
        return out
    signature = cert.get("signature")
    if key is not None:
        check("signature", signature and hmac.compare_digest(
            signature, hmac.new(key.encode(), canon(body).encode(), "sha256").hexdigest()), "wrong key or forged")
    elif signature:
        out.append(("signature", True, "present, not checked: no key given"))
    try:
        snap = body["snapshot"]
        text = snap["body"]
        check("snapshot id is the hash of its text", snap["id"] == "S-" + hashlib.sha256(text.encode()).hexdigest()[:12])
        parsed = json.loads(text)
        for rule_id, version, mode, digest in parsed.get("rules", []):
            have = body.get("rule_bodies", {}).get(f"{rule_id}:{version}")
            if have is not None:
                check(f"rule {rule_id} v{version} matches its bound hash", hashlib.sha256(have.encode()).hexdigest() == digest)
        releases = {(q, t, k): (r, h) for q, t, k, r, h in parsed["releases"]}
        line, group, result = body["line"], body["group"], body["decision"]
        dos = day(line["dos"])
        by_seq = {g["seq"]: g for g in group}
        check("the line is in its own group", line["seq"] in by_seq)
        table_of = {"practitioner": "PRA", "outpatient": "OPH", "dme": "DME"}
        table = table_of.get(line["source"].strip().lower())
        quarter = f"{dos.year}Q{(dos.month - 1) // 3 + 1}" if dos else None
        kinds = []
        for n, edit in enumerate(body["edits"]):
            kind, tag = edit["kind"], f"edit {n + 1} ({edit['rule_id']})"
            kinds.append(kind)
            if kind in ("CUSTOM", "CUSTOM_REVIEW", "SHADOW_DENY", "SHADOW_REVIEW"):
                ok = f"{edit['rule_id'][5:]}:{edit['rule_version']}" in body.get("rule_bodies", {})
                check(f"{tag} names a rule bound to the snapshot", ok and any(
                    r[0] == edit["rule_id"][5:] and r[1] == edit["rule_version"] for r in parsed.get("rules", [])))
                continue
            check(f"{tag} uses the quarter of the date of service", edit["quarter"] == quarter, f"{edit['quarter']} vs {quarter}")
            tbl = edit["rule_id"].split("-")[1]
            check(f"{tag} is from the {tbl} table for this claim source", tbl == table)
            want = "mue" if kind == "MUE" else "ptp"
            held = releases.get((edit["quarter"], tbl, want))
            check(f"{tag} names release {edit['release']} which the snapshot holds", held and held[0] == edit["release"])
            want_kind = want
            src = [s for s in body.get("sources", []) if (s.get("quarter"), s.get("table"), s.get("kind"), s.get("release")) == (edit["quarter"], tbl, want_kind, edit["release"])]
            check(f"{tag} names the source file of its table release",
                  bool(src) and bool(src[0].get("files")) and all(f.get("file") and len(str(f.get("sha256", ""))) == 64
                                                                  and all(ch in "0123456789abcdef" for ch in f["sha256"]) for f in src[0]["files"]))
            ev = edit.get("evidence") or {}
            if kind == "MUE":
                code = edit["rule_id"].split("-", 2)[2]
                check(f"{tag} evidence is the MUE row for {code}", ev.get("code") == code and ev.get("release") == edit["release"])
                units = int(line["units"]) if ev.get("mai") == 1 else sum(
                    int(g["units"]) for g in group if g["code"].strip().upper() == code and g["source"] == line["source"])
                check(f"{tag} units {units} exceed the limit {ev.get('value')}", units > ev.get("value", 10 ** 9))
            else:
                _, _, c1, c2 = edit["rule_id"].split("-")
                rows = ev.get("rows") or []
                check(f"{tag} has a table row for the pair", bool(rows))
                check(f"{tag} the line carries column two", line["code"].strip().upper() == c2)
                partner = by_seq.get(edit.get("other_sequence_id"))
                check(f"{tag} the column one line is in the group", partner and partner["code"].strip().upper() == c1)
                if rows and dos:
                    live = [r for r in rows if r["indicator"] != 9 and as_day(r["effective"]) <= dos <= as_day(r["deletion"])]
                    check(f"{tag} a row is active on the date of service", bool(live))
                    if kind == "BYPASS":
                        check(f"{tag} the row allows a modifier bypass", any(r["indicator"] == 1 for r in live))
        reason = result.get("reason")
        if reason is not None or result["disposition"] in ("NOT_EVALUABLE", "QUARANTINED"):
            family = "NOT_EVALUABLE" if reason in ("NO_QUARTER", "EDIT_LOOP", "CUSTOM_REVIEW") else "QUARANTINED"
            check("the reason belongs to the outcome", reason is not None and result["disposition"] == family,
                  f"reason {reason} with outcome {result['disposition']}")
        if dos and table and got_disposition(result) != "QUARANTINED":
            held = (quarter, table, "mue") in releases and (table == "DME" or (quarter, table, "ptp") in releases)
            check("a table is held for the date of service exactly when the line was evaluated",
                  held == (result.get("reason") != "NO_QUARTER"),
                  f"{'held' if held else 'not held'} in {quarter} {table}, reason {result.get('reason')}")
        deny = any(k in ("PTP", "MUE", "CUSTOM") for k in kinds)
        hold = any(k in ("CYCLE", "CUSTOM_REVIEW") for k in kinds)
        got = result["disposition"]
        if got == "QUARANTINED":
            check("the outcome follows from the edits", not kinds)
        elif got == "NOT_EVALUABLE" and result.get("reason") == "NO_QUARTER":
            check("the outcome follows from the edits", not kinds)
        else:
            want = "DENY" if deny else "NOT_EVALUABLE" if hold else "PAY"
            check("the outcome follows from the edits", got == want, f"edits give {want}, certificate says {got}")
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as error:
        check("the certificate is complete", False, f"{type(error).__name__}: {error}")
    return out


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    key = None
    if "--key" in argv:
        i = argv.index("--key")
        key = argv[i + 1]
        del argv[i:i + 2]
    if len(argv) != 1:
        print(__doc__)
        return 2
    try:
        with open(argv[0], encoding="utf-8") as handle:
            cert = json.load(handle)
    except (OSError, ValueError) as error:
        print("FAIL cannot read the certificate:", error)
        return 1
    results = verify(cert, key)
    for name, ok, detail in results:
        print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    good = all(ok for _, ok, _ in results)
    print("CERTIFICATE VALID" if good else "CERTIFICATE REJECTED")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
