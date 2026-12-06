"""野生ポケモン出現データ（src/data/wild_encounters.json）。
base_label の末尾 _FireRed / _LeafGreen で版を区別する。出現率はフィールド定義の encounter_rates（スロットごと％）。"""
import json
from common.paths import PFR, UNKNOWN


def load_encounters() -> list:
    j = json.loads((PFR / "src/data/wild_encounters.json").read_text(encoding="utf-8"))
    rows = []
    for g in j["wild_encounter_groups"]:
        rates = {f["type"]: f.get("encounter_rates") for f in g["fields"]}
        for e in g["encounters"]:
            label = e.get("base_label", "")
            ver = "FIRERED" if label.endswith("_FireRed") else "LEAFGREEN" if label.endswith("_LeafGreen") else "BOTH"
            for method in ("land_mons", "water_mons", "rock_smash_mons", "fishing_mons"):
                if method not in e:
                    continue
                block = e[method]
                r = rates.get(method) or []
                for slot, mon in enumerate(block.get("mons", [])):
                    rows.append({
                        "map_id": e["map"], "version": ver, "method": method.replace("_mons", ""),
                        "encounter_rate": block.get("encounter_rate"), "slot": slot,
                        "species": mon["species"], "min_level": mon["min_level"], "max_level": mon["max_level"],
                        "slot_rate_percent": r[slot] if slot < len(r) else UNKNOWN,
                        "base_label": label,
                    })
    return rows
