"""Comprueba el catálogo, la equivalencia con el prompt y los ejemplos monetarios."""
import json
import re
from collections import Counter
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parent
prompt = (ROOT.parent / "PROMPT_MAESTRO.md").read_text(encoding="utf-8")


def read(name):
    return json.loads((ROOT / f"{name}.json").read_text(encoding="utf-8"))


def check(condition, message):
    if not condition:
        raise ValueError(message)


tasks, tests, refs = (read(name) for name in ["tareas", "escenarios", "referencias"])
for records, prefix, digits, size in [(tasks, "T", 3, 215), (tests, "E", 2, 32), (refs, "R", 2, 67)]:
    keys = [r["id"] for r in records]
    expected = [f"{prefix}{n:0{digits}d}" for n in range(1, size+1)]
    check(keys == expected, f"Faltan o se repiten códigos en {prefix}")
check(Counter(x["area"] for x in tasks) == {"General":131,"Consultoría":47,"Laboratorio":37}, "Áreas")
check(len({x["group"] for x in tasks}) == 20, "Grupos")
for r in refs:
    check(r["url"].startswith("https://"), r["id"])
    check(f'- {r["id"]} [{r["title"]}]({r["url"]})' in prompt, r["id"])
for r in tasks:
    check(r["mode"] in ("A","H","P","E"), r["id"])
    check(not r["reference"] or r["reference"] in {v["id"] for v in refs}, r["id"])
    fields = ["id","trigger","kind","mode","roles","action","evidence","reference"]
    line = "| " + " | ".join(r[k] or "" for k in fields) + " |"
    check(prompt.count(line) == 1, r["id"])
    group = prompt.split(line)[0].rsplit("### ",1)[1].splitlines()[0]
    check(group == f'{r["group"]} ({r["area"]})', r["id"])
for r in tests:
    line = "| " + " | ".join(r[k] for k in ["id","title","given","expected"]) + " |"
    check(prompt.count(line) == 1, r["id"])
for block in re.findall(r"```json\n(.*?)\n```",prompt,re.S):
    json.loads(block)


def case(number):
    scenario = tests[number-1]
    return scenario["input"], scenario["output"]


x, y = case(4)
base = x["people"] * D(x["monthly"]) * D(x["dedication"]) * x["months"]
loaded = base * D(x["factor"])
check(base == D(y["base"]) and loaded == D(y["loaded"]) and loaded + D(x["direct"]) == D(y["subtotal"]), "E04")
x, y = case(6)
left = D(x["open"]) - D(x["applied"])
check(left == D(y["balance"]) and (D(x["attempt"]) <= left) == y["last_allowed"], "E06")
x, y = case(7)
gross = D(x["service"]) + D(x["vat"])
net = gross - sum(map(D,x["withholdings"])) - D(x["advance"]) - D(x["guarantee"])
check(gross == D(y["invoice"]) and net == D(y["expected_cash"]), "E07 giro")
check(net-D(x["deposits"][0]) == D(y["after_first"]), "E07 primer pago")
check(net-sum(map(D,x["deposits"])) == D(y["after_second"]), "E07 liquidación")
check(x["guarantee"] == y["guarantee_open"], "E07 garantía")
x, y = case(9)
cost = sum(map(D,x["costs"]))
gain = D(x["revenue"]) - cost
check(cost == D(y["cost"]) and cost/x["samples"] == D(y["per_sample"]), "E09 costos")
check(gain == D(y["result"]) and gain/D(x["revenue"]) == D(y["margin"]), "E09 margen")
x, y = case(10)
check(D(y["allocated"]) == cost and D(y["sales"]) == 0 and y["margin"] is None, "E10")
x, y = case(11)
check(x["packages"] * D(x["unit_price"]) + D(x["extra"]) == D(y["subtotal"]) and y["repeats_charged"] == 0, "E11")
x, y = case(13)
q, rem = divmod(int(D(x["amount"])*100), len(x["weights"]))
check([D(q+(i<rem))/100 for i in range(len(x["weights"]))] == list(map(D,y["amounts"])), "E13")
x, y = case(15)
units = x["units"] - x["used"]
check(units == y["units_left"] and D(x["price"])*units == D(y["stock"]), "E15 stock")
check(x["used"]*D(x["price"]) == D(y["cost"]) and (x["attempt"]<=units) == y["last_allowed"], "E15 consumo")
x, y = case(16)
check([D(ratio)*D(x["total"]) for ratio in x["ratios"]] == list(map(D,y["amounts"])), "E16")
check(sum(map(D,y["amounts"])) == D(x["total"]), "E16 suma")
print("Catálogo verificado. 215 tareas, 20 procesos, 32 escenarios, 67 referencias y ejemplos numéricos consistentes.")
