"""Build and query the local national Pokedex with Python's standard library."""
import argparse
import csv
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "vendor/pokeapi/data/v2/csv"
DATABASE = ROOT / "data/pokemon.sqlite3"
TITLE_SQL = """
SELECT v.id, v.identifier, coalesce(n.name,CASE WHEN v.identifier='champions' THEN 'チャンピオンズ' ELSE v.identifier END) AS name, g.id AS group_id,
       g.identifier AS version_group, g.generation_id
FROM versions v JOIN version_groups g ON g.id=v.version_group_id
LEFT JOIN version_names n ON n.version_id=v.id AND n.local_language_id=1
WHERE g.generation_id>=3 ORDER BY g."order", v.id
"""


def build():
    temp = DATABASE.with_suffix(".building")
    temp.unlink(missing_ok=True)
    with sqlite3.connect(temp) as db:
        for path in sorted(SOURCE.glob("*.csv")):
            with path.open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.reader(stream)
                fields = next(reader)
                # NUMERIC affinity preserves nonnumeric strings while typing identifiers and stats.
                text_fields = {"name","identifier","form_identifier","description","flavor_text","genus",
                               "short_effect","effect","text","message","condition_expression"}
                columns = ", ".join(f'"{k}" {"TEXT" if k in text_fields else "NUMERIC"}' for k in fields)
                db.execute(f'CREATE TABLE "{path.stem}" ({columns})')
                params = ",".join("?" for _ in fields)
                db.executemany(f'INSERT INTO "{path.stem}" VALUES ({params})',
                               ([s if s else None for s in row] for row in reader))
        for table, keys in {
            "pokemon_moves":"pokemon_id,version_group_id", "encounters":"pokemon_id,version_id",
            "pokemon_species_names":"pokemon_species_id,local_language_id",
            "pokemon_species_flavor_text":"species_id,version_id", "pokemon":"species_id",
            "pokemon_forms":"pokemon_id", "pokemon_stats":"pokemon_id", "pokemon_types":"pokemon_id",
            "pokemon_abilities":"pokemon_id", "move_names":"move_id,local_language_id",
            "pokemon_species":"id", "moves":"id", "location_areas":"id", "locations":"id",
        }.items():
            db.execute(f'CREATE INDEX "idx_{table}" ON "{table}" ({keys})')
        species = [r[0] for r in db.execute("SELECT id FROM pokemon_species ORDER BY id")]
        assert species == list(range(1,1026)), "National Dex changed; review coverage"
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    db.close()
    temp.replace(DATABASE)


def rows(db, sql, args=()):
    return [dict(row) for row in db.execute(sql,args)]


def lookup(db, title, species):
    titles = rows(db,TITLE_SQL)
    game = next((t for t in titles if title in (t["name"],t["identifier"])), None)
    if not game:
        raise ValueError("Unknown title; run titles")
    record = rows(db, """
        SELECT s.*,n.name AS name_ja FROM pokemon_species s
        JOIN pokemon_species_names n ON n.pokemon_species_id=s.id AND n.local_language_id=1
        WHERE s.id=? OR s.identifier=? OR n.name=?""", (species,species,species))
    if not record:
        raise ValueError("Unknown species")
    national = record[0]
    sid = national["id"]
    forms = rows(db,"SELECT * FROM pokemon WHERE species_id=? ORDER BY id",(sid,))
    for form in forms:
        pid = form["id"]
        form["base_stats_current"] = rows(db,"SELECT s.identifier,p.base_stat,p.effort FROM pokemon_stats p JOIN stats s ON s.id=p.stat_id WHERE p.pokemon_id=? ORDER BY s.id",(pid,))
        form["types_current"] = rows(db,"SELECT t.identifier FROM pokemon_types p JOIN types t ON t.id=p.type_id WHERE p.pokemon_id=? ORDER BY p.slot",(pid,))
        form["abilities_current"] = rows(db,"SELECT a.identifier,p.is_hidden,p.slot FROM pokemon_abilities p JOIN abilities a ON a.id=p.ability_id WHERE p.pokemon_id=? ORDER BY p.slot",(pid,))
        form["forms"] = rows(db,"SELECT * FROM pokemon_forms WHERE pokemon_id=?",(pid,))
        form["moves_in_version_group"] = rows(db,"""
            SELECT m.identifier, n.name, method.identifier AS method, pm.level
            FROM pokemon_moves pm JOIN moves m ON m.id=pm.move_id
            JOIN pokemon_move_methods method ON method.id=pm.pokemon_move_method_id
            LEFT JOIN move_names n ON n.move_id=m.id AND n.local_language_id=1
            WHERE pm.pokemon_id=? AND pm.version_group_id=? ORDER BY method.id,pm.level,m.id""",
            (pid,game["group_id"]))
        form["encounters_in_title"] = rows(db,"""
            SELECT e.id,l.identifier AS location,a.identifier AS area, m.identifier AS method,
                   e.min_level,e.max_level,s.rarity
            FROM encounters e JOIN location_areas a ON a.id=e.location_area_id
            JOIN locations l ON l.id=a.location_id JOIN encounter_slots s ON s.id=e.encounter_slot_id
            JOIN encounter_methods m ON m.id=s.encounter_method_id
            WHERE e.pokemon_id=? AND e.version_id=? ORDER BY e.id""",(pid,game["id"]))
    result = {"title":game,"national_species":national,"national_variants":forms}
    result["flavor_text_in_title"] = rows(db,"SELECT language_id,flavor_text FROM pokemon_species_flavor_text WHERE species_id=? AND version_id=? AND language_id IN (1,11,9)",(sid,game["id"]))
    if game["identifier"] == "champions":
        catalogue = json.loads((ROOT/"data/champions.json").read_text(encoding="utf-8"))
        result["champions_battle_forms"] = {k:v for k,v in catalogue["species"].items() if v["num"]==sid}
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("build")
    sub.add_parser("titles")
    query=sub.add_parser("lookup")
    query.add_argument("title")
    query.add_argument("species")
    args=parser.parse_args()
    if args.command=="build":
        build()
        return
    with sqlite3.connect(DATABASE.as_uri()+"?mode=ro",uri=True) as db:
        db.row_factory=sqlite3.Row
        data = rows(db,TITLE_SQL) if args.command=="titles" else lookup(db,args.title,args.species)
        print(json.dumps(data,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
