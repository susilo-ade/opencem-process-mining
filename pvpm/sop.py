"""SOP normatif sebagai process tree -> Petri net.

SOP PV-first (satu-satunya model acuan): grid hanya setelah SOC Low, maks 2 episode/hari,
PV Start/Stop sekali. SOP v2 dihapus pada revisi 20 Des 2026.
"""
from __future__ import annotations

from pm4py.objects.process_tree.utils.generic import parse

# Potongan tree yang dipakai ulang ------------------------------------------------
_NIGHT = "*( tau, X( 'Battery Idle', 'Battery Discharge' ) )"
_GRID_CORE = ("'Grid Import Start', *( tau, X( 'Battery Charge (Grid)', 'Battery Full', "
              "'Battery Idle', 'Battery Discharge' ) ), 'Grid Import End'")
_GRID_AFTER_SOC_LOW = f"->( 'SOC Low', {_GRID_CORE} )"
_DAY = ("->( 'PV Start', +( X( 'PV Peak', tau ), *( tau, X( 'Battery Charge (PV)', "
        "'Battery Full', 'Battery Idle', 'Battery Discharge' ) ) ), 'PV Stop' )")
_EVENING = "*( tau, X( 'Battery Discharge', 'Battery Idle' ) )"

SOP_PV_FIRST = (
    f"->( {_NIGHT}, X( tau, {_GRID_AFTER_SOC_LOW} ), {_DAY}, {_EVENING}, "
    f"X( tau, {_GRID_AFTER_SOC_LOW} ) )"
)

SOPS = {"sop_pv_first": SOP_PV_FIRST}


def sop_alphabet(name: str) -> set[str]:
    import re
    return set(re.findall(r"'([^']+)'", SOPS[name]))


def sop_petri(name: str):
    import pm4py
    tree = parse(SOPS[name])
    net, im, fm = pm4py.convert_to_petri_net(tree)
    return tree, net, im, fm


def export_sops(cfg: dict) -> dict:
    import pm4py
    from .common import LOG, out_dir
    od = out_dir(cfg, "pm4py")
    nets = {}
    for name in SOPS:
        tree, net, im, fm = sop_petri(name)
        pm4py.write_pnml(net, im, fm, str(od / f"{name}.pnml"))
        try:
            pm4py.save_vis_petri_net(net, im, fm, str(od / f"{name}.png"))
            pm4py.save_vis_process_tree(tree, str(od / f"{name}_tree.png"))
        except Exception as exc:
            LOG.warning("  visualisasi %s dilewati (graphviz?): %s", name, exc)
        nets[name] = (net, im, fm)
    return nets
