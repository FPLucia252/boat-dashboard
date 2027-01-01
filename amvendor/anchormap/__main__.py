"""python3 -m anchormap run [--drop auto|"YYYY-MM-DD HH:MM" ET|ISO-UTC] [--chain-ft N] [--chartshot PNG ...] [--tag X] [--live] [--no-fetch]"""
import argparse, json, shutil, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from anchormap import detect as DT


def main():
    ap = argparse.ArgumentParser(prog="python3 -m anchormap", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="detect the stay, pull (read-only) + cache Pi logs, fit, draw the big + zoom maps")
    r.add_argument("--drop", default="auto", help="auto = latest anchor drop; or a time near the drop (ET 'YYYY-MM-DD HH:MM' or UTC ending in Z)")
    r.add_argument("--chain-ft", type=float, default=None, help="chain out (the owner's number). Default: anchorages/*.json note, else estimated from the swing (or 5:1 scope if the swing arc is small)")
    r.add_argument("--chartshot", nargs="*", default=[], help="Aqua Map screenshots, each with a <png>.json sidecar (see chartshot.py)")
    r.add_argument("--tag", default=None, help="output tag (file names *_big_<tag>.png)")
    r.add_argument("--live", action="store_true", help="live watch (keeps watch_state.json baselines) instead of the whole-stay review")
    r.add_argument("--no-fetch", action="store_true", help="use only the stay's cached Pi pulls")
    r.add_argument("--name", default=None, help="place name override (default: nearest named OSM place/beach/bay/cay)")
    r.add_argument("--no-draw", action="store_true", help="stop after detection / pulls / chartshot (no render)")
    r.add_argument("--center", default=None, help="fit the zoom frame around this neighbour (AIS name) instead of Boat dashboard; big frame unchanged")
    r.add_argument("--stays", default=str(DT.STAYS), help="root folder for per-stay output")
    a = ap.parse_args()
    root = Path(a.stays); cache = root / "_cache"
    st, D = DT.pick_stay(a.drop, cache, root)
    if not a.chain_ft and st.get("_saved_raw") and (st["_saved_raw"].get("chain_ft") not in (None, "", "None")):
        chain, src = float(st["_saved_raw"]["chain_ft"]), (st["_saved_raw"].get("chain_src") or "saved stay.json")
    else:
        chain, src = (a.chain_ft, "--chain-ft") if a.chain_ft else DT.chain_from_notes(st)
    if not chain:
        chain, R, src = DT.swing_chain_estimate(st)
    saved_raw = st.pop("_saved_raw", None); saved_dir = st.pop("_saved_dir", None)
    if saved_raw is None:
        DT.set_pin(st, chain)
    # else: saved open stay -> keep its saved drop pin (the origin the report's neighbor fits are in)
    place = a.name or (saved_raw or {}).get("place") or DT.place_name(st["lat"], st["lon"], cache)
    stay = saved_dir if saved_dir is not None else root / f"{st['t_drop'].strftime('%Y-%m-%d')}_{DT.slug(place)}"
    stay.mkdir(parents=True, exist_ok=True)
    if saved_raw is None:
        info = {k: (str(v) if k not in ("pull", "stop") else ({kk: str(vv) for kk, vv in v.items()} if v else None)) for k, v in st.items() if k != "D_stay"}
        info.update(place=place, chain_ft=chain, chain_src=src)
        (stay / "stay.json").write_text(json.dumps(info, indent=1))
    print(f"stay: {place} · drop {st['t_drop']:%a %b %d %-I:%M %p} ET · pin {st['lat']:.6f},{st['lon']:.6f} ({st['pin_method']}) · "
          f"chain {chain:.0f} ft ({src}) · water {st['water_ft']} ft · up {st['t_up'] if st['t_up'] is not None else 'still anchored'} -> {stay}", file=sys.stderr)
    from anchormap import core as C
    C.configure(stay, st, chain, src, place)
    if not a.no_fetch:
        C.fetch(); C.ensure_dims()
    else:
        C.merge_discovered()
    if a.chartshot:
        from anchormap import chartshot as CS
        dst = stay / "chartshot"; dst.mkdir(exist_ok=True); pngs = []
        for p in a.chartshot:
            p = Path(p)
            if p.resolve() != (dst / p.name).resolve():
                shutil.copy2(p, dst / p.name); shutil.copy2(str(p) + ".json", dst / (p.name + ".json"))
            pngs.append(dst / p.name)
        src_m = max(max(Path(p).stat().st_mtime, Path(str(p) + ".json").stat().st_mtime) for p in a.chartshot)
        if C.DEPTH_JSON.exists() and C.DEPTH_JSON.stat().st_mtime > src_m and json.loads(C.DEPTH_JSON.read_text()).get("shots_in") == sorted(p.name for p in pngs):
            print("chartshot: unchanged screenshots, reusing " + str(C.DEPTH_JSON), file=sys.stderr); pngs = []
    if a.chartshot and pngs:
        H = C.load_helm(); A = C.load_ais()
        Dj = CS.build(pngs, CS.Grid(C.DROP_LAT, C.DROP_LON), H, A, C.DEPTH_JSON)
        Dj["shots_in"] = sorted(p.name for p in pngs); C.DEPTH_JSON.write_text(json.dumps(Dj, indent=0))
        print("chartshot: " + json.dumps(Dj["shots"]) + " bridges: " + json.dumps([{k: v for k, v in b.items() if k != "pts"} for b in Dj["bridges"]]), file=sys.stderr)
    if a.no_draw: return
    argv = ["--no-fetch"] + ([] if a.live else ["--final"]) + (["--tag", a.tag] if a.tag else []) + (["--center", a.center] if a.center else [])
    C.main(argv)


if __name__ == "__main__":
    main()
