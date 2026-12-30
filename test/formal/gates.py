#!/usr/bin/env python3
"""Rewrite the clock gates of a flattened Yosys JSON netlist for formal proofs.

    gates.py in.json out.json            # flop on a gated clock -> flop on clk with an enable
    gates.py in.json out.json --check    # and assert that no energy gate matters

The rewrite is justified by icg_lemma.v. Storage gates (FIFO entries,
instruction memory, LUT tables) *are* the write enable of the word they clock.
Every other gate exists only to save energy, so --check adds, for each flop
behind one, the assertion

    gate open, or the flop's next value equals its present value

i.e. the clock edge the gate removes would have done nothing. If that holds in
every state, the chip with the gates behaves exactly like the chip without them.
"""
import json
import re
import sys

STORAGE = re.compile(r"(g_ent\[\d+\]|g_row\[\d+\])\.u_g$")


def cell(kind: str, conn: dict, width: int = 0) -> dict:
    out = {"Y"}
    par = {}
    if width:                                   # a two-input word operator
        par = {"A_SIGNED": "0", "B_SIGNED": "0", "A_WIDTH": f"{width:032b}", "B_WIDTH": f"{width:032b}",
               "Y_WIDTH": f"{1:032b}"}
    return {"hide_name": 0, "type": kind, "parameters": par, "attributes": {},
            "port_directions": {p: "output" if p in out else "input" for p in conn}, "connections": conn}


def main(src: str, dst: str, check: bool) -> None:
    d = json.load(open(src))
    d["modules"].pop("pe_icg", None)
    (top,) = [m for m in d["modules"].values() if int(m["attributes"].get("top", "0"), 2)]
    cells = top["cells"]
    gate = {}                                   # gclk net bit -> (name, clk bit, enable bit)
    for name, c in list(cells.items()):
        if c["type"] == "pe_icg":
            k = c["connections"]
            gate[k["gclk"][0]] = (name, k["clk"][0], k["en"][0])
            del cells[name]
    clocks = {g[1] for g in gate.values()}
    assert len(clocks) == 1, "all gates must hang off the one chip clock"
    flops: dict[str, int] = {}                  # energy gate -> flop bits behind it
    storage, new = set(), {}
    bits = [b for n in top["netnames"].values() for b in n["bits"] if isinstance(b, int)]
    bits += [b for c in cells.values() for v in c["connections"].values() for b in v if isinstance(b, int)]
    fresh = max(bits) + 1
    for name, c in cells.items():
        if "CLK" not in c["connections"]:
            for v in c["connections"].values():
                assert not any(b in gate for b in v), f"{name}: gated clock used as data"
            continue
        clk = c["connections"]["CLK"][0]
        assert c["type"] in ("$dff", "$adff"), f"{name}: unexpected {c['type']}"
        assert int(c["parameters"]["CLK_POLARITY"], 2) == 1
        if clk not in gate:
            assert clk in clocks, f"{name}: clocked by something else than clk or a gate"
            continue
        gname, root, en = gate[clk]
        k = c["connections"]
        k["CLK"], k["EN"] = [root], [en]
        c["type"] += "e"
        c["parameters"]["EN_POLARITY"] = "1"
        c.setdefault("port_directions", {})["EN"] = "input"
        if STORAGE.search(gname):
            storage.add(gname)
            continue
        w = len(k["D"])
        flops[gname] = flops.get(gname, 0) + w
        if check:
            same, ok = fresh, fresh + 1
            fresh += 2
            i = len(new)
            new[f"same{i}"] = cell("$eq", {"A": k["D"], "B": k["Q"], "Y": [same]}, w)
            new[f"ok{i}"] = cell("$or", {"A": [en], "B": [same], "Y": [ok]}, 1)
            new[f"gate_does_not_matter{i}"] = cell("$assert", {"A": [ok], "EN": ["1"]})
    assert len(flops) + len(storage) == len(gate), "a gate clocks nothing"
    cells.update(new)
    json.dump(d, open(dst, "w"))
    print(f"{len(flops)} energy gates ({sum(flops.values())} flops), {len(storage)} storage gates")
    if check:
        print("\n".join(f"  {g}: {n} flops" for g, n in sorted(flops.items())))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], "--check" in sys.argv[3:])
