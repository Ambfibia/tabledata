"""Lossless authoring tables for the shared RustyFusion/FFOneUnity XDT."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

HERE = Path(__file__).resolve().parent
XDT = HERE.parent / "xdt.json"
CLOTHING = ("id", "level", "rarity", "sex", "mesh", "icon", "price", "sellPrice",
            "defense", "dodge", "protection", "starterZone", "extra")
OBJECTIVE = ("enemy", "kills", "item", "count", "dropItem", "dropRate", "startCount")
TABLES = ("npc", "mission", "shirts", "pants", "shoes", "hat")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate field {key}")
        result[key] = value
    return result


def dumps(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def schema(folder):
    config = json.loads((folder / "schema.json").read_bytes(), object_pairs_hook=unique)
    require(config["version"] == 1 and set(config["tables"]) == set(TABLES), "expected XDT authoring v1")
    return config["tables"]


def defaults(spec, fields):
    values = dict.fromkeys(spec["columns"], 0)
    values.update(spec["defaults"])
    if "profiles" in spec:
        key = fields.get("profile")
        require(key in spec["profiles"], f"unknown NPC profile {key!r}")
        values.update(spec["profiles"][key])
    for key, value in spec["defaults"].items():
        if value == "$id":
            values[key] = fields["id"]
    if "starterZone" in fields:
        require("cash" not in fields, "cash and starterZone are mutually exclusive")
        values["cash"] = None
    return values


def compact(spec, row):
    columns = spec["columns"]
    fields = {k: row[v] for k, v in columns.items() if v in row}
    require(len(fields) == len(row), f"unmapped columns {row.keys() - set(columns.values())}")
    result = {"id": fields["id"]}
    if "profiles" in spec:
        profiles = {p["category"]: key for key, p in spec["profiles"].items()}
        result["profile"] = profiles[fields["category"]]
    if "mission" in fields:
        result.update(mission=fields["mission"], type=fields["type"])
        slots = [{key: fields[key][i] for key in OBJECTIVE if fields[key][i]} for i in range(3)]
        while slots and not slots[-1]:
            slots.pop()
        if slots:
            result["objectives"] = slots
        for key in OBJECTIVE:
            del fields[key]
    base = defaults(spec, fields | result)
    for key, value in fields.items():
        if dumps(value) != dumps(base[key]):
            if isinstance(value, list):
                value = value.copy()
                while value and value[-1] == 0:
                    value.pop()
            result[key] = value
    return result


def expand(spec, source):
    require(isinstance(source, dict), "expected a row object")
    fields = source.copy()
    require(type(fields.get("id")) is int and fields["id"] >= 0, "missing or invalid id")
    columns = spec["columns"]
    values = defaults(spec, fields)
    if "profiles" in spec:
        del fields["profile"]
        require("category" not in fields, "choose category through profile")
    if "mission" in columns:
        require("mission" in fields and "type" in fields, "mission and type are required")
        require(not fields.keys() & set(OBJECTIVE), "use objectives for slot fields")
        slots = fields.pop("objectives", [])
        require(isinstance(slots, list) and len(slots) <= 3, "expected at most three objectives")
        for slot in slots:
            require(isinstance(slot, dict) and slot.keys() <= set(OBJECTIVE), f"invalid objective {slot}")
        for key in OBJECTIVE:
            fields[key] = [slot.get(key, 0) for slot in slots]
    for key, value in fields.items():
        require(key in columns, f"unknown column {key}")
        default = values[key]
        if isinstance(default, list):
            require(isinstance(value, list) and len(value) <= len(default)
                    and all(type(i) is int for i in value), f"bad array {key}")
            value = value + [0] * (len(default) - len(value))
        elif key == "_ffoneInventory":
            require(isinstance(value, dict), "invalid inventory extension")
        elif isinstance(default, str):
            require(isinstance(value, str), f"expected string in {key}")
        elif columns[key].startswith("m_f"):
            require(type(value) in (float, int) and math.isfinite(value), f"invalid number in {key}")
        else:
            require(type(value) is int, f"expected integer in {key}")
        values[key] = value
    return {col: values[k] for k, col in columns.items() if values[k] is not None}


def export(folder, doc):
    tables = schema(HERE)
    folder.mkdir()
    (folder / "schema.json").write_bytes((HERE / "schema.json").read_bytes())
    for name, spec in tables.items():
        rows = doc[spec["table"]][spec["data"]]
        items = (compact(spec, row) for row in rows)
        if name in ("npc", "mission"):
            with (folder / (name + ".jsonl")).open("w", encoding="utf-8", newline="\n") as out:
                for item in items:
                    out.write(dumps(item) + "\n")
        else:
            with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as out:
                writer = csv.DictWriter(out, CLOTHING, lineterminator="\n")
                writer.writeheader()
                for item in items:
                    extra = {key: item.pop(key) for key in list(item) if key not in CLOTHING}
                    if extra:
                        item["extra"] = dumps(extra)
                    writer.writerow(item)
    save_revision(folder, doc, tables)


def parse_csv(row):
    require(len(row) == len(CLOTHING), "wrong column count")
    result = {k: int(v) for k, v in zip(CLOTHING[:-1], row) if v.strip()}
    if row[-1]:
        extra = json.loads(row[-1], object_pairs_hook=unique)
        require(isinstance(extra, dict) and not extra.keys() & set(CLOTHING), "invalid extra fields")
        result.update(extra)
    return result


def read_rows(folder, name, spec):
    text = name in ("npc", "mission")
    path = folder / (name + (".jsonl" if text else ".csv"))
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        lines = stream if text else csv.reader(stream, strict=True)
        if not text:
            require(next(lines, None) == list(CLOTHING), f"{path}: wrong header")
        for line, raw in enumerate(lines, 1 if text else 2):
            try:
                item = json.loads(raw, object_pairs_hook=unique) if text else parse_csv(raw)
                row = expand(spec, item)
                require(item["id"] not in seen, f"duplicate id {item['id']}")
                seen.add(item["id"])
                yield row
            except (TypeError, ValueError, KeyError) as error:
                raise ValueError(f"{path.name}:{line}: {error}") from error


def revision(doc, tables):
    digest = hashlib.sha256()
    for name in TABLES:
        spec = tables[name]
        digest.update(dumps(doc[spec["table"]][spec["data"]]).encode())
    return digest.hexdigest()


def atomic(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        out.write(content)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def save_revision(folder, doc, tables):
    atomic(folder / "base.sha256", (revision(doc, tables) + "\n").encode())


def validate_links(doc, previous):
    rows = doc["m_pMissionTable"]["m_pMissionData"]
    tasks = {row["m_iHTaskID"] for row in rows}
    missions = {row["m_iHMissionID"] for row in rows}
    npcs = {row["m_iNpcNumber"] for row in doc["m_pNpcTable"]["m_pNpcData"]}
    targets = {"m_iSUOutgoingTask": tasks, "m_iFOutgoingTask": tasks, "m_iCSTReqMission": missions,
               "m_iCSUEnemyID": npcs, "m_iHNPCID": npcs, "m_iHTerminatorNPCID": npcs,
               "m_iHJournalNPCID": npcs, "m_iSTGrantWayPoint": npcs, "m_iCSUDEFNPCID": npcs}
    for i, row in enumerate(rows):
        task = row["m_iHTaskID"]
        require(task == 0 or row["m_iHMissionID"] > 0, f"task {task}: missing mission")
        for field, ids in targets.items():
            value = row[field]
            for ref in value if isinstance(value, list) else [value]:
                if ref in ids:
                    continue
                message = f"task {task}: {field} references missing ID {ref}"
                # Surface inherited broken links without inventing a replacement task.
                require(i < len(previous) and previous[i].get(field) == value, message)
                print("Existing XDT warning:", message)


def compile_tables(folder, doc):
    tables = schema(folder)
    base = revision(doc, tables)
    changes = []
    previous = doc["m_pMissionTable"]["m_pMissionData"]
    for name, spec in tables.items():
        group = doc[spec["table"]]
        original = group[spec["data"]]
        rows = list(read_rows(folder, name, spec))
        id_key = spec["columns"]["id"]
        require(len(rows) >= len(original), f"{name}: removed rows")
        for old, new in zip(original, rows):
            require(old[id_key] == new[id_key], f"{name}: changed order or ID at {old[id_key]}")
            if dumps(old) != dumps(new):
                require(old[id_key] != 0, f"{name}: reserved row 0 changed")
                changes.append(f"{name} #{old[id_key]}")
        changes.extend(f"{name} +{row[id_key]}" for row in rows[len(original):])
        group[spec["data"]] = rows
    validate_links(doc, previous)
    if changes:
        require(base == (folder / "base.sha256").read_text().strip(),
                "XDT changed separately. Export to a new directory and reconcile changes first.")
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("export", "check", "build", "publish"))
    parser.add_argument("output", nargs="?", type=Path)
    parser.add_argument("--folder", type=Path, default=HERE)
    args = parser.parse_args()
    require(bool(args.output) == (args.action in ("export", "build")), "export/build need a new output path")
    original = XDT.read_bytes()
    doc = json.loads(original)
    if args.action == "export":
        export(args.output, doc)
        args.folder = args.output
    changes = compile_tables(args.folder, doc)
    print(f"{len(TABLES)} tables, {len(changes)} changed rows", *changes[:12])
    if args.action in ("check", "export"):
        require(not changes, "authoring files and xdt.json differ")
    elif args.action == "build" or changes:
        content = (json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
        if args.action == "build":
            with args.output.open("xb") as file:
                file.write(content)
        else:
            require(XDT.read_bytes() == original, "XDT changed during publication")
            atomic(XDT, content)
    if args.action == "publish":
        save_revision(args.folder, doc, schema(args.folder))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, csv.Error) as error:
        raise SystemExit(str(error)) from error
