"""Offline successor reader for two exact formats and two generations.

The private predecessor is provided by its owner. No service or file writes.
Keep the original INSTALL literal's spacing and all surrounding source intact.
"""
import ast
import hashlib

PUBLIC = "aef7c38cea98727e52234c137270b21c5acdf94fd23516d81907df9c42d5f8d6"
OBSERVED = "565fe2fdf0bdd4b63779c0cab27a0a2e3b7c13011c0a4412fc41822b738f49a7"
CANARY = {PUBLIC: "d1321b2c1302b7c5af817d95da32960525154a927593a3b1182fb6e88cdb6cc1",
          OBSERVED: "7f00a7ab42f7c728f41f04b2e5c0269a4216343bc0542a63d812d6473ffaa062"}
AFTER = {PUBLIC: "ca62f27dd6926f3635640bc92ef3e28129b6c688e44c839e7da5a63e852b718a",
         OBSERVED: "292da4fb07bad3736b3f9df6509c7f3338350ac186515c0e5e3e0b63bd21ac9b"}
AFTER.update({CANARY[k]: AFTER[k] for k in CANARY})
CANARY_READER = "a8c4957835dc5c70102e772343e160e8546d76a61e39b031ead08920c92febcb"
PREFIX = "\nimport fcntl, json, os, stat, sys, tempfile\n"
READER = "96dba76be9b2dccdaaf7bc20a0e74a12c66181fe8f2481f170c86bee9e42ee5e"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def literal(raw):
    [assignment] = [item for item in ast.parse(raw).body if isinstance(item, ast.Assign)
                    and any(isinstance(v, ast.Name) and v.id == "INSTALL" for v in item.targets)]
    text = ast.literal_eval(assignment.value)
    if type(text) is not str or raw.count(repr(text).encode()) != 1:
        raise ValueError("unexpected_install_literal")
    return text


def transform(raw, prior_reader, successor):
    """Return a review candidate bound to the exact predecessor and source report."""
    report = successor["report"]
    reader = successor["reader"]
    if sha(raw) not in AFTER or sha(prior_reader) != (READER if sha(raw) in CANARY else CANARY_READER):
        raise ValueError("unapproved_controller_predecessor")
    if sha(reader) != report["readerSha256"] or not reader.startswith(prior_reader):
        raise ValueError("controller_registry_binding")
    old = literal(raw)
    prefix = PREFIX + prior_reader.decode()
    if not old.startswith(prefix) or old.count(prior_reader.decode()) != 1:
        raise ValueError("controller_registry_location")
    expected = ("\nFUNCTIONAL_FAMILIES = {**FUNCTIONAL_FAMILIES, **"
                '{"' + report["sdk"] + '":{"native":"' + report["native"]
                + '","parent":"' + report["parentSdk"] + '"}}}\n').encode()
    if not reader.endswith(expected) or sha(reader[:-len(expected)]) != CANARY_READER:
        raise ValueError("unexpected_reader_delta")
    new = PREFIX + reader.decode() + old[len(prefix):]
    candidate = raw.replace(repr(old).encode(), repr(new).encode(), 1)
    if literal(candidate) != new or sha(candidate) != AFTER[sha(raw)]:
        raise ValueError("controller_registry_literal")
    compile(candidate, "device_scripts.py", "exec", dont_inherit=True)
    compile(new, "INSTALL", "exec", dont_inherit=True)
    return candidate
