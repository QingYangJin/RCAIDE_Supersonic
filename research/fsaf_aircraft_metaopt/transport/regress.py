"""Separate workstation replay of unmodified g2.3.0 with official local dependencies."""
import argparse
import hashlib
from pathlib import Path
from backend import G2,load
from collect import write


def sha(path):
    return hashlib.sha256(Path(path).read_bytes().replace(b'\r\n',b'\n')).hexdigest()


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--folder',type=Path,default=Path('runs/official'))
    p.add_argument('--src',type=Path)
    p.add_argument('--airfoils',type=Path)
    p.add_argument('--execute',action='store_true')
    a=p.parse_args()
    g=load(G2)
    if a.src:
        g.SRC=str(a.src.resolve())
    if a.airfoils:
        g.AFDIR=str(a.airfoils.resolve())
    print(g.MODEL_VERSION,g.SRC,g.AFDIR,sha(G2))
    if not a.execute:
        raise SystemExit()
    if g.MODEL_VERSION!='g2.3.0' or sha(G2)!='5f524e01f24907a2d93c55e4f4a8ddfd73d7a8fb04c0db329e453faa06f00fbd':
        raise ValueError('Check g2 against #26')
    if sha(G2.with_name('wing_tank.py'))!='c0ee40ee8f28caf8953e916c5f9c20c693a55673450112b64703b3455e0d109e':
        raise ValueError('Check wing_tank against #26')
    source=sha(g.SRC)
    for k,f in g.AF_FILES.items():
        data=Path(g.AFDIR,f).read_bytes().replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
        if hashlib.sha256(data).hexdigest()!=g.AF_SHA[k]:
            raise ValueError('Airfoil mismatch '+f)
    a.folder.mkdir(parents=True,exist_ok=False)
    g.LEDGER=str(a.folder/'official.jsonl')
    g.CACHE=str(a.folder/'cache.jsonl')
    g.AFOUT=str(a.folder/'airfoils')
    r=g.evaluate_aircraft(g.X0,g.TASK_MATRIX['T01'],use_cache=False)
    segs=[s['tag'] for s in r['summary']['segments']]
    success=bool(r.get('feasible') and g.vlm_call_count()==30 and
                 len(r['summary']['segments'])==7 and
                 segs==['climb_1','climb_2','climb_3','cruise','descent_1','descent_2','descent_3'] and
                 abs(r['objective_fuel_kg']-4161.444669708770)<1.e-5)
    write(a.folder/'replay.json',dict(passed=success,vlm_calls=g.vlm_call_count(),
                                     g2_sha=sha(G2),wing_tank_sha=sha(G2.with_name('wing_tank.py')),
                                     source_sha=source,segs=segs,record=r))
    print('PASS' if success else 'FAIL',r.get('failure_codes'),r.get('objective_fuel_kg'))
    raise SystemExit(0 if success else 1)
